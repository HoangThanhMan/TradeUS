"""
The candle buffer decides what the model and the market snapshot see.

``collector-price`` publishes every update of a candle, so counting messages
instead of closed candles once let a single open hour fill the whole buffer.
"""

import asyncio
from collections import defaultdict

import httpx
import pytest

from app.ml.candle_buffer import CandleBuffer, parse_closed_candle
from app.services import candle_backfill

HOUR = 3_600_000
T0 = 1_766_620_800_000


def candle(index=0, close=100.0, is_closed=True):
    """The candle that opens ``index`` hours after T0."""
    return {
        "openTime": T0 + index * HOUR,
        "open": close,
        "high": close + 1,
        "low": close - 1,
        "close": close,
        "volume": 10.0,
        "isClosed": is_closed,
    }


@pytest.fixture
def buffer():
    """An empty buffer."""
    return CandleBuffer(maxlen=200)


def fill(buffer, symbol="BTCUSDT", interval="1h", count=200, step=HOUR):
    """Add ``count`` consecutive closed candles."""
    for i in range(count):
        buffer.add(symbol, interval, {**candle(), "openTime": T0 + i * step})


class TestAdd:
    """Only a new closed candle may change the buffer."""

    def test_updates_of_one_open_candle_add_nothing(self, buffer):
        for _ in range(60):
            assert buffer.add("BTCUSDT", "1h", candle(is_closed=False)) is False

        assert buffer.status() == {}

    def test_same_closed_candle_twice_is_stored_once(self, buffer):
        assert buffer.add("BTCUSDT", "1h", candle()) is True
        assert buffer.add("BTCUSDT", "1h", candle()) is False

        assert len(buffer.candles("BTCUSDT", "1h")) == 1

    def test_older_candle_is_ignored(self, buffer):
        buffer.add("BTCUSDT", "1h", candle(5, close=105))

        assert buffer.add("BTCUSDT", "1h", candle(4, close=104)) is False
        assert buffer.candles("BTCUSDT", "1h")[-1]["close"] == 105

    def test_oldest_candles_are_dropped_at_the_limit(self, buffer):
        fill(buffer, count=250)

        candles = buffer.candles("BTCUSDT", "1h")
        assert len(candles) == 200
        assert candles[0]["openTime"] == T0 + 50 * HOUR


class TestReadiness:
    """A prediction needs an unbroken run of the pair the model was trained on."""

    def test_btcusdt_1h_with_full_history_is_ready(self, buffer):
        fill(buffer)

        assert buffer.is_ready("BTCUSDT", "1h") is True

    def test_backfilled_history_is_enough(self, buffer):
        """Binance returns 200 candles, the last of them unfinished."""
        fill(buffer, count=199)

        assert buffer.is_ready("BTCUSDT", "1h") is True

    def test_history_too_short_for_the_indicators_is_not_ready(self, buffer):
        """RSI and MACD computed on 50 candles differ from the training values."""
        fill(buffer, count=50)

        assert buffer.is_ready("BTCUSDT", "1h") is False

    def test_gap_in_open_time_blocks_prediction(self, buffer):
        fill(buffer)
        buffer.add("BTCUSDT", "1h", candle(201))

        assert buffer.is_ready("BTCUSDT", "1h") is False
        assert len(buffer.candles("BTCUSDT", "1h")) == 1

    @pytest.mark.parametrize(
        "symbol,interval,step", [("ETHUSDT", "1h", HOUR), ("BTCUSDT", "4h", 4 * HOUR)]
    )
    def test_only_btcusdt_1h_is_ready(self, buffer, symbol, interval, step):
        fill(buffer, symbol, interval, step=step)

        assert len(buffer.candles(symbol, interval)) == 200
        assert buffer.is_ready(symbol, interval) is False


class TestMerge:
    """Backfilled history has to join candles that are already there."""

    def test_history_fills_a_gap(self, buffer):
        fill(buffer, count=100)
        buffer.add("BTCUSDT", "1h", candle(102))

        buffer.merge("BTCUSDT", "1h", [candle(i) for i in range(98, 102)])

        opened = [c["openTime"] for c in buffer.candles("BTCUSDT", "1h")]
        assert opened == [T0 + i * HOUR for i in range(103)]


class TestParse:
    """What the consumer keeps from a collector message."""

    MESSAGE = {
        "symbol": "btcusdt",
        "interval": "1h",
        "openTime": T0,
        "closeTime": T0 + HOUR - 1,
        "open": "100",
        "high": 102,
        "low": 99,
        "close": 101,
        "volume": 12.5,
        "isClosed": True,
        "streamType": "kline",
    }

    def test_closed_candle_is_normalised(self):
        symbol, interval, parsed = parse_closed_candle(self.MESSAGE)

        assert (symbol, interval) == ("BTCUSDT", "1h")
        assert parsed["open"] == 100.0
        assert parsed["openTime"] == T0
        assert parsed["isClosed"] is True

    @pytest.mark.parametrize(
        "change",
        [
            {"isClosed": False},
            {"isClosed": None},
            {"isClosed": "false"},
            {"interval": None},
            {"openTime": None},
            {"symbol": ""},
            {"close": 0},
            {"close": None},
        ],
    )
    def test_anything_else_is_skipped(self, change):
        """A missing interval used to be filed under 1h."""
        assert parse_closed_candle({**self.MESSAGE, **change}) is None


