import unittest
from market_feed_contract import normalize_tick


class MarketFeedContractTests(unittest.TestCase):
    def setUp(self):
        self.data = {
            "symbol": "XAUUSD", "bid": 2000.0, "ask": 2000.2, "mid": 2000.1,
            "timestamp": "2026-12-14T10:00:00Z",
        }

    def test_preserves_provider_timestamp_and_separate_receive_time(self):
        result = normalize_tick(self.data, received_at="2026-12-14T13:00:01+03:00")
        self.assertEqual(result["timestamp"], "2026-12-14T10:00:00Z")
        self.assertEqual(result["received_at"], "2026-12-14T10:00:01Z")
        self.assertEqual(result["mid"], 2000.1)

    def test_normalizes_provider_timestamp_to_utc(self):
        data = dict(self.data, timestamp="2026-12-14T13:00:00+03:00")
        result = normalize_tick(data, received_at="2026-12-14T13:00:01Z")
        self.assertEqual(result["timestamp"], "2026-12-14T10:00:00Z")

    def test_rejects_missing_or_naive_provider_timestamp(self):
        for timestamp in (None, "2026-12-14T10:00:00"):
            data = dict(self.data)
            if timestamp is None:
                data.pop("timestamp")
            else:
                data["timestamp"] = timestamp
            with self.assertRaises(ValueError):
                normalize_tick(data, received_at="2026-12-14T10:00:01Z")

    def test_rejects_non_finite_or_invalid_spread(self):
        for field, value in (("bid", float("nan")), ("ask", float("inf")), ("mid", 0)):
            data = dict(self.data)
            data[field] = value
            with self.assertRaises(ValueError):
                normalize_tick(data, received_at="2026-12-14T10:00:01Z")
        with self.assertRaises(ValueError):
            normalize_tick({**self.data, "bid": 2001}, received_at="2026-12-14T10:00:01Z")
        with self.assertRaises(ValueError):
            normalize_tick({**self.data, "mid": 2001}, received_at="2026-12-14T10:00:01Z")

    def test_rejects_naive_receive_timestamp(self):
        with self.assertRaises(ValueError):
            normalize_tick(self.data, received_at="2026-12-14T10:00:00")


if __name__ == "__main__":
    unittest.main()
