"""
From a collector message to a prediction.

Needs torch and the committed checkpoint, so CI does not run this file. The
torch-free half of the path is covered by ``test_candles.py``.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.ml.candle_buffer import CandleBuffer
from app.ml.indicators import FEATURES
from app.ml.model_manager import CryptoPredictor, ModelManager, save_checkpoint
from app.rabbitmq import consumer as consumer_module
from app.services import candle_backfill

HOUR = 3_600_000
T0 = 1_766_620_800_000


def message(index, is_closed=True, symbol="BTCUSDT", interval="1h"):
    """A collector message shaped like an aio-pika delivery."""
    body = {
        "symbol": symbol,
        "interval": interval,
        "openTime": T0 + index * HOUR,
        "open": 100.0,
        "high": 102.0,
        "low": 99.0,
        "close": 100.0 + index % 7,
        "volume": 10.0,
        "isClosed": is_closed,
    }

    class Delivery:
        def __init__(self):
            self.body = json.dumps(body).encode()

        @asynccontextmanager
        async def process(self):
            yield

    return Delivery()


@pytest.fixture
def buffer(monkeypatch):
    """An empty buffer in place of the shared one."""
    fresh = CandleBuffer()
    monkeypatch.setattr(consumer_module, "candle_buffer", fresh)
    return fresh


@pytest.fixture
def backfilled(monkeypatch):
    """Record backfill requests instead of calling Binance."""
    calls = []

    async def record(symbols, interval="1h", limit=200):
        calls.append(symbols)
        return {}

    monkeypatch.setattr(consumer_module, "backfill", record)
    return calls


def deliver(*messages, publisher=None):
    """Pass messages through the consumer in order."""
    consumer = consumer_module.PredictionConsumer()
    consumer._publisher = publisher

    async def go():
        for item in messages:
            await consumer._process_price_message(item)

    asyncio.run(go())


class TestConsumer:
    """Messages are filtered before they reach the model."""

    def test_updates_of_an_open_candle_are_dropped(self, buffer, backfilled):
        deliver(*[message(0, is_closed=False) for _ in range(60)])

        assert buffer.status() == {}
        assert backfilled == []

    def test_a_missed_candle_is_fetched_again(self, buffer, backfilled):
        """A reconnect can swallow the closing message of an hour."""
        deliver(*[message(i) for i in range(160)])
        backfilled.clear()

        deliver(message(160), message(162, symbol="BTCUSDT"))

        assert backfilled == [["BTCUSDT"]]

    def test_other_intervals_do_not_trigger_a_backfill(self, buffer, backfilled):
        deliver(message(0, interval="5m"))

        assert "5m" in buffer.status()["BTCUSDT"]
        assert backfilled == []

    def test_publishes_a_prediction_after_a_closed_candle_when_enabled(
        self, buffer, backfilled, manager, monkeypatch
    ):
        monkeypatch.setattr(settings, "auto_predict", True)
        monkeypatch.setattr(consumer_module, "model_manager", manager)
        publisher = AsyncMock()

        deliver(*[message(i) for i in range(150)], publisher=publisher)

        publisher.publish_prediction.assert_awaited_once()
        published = publisher.publish_prediction.await_args.args[0]
        assert 0 < published["probability_up"] < 1


def save_random_model(path, calibration=1.0, **changes):
    """A model with random weights, saved the way training saves it."""
    torch.manual_seed(0)
    parts = {
        "center": np.zeros(len(FEATURES)),
        "scale": np.array([0.01, 1, 10, 0.1, 1]),
        "calibration": calibration,
        "trained_until": "2026-07-01",
        "evaluation": {"accuracy": 0.52},
    }
    save_checkpoint(path, CryptoPredictor(len(FEATURES), 8, 1), **parts, **changes)
    return str(path)


@pytest.fixture
def manager(buffer, tmp_path):
    """A manager that reads the test's buffer and has a model loaded."""
    loaded = ModelManager(buffer)
    assert loaded.load_model(save_random_model(tmp_path / "model.pt")) is True
    return loaded


