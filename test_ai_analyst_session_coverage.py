import unittest
from datetime import datetime, timezone

from ai_analyst.session_coverage import (
    CoverageError, SessionCalendar, UtcWindow, WeeklySession,
    verify_timeframe_coverage,
)


class SessionCoverageTests(unittest.TestCase):
    def setUp(self):
        # Test-only calendar: Monday 00:00 through Friday 23:59 UTC.
        self.calendar = SessionCalendar(
            sessions=(WeeklySession(0, 0, 4, 1439),),
            maintenance=(UtcWindow(1, 120, 180),),
            version="test-calendar-v1",
            provider_guarantees_bar_each_interval=True,
        )

    def bar(self, stamp):
        return {
            "time": stamp.isoformat().replace("+00:00", "Z"),
            "is_closed": True, "open": 2600.0, "high": 2601.0,
            "low": 2599.0, "close": 2600.5,
        }

    def test_expected_maintenance_break_is_not_a_gap(self):
        stamps = [
            datetime(2026, 12, 15, 1, 55, tzinfo=timezone.utc),
            datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 15, 3, 5, tzinfo=timezone.utc),
        ]
        bars = [self.bar(stamp) for stamp in stamps]
        report = verify_timeframe_coverage(bars, "M5", self.calendar)
        self.assertTrue(report["complete"])

    def test_missing_open_session_bar_is_detected(self):
        stamps = [
            datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 15, 10, 10, tzinfo=timezone.utc),
        ]
        report = verify_timeframe_coverage(
            [self.bar(stamp) for stamp in stamps], "M5", self.calendar
        )
        self.assertFalse(report["complete"])
        self.assertEqual(report["missing_count"], 1)

    def test_weekend_is_not_counted_as_missing(self):
        stamps = [
            datetime(2026, 12, 18, 23, 55, tzinfo=timezone.utc),
            datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc),
        ]
        report = verify_timeframe_coverage(
            [self.bar(stamp) for stamp in stamps], "M5", self.calendar
        )
        self.assertTrue(report["complete"])

    def test_duplicate_timestamps_rejected(self):
        stamp = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        with self.assertRaises(CoverageError):
            verify_timeframe_coverage(
                [self.bar(stamp), self.bar(stamp)], "M5", self.calendar
            )

    def test_misaligned_timeframe_timestamps_rejected(self):
        stamps = [
            datetime(2026, 12, 15, 10, 1, tzinfo=timezone.utc),
            datetime(2026, 12, 15, 10, 6, tzinfo=timezone.utc),
        ]
        with self.assertRaisesRegex(CoverageError, "not aligned"):
            verify_timeframe_coverage(
                [self.bar(stamp) for stamp in stamps], "M5", self.calendar
            )

    def test_calendar_without_bar_emission_contract_is_rejected(self):
        with self.assertRaisesRegex(CoverageError, "guarantee one candle"):
            SessionCalendar(
                sessions=(WeeklySession(0, 0, 4, 1439),),
                version="unverified-bars-v1",
            )


if __name__ == "__main__":
    unittest.main()
