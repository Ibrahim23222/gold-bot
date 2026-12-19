import unittest
from scripts.dukascopy_shadow_replay_gate import evaluate_gate


def valid_preflight():
    return {"report_type": "OFFLINE_SHADOW_PREFLIGHT", "symbol": "XAUUSD",
            "period": "2026-11", "invalid_rows": 0, "november_tick_rows": 12458106,
            "spread_usd": {"maximum_observed_minute_spread": 0.42}}


def valid_calendar():
    return {"verification": "official_historical_xauusd_calendar", "symbol": "XAUUSD",
            "period": "2026-11", "timezone": "UTC", "official_source_verified": True,
            "calendar_version": "operator-reviewed-v1",
            "source_reference": "official provider document reference",
            "coverage_complete": True, "unexplained_gaps": 0}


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

    def test_unexplained_gap_blocks(self):
        calendar = valid_calendar()
        calendar["unexplained_gaps"] = 1
        result = evaluate_gate(valid_preflight(), calendar, 0.50)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("UNEXPLAINED_DATA_GAPS_REMAIN", result["blocking_reasons"])

    def test_all_prerequisites_only_reach_manual_review(self):
        result = evaluate_gate(valid_preflight(), valid_calendar(), 0.50)
        self.assertEqual(result["status"], "READY_FOR_MANUAL_REVIEW")
        self.assertFalse(result["ai_invoked"])
        self.assertFalse(result["signals_published"])
        self.assertFalse(result["trade_execution"])

    def test_invalid_source_rows_block(self):
        preflight = valid_preflight()
        preflight["invalid_rows"] = 1
        result = evaluate_gate(preflight, valid_calendar(), 0.50)
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertIn("INVALID_SOURCE_ROWS_PRESENT", result["blocking_reasons"])


if __name__ == "__main__":
    unittest.main()
