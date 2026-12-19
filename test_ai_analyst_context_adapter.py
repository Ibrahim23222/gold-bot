import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from ai_analyst.context_adapter import build_analyst_context
from ai_analyst.market_context import InvalidMarketContext


def complete_coverage():
    names = ("D1", "H1", "M15", "M5", "M1")
    return {
        "complete": True, "gaps_detected": False, "calendar_version": "fixture-v1",
        "timeframes": {
            name: {
                "timeframe": name, "complete": True, "gaps_detected": False,
                "calendar_version": "fixture-v1",
                "expected_count": 200, "observed_count": 200,
            }
            for name in names
        },
    }


def candles(count, step, start):
    result = []
    for index in range(count):
        stamp = start + step * index
        result.append({
            "time": stamp.isoformat().replace("+00:00", "Z"),
            "is_closed": True,
            "open": 2600.0,
            "high": 2605.0,
            "low": 2595.0,
            "close": 2602.0,
        })
    return result


class TestContextAdapter(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.m1 = candles(200, timedelta(minutes=1), now - timedelta(minutes=200))
        self.timeframes = {
            "D1": candles(20, timedelta(days=1), datetime(2026, 11, 28, 0, tzinfo=timezone.utc)),
            "H1": candles(20, timedelta(hours=1), now - timedelta(hours=20)),
            "M15": candles(10, timedelta(minutes=15), now - timedelta(minutes=150)),
            "M5": candles(10, timedelta(minutes=5), now - timedelta(minutes=50)),
        }
        self.analysis = {
            "signal": "WAIT",
            "reason": "No deterministic entry",
            "base_setup": None,
            "smc_ict": {"ready": True, "bias": "NEUTRAL", "confirmed": False},
            "rsi": 50.0,
            "atr": 2.0,
            "adx": 18.0,
        }

    @patch("ai_analyst.context_adapter.analyze_gold")
    def test_converts_all_four_timeframes_and_filters_risk_levels(self, analyze):
        analyze.return_value = self.analysis
        context = build_analyst_context(
            self.m1, self.timeframes,
            as_of_utc="2026-12-18T12:01:00Z",
            coverage_report=complete_coverage(),
        )
        self.assertEqual(set(context["timeframes"]), {"D1", "H1", "M15", "M5"})
        self.assertEqual(context["timeframes"]["D1"][0]["timestamp_utc"], "2026-11-28T00:00:00Z")
        self.assertTrue(context["timeframes"]["M5"][-1]["is_closed"])
        self.assertEqual(context["technical_indicators"]["rsi"], 50.0)
        self.assertNotIn("entry", context)
        self.assertNotIn("stop_loss", context)
        self.assertNotIn("take_profit", context)
        analyze.assert_called_once()

    @patch("ai_analyst.context_adapter.analyze_gold")
    def test_missing_session_coverage_fails_closed(self, analyze):
        analyze.return_value = self.analysis
        with self.assertRaises(InvalidMarketContext):
            build_analyst_context(
                self.m1, self.timeframes, as_of_utc="2026-12-18T12:01:00Z",
                coverage_report=None,
            )
        analyze.assert_not_called()

    @patch("ai_analyst.context_adapter.analyze_gold")
    def test_missing_d1_fails_before_deterministic_analysis(self, analyze):
        incomplete = dict(self.timeframes)
        incomplete.pop("D1")
        with self.assertRaises(InvalidMarketContext):
            build_analyst_context(
                self.m1, incomplete,
                as_of_utc="2026-12-18T12:01:00Z",
                coverage_report=complete_coverage(),
            )
        analyze.assert_not_called()

    @patch("ai_analyst.context_adapter.analyze_gold")
    def test_duplicate_timestamps_fail_closed(self, analyze):
        malformed = dict(self.timeframes)
        malformed["M5"] = list(malformed["M5"])
        malformed["M5"][1] = dict(malformed["M5"][0])
        with self.assertRaises(InvalidMarketContext):
            build_analyst_context(
                self.m1, malformed,
                as_of_utc="2026-12-18T12:01:00Z",
                coverage_report=complete_coverage(),
            )
        analyze.assert_not_called()

    @patch("ai_analyst.context_adapter.analyze_gold")
    def test_inconsistent_coverage_counts_fail_closed(self, analyze):
        analyze.return_value = self.analysis
        report = complete_coverage()
        report["timeframes"]["M5"]["observed_count"] = 199
        with self.assertRaises(InvalidMarketContext):
            build_analyst_context(
                self.m1, self.timeframes, as_of_utc="2026-12-18T12:01:00Z",
                coverage_report=report,
            )
        analyze.assert_not_called()

    @patch("ai_analyst.context_adapter.analyze_gold")
    def test_missing_calendar_version_fails_closed(self, analyze):
        analyze.return_value = self.analysis
        report = complete_coverage()
        report["calendar_version"] = ""
        with self.assertRaises(InvalidMarketContext):
            build_analyst_context(
                self.m1, self.timeframes, as_of_utc="2026-12-18T12:01:00Z",
                coverage_report=report,
            )
        analyze.assert_not_called()


if __name__ == "__main__":
    unittest.main()