class TestBackfill:
    """History comes from the spot API, the market the collector streams."""

    @staticmethod
    def kline(index, now_index=1000):
        """One row in the Binance klines format."""
        opened = T0 + (index - now_index) * HOUR
        return [opened, "100", "101", "99", "100.5", "7", opened + HOUR - 1, "0", 1]

    def run(self, monkeypatch, buffer, handler, symbols=("BTCUSDT",)):
        """Run backfill against a fake Binance, half an hour into candle 1000."""
        real_client = httpx.AsyncClient
        monkeypatch.setattr(
            candle_backfill.httpx,
            "AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(handler)),
        )
        monkeypatch.setattr(candle_backfill, "_now_ms", lambda: T0 + HOUR // 2)
        monkeypatch.setattr(candle_backfill, "candle_buffer", buffer)
        return asyncio.run(candle_backfill.backfill(list(symbols)))

    def test_drops_the_unfinished_last_candle(self, monkeypatch, buffer):
        def handler(request):
            assert request.url.host == "api.binance.com"
            assert request.url.params["interval"] == "1h"
            return httpx.Response(200, json=[self.kline(i) for i in range(801, 1001)])

        counts = self.run(monkeypatch, buffer, handler)

        assert counts == {"BTCUSDT": 199}
        assert buffer.candles("BTCUSDT", "1h")[-1]["openTime"] == T0 - HOUR
        assert buffer.is_ready("BTCUSDT", "1h") is True

    def test_one_failing_symbol_does_not_stop_the_others(self, monkeypatch, buffer):
        def handler(request):
            if request.url.params["symbol"] == "BTCUSDT":
                raise httpx.ConnectError("no route")
            if request.url.params["symbol"] == "BNBUSDT":
                return httpx.Response(451, json={"msg": "restricted location"})
            return httpx.Response(200, json=[self.kline(998), self.kline(999)])

        counts = self.run(
            monkeypatch, buffer, handler, ("BTCUSDT", "BNBUSDT", "ETHUSDT")
        )

        assert counts == {"BTCUSDT": 0, "BNBUSDT": 0, "ETHUSDT": 2}


class TestIsCurrent:
    """The live stream can stop; old candles must not pass for the last 24 hours."""

    MINUTE = 60_000
    NEXT_CLOSE = T0 + 201 * HOUR  # ``fill`` ends with the candle that closed at 200

    @pytest.fixture
    def binance(self, monkeypatch, buffer):
        """A fake Binance and clock; ``asked`` holds the pairs it was asked for."""

        class Binance:
            asked: list[str] = []
            now = self.NEXT_CLOSE
            down = False

            async def backfill(self, symbols, interval, timeout):
                self.asked = [*self.asked, *symbols]
                await asyncio.sleep(0)
                if not self.down:
                    newest = (self.now - T0) // HOUR - 1
                    buffer.merge(symbols[0], interval, [candle(newest)])

        fake = Binance()
        monkeypatch.setattr(candle_backfill, "candle_buffer", buffer)
        monkeypatch.setattr(candle_backfill, "backfill", fake.backfill)
        monkeypatch.setattr(candle_backfill, "_now_ms", lambda: fake.now)
        monkeypatch.setattr(candle_backfill, "_last_try", {})
        monkeypatch.setattr(candle_backfill, "_locks", defaultdict(asyncio.Lock))
        return fake

    def check(self, times=1):
        """Ask ``times`` times at once whether BTCUSDT is current."""

        async def go():
            return await asyncio.gather(
                *(candle_backfill.is_current("BTCUSDT", "1h") for _ in range(times))
            )

        return asyncio.run(go())

    def test_a_new_candle_gets_a_minute_to_arrive(self, buffer, binance):
        fill(buffer)
        binance.now = self.NEXT_CLOSE + self.MINUTE

        assert self.check() == [True]
        assert binance.asked == []

    def test_a_missed_candle_is_loaded_once_for_everybody(self, buffer, binance):
        fill(buffer)
        binance.now = self.NEXT_CLOSE + self.MINUTE + 1

        assert self.check(times=3) == [True, True, True]
        assert binance.asked == ["BTCUSDT"]
        assert buffer.candles("BTCUSDT", "1h")[-1]["openTime"] == T0 + 200 * HOUR

    def test_an_unreachable_binance_is_asked_once_a_minute(self, buffer, binance):
        fill(buffer)
        binance.now, binance.down = self.NEXT_CLOSE + 5 * HOUR, True

        assert self.check() == [False]
        assert self.check() == [False]
        assert len(binance.asked) == 1

        binance.now += self.MINUTE
        assert self.check() == [False]
        assert len(binance.asked) == 2

    def test_an_empty_buffer_is_filled(self, buffer, binance):
        assert self.check() == [True]
        assert binance.asked == ["BTCUSDT"]
