import unittest
from market_feed_contract import normalize_tick


class MarketFeedContractTests(unittest.TestCase):
    def setUp(self):
        self.data={"symbol":"XAUUSD","bid":2000.0,"ask":2000.2,"mid":2000.1}

    def test_adds_explicit_utc_receive_timestamp(self):
        result=normalize_tick(self.data,received_at="2026-12-14T10:00:00+03:00")
        self.assertEqual(result["received_at"],"2026-12-14T07:00:00Z")
        self.assertEqual(result["mid"],2000.1)

    def test_rejects_non_finite_or_invalid_spread(self):
        for field,value in (("bid",float("nan")),("ask",float("inf")),("mid",0)):
            data=dict(self.data)
            data[field]=value
            with self.assertRaises(ValueError):
                normalize_tick(data,received_at="2026-12-14T10:00:00Z")
        with self.assertRaises(ValueError):
            normalize_tick({**self.data,"bid":2001},received_at="2026-12-14T10:00:00Z")
        with self.assertRaises(ValueError):
            normalize_tick({**self.data,"mid":2001},received_at="2026-12-14T10:00:00Z")

    def test_rejects_naive_receive_timestamp(self):
        with self.assertRaises(ValueError):
            normalize_tick(self.data,received_at="2026-12-14T10:00:00")


if __name__ == "__main__":
    unittest.main()
