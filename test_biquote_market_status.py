import unittest
from datetime import datetime, timezone, timedelta

from biquote_market_status import MarketStatusError, validate_market_status


class BiQuoteMarketStatusTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        self.payload = {
            "symbol": "XAUUSD",
            "bid": 4300.0,
            "ask": 4300.2,
            "mid": 4300.1,
            "timestamp": "2026-12-19T11:59:30Z",
            "marketState": "open",
            "stale": False,
            "quoteAgeSeconds": 30,
            "source": "ScoreCM.com",
        }

    def test_fresh_open_market_is_eligible(self):
        result = validate_market_status(self.payload, now_utc=self.now)
        self.assertTrue(result["analysis_eligible"])
        self.assertEqual(result["reason"], "LIVE_QUOTE")
        self.assertFalse(result["calendar_verified"])

    def test_closed_market_is_never_eligible(self):
        payload = dict(self.payload, marketState="closed")
        result = validate_market_status(payload, now_utc=self.now)
        self.assertFalse(result["analysis_eligible"])
        self.assertEqual(result["reason"], "MARKET_CLOSED")

    def test_stale_quote_is_never_eligible(self):
        payload = dict(self.payload, stale=True, quoteAgeSeconds=30)
        result = validate_market_status(payload, now_utc=self.now)
        self.assertFalse(result["analysis_eligible"])
        self.assertEqual(result["reason"], "STALE_QUOTE")

    def test_quote_age_limit_is_enforced(self):
        payload = dict(
            self.payload,
            timestamp="2026-12-19T11:55:00Z",
            quoteAgeSeconds=300,
        )
        result = validate_market_status(payload, now_utc=self.now)
        self.assertFalse(result["analysis_eligible"])
        self.assertEqual(result["reason"], "STALE_QUOTE")

    def test_future_timestamp_is_rejected(self):
        payload = dict(
            self.payload,
            timestamp="2026-12-19T12:01:00Z",
            quoteAgeSeconds=0,
        )
        with self.assertRaises(MarketStatusError):
            validate_market_status(payload, now_utc=self.now)

    def test_inconsistent_provider_age_is_rejected(self):
        payload = dict(self.payload, quoteAgeSeconds=200)
        with self.assertRaises(MarketStatusError):
            validate_market_status(payload, now_utc=self.now)

    def test_bad_spread_is_rejected(self):
        payload = dict(self.payload, ask=4299.0)
        with self.assertRaises(MarketStatusError):
            validate_market_status(payload, now_utc=self.now)

    def test_unknown_market_state_fails_closed(self):
        payload = dict(self.payload, marketState="unknown")
        with self.assertRaises(MarketStatusError):
            validate_market_status(payload, now_utc=self.now)


if __name__ == "__main__":
    unittest.main()
