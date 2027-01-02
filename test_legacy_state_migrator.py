import json
import tempfile
import unittest
from pathlib import Path

import admin_database
import legacy_state_importer
import legacy_state_migrator


class LegacyStateMigratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = str(self.root / "admin.sqlite3")
        self.source = self.root / "gold_ai_state.json"
        admin_database.init_db(self.db)
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO admins(telegram_id,role,is_active) VALUES(9001,'owner',1)"
            )
        self.channel_map = {"public": "@test_public", "vip": "-100test_vip"}
        self.state = {
            "active_trade": {
                "direction": "BUY",
                "entry": 2001.0,
                "entry_zone": [2000.0, 2002.0],
                "stop_loss": 1991.0,
                "current_stop": 2001.0,
                "targets": [2011.0, 2016.0, 2021.0],
                "next_target": 1,
                "protection_stage": 1,
                "message_ids": {"@test_public": 202, "-100test_vip": 101},
                "entry_delivery_status": "completed",
                "public_forward_events": {
                    "a" * 64: {
                        "status": "completed",
                        "vip_result_message_id": 501,
                        "public_forward_message_id": 601,
                    }
                },
            },
            "last_signal_candle": "2026-12-14T10:00:00+00:00",
            "public_signals_sent": 2,
            "public_signals_date": "2026-12-14",
        }
        self.write_state()

    def tearDown(self):
        self.tmp.cleanup()

    def write_state(self):
        self.source.write_text(json.dumps(self.state), encoding="utf-8")

    def migrate(self, **overrides):
        preview = legacy_state_importer.inspect_state_file(self.source)
        args = {
            "source_path": self.source,
            "expected_sha256": preview["source_sha256"],
            "db_path": self.db,
            "channel_map": self.channel_map,
            "owner_telegram_id": 9001,
            "owner_approved": True,
        }
        args.update(overrides)
        return legacy_state_migrator.migrate_legacy_state_file(**args)

    def test_imports_active_trade_runtime_publications_quota_and_forward_history(self):
        original = self.source.read_bytes()
        result = self.migrate()
        self.assertEqual(result["status"], "imported")
        self.assertEqual(result["forward_events_imported"], 1)
        self.assertEqual(self.source.read_bytes(), original)

        with admin_database.connect(self.db) as conn:
            trade = conn.execute("SELECT * FROM trades").fetchone()
            runtime = conn.execute(
                "SELECT * FROM trade_runtime_state WHERE trade_id=?", (trade["id"],)
            ).fetchone()
            publications = conn.execute(
                "SELECT channel_type,entry_message_id FROM trade_publications ORDER BY channel_type"
            ).fetchall()
            bot_state = conn.execute("SELECT * FROM bot_runtime_state WHERE id=1").fetchone()
            forward = conn.execute("SELECT * FROM trade_forward_events").fetchone()
            audit = conn.execute(
                "SELECT action FROM admin_logs WHERE target_type='legacy_state'"
            ).fetchone()

        self.assertEqual(trade["direction"], "BUY")
        self.assertEqual(trade["status"], "open")
        self.assertEqual(runtime["current_stop"], 2001.0)
        self.assertEqual(runtime["protection_stage"], 1)
        self.assertEqual(json.loads(runtime["message_ids_json"]), {
            "public": 202, "vip": 101
        })
        self.assertEqual(
            {row["channel_type"]: row["entry_message_id"] for row in publications},
            {"public": 202, "vip": 101},
        )
        self.assertEqual(bot_state["public_signals_sent"], 2)
        self.assertEqual(bot_state["public_signals_date"], "2026-12-14")
        self.assertEqual(forward["status"], "completed")
        self.assertEqual(forward["public_forward_message_id"], 601)
        self.assertEqual(audit["action"], "legacy_trade_state_imported")

    def test_same_source_replay_is_idempotent(self):
        first = self.migrate()
        second = self.migrate()
        self.assertEqual(first["status"], "imported")
        self.assertEqual(second["status"], "already_imported")
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_events").fetchone()[0], 3)

    def test_owner_approval_is_mandatory(self):
        with self.assertRaises(PermissionError):
            self.migrate(owner_approved=False)

    def test_stale_preview_hash_is_rejected(self):
        preview = legacy_state_importer.inspect_state_file(self.source)
        self.state["public_signals_sent"] = 1
        self.write_state()
        with self.assertRaisesRegex(ValueError, "changed after preview"):
            legacy_state_migrator.migrate_legacy_state_file(
                source_path=self.source, expected_sha256=preview["source_sha256"],
                db_path=self.db, channel_map=self.channel_map,
                owner_telegram_id=9001, owner_approved=True,
            )

    def test_incomplete_entry_publication_is_blocked(self):
        self.state["active_trade"]["entry_delivery_status"] = "vip_sent"
        self.write_state()
        with self.assertRaisesRegex(ValueError, "Interrupted entry publication"):
            self.migrate()

    def test_unresolved_public_forward_is_blocked(self):
        self.state["active_trade"]["public_forward_events"] = {
            "b" * 64: {"status": "in_flight"}
        }
        self.write_state()
        with self.assertRaisesRegex(ValueError, "Unresolved public result forwarding"):
            self.migrate()

    def test_missing_vip_entry_reference_is_blocked(self):
        self.state["active_trade"]["message_ids"] = {"@test_public": 202}
        self.write_state()
        with self.assertRaisesRegex(ValueError, "no confirmed VIP entry"):
            self.migrate()

    def test_unknown_channel_reference_is_blocked(self):
        self.state["active_trade"]["message_ids"] = {
            "wrong_channel": 101, "-100test_vip": 102
        }
        self.write_state()
        with self.assertRaisesRegex(ValueError, "do not match"):
            self.migrate()

    def test_non_owner_and_nonempty_trade_database_are_blocked(self):
        with self.assertRaises(PermissionError):
            self.migrate(owner_telegram_id=7007)
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO trades(signal_key,direction,opened_at_utc) "
                "VALUES('existing','BUY','2026-12-14T00:00:00+00:00')"
            )
        with self.assertRaisesRegex(RuntimeError, "not empty"):
            self.migrate()

    def test_empty_legacy_runtime_can_be_imported_without_creating_trade(self):
        self.state = {
            "active_trade": None,
            "last_signal_candle": None,
            "public_signals_sent": 0,
            "public_signals_date": None,
        }
        self.write_state()
        result = self.migrate()
        self.assertIsNone(result["trade_id"])
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0], 0)
            state = conn.execute("SELECT * FROM bot_runtime_state WHERE id=1").fetchone()
        self.assertEqual(state["public_signals_sent"], 0)
        self.assertIsNone(state["last_signal_candle"])


    def test_idempotent_replay_refuses_missing_runtime_state(self):
        self.migrate()
        with admin_database.connect(self.db) as conn:
            trade_id = conn.execute("SELECT id FROM trades").fetchone()["id"]
            conn.execute("DELETE FROM trade_runtime_state WHERE trade_id=?", (trade_id,))
        with self.assertRaisesRegex(RuntimeError, "runtime state is missing"):
            self.migrate()


if __name__ == "__main__":
    unittest.main()
