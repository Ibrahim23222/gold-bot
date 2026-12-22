import unittest
from datetime import datetime, timezone

from m5_entry_gate import select_new_closed_m5_candle


class M5EntryGateTests(unittest.TestCase):
    def setUp(self):
        self.bar = {"time": "2026-12-22T11:40:00Z", "open": 100.0,
                    "high": 102.0, "low": 99.0, "close": 101.0}
        self.data = {"M5": [self.bar]}

    def test_selects_latest_closed_m5_bar(self):
        result = select_new_closed_m5_candle(
            self.data, "2026-12-22T11:45:20Z"
        )
        self.assertEqual(result, self.bar)

    def test_rejects_forming_bar(self):
        self.assertIsNone(select_new_closed_m5_candle(
            self.data, "2026-12-22T11:44:59Z"
        ))

    def test_rejects_stale_bar(self):
        self.assertIsNone(select_new_closed_m5_candle(
            self.data, "2026-12-22T11:47:00Z", max_age_seconds=60
        ))

    def test_does_not_analyze_same_bar_twice(self):
        self.assertIsNone(select_new_closed_m5_candle(
            self.data, "2026-12-22T11:45:20Z",
            last_analyzed_time=self.bar["time"]
        ))

    def test_rejects_misaligned_timestamp(self):
        bad = dict(self.bar, time="2026-12-22T11:41:00Z")
        self.assertIsNone(select_new_closed_m5_candle(
            {"M5": [bad]}, "2026-12-22T11:46:00Z"
        ))

    def test_rejects_missing_or_invalid_mtf(self):
        self.assertIsNone(select_new_closed_m5_candle(None, "2026-12-22T11:45:20Z"))
        self.assertIsNone(select_new_closed_m5_candle({}, "2026-12-22T11:45:20Z"))
        self.assertIsNone(select_new_closed_m5_candle(
            {"M5": [dict(self.bar, time="not-a-date")]},
            "2026-12-22T11:45:20Z"
        ))


if __name__ == "__main__":
    unittest.main()
