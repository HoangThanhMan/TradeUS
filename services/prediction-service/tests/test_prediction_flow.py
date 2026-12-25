"""
From a collector message to a prediction.

Needs torch and the committed checkpoint, so CI does not run this file. The
torch-free half of the path is covered by ``test_candles.py``.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.ml.candle_buffer import CandleBuffer
from app.ml.model_manager import ModelManager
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


def deliver(*messages):
    """Pass messages through the consumer in order."""
    consumer = consumer_module.PredictionConsumer()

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


class TestModelManager:
    """The checkpoint runs on closed candles only."""

    def test_predicts_from_a_full_buffer(self, buffer, backfilled):
        deliver(*[message(i) for i in range(200)])
        manager = ModelManager(buffer)
        assert manager.can_predict("BTCUSDT", "1h") is False, "model not loaded yet"

        assert manager.load_model(settings.model_path) is True
        result = manager.predict("BTCUSDT", "1h")

        assert result["current_price"] == 100.0 + 199 % 7
        assert result["model_info"]["buffer_size"] == 200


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

    def test_missing_history_names_the_real_requirement(self, monkeypatch, binance_down):
        from app.routes import prediction_routes

        monkeypatch.setattr(prediction_routes.model_manager, "is_loaded", True)
        response = TestClient(app).get("/predictions/predict?symbol=BTCUSDT")

        assert response.status_code == 400
        assert response.json()["detail"]["message"] == "Need 150 candles, have 0"
