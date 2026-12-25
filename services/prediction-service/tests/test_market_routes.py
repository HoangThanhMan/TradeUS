"""The market snapshot: measured facts about closed candles, no forecast."""

import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ml.candle_buffer import CandleBuffer
from app.routes import market_routes
from app.services import candle_backfill

HOUR = 3_600_000
T0 = 1_766_620_800_000  # 2025-12-25T00:00:00Z


@pytest.fixture
def buffer(monkeypatch):
    """An empty buffer behind the route, at the time the 25th candle closes."""
    fresh = CandleBuffer()
    monkeypatch.setattr(market_routes, "candle_buffer", fresh)
    monkeypatch.setattr(candle_backfill, "candle_buffer", fresh)
    monkeypatch.setattr(candle_backfill, "_now_ms", lambda: T0 + 25 * HOUR)
    monkeypatch.setattr(candle_backfill, "_last_try", {})
    return fresh


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    """Binance cannot be reached; returns the pairs it was asked for."""
    asked = []

    async def backfill(symbols, interval, timeout):
        asked.extend(symbols)

    monkeypatch.setattr(candle_backfill, "backfill", backfill)
    return asked


@pytest.fixture
def client():
    """The router alone, so the test does not need torch."""
    app = FastAPI()
    app.include_router(market_routes.router)
    return TestClient(app)


def fill(buffer, closes, symbol="ETHUSDT"):
    """One closed hourly candle per close."""
    for i, close in enumerate(closes):
        buffer.add(
            symbol,
            "1h",
            {
                "openTime": T0 + i * HOUR,
                "open": close,
                "high": close + 2,
                "low": close - 3,
                "close": close,
                "volume": 1.0,
                "isClosed": True,
            },
        )


def test_summarises_the_last_24_hours(client, buffer):
    fill(buffer, [100.0 + i for i in range(25)])

    response = client.get("/market/snapshot", params={"symbol": "ethusdt"})

    assert response.status_code == 200
    body = response.json()
    volatility = body.pop("volatility_24h_pct")
    assert body == {
        "symbol": "ETHUSDT",
        "interval": "1h",
        "as_of": "2025-12-26T01:00:00Z",
        "last_close": 124.0,
        "change_24h_pct": 24.0,
        "high_24h": 126.0,
        "low_24h": 98.0,
        "rsi_14": 100.0,
        "candles": 25,
    }
    returns = [math.log((101 + i) / (100 + i)) for i in range(24)]
    mean = sum(returns) / 24
    expected = math.sqrt(sum((r - mean) ** 2 for r in returns) / 24) * 100
    assert volatility == pytest.approx(expected, abs=1e-4)


def test_older_candles_do_not_affect_the_24h_figures(client, buffer):
    fill(buffer, [1000.0] * 10 + [100.0 + i for i in range(25)])

    body = client.get("/market/snapshot?symbol=ETHUSDT").json()

    assert body["change_24h_pct"] == 24.0
    assert body["high_24h"] == 126.0


def test_too_little_history_is_503(client, buffer):
    fill(buffer, [100.0] * 24)

    response = client.get("/market/snapshot?symbol=ETHUSDT")

    assert response.status_code == 503
    assert "ETHUSDT" in response.json()["detail"]


def test_unknown_symbol_is_404(client, buffer, asked):
    response = client.get("/market/snapshot?symbol=DOGEUSDT")

    assert response.status_code == 404
    assert "DOGEUSDT" in response.json()["detail"]
    assert asked == []


def test_a_supported_pair_without_candles_is_503(client, buffer, asked):
    """404 would tell the chat agent that this coin does not exist here."""
    response = client.get("/market/snapshot?symbol=ETHUSDT")

    assert response.status_code == 503
    assert asked == ["ETHUSDT"]


def test_old_prices_are_not_the_last_24_hours(client, buffer, monkeypatch):
    fill(buffer, [100.0 + i for i in range(25)])
    monkeypatch.setattr(candle_backfill, "_now_ms", lambda: T0 + 30 * HOUR)

    response = client.get("/market/snapshot?symbol=ETHUSDT")

    assert response.status_code == 503
    assert response.json()["detail"] == "No new prices for ETHUSDT since 2025-12-26T01:00:00Z"
