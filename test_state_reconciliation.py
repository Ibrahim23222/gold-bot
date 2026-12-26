import unittest

from state_reconciliation import build_reconciliation_preview


class StateReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.legacy = {
            "migration_mode": "READ_ONLY_PREVIEW",
            "active_trade": {
                "direction": "BUY", "entry": 2001.0,
                "entry_zone": [2000.0, 2002.0], "stop_loss": 1991.0,
                "current_stop": 2001.0, "targets": [2011.0, 2016.0, 2021.0],
                "next_target": 1, "protection_stage": 1,
                "message_ids": {"-100vip": 101, "-100public": 202},
            },
        }
        self.trade = {
            "status": "open", "direction": "BUY",
            "reference_entry": 2001.0, "entry_low": 2000.0,
            "entry_high": 2002.0, "stop_loss": 1991.0,
            "tp1": 2011.0, "tp2": 2016.0, "tp3": 2021.0,
        }
        self.runtime = {
            "current_stop": 2001.0, "next_target": 1,
            "protection_stage": 1,
            "message_ids": {"-100vip": 101, "-100public": 202},
        }

    def test_no_active_trade_on_either_side(self):
        legacy = dict(self.legacy, active_trade=None)
        result = build_reconciliation_preview(legacy, [])
        self.assertEqual(result["status"], "NO_ACTIVE_TRADE_MATCH")
        self.assertFalse(result["migration_allowed"])

    def test_legacy_missing_but_ledger_open_is_conflict(self):
        legacy = dict(self.legacy, active_trade=None)
        result = build_reconciliation_preview(legacy, [self.trade])
        self.assertEqual(result["status"], "CONFLICT_LEDGER_HAS_OPEN_TRADE")

    def test_multiple_ledger_open_trades_fail_closed(self):
        result = build_reconciliation_preview(self.legacy, [self.trade, self.trade])
        self.assertEqual(result["status"], "CONFLICT_OPEN_TRADE_COUNT")

    def test_static_trade_match_without_runtime_snapshot_is_blocked(self):
        result = build_reconciliation_preview(self.legacy, [self.trade])
        self.assertEqual(result["status"], "BLOCKED_RUNTIME_STATE_NOT_REPRESENTED")
        self.assertTrue(result["static_trade_match"])
        self.assertFalse(result["migration_allowed"])

    def test_static_trade_mismatch_is_conflict(self):
        trade = dict(self.trade, tp1=2012.0)
        result = build_reconciliation_preview(self.legacy, [trade], self.runtime)
        self.assertEqual(result["status"], "CONFLICT_TRADE_FIELDS")
        self.assertIn("tp1", result["mismatches"])

    def test_runtime_mismatch_is_conflict(self):
        runtime = dict(self.runtime, next_target=2)
        result = build_reconciliation_preview(self.legacy, [self.trade], runtime)
        self.assertEqual(result["status"], "CONFLICT_RUNTIME_STATE")
        self.assertIn("next_target", result["mismatches"])

    def test_complete_match_remains_read_only(self):
        result = build_reconciliation_preview(self.legacy, [self.trade], self.runtime)
        self.assertEqual(result["status"], "MATCHED_READ_ONLY_ONLY")
        self.assertTrue(result["human_approval_required"])
        self.assertFalse(result["migration_allowed"])

    def test_requires_validated_preview(self):
        with self.assertRaises(ValueError):
            build_reconciliation_preview({"active_trade": None}, [])

    def test_invalid_ledger_numeric_value_fails_closed(self):
        trade = dict(self.trade, tp1=float("nan"))
        result = build_reconciliation_preview(self.legacy, [trade], self.runtime)
        self.assertEqual(result["status"], "BLOCKED_INVALID_LEDGER_SNAPSHOT")


if __name__ == "__main__":
    unittest.main()
