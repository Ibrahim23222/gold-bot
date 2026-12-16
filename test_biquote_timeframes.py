import unittest

import biquote_timeframes


class BiQuoteTimeframeTests(unittest.TestCase):
    def payload(self, interval="5m", is_open=True):
        return {
            "symbol": "XAUUSD",
            "interval": interval,
            "bars": [
                {"openTime": "2026-12-16T06:00:00Z", "open": 100, "high": 102, "low": 99, "close": 101, "isOpen": is_open},
                {"openTime": "2026-12-16T05:55:00Z", "open": 99, "high": 101, "low": 98, "close": 100, "isOpen": False},
            ],
        }

    def test_parser_keeps_only_closed_bars_and_sorts_oldest_first(self):
        payload = self.payload()
        result = biquote_timeframes.parse_closed_timeframe(payload, interval="5m", minimum=1)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["close"], 100.0)

    def test_parser_rejects_numeric_strings(self):
        payload = self.payload()
        payload["bars"][1]["open"] = "99"
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(payload, interval="5m", minimum=1)

    def test_parser_rejects_wrong_interval(self):
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(self.payload("1m"), interval="5m", minimum=1)

    def test_parser_rejects_insufficient_closed_bars(self):
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(self.payload(is_open=True), interval="5m", minimum=2)


    def test_parser_rejects_timestamp_not_aligned_to_interval(self):
        payload = self.payload()
        payload["bars"][1]["openTime"] = "2026-12-16T05:57:00Z"
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(payload, interval="5m", minimum=1)

    def test_parser_rejects_unknown_interval_and_invalid_minimum(self):
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(self.payload(), interval="2m", minimum=1)
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(self.payload(), interval="5m", minimum=0)

    def test_parser_rejects_duplicate_closed_timestamps(self):
        payload = self.payload()
        payload["bars"][0]["isOpen"] = False
        payload["bars"][0]["openTime"] = payload["bars"][1]["openTime"]
        with self.assertRaises(ValueError):
            biquote_timeframes.parse_closed_timeframe(payload, interval="5m", minimum=1)


if __name__ == "__main__":
    unittest.main()
