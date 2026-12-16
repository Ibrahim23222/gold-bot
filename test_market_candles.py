import unittest
from datetime import datetime, timezone

from market_candles import InvalidTick, MinuteCandleBuilder


def tick(at, mid=2000.0, symbol="XAUUSD"):
    return {"symbol": symbol, "timestamp": at, "bid": mid-0.1,
            "ask": mid+0.1, "mid": mid}


class MinuteCandleBuilderTests(unittest.TestCase):
    def setUp(self):
        self.builder = MinuteCandleBuilder()

    def test_builds_ohlc_for_ticks_in_same_minute(self):
        self.assertEqual(self.builder.ingest(tick("2026-12-14T10:00:01Z", 2000))["status"], "started")
        self.assertEqual(self.builder.ingest(tick("2026-12-14T10:00:45Z", 2003))["status"], "updated")
        candle = self.builder.current_candle
        self.assertEqual((candle["open"], candle["high"], candle["low"], candle["close"]), (2000, 2003, 2000, 2003))
        self.assertEqual(candle["tick_count"], 2)

    def test_next_minute_closes_previous_candle(self):
        self.builder.ingest(tick("2026-12-14T10:00:10Z", 2000))
        result = self.builder.ingest(tick("2026-12-14T10:01:02Z", 2001))
        self.assertEqual(result["status"], "closed")
        self.assertEqual(result["completed_candle"]["close"], 2000)
        self.assertEqual(result["missing_minutes"], 0)
        self.assertEqual(result["candle"]["open"], 2001)

    def test_gap_is_reported_without_synthetic_candles(self):
        self.builder.ingest(tick("2026-12-14T10:00:10Z", 2000))
        result = self.builder.ingest(tick("2026-12-14T10:05:02Z", 2001))
        self.assertEqual(result["missing_minutes"], 4)
        self.assertEqual(result["gap_from_utc"], "2026-12-14T10:01:00+00:00")
        self.assertEqual(result["gap_to_utc"], "2026-12-14T10:05:00+00:00")
        self.assertEqual(result["completed_candle"]["tick_count"], 1)
        self.assertEqual(result["candle"]["open_time_utc"], "2026-12-14T10:05:00Z")

    def test_out_of_order_tick_does_not_change_state(self):
        self.builder.ingest(tick("2026-12-14T10:01:10Z", 2000))
        before = self.builder.current_candle
        result = self.builder.ingest(tick("2026-12-14T10:00:59Z", 2100))
        self.assertEqual(result["status"], "out_of_order")
        self.assertEqual(self.builder.current_candle, before)

    def test_rejects_invalid_symbol_timestamp_prices_and_spread(self):
        with self.assertRaises(InvalidTick):
            self.builder.ingest(tick("2026-12-14T10:00:00Z", symbol="EURUSD"))
        with self.assertRaises(InvalidTick):
            self.builder.ingest({"symbol":"XAUUSD","timestamp":"2026-12-14T10:00:00",
                                 "bid":1,"ask":2,"mid":1.5})
        with self.assertRaises(InvalidTick):
            self.builder.ingest(tick("2026-12-14T10:00:00Z", float("nan")))
        with self.assertRaises(InvalidTick):
            self.builder.ingest({"symbol":"XAUUSD","timestamp":"2026-12-14T10:00:00Z",
                                 "bid":2,"ask":1,"mid":1.5})

    def test_missing_provider_timestamp_never_falls_back_to_received_at(self):
        payload = {
            "symbol": "XAUUSD",
            "received_at": "2026-12-14T10:00:00Z",
            "bid": 1999.9,
            "ask": 2000.1,
            "mid": 2000.0,
        }
        with self.assertRaises(InvalidTick):
            self.builder.ingest(payload)

        payload["timestamp"] = ""
        with self.assertRaises(InvalidTick):
            self.builder.ingest(payload)

    def test_configured_symbol_is_preserved_in_candles(self):
        builder=MinuteCandleBuilder("xauusd")
        result=builder.ingest(tick("2026-12-14T10:00:00Z", symbol="XAUUSD"))
        self.assertEqual(result["candle"]["symbol"],"XAUUSD")

    def test_flush_is_idempotent_and_clears_state(self):
        self.builder.ingest(tick("2026-12-14T10:00:00Z"))
        self.assertIsNotNone(self.builder.flush())
        self.assertIsNone(self.builder.flush())
        self.assertIsNone(self.builder.current_candle)


if __name__ == "__main__":
    unittest.main()