class TestModelManager:
    """The checkpoint runs on closed candles only and answers with a probability."""

    def test_predicts_from_a_full_buffer(self, buffer, backfilled, manager):
        assert manager.can_predict("BTCUSDT", "1h") is False, "no candles yet"
        deliver(*[message(i) for i in range(200)])

        result = manager.predict("BTCUSDT", "1h")

        assert result["last_close"] == 100.0 + 199 % 7
        assert result["as_of"] == buffer.as_of("BTCUSDT", "1h")
        assert 0 < result["probability_up"] < 1

    def test_the_model_forecasts_no_price_and_gives_no_trading_signal(
        self, buffer, backfilled, manager
    ):
        deliver(*[message(i) for i in range(200)])

        assert set(manager.predict("BTCUSDT", "1h")) == {
            "symbol", "interval", "as_of", "last_close", "probability_up",
        }

    def test_calibration_pulls_the_probability_towards_a_half(
        self, buffer, backfilled, tmp_path
    ):
        """Shown as it is, the network's own number would be overconfident."""
        deliver(*[message(i) for i in range(200)])
        odds = []
        for calibration in (1.0, 0.5):
            loaded = ModelManager(buffer)
            loaded.load_model(save_random_model(tmp_path / "model.pt", calibration))
            p = loaded.predict("BTCUSDT", "1h")["probability_up"]
            odds.append(np.log(p / (1 - p)))

        assert abs(odds[0]) > 0.01, "the random model has an opinion"
        assert odds[1] == pytest.approx(odds[0] / 2, abs=5e-4), "rounded to four digits"

    def test_a_checkpoint_with_other_inputs_is_refused(self, buffer, tmp_path):
        """The first model had six inputs; feeding it these five would be nonsense."""
        path = save_random_model(tmp_path / "old.pt", feature_cols=["log_ret", "sentiment"])
        loaded = ModelManager(buffer)

        assert loaded.load_model(path) is False
        assert loaded.is_loaded is False


class TestPredictRoute:
    """Pairs the model never saw are refused, not extrapolated."""

    @pytest.mark.parametrize(
        "symbol,interval", [("ETHUSDT", "1h"), ("BTCUSDT", "4h"), ("ethusdt", "1h")]
    )
    def test_untrained_pair_is_422(self, symbol, interval):
        response = TestClient(app).get(
            "/predictions/predict", params={"symbol": symbol, "interval": interval}
        )

        assert response.status_code == 422
        assert response.json()["detail"] == "Model was trained on BTCUSDT 1h only"

    @pytest.fixture
    def binance_down(self, monkeypatch):
        async def backfill(symbols, interval, timeout):
            pass

        monkeypatch.setattr(candle_backfill, "backfill", backfill)
        monkeypatch.setattr(candle_backfill, "_last_try", {})

    def test_old_prices_are_not_extrapolated(self, monkeypatch, buffer, binance_down):
        from app.routes import prediction_routes

        buffer.merge("BTCUSDT", "1h", [json.loads(message(i).body) for i in range(200)])
        monkeypatch.setattr(candle_backfill, "candle_buffer", buffer)
        monkeypatch.setattr(prediction_routes.model_manager, "is_loaded", True)
        monkeypatch.setattr(prediction_routes.model_manager, "buffer", buffer)

        response = TestClient(app).get("/predictions/predict?symbol=BTCUSDT")

        assert response.status_code == 503
        assert "No new prices for BTCUSDT" in response.json()["detail"]

    def test_answers_with_a_probability(self, monkeypatch, buffer, manager):
        from app.routes import prediction_routes

        async def current(symbol, interval):
            return True

        buffer.merge("BTCUSDT", "1h", [json.loads(message(i).body) for i in range(200)])
        monkeypatch.setattr(prediction_routes, "model_manager", manager)
        monkeypatch.setattr(prediction_routes, "is_current", current)
        client = TestClient(app)

        prediction = client.get("/predictions/predict?symbol=btcusdt").json()
        info = client.get("/predictions/model-info").json()

        assert prediction == manager.predict("BTCUSDT", "1h")
        assert info["trained_until"] == "2026-07-01"
        assert info["evaluation"] == {"accuracy": 0.52}
        assert info["feature_cols"] == FEATURES

    def test_missing_history_names_the_real_requirement(self, monkeypatch, binance_down):
        from app.routes import prediction_routes

        monkeypatch.setattr(prediction_routes.model_manager, "is_loaded", True)
        response = TestClient(app).get("/predictions/predict?symbol=BTCUSDT")

        assert response.status_code == 400
        assert response.json()["detail"]["message"] == "Need 150 candles, have 0"
