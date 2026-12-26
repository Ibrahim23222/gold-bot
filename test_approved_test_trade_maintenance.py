"""Isolated safety tests for the one-time TEST maintenance recovery in bot.py.

The function is compiled from its AST so importing the full live bot and its
Telegram/feed dependencies is unnecessary. Every filesystem path is temporary;
ledger operations and state inspection are controlled test doubles.
"""
import ast
import json
import logging
import math
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from state_persistence import PersistenceError, atomic_write_json


APPROVED_STATE_SHA256 = "f15e5dc6190c8493cedeeb97a8f670d82c78b5ec272868adcbc4e463aa72d550"
APPROVED_MARKER = {
    "status": "PERSISTENCE_FAILURE",
    "reason": "Trading halted; owner reconciliation is required",
}


class ApprovedTestTradeMaintenanceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_path = str(Path(self.tmp.name) / "state.json")
        self.marker_path = self.state_path + ".persistence_failed"
        self.trade = {
            "ledger_trade_id": 9,
            "direction": "BUY",
            "entry_delivery_status": "completed",
            "message_ids": {"-1005671788645": 44},
            "entry": 3632.38,
            "entry_zone": [3631.81, 3632.94],
            "next_target": 1,
            "protection_stage": 1,
            "current_stop": 3632.38,
            "stop_loss": 3622.38,
            "targets": [3642.38, 3647.38, 3652.38],
        }
        self.raw_state = {
            "active_trade": dict(self.trade),
            "last_signal_candle": None,
            "public_signals_sent": 0,
            "public_signals_date": "2026-12-16",
        }
        Path(self.state_path).write_text(json.dumps(self.raw_state), encoding="utf-8")
        self.write_marker()
        self.ledger = {
            "status": "open", "direction": "BUY",
            "entry_low": 3631.81, "entry_high": 3632.94,
            "reference_entry": 3632.38, "stop_loss": 3622.38,
            "tp1": 3642.38, "tp2": 3647.38, "tp3": 3652.38,
        }
        self.close_calls = []
        self.active_preview = {
            "active_trade": dict(self.trade),
            "source_sha256": APPROVED_STATE_SHA256,
        }
        self.cleared_preview = {"active_trade": None}
        self.inspect = Mock(side_effect=[self.active_preview, self.cleared_preview])

        def close_trade(**kwargs):
            self.close_calls.append(kwargs)
            self.ledger.update({
                "status": "cancelled_maintenance",
                "final_outcome": "CANCELLED_MAINTENANCE",
                "points": 0,
                "close_price": kwargs["close_price"],
                "close_reason": kwargs["close_reason"],
            })
            return dict(self.ledger)

        self.namespace = {
            "os": os,
            "json": json,
            "stat": stat,
            "math": math,
            "logging": logging,
            "STATE_FILE": self.state_path,
            "CHANNEL_MODE": "test",
            "inspect_state_file": self.inspect,
            "bot_performance_bridge": SimpleNamespace(
                trade_status=lambda trade_id: dict(self.ledger) if trade_id == 9 else None,
                assert_active_trade_reconciles=lambda active_trade: None,
            ),
            "trade_ledger": SimpleNamespace(close_trade=close_trade),
            "atomic_write_json": atomic_write_json,
        }
        source = Path(__file__).with_name("bot.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        function_node = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "recover_approved_test_trade_maintenance"
        )
        isolated_module = ast.Module(body=[function_node], type_ignores=[])
        exec(compile(isolated_module, "bot.py", "exec"), self.namespace)
        self.recover = self.namespace["recover_approved_test_trade_maintenance"]

    def write_marker(self, marker=None):
        Path(self.marker_path).write_text(
            json.dumps(APPROVED_MARKER if marker is None else marker),
            encoding="utf-8",
        )

    def set_ledger_cancelled(self):
        self.ledger.update({
            "status": "cancelled_maintenance",
            "final_outcome": "CANCELLED_MAINTENANCE",
            "points": 0,
            "close_price": 3632.38,
            "close_reason": "MAINTENANCE_CANCELLED",
        })

    def test_success_closes_only_approved_trade_and_removes_marker_after_validation(self):
        self.recover()

        self.assertEqual(len(self.close_calls), 1)
        self.assertEqual(self.close_calls[0], {
            "trade_id": 9,
            "outcome": "CANCELLED_MAINTENANCE",
            "points": 0,
            "close_price": 3632.38,
            "close_reason": "MAINTENANCE_CANCELLED",
        })
        saved = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
        self.assertIsNone(saved["active_trade"])
        self.assertFalse(Path(self.marker_path).exists())
        self.assertEqual(self.inspect.call_count, 2)

    def test_missing_marker_is_a_no_op(self):
        Path(self.marker_path).unlink()
        self.recover()
        self.assertEqual(self.inspect.call_count, 0)
        self.assertEqual(self.close_calls, [])

    def test_unknown_marker_is_rejected_and_preserved(self):
        self.write_marker({"status": "PERSISTENCE_FAILURE", "reason": "unrecognized"})
        with self.assertRaisesRegex(RuntimeError, "not recognized"):
            self.recover()
        self.assertTrue(Path(self.marker_path).exists())
        self.assertEqual(self.close_calls, [])

    def test_non_test_mode_is_rejected_and_preserves_marker(self):
        self.namespace["CHANNEL_MODE"] = "production"
        with self.assertRaisesRegex(RuntimeError, "restricted to TEST"):
            self.recover()
        self.assertTrue(Path(self.marker_path).exists())
        self.assertEqual(self.inspect.call_count, 0)

    def test_unapproved_state_fingerprint_is_rejected(self):
        self.inspect.side_effect = [
            {"active_trade": dict(self.trade), "source_sha256": "0" * 64}
        ]
        with self.assertRaisesRegex(RuntimeError, "not the owner-approved trade #9"):
            self.recover()
        self.assertTrue(Path(self.marker_path).exists())
        self.assertEqual(self.close_calls, [])

    def test_mismatched_ledger_entry_is_rejected(self):
        self.ledger["reference_entry"] = 3633.0
        with self.assertRaisesRegex(RuntimeError, "field reference_entry differs"):
            self.recover()
        self.assertTrue(Path(self.marker_path).exists())
        self.assertEqual(self.close_calls, [])

    def test_missing_ledger_trade_is_rejected(self):
        self.namespace["bot_performance_bridge"].trade_status = lambda trade_id: None
        with self.assertRaisesRegex(RuntimeError, "missing from ledger"):
            self.recover()
        self.assertTrue(Path(self.marker_path).exists())
        self.assertEqual(self.close_calls, [])

    def test_failed_state_write_keeps_marker_and_retry_finishes_existing_cancellation(self):
        real_atomic_write = atomic_write_json
        write_attempts = {"count": 0}

        def fail_first_write(path, state):
            write_attempts["count"] += 1
            if write_attempts["count"] == 1:
                raise PersistenceError("injected test-only state write failure")
            return real_atomic_write(path, state)

        self.namespace["atomic_write_json"] = fail_first_write
        self.inspect.side_effect = [
            self.active_preview,
            self.active_preview,
            self.cleared_preview,
        ]

        with self.assertRaisesRegex(PersistenceError, "injected test-only"):
            self.recover()

        self.assertTrue(Path(self.marker_path).exists())
        still_active = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
        self.assertIsNotNone(still_active["active_trade"])
        self.assertEqual(self.ledger["status"], "cancelled_maintenance")
        self.assertEqual(len(self.close_calls), 1)

        # A fresh startup sees the already-finalized ledger row and safely
        # completes only the state write; it must not attempt a second close.
        self.recover()
        saved = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
        self.assertIsNone(saved["active_trade"])
        self.assertFalse(Path(self.marker_path).exists())
        self.assertEqual(len(self.close_calls), 1)
        self.assertEqual(write_attempts["count"], 2)

    def test_already_cancelled_ledger_is_accepted_only_when_all_close_fields_match(self):
        self.set_ledger_cancelled()
        self.recover()
        self.assertEqual(self.close_calls, [])
        self.assertFalse(Path(self.marker_path).exists())
        saved = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
        self.assertIsNone(saved["active_trade"])

    def test_mismatched_prior_cancellation_is_rejected(self):
        self.set_ledger_cancelled()
        self.ledger["close_reason"] = "STOP_LOSS"
        with self.assertRaisesRegex(RuntimeError, "prior cancellation of trade #9"):
            self.recover()
        self.assertTrue(Path(self.marker_path).exists())
        self.assertEqual(self.close_calls, [])

    def test_cleared_state_requires_matching_maintenance_cancellation(self):
        self.set_ledger_cancelled()
        self.inspect.side_effect = [self.cleared_preview, self.cleared_preview]
        self.recover()
        self.assertFalse(Path(self.marker_path).exists())
        self.assertEqual(self.close_calls, [])

    def test_startup_runs_recovery_before_load_state(self):
        source = Path(__file__).with_name("bot.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        main_node = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "main"
        )
        calls = {
            node.func.id: node.lineno
            for node in ast.walk(main_node)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in {"recover_approved_test_trade_maintenance", "load_state"}
        }
        self.assertIn("recover_approved_test_trade_maintenance", calls)
        self.assertIn("load_state", calls)
        self.assertLess(
            calls["recover_approved_test_trade_maintenance"],
            calls["load_state"],
        )


if __name__ == "__main__":
    unittest.main()
