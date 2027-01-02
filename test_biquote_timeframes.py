import unittest
from datetime import datetime, timedelta, timezone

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

    def _aligned_sets(self):
        now = datetime(2026, 12, 16, 7, 0, tzinfo=timezone.utc)
        def bars(start, count, minutes):
            return [{
                "time": (start + timedelta(minutes=i * minutes)).isoformat().replace("+00:00", "Z"),
                "open": 100, "high": 101, "low": 99, "close": 100,
            } for i in range(count)]
        return {
            "H1": bars(datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc), 20, 60),
            "M15": bars(datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc), 10, 15),
            "M5": bars(datetime(2026, 12, 16, 6, 10, tzinfo=timezone.utc), 10, 5),
        }, now

    def test_mtf_validator_accepts_fresh_aligned_closed_timeframes(self):
        datasets, now = self._aligned_sets()
        self.assertTrue(biquote_timeframes.validate_smc_ict_timeframes(datasets, now=now))

    def test_mtf_validator_rejects_stale_latest_candle(self):
        datasets, now = self._aligned_sets()
        with self.assertRaises(ValueError):
            biquote_timeframes.validate_smc_ict_timeframes(datasets, now=now + timedelta(minutes=8))

    def test_mtf_validator_rejects_unexpected_internal_gap(self):
        datasets, now = self._aligned_sets()
        datasets["M5"][5]["time"] = "2026-12-16T06:45:00Z"
        with self.assertRaises(ValueError):
            biquote_timeframes.validate_smc_ict_timeframes(datasets, now=now)

    def test_mtf_validator_rejects_cross_timeframe_misalignment(self):
        datasets, now = self._aligned_sets()
        datasets["M15"][-1]["time"] = "2026-12-16T06:15:00Z"
        with self.assertRaises(ValueError):
            biquote_timeframes.validate_smc_ict_timeframes(datasets, now=now)


    def _market_gap_datasets(self, h1_start, h1_end, m15_start, m5_start):
        def bars(start, count, minutes):
            base = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
            return [{
                "time": (base + timedelta(minutes=i * minutes)).isoformat().replace("+00:00", "Z"),
                "open": 100, "high": 101, "low": 99, "close": 100,
            } for i in range(count)]
        h1 = bars(h1_start, 20, 60) + bars(h1_end, 1, 60)
        return {
            "H1": h1,
            "M15": bars(m15_start, 10, 15),
            "M5": bars(m5_start, 10, 5),
        }

    def test_mtf_validator_accepts_friday_close_and_good_friday_gaps(self):
        friday = self._market_gap_datasets(
            "2026-07-31T01:00:00", "2026-08-01T00:00:00",
            "2026-07-31T22:30:00", "2026-08-01T00:10:00",
        )
        self.assertTrue(biquote_timeframes.validate_smc_ict_timeframes(
            friday, now=datetime(2026, 8, 1, 1, 1, tzinfo=timezone.utc)
        ))

        good_friday = self._market_gap_datasets(
            "2026-04-02T01:00:00", "2026-04-05T00:00:00",
            "2026-04-04T22:30:00", "2026-04-05T00:10:00",
        )
        self.assertTrue(biquote_timeframes.validate_smc_ict_timeframes(
            good_friday, now=datetime(2026, 4, 5, 1, 1, tzinfo=timezone.utc)
        ))

    def test_mtf_validator_still_rejects_multi_hour_weekday_outage(self):
        weekday_gap = self._market_gap_datasets(
            "2026-07-29T01:00:00", "2026-07-30T00:00:00",
            "2026-07-29T22:30:00", "2026-07-30T00:10:00",
        )
        with self.assertRaisesRegex(ValueError, "Unexpected H1 candle gap"):
            biquote_timeframes.validate_smc_ict_timeframes(
                weekday_gap, now=datetime(2026, 7, 30, 1, 1, tzinfo=timezone.utc)
            )


if __name__ == "__main__":
    unittest.main()
