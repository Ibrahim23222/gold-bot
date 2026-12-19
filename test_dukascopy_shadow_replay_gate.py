import unittest
from scripts.dukascopy_shadow_replay_gate import evaluate_gate


def valid_preflight():
    return {"report_type": "OFFLINE_SHADOW_PREFLIGHT", "symbol": "XAUUSD",
            "period": "2026-11", "invalid_rows": 0, "november_tick_rows": 12458106,
            "spread_usd": {"maximum_observed_minute_spread": 0.42},
            "observed_minute_gaps": []}


def valid_calendar():
    return {"verification": "official_historical_xauusd_calendar", "symbol": "XAUUSD",
            "period": "2026-11", "timezone": "UTC", "official_source_verified": True,
            "calendar_version": "operator-reviewed-v1",
            "source_reference": "official provider document reference",
            "coverage_complete": True, "gap_reconciliation": []}


class ShadowReplayGateTests(unittest.TestCase):
    def test_missing_calendar_and_spread_cap_blocks(self):
        result = evaluate_gate(valid_preflight(), None, None)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("SPREAD_LIMIT_NOT_CONFIGURED", result["blocking_reasons"])
        self.assertIn("OFFICIAL_SESSION_CALENDAR_NOT_PROVIDED", result["blocking_reasons"])
        self.assertFalse(result["ai_invoked"])

    def test_excessive_spread_blocks(self):
        result = evaluate_gate(valid_preflight(), valid_calendar(), 0.30)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("SPREAD_LIMIT_EXCEEDED_OR_UNAVAILABLE", result["blocking_reasons"])

    def test_every_observed_gap_requires_exact_official_reconciliation(self):
        preflight = valid_preflight()
        preflight["observed_minute_gaps"] = [
            {"after_utc": "2026-11-02T21:59:00+00:00",
             "before_utc": "2026-11-02T23:00:00+00:00", "missing_minutes": 60}
        ]
        result = evaluate_gate(preflight, valid_calendar(), 0.50)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("OBSERVED_GAPS_NOT_EXACTLY_RECONCILED", result["blocking_reasons"])

        calendar = valid_calendar()
        calendar["gap_reconciliation"] = [{
            "after_utc": "2026-11-02T21:59:00+00:00",
            "before_utc": "2026-11-02T23:00:00+00:00",
            "classification": "scheduled_daily_break",
            "official_source_reference": "official calendar entry"
        }]
        result = evaluate_gate(preflight, calendar, 0.50)
        self.assertEqual(result["status"], "READY_FOR_MANUAL_REVIEW")
        self.assertTrue(result["gap_reconciliation_passed"])

    def test_duplicate_or_unreferenced_gap_mapping_blocks(self):
        preflight = valid_preflight()
        preflight["observed_minute_gaps"] = [
            {"after_utc": "A", "before_utc": "B", "missing_minutes": 1}
        ]
        calendar = valid_calendar()
        item = {"after_utc": "A", "before_utc": "B",
                "classification": "scheduled_daily_break",
                "official_source_reference": "official entry"}
        calendar["gap_reconciliation"] = [item, item]
        result = evaluate_gate(preflight, calendar, 0.50)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("OBSERVED_GAPS_NOT_EXACTLY_RECONCILED", result["blocking_reasons"])

    def test_all_prerequisites_only_reach_manual_review(self):
        result = evaluate_gate(valid_preflight(), valid_calendar(), 0.50)
        self.assertEqual(result["status"], "READY_FOR_MANUAL_REVIEW")
        self.assertFalse(result["ai_invoked"])
        self.assertFalse(result["signals_published"])
        self.assertFalse(result["trade_execution"])

    def test_invalid_source_rows_block(self):
        for invalid_rows in (1, True, None, "0"):
            with self.subTest(invalid_rows=invalid_rows):
                preflight = valid_preflight()
                preflight["invalid_rows"] = invalid_rows
                result = evaluate_gate(preflight, valid_calendar(), 0.50)
                self.assertEqual(result["status"], "SHADOW_BLOCKED")
                self.assertIn("INVALID_SOURCE_ROWS_PRESENT", result["blocking_reasons"])

    def test_boolean_tick_count_is_rejected(self):
        preflight = valid_preflight()
        preflight["november_tick_rows"] = True
        result = evaluate_gate(preflight, valid_calendar(), 0.50)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("NO_VALID_NOVEMBER_TICKS", result["blocking_reasons"])

    def test_duplicate_or_malformed_observed_gaps_block(self):
        for gaps in (
            [{"after_utc": "A", "before_utc": "B", "missing_minutes": 1},
             {"after_utc": "A", "before_utc": "B", "missing_minutes": 1}],
            [{"after_utc": "A", "before_utc": "B", "missing_minutes": True}],
            [{"after_utc": "2026-11-02T21:59:00+00:00",
              "before_utc": "2026-11-02T23:00:00+00:00", "missing_minutes": 59}],
            [{"after_utc": "2026-11-02T21:59:00",
              "before_utc": "2026-11-02T23:00:00", "missing_minutes": 60}],
        ):
            with self.subTest(gaps=gaps):
                preflight = valid_preflight()
                preflight["observed_minute_gaps"] = gaps
                result = evaluate_gate(preflight, valid_calendar(), 0.50)
                self.assertEqual(result["status"], "SHADOW_BLOCKED")
                self.assertIn("OBSERVED_GAPS_NOT_EXACTLY_RECONCILED", result["blocking_reasons"])


if __name__ == "__main__":
    unittest.main()
