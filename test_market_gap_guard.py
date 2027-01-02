import unittest

from market_gap_guard import MarketGapGuard, is_expected_market_session_gap


class MarketSessionGapTests(unittest.TestCase):
    def test_daily_scheduled_maintenance_gap_is_allowed(self):
        self.assertTrue(is_expected_market_session_gap(
            "2026-12-15T21:00:00Z", "2026-12-15T22:00:00Z"
        ))

    def test_weekend_market_closure_is_allowed(self):
        self.assertTrue(is_expected_market_session_gap(
            "2026-12-11T22:00:00Z", "2026-12-13T23:00:00Z"
        ))

    def test_unexpected_weekday_outage_is_not_allowed(self):
        self.assertFalse(is_expected_market_session_gap(
            "2026-12-15T12:01:00Z", "2026-12-15T12:05:00Z"
        ))


class MarketGapGuardTests(unittest.TestCase):
    def setUp(self):
        self.guard = MarketGapGuard()
        observed = self.guard.observe({
            "missing_minutes": 2,
            "gap_from_utc": "2026-12-14T10:01:00Z",
            "gap_to_utc": "2026-12-14T10:03:00Z",
        })
        self.assertTrue(observed["paused"])

    def candles(self):
        return [
            {"symbol": "XAUUSD", "open_time_utc": "2026-12-14T10:01:00Z",
             "open": 2000, "high": 2002, "low": 1999, "close": 2001},
            {"symbol": "XAUUSD", "open_time_utc": "2026-12-14T10:02:00Z",
             "open": 2001, "high": 2003, "low": 2000, "close": 2002},
        ]

    def test_pause_remains_until_validated_backfill_is_inserted(self):
        validated = self.guard.validate_backfill(self.candles())
        self.assertEqual(validated["status"], "STRUCTURALLY_VALIDATED_READ_ONLY")
        self.assertFalse(validated["resume_allowed"])
        self.assertTrue(self.guard.paused)
        self.assertTrue(self.guard.acknowledge_inserted_backfill(validated))
        self.assertFalse(self.guard.paused)

    def test_missing_candle_fails_closed(self):
        with self.assertRaises(ValueError):
            self.guard.validate_backfill(self.candles()[:1])
        self.assertTrue(self.guard.paused)

    def test_noncontiguous_or_duplicate_minutes_fail_closed(self):
        candles = self.candles()
        candles[1]["open_time_utc"] = candles[0]["open_time_utc"]
        with self.assertRaises(ValueError):
            self.guard.validate_backfill(candles)
        self.assertTrue(self.guard.paused)

    def test_bad_ohlc_fails_closed(self):
        candles = self.candles()
        candles[0]["high"] = 1998
        with self.assertRaises(ValueError):
            self.guard.validate_backfill(candles)

    def test_invalid_or_naive_time_fails_closed(self):
        candles = self.candles()
        candles[0]["open_time_utc"] = "2026-12-14T10:01:00"
        with self.assertRaises(ValueError):
            self.guard.validate_backfill(candles)

    def test_cannot_acknowledge_unvalidated_or_changed_gap(self):
        with self.assertRaises(ValueError):
            self.guard.acknowledge_inserted_backfill({"status": "STRUCTURALLY_VALIDATED_READ_ONLY"})
        validated = self.guard.validate_backfill(self.candles())
        validated["candles"][0]["close"] = 5000
        with self.assertRaises(ValueError):
            self.guard.acknowledge_inserted_backfill(validated)
        self.assertTrue(self.guard.paused)

    def test_gap_boundaries_must_match_missing_count(self):
        guard = MarketGapGuard()
        with self.assertRaises(ValueError):
            guard.observe({
                "missing_minutes": 3,
                "gap_from_utc": "2026-12-14T10:01:00Z",
                "gap_to_utc": "2026-12-14T10:03:00Z",
            })

    def test_new_gap_is_logged_without_overwriting_unresolved_gap(self):
        observed = self.guard.observe({
            "missing_minutes": 1,
            "gap_from_utc": "2026-12-14T10:04:00Z",
            "gap_to_utc": "2026-12-14T10:05:00Z",
        })
        self.assertTrue(observed["paused"])
        self.assertTrue(observed["additional_gap"])
        self.assertEqual(
            observed["pending_gap"]["gap_from_utc"],
            "2026-12-14T10:01:00+00:00",
        )
        self.assertEqual(
            self.guard.pending_gap["gap_to_utc"],
            "2026-12-14T10:03:00+00:00",
        )

    def test_reobserving_same_gap_is_idempotent(self):
        observed = self.guard.observe({
            "missing_minutes": 2,
            "gap_from_utc": "2026-12-14T10:01:00Z",
            "gap_to_utc": "2026-12-14T10:03:00Z",
        })
        self.assertTrue(observed["paused"])
        self.assertTrue(observed["already_pending"])
        self.assertFalse(observed["additional_gap"])


if __name__ == "__main__":
    unittest.main()
