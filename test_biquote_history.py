import json
import unittest
from unittest.mock import patch
from datetime import timedelta

import biquote_history


class FakeResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class BiquoteHistoryTests(unittest.TestCase):
    def setUp(self):
        self.start = "2026-12-14T10:01:00Z"
        self.end = "2026-12-14T10:03:00Z"
        self.payload = {
            "symbol": "XAUUSD",
            "interval": "1m",
            "bars": [
                {"openTime": "2026-12-14T10:02:00Z", "open": 2001,
                 "high": 2003, "low": 2000, "close": 2002, "isOpen": False},
                {"openTime": "2026-12-14T10:01:00Z", "open": 2000,
                 "high": 2002, "low": 1999, "close": 2001, "isOpen": False},
            ],
        }

    def test_sorts_provider_bars_and_returns_exact_contiguous_gap(self):
        result = biquote_history.parse_biquote_ohlc_backfill(
            self.payload, gap_from_utc=self.start, gap_to_utc=self.end
        )
        self.assertEqual([row["open_time_utc"] for row in result], [
            "2026-12-14T10:01:00Z", "2026-12-14T10:02:00Z"
        ])
        self.assertEqual(result[0]["open"], 2000.0)

    def test_incomplete_backfill_fails_closed(self):
        payload = dict(self.payload, bars=self.payload["bars"][:1])
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                payload, gap_from_utc=self.start, gap_to_utc=self.end
            )

    def test_duplicate_minutes_fail_closed(self):
        payload = dict(self.payload, bars=self.payload["bars"] + [self.payload["bars"][0]])
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                payload, gap_from_utc=self.start, gap_to_utc=self.end
            )

    def test_open_bar_inside_gap_is_not_accepted(self):
        payload = dict(self.payload, bars=[
            dict(self.payload["bars"][0], isOpen=True),
            self.payload["bars"][1],
        ])
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                payload, gap_from_utc=self.start, gap_to_utc=self.end
            )

    def test_wrong_symbol_interval_and_bad_ohlc_fail_closed(self):
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                dict(self.payload, symbol="EURUSD"),
                gap_from_utc=self.start, gap_to_utc=self.end
            )
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                dict(self.payload, interval="5m"),
                gap_from_utc=self.start, gap_to_utc=self.end
            )
        bars = [dict(row) for row in self.payload["bars"]]
        bars[0]["high"] = 1990
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                dict(self.payload, bars=bars),
                gap_from_utc=self.start, gap_to_utc=self.end
            )

    def test_gap_over_documented_m1_window_is_rejected(self):
        start = "2026-12-14T00:00:00Z"
        end = (biquote_history._utc_minute(start, "start") +
               timedelta(minutes=301)).isoformat()
        with self.assertRaises(ValueError):
            biquote_history.parse_biquote_ohlc_backfill(
                {"symbol": "XAUUSD", "interval": "1m", "bars": []},
                gap_from_utc=start, gap_to_utc=end
            )

    def test_fetch_uses_exact_symbol_and_range_endpoint(self):
        with patch.object(biquote_history, "urlopen", return_value=FakeResponse(self.payload)) as mocked:
            result = biquote_history.fetch_biquote_ohlc_backfill(
                gap_from_utc=self.start, gap_to_utc=self.end
            )
        self.assertEqual(len(result), 2)
        request = mocked.call_args.args[0]
        self.assertIn("/api/XAUUSD/ohlc?", request.full_url)
        self.assertIn("interval=1m", request.full_url)
        self.assertEqual(mocked.call_args.kwargs["timeout"], 20)


if __name__ == "__main__":
    unittest.main()
