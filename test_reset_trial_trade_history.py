"""Tests for the owner-confirmed trial trade-history reset utility."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from reset_trial_trade_history import (
    CONFIRMATION,
    reset_trial_trade_history,
)


class TrialTradeResetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = self.root / "gold_ai_state.json"
        self.marker = Path(str(self.state) + ".persistence_failed")
        self.database = self.root / "gold_ai_admin.sqlite3"
        self.backups = self.root / "backups"
        self.state.write_text(json.dumps({
            "active_trade": {"ledger_trade_id": 7},
            "last_signal_candle": "old-candle",
            "public_signals_sent": 2,
            "public_signals_date": "2026-12-15",
        }), encoding="utf-8")
        self.marker.write_text('{"status":"PERSISTENCE_FAILURE"}', encoding="utf-8")
        self._create_database()

    def tearDown(self):
        self.temp.cleanup()

    def _create_database(self):
        with sqlite3.connect(self.database) as conn:
            conn.executescript("""
                PRAGMA foreign_keys = ON;
                CREATE TABLE users (telegram_id INTEGER PRIMARY KEY);
                CREATE TABLE payment_requests (id INTEGER PRIMARY KEY);
                CREATE TABLE subscriptions (id INTEGER PRIMARY KEY);
                CREATE TABLE admin_logs (id INTEGER PRIMARY KEY);
                CREATE TABLE trades (id INTEGER PRIMARY KEY, status TEXT);
                CREATE TABLE trade_notifications (
                    id INTEGER PRIMARY KEY,
                    trade_id INTEGER REFERENCES trades(id)
                );
                CREATE TABLE trade_forward_events (
                    id INTEGER PRIMARY KEY,
                    trade_id INTEGER REFERENCES trades(id)
                );
                CREATE TABLE trade_runtime_state (
                    trade_id INTEGER PRIMARY KEY REFERENCES trades(id)
                );
                CREATE TABLE trade_events (
                    id INTEGER PRIMARY KEY,
                    trade_id INTEGER REFERENCES trades(id)
                );
                CREATE TABLE trade_publications (
                    id INTEGER PRIMARY KEY,
                    trade_id INTEGER REFERENCES trades(id)
                );
                CREATE TABLE performance_reports (id INTEGER PRIMARY KEY);
                CREATE TABLE performance_report_deliveries (
                    id INTEGER PRIMARY KEY,
                    report_id INTEGER REFERENCES performance_reports(id)
                );
                CREATE TABLE bot_runtime_state (id INTEGER PRIMARY KEY);
                INSERT INTO users VALUES (123);
                INSERT INTO payment_requests VALUES (1);
                INSERT INTO subscriptions VALUES (1);
                INSERT INTO admin_logs VALUES (1);
                INSERT INTO trades VALUES (7, 'open');
                INSERT INTO trade_notifications VALUES (1, 7);
                INSERT INTO trade_forward_events VALUES (1, 7);
                INSERT INTO trade_runtime_state VALUES (7);
                INSERT INTO trade_events VALUES (1, 7);
                INSERT INTO trade_publications VALUES (1, 7);
                INSERT INTO performance_reports VALUES (1);
                INSERT INTO performance_report_deliveries VALUES (1, 1);
                INSERT INTO bot_runtime_state VALUES (1);
            """)

    def test_requires_exact_confirmation_without_mutating_files(self):
        original = self.state.read_text(encoding="utf-8")
        with self.assertRaises(PermissionError):
            reset_trial_trade_history(
                state_path=self.state,
                db_path=self.database,
                backup_root=self.backups,
                confirmation="wrong",
            )
        self.assertEqual(self.state.read_text(encoding="utf-8"), original)
        self.assertTrue(self.marker.exists())

    def test_backs_up_then_clears_only_trade_and_report_data(self):
        result = reset_trial_trade_history(
            state_path=self.state,
            db_path=self.database,
            backup_root=self.backups,
            confirmation=CONFIRMATION,
        )

        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertIsNone(state["active_trade"])
        self.assertIsNone(state["last_signal_candle"])
        self.assertEqual(state["public_signals_sent"], 0)
        self.assertIsNone(state["public_signals_date"])
        self.assertFalse(self.marker.exists())

        with sqlite3.connect(self.database) as conn:
            for table in (
                "trade_notifications", "trade_forward_events", "trade_runtime_state",
                "trade_events", "trade_publications", "performance_report_deliveries",
                "performance_reports", "trades", "bot_runtime_state",
            ):
                self.assertEqual(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0], 0)
            for table in ("users", "payment_requests", "subscriptions", "admin_logs"):
                self.assertEqual(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0], 1)

        backup_dir = Path(result["backup_directory"])
        self.assertTrue((backup_dir / "gold_ai_state.json.bak").is_file())
        self.assertTrue((backup_dir / "gold_ai_state.json.persistence_failed.bak").is_file())
        self.assertTrue((backup_dir / "gold_ai_admin.sqlite3.bak").is_file())
        self.assertEqual(
            json.loads((backup_dir / "gold_ai_state.json.bak").read_text(encoding="utf-8"))["active_trade"]["ledger_trade_id"],
            7,
        )


if __name__ == "__main__":
    unittest.main()
