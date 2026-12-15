import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import admin_database


class AdminDatabaseTests(unittest.TestCase):
    def test_v3_migration_preserves_reports_and_adds_monthly_and_wallet_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "legacy.sqlite3")
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                conn.execute("INSERT INTO schema_meta VALUES('schema_version','3')")
                conn.execute("PRAGMA user_version=3")
                conn.execute("""CREATE TABLE payment_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
                    package_code TEXT NOT NULL, expected_amount_usdt TEXT NOT NULL,
                    network TEXT NOT NULL DEFAULT 'TRON-TRC20', txid TEXT UNIQUE,
                    sender_address TEXT, receiver_address TEXT, received_amount_usdt TEXT,
                    transfer_time_utc TEXT, chain_status TEXT, token_contract TEXT,
                    is_solidified INTEGER, block_number INTEGER,
                    status TEXT NOT NULL DEFAULT 'pending', submitted_at TEXT NOT NULL,
                    verified_at TEXT, confirmed_at TEXT, confirmed_by INTEGER,
                    rejection_reason TEXT, notes TEXT
                )""")
                conn.execute("""CREATE TABLE performance_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_type TEXT NOT NULL CHECK (channel_type IN ('public','vip')),
                    period_type TEXT NOT NULL CHECK (period_type IN ('daily','weekly')),
                    period_start_utc TEXT NOT NULL, period_end_utc TEXT NOT NULL,
                    total_trades INTEGER NOT NULL DEFAULT 0, winning_trades INTEGER NOT NULL DEFAULT 0,
                    losing_trades INTEGER NOT NULL DEFAULT 0, breakeven_trades INTEGER NOT NULL DEFAULT 0,
                    profit_points INTEGER NOT NULL DEFAULT 0, loss_points INTEGER NOT NULL DEFAULT 0,
                    net_points INTEGER NOT NULL DEFAULT 0, win_rate REAL NOT NULL DEFAULT 0,
                    sent_at_utc TEXT, telegram_message_id INTEGER,
                    UNIQUE(channel_type,period_type,period_start_utc)
                )""")
                conn.execute("INSERT INTO performance_reports(channel_type,period_type,period_start_utc,period_end_utc,total_trades) VALUES('vip','weekly','2026-12-07','2026-12-13',7)")
                conn.commit()
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(payment_requests)")}
                report_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='performance_reports'").fetchone()[0]
                old_report = conn.execute("SELECT total_trades FROM performance_reports WHERE period_type='weekly'").fetchone()
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                self.assertIn("receiver_address_snapshot", columns)
                self.assertIn("base_amount_usdt", columns)
                self.assertIn("discount_percent", columns)
                self.assertIn("discount_code_id", columns)
                self.assertIn("referral_reward_id", columns)
                self.assertIn("monthly", report_sql)
                self.assertEqual(old_report[0], 7)
                self.assertEqual(version, 14)
                conn.execute("INSERT INTO performance_reports(channel_type,period_type,period_start_utc,period_end_utc) VALUES('vip','monthly','2026-12-01','2026-12-31')")
                conn.commit()

    def test_v5_migration_adds_trade_event_ledger_without_losing_trades(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "v5.sqlite3")
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                conn.execute("PRAGMA user_version=5")
                conn.execute("UPDATE schema_meta SET value='5' WHERE key='schema_version'")
                conn.execute("DROP TRIGGER IF EXISTS trg_admin_logs_hash_immutable")
                conn.execute("DROP TRIGGER IF EXISTS trg_admin_logs_require_hash_insert")
                conn.execute("UPDATE admin_logs SET previous_hash=NULL,audit_hash=NULL")
                conn.execute("DROP TABLE IF EXISTS trade_events")
                conn.commit()
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(version, 14)
            self.assertIn("trade_events", names)

    def test_v11_migration_adds_payment_resolution_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "v11.sqlite3")
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                conn.execute("ALTER TABLE payment_requests DROP COLUMN resolved_at_utc")
                conn.execute("UPDATE schema_meta SET value='11' WHERE key='schema_version'")
                conn.execute("PRAGMA user_version=11")
                conn.commit()
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(payment_requests)")}
                version = conn.execute("PRAGMA user_version").fetchone()[0]
            self.assertIn("resolved_at_utc", columns)
            self.assertEqual(version, 14)


    def test_v13_migration_adds_legacy_runtime_state_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "v13.sqlite3")
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                conn.execute("UPDATE schema_meta SET value='13' WHERE key='schema_version'")
                conn.execute("PRAGMA user_version=13")
                conn.commit()
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                names = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
            self.assertEqual(version, 14)
            self.assertIn("bot_runtime_state", names)
            self.assertIn("trade_forward_events", names)

    def test_audit_hash_chain_detects_edits_and_refuses_append_after_latest_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "audit.sqlite3")
            admin_database.init_db(path)
            with admin_database.connect(path) as conn:
                admin_database.append_audit_record(
                    conn, 123, "test_action_one", "test", "1", '{"safe":true}', "2026-12-14T00:00:00Z"
                )
                admin_database.append_audit_record(
                    conn, 123, "test_action_two", "test", "2", '{"safe":false}', "2026-12-14T00:00:01Z"
                )
            result = admin_database.audit_log_integrity_check(path)
            self.assertTrue(result["healthy"])
            self.assertEqual(result["checked"], 2)

            with sqlite3.connect(path) as conn:
                conn.execute("UPDATE admin_logs SET details='{}' WHERE id=2")
                conn.commit()
            result = admin_database.audit_log_integrity_check(path)
            self.assertFalse(result["healthy"])
            self.assertEqual(result["failed_record_id"], 2)
            with admin_database.connect(path) as conn:
                with self.assertRaisesRegex(RuntimeError, "integrity check failed"):
                    admin_database.append_audit_record(
                        conn, 123, "must_not_append", "test", "3", "{}", "2026-12-14T00:00:02Z"
                    )

    def test_audit_hash_metadata_is_required_and_chain_links_cannot_be_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "audit-guards.sqlite3")
            admin_database.init_db(path)
            with admin_database.connect(path) as conn:
                with self.assertRaisesRegex(sqlite3.IntegrityError, "Audit hash fields are required"):
                    conn.execute(
                        "INSERT INTO admin_logs(admin_telegram_id,action,details,created_at) "
                        "VALUES(1,'direct_insert','{}','2026-12-14T00:00:00Z')"
                    )
                admin_database.append_audit_record(
                    conn, 123, "protected_action", "test", "1", "{}", "2026-12-14T00:00:00Z"
                )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "Audit hash links cannot be rewritten"):
                    conn.execute("UPDATE admin_logs SET audit_hash=? WHERE id=1", ("f" * 64,))
            self.assertTrue(admin_database.audit_log_integrity_check(path)["healthy"])

    def test_audit_hash_chain_detects_deleted_middle_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "audit-delete.sqlite3")
            admin_database.init_db(path)
            with admin_database.connect(path) as conn:
                for index in range(1, 4):
                    admin_database.append_audit_record(
                        conn, 123, f"action_{index}", "test", str(index), "{}", f"2026-12-14T00:00:0{index}Z"
                    )
            with sqlite3.connect(path) as conn:
                conn.execute("DELETE FROM admin_logs WHERE id=2")
                conn.commit()
            result = admin_database.audit_log_integrity_check(path)
            self.assertFalse(result["healthy"])
            self.assertEqual(result["failed_record_id"], 3)

            with admin_database.connect(path) as conn:
                with self.assertRaisesRegex(RuntimeError, "integrity check failed"):
                    admin_database.append_audit_record(
                        conn, 123, "must_not_append_after_middle_delete",
                        "test", "4", "{}", "2026-12-14T00:00:04Z"
                    )

    def test_v10_migration_backfills_existing_audit_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "legacy-v10.sqlite3")
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                conn.execute("INSERT INTO schema_meta VALUES('schema_version','10')")
                conn.execute("PRAGMA user_version=10")
                conn.execute("""CREATE TABLE admin_logs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_telegram_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    target_type TEXT,
                    target_id TEXT,
                    details TEXT,
                    created_at TEXT NOT NULL
                )""")
                conn.execute(
                    "INSERT INTO admin_logs(admin_telegram_id,action,target_type,target_id,details,created_at) "
                    "VALUES(123,'legacy_action','payment_request','9','{}','2026-12-13T00:00:00Z')"
                )
                conn.commit()
            admin_database.init_db(path)
            result = admin_database.audit_log_integrity_check(path)
            self.assertTrue(result["healthy"])
            self.assertEqual(result["checked"], 1)
            with sqlite3.connect(path) as conn:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                hashes = conn.execute(
                    "SELECT previous_hash,audit_hash FROM admin_logs WHERE id=1"
                ).fetchone()
            self.assertEqual(version, 14)
            self.assertEqual(hashes[0], admin_database.AUDIT_GENESIS_HASH)
            self.assertEqual(len(hashes[1]), 64)

    def test_new_schema_contains_discount_and_referral_foundations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "fresh.sqlite3")
            admin_database.init_db(path)
            with sqlite3.connect(path) as conn:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"discount_codes", "discount_redemptions", "referrals", "referral_rewards", "referral_reward_redemptions", "referral_codes", "vip_memberships", "vip_membership_actions"}.issubset(tables))


    def test_database_file_permissions_are_restricted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "private.sqlite3"
            with admin_database.connect(str(path)):
                pass
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.chmod(0o644)
            with admin_database.connect(str(path)):
                pass
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_database_refuses_symbolic_link_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.sqlite3"
            link = Path(tmp) / "linked.sqlite3"
            with sqlite3.connect(target) as conn:
                conn.execute("CREATE TABLE sentinel(value TEXT)")
                conn.execute("INSERT INTO sentinel VALUES('preserve')")
            link.symlink_to(target)
            with self.assertRaises(ValueError):
                with admin_database.connect(str(link)):
                    pass
            with sqlite3.connect(target) as conn:
                value = conn.execute("SELECT value FROM sentinel").fetchone()[0]
            self.assertEqual(value, "preserve")


    def test_database_rejects_symlink_before_opening_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.sqlite3"
            link = Path(tmp) / "linked.sqlite3"
            target.write_bytes(b"preserve")
            link.symlink_to(target)
            with patch("admin_database.sqlite3.connect") as sqlite_connect:
                with self.assertRaises(ValueError):
                    with admin_database.connect(str(link)):
                        pass
                sqlite_connect.assert_not_called()
            self.assertEqual(target.read_bytes(), b"preserve")

    def test_duplicate_normalized_txid_migration_error_redacts_payment_identifiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "duplicate-txids.sqlite3")
            admin_database.init_db(path)
            txid = "AbCdEf0123456789"
            with sqlite3.connect(path) as conn:
                conn.execute("DROP INDEX IF EXISTS idx_payment_requests_txid_normalized")
                conn.execute("INSERT INTO users(telegram_id) VALUES(101),(202)")
                conn.execute(
                    "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,txid) "
                    "VALUES(101,'monthly','50',?)",
                    (txid,),
                )
                conn.execute(
                    "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,txid) "
                    "VALUES(202,'monthly','50',?)",
                    (txid.lower(),),
                )
                conn.execute(
                    "UPDATE schema_meta SET value='10' WHERE key='schema_version'"
                )
                conn.execute("PRAGMA user_version=10")
                conn.commit()

            with sqlite3.connect(path) as conn:
                before_rows = conn.execute(
                    "SELECT id,telegram_id,txid FROM payment_requests ORDER BY id"
                ).fetchall()
                before_version = conn.execute("PRAGMA user_version").fetchone()[0]

            with self.assertRaises(RuntimeError) as raised:
                admin_database.init_db(path)

            message = str(raised.exception)
            self.assertIn("Duplicate normalized TXIDs", message)
            self.assertNotIn(txid, message)
            self.assertNotIn(txid.lower(), message)
            self.assertNotIn("1", message)
            self.assertNotIn("2", message)

            with sqlite3.connect(path) as conn:
                after_rows = conn.execute(
                    "SELECT id,telegram_id,txid FROM payment_requests ORDER BY id"
                ).fetchall()
                after_version = conn.execute("PRAGMA user_version").fetchone()[0]
                index_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' "
                    "AND name='idx_payment_requests_txid_normalized'"
                ).fetchone()

            self.assertEqual(after_rows, before_rows)
            self.assertEqual(after_version, before_version)
            self.assertIsNone(index_exists)


if __name__ == "__main__":
    unittest.main()
