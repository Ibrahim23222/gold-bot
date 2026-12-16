import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from news_calendar_filter import load_usd_high_impact_event_times, is_in_news_blackout


class NewsCalendarFilterTests(unittest.TestCase):
    def test_loads_only_timed_usd_high_events_as_utc(self):
        rows = [
            ["Tue Apr 21 2026", "12:30", "USD", "High", "Core Retail Sales m/m"],
            ["Tue Apr 21 2026", "12:30", "USD", "High", "Retail Sales m/m"],
            ["Tue Apr 21 2026", "12:30", "EUR", "High", "EUR event"],
            ["Tue Apr 21 2026", "12:30", "USD", "Medium", "Medium event"],
            ["Tue Apr 21 2026", "All Day", "USD", "High", "Bank Holiday"],
            ["Tue Apr 21 2026", "Tentative", "USD", "High", "Tentative event"],
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calendar.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["date", "time", "currency", "impact", "event"])
                writer.writerows(rows)
            events = load_usd_high_impact_event_times(path)
        expected = datetime(2026, 4, 21, 12, 30, tzinfo=timezone.utc)
        self.assertEqual(events, [expected, expected])

    def test_blackout_is_pre_release_and_excludes_release_time(self):
        event = datetime(2026, 4, 21, 12, 30, tzinfo=timezone.utc)
        self.assertTrue(is_in_news_blackout(event.replace(minute=1), [event], 30))
        self.assertFalse(is_in_news_blackout(event.replace(hour=11, minute=59), [event], 30))
        self.assertFalse(is_in_news_blackout(event, [event], 30))
        self.assertFalse(is_in_news_blackout(event.replace(minute=1), [event], 10))

    def test_calendar_range_is_start_inclusive_end_exclusive(self):
        event = datetime(2026, 4, 21, 12, 30, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calendar.csv"
            path.write_text(
                "date,time,currency,impact,event\nTue Apr 21 2026,12:30,USD,High,Release\n",
                encoding="utf-8",
            )
            events = load_usd_high_impact_event_times(
                path,
                start=datetime(2026, 4, 21, 12, 30, tzinfo=timezone.utc),
                end=datetime(2026, 4, 21, 12, 31, tzinfo=timezone.utc),
            )
        self.assertEqual(events, [event])


if __name__ == "__main__":
    unittest.main()
