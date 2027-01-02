import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import admin_database
import retention_manager
import trade_ledger
import trade_outbox


class RetentionManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "retention.sqlite3")
        admin_database.init_db(self.db)
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO admins(telegram_id,role,is_active) VALUES(111,'owner',1)"
            )
        self.now = datetime(2026, 12, 15, tzinfo=timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def make_trade(self, key, opened="2024-01-01T00:00:00+00:00"):
        return trade_ledger.create_trade(
            signal_key=key, direction="BUY", entry_low=2000, entry_high=2002,
            reference_entry=2001, stop_loss=1991, tp1=2011, tp2=2016, tp3=2021,
            opened_at_utc=opened, db_path=self.db,
        )

    def close_old_trade(self, key):
        trade = self.make_trade(key)
        trade_ledger.close_trade(
            trade_id=trade["id"], outcome="TP1_BE", points=10, close_price=2011,
            close_reason="TP1_BE_PROTECTED",
            closed_at_utc="2025-01-01T00:00:00+00:00", db_path=self.db,
        )
        return trade

    def make_sent_notification(self, key, sent_at):
        row = trade_outbox.enqueue_notification(
            idempotency_key=key, channel_type="vip", notification_type="tp1",
            message_text="private rendered signal", db_path=self.db,
        )
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "UPDATE trade_notifications SET status='sent',telegram_message_id=77,"
                "sent_at_utc=? WHERE id=?",
                (sent_at, row["id"]),
            )
        return row

    def test_dry_run_is_read_only_and_lists_only_expired_sent_text(self):
        old = self.make_sent_notification("old-sent", "2026-10-01T00:00:00+00:00")
        recent = self.make_sent_notification("recent-sent", "2026-12-01T00:00:00+00:00")
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertIn(old["id"], plan["erase_outbox_message_text_ids"])
        self.assertNotIn(recent["id"], plan["erase_outbox_message_text_ids"])
        with admin_database.connect(self.db) as conn:
            self.assertEqual(
                conn.execute("SELECT message_text FROM trade_notifications WHERE id=?", (old["id"],)).fetchone()[0],
                "private rendered signal",
            )

    def test_active_and_uncertain_records_are_never_candidates(self):
        active = self.make_trade("still-open")
        uncertain = trade_outbox.enqueue_notification(
            idempotency_key="uncertain", channel_type="vip",
            notification_type="entry", message_text="must be preserved", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertTrue(trade_outbox.mark_uncertain(
            uncertain["id"], claimed["claim_token"], "unknown remote result", db_path=self.db
        ))
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(active["id"], plan["delete_closed_trade_ids"])
        self.assertNotIn(uncertain["id"], plan["erase_outbox_message_text_ids"])

    def test_legal_hold_blocks_trade_and_notification_cleanup(self):
        trade = self.close_old_trade("held-trade")
        notification = self.make_sent_notification(
            "held-message", "2026-10-01T00:00:00+00:00"
        )
        hold_id = retention_manager.add_hold(
            owner_telegram_id=111, scope_type="trade", scope_id=trade["id"],
            reason_code="dispute", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(trade["id"], plan["delete_closed_trade_ids"])
        # A trade hold does not implicitly hold unrelated notifications.
        self.assertIn(notification["id"], plan["erase_outbox_message_text_ids"])
        self.assertTrue(retention_manager.release_hold(
            owner_telegram_id=111, hold_id=hold_id, db_path=self.db, now=self.now
        ))

    def test_notification_specific_hold_preserves_sent_message_text(self):
        notification = self.make_sent_notification(
            "held-notification", "2026-10-01T00:00:00+00:00"
        )
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="trade_notification",
            scope_id=notification["id"], reason_code="investigation",
            db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(notification["id"], plan["erase_outbox_message_text_ids"])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["outbox_message_text_erased"], 0)
        with admin_database.connect(self.db) as conn:
            self.assertEqual(
                conn.execute("SELECT message_text FROM trade_notifications WHERE id=?", (notification["id"],)).fetchone()[0],
                "private rendered signal",
            )

    def test_test_apply_erases_old_sent_text_and_deletes_old_closed_trade(self):
        trade = self.close_old_trade("expired-trade")
        notification = self.make_sent_notification(
            "expired-message", "2026-10-01T00:00:00+00:00"
        )
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["outbox_message_text_erased"], 1)
        self.assertEqual(result["closed_trades_deleted"], 1)
        with admin_database.connect(self.db) as conn:
            self.assertEqual(
                conn.execute("SELECT message_text FROM trade_notifications WHERE id=?", (notification["id"],)).fetchone()[0],
                "",
            )
            self.assertIsNone(conn.execute("SELECT id FROM trades WHERE id=?", (trade["id"],)).fetchone())

    def test_outbox_metadata_is_kept_until_12_months_then_deleted(self):
        old = self.make_sent_notification("old-metadata", "2025-12-01T00:00:00+00:00")
        recent = self.make_sent_notification("recent-metadata", "2026-06-01T00:00:00+00:00")
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertIn(old["id"], plan["delete_outbox_metadata_ids"])
        self.assertNotIn(recent["id"], plan["delete_outbox_metadata_ids"])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["outbox_metadata_deleted"], 1)
        with admin_database.connect(self.db) as conn:
            self.assertIsNone(conn.execute(
                "SELECT id FROM trade_notifications WHERE id=?", (old["id"],)
            ).fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT id FROM trade_notifications WHERE id=?", (recent["id"],)
            ).fetchone())

    def test_old_trade_is_removed_only_after_its_expired_outbox_metadata(self):
        trade = self.close_old_trade("trade-with-old-outbox")
        notification = self.make_sent_notification(
            "old-trade-outbox", "2025-12-01T00:00:00+00:00"
        )
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "UPDATE trade_notifications SET trade_id=? WHERE id=?",
                (trade["id"], notification["id"]),
            )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertIn(notification["id"], plan["delete_outbox_metadata_ids"])
        self.assertIn(trade["id"], plan["delete_closed_trade_ids"])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["outbox_metadata_deleted"], 1)
        self.assertEqual(result["closed_trades_deleted"], 1)
        with admin_database.connect(self.db) as conn:
            self.assertIsNone(conn.execute(
                "SELECT id FROM trade_notifications WHERE id=?", (notification["id"],)
            ).fetchone())
            self.assertIsNone(conn.execute(
                "SELECT id FROM trades WHERE id=?", (trade["id"],)
            ).fetchone())

    def test_notification_hold_blocks_12_month_metadata_deletion(self):
        old = self.make_sent_notification("held-old-metadata", "2025-12-01T00:00:00+00:00")
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="trade_notification",
            scope_id=old["id"], reason_code="legal_request",
            db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(old["id"], plan["delete_outbox_metadata_ids"])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["outbox_metadata_deleted"], 0)
        with admin_database.connect(self.db) as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT id FROM trade_notifications WHERE id=?", (old["id"],)
            ).fetchone())

    def test_old_no_txid_rejected_payment_is_review_candidate_not_deleted(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id) VALUES(7001)")
            conn.execute(
                "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,"
                "status,submitted_at,resolved_at_utc) VALUES(7001,'monthly','50','rejected',?,?)",
                ("2026-05-01T00:00:00+00:00", "2026-05-01T00:00:00+00:00"),
            )
            request_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertIn(request_id, plan["no_txid_payment_request_review_ids"])
        self.assertIn("no payment request is deleted", plan["payment_request_review_only"])
        with admin_database.connect(self.db) as conn:
            self.assertIsNotNone(conn.execute(
                "SELECT id FROM payment_requests WHERE id=?", (request_id,)
            ).fetchone())

    def test_payment_review_requires_no_txid_no_hold_and_no_fk_references(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id) VALUES(7002),(7003)")
            conn.execute(
                "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,"
                "status,submitted_at,resolved_at_utc,txid) "
                "VALUES(7002,'monthly','50','rejected',?,?,?)",
                ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00", "a" * 64),
            )
            txid_request_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,"
                "status,submitted_at,resolved_at_utc) VALUES(7003,'monthly','50','expired',?,?)",
                ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
            )
            held_request_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="user", scope_id=7003,
            reason_code="legal_request", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(txid_request_id, plan["no_txid_payment_request_review_ids"])
        self.assertNotIn(held_request_id, plan["no_txid_payment_request_review_ids"])

    def test_legacy_hold_scope_table_migrates_without_losing_active_holds(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("DROP INDEX IF EXISTS idx_retention_active_hold")
            conn.execute("DROP TABLE IF EXISTS retention_holds")
            conn.execute("""CREATE TABLE retention_holds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_type TEXT NOT NULL CHECK(scope_type IN
                    ('global','trade','trade_notification','payment_request','user','admin_log')),
                scope_id TEXT,
                reason_code TEXT NOT NULL CHECK(reason_code IN
                    ('dispute','investigation','legal_request','regulatory_duty','fraud_review','owner_review')),
                created_by INTEGER NOT NULL, created_at_utc TEXT NOT NULL,
                released_by INTEGER, released_at_utc TEXT,
                CHECK ((scope_type='global' AND scope_id IS NULL) OR
                       (scope_type!='global' AND scope_id IS NOT NULL))
            )""")
            conn.execute(
                "INSERT INTO retention_holds(scope_type,scope_id,reason_code,created_by,created_at_utc) "
                "VALUES('user','7001','legal_request',111,'2026-01-01T00:00:00+00:00')"
            )
        new_hold = retention_manager.add_hold(
            owner_telegram_id=111, scope_type="subscription", scope_id=88,
            reason_code="investigation", db_path=self.db, now=self.now,
        )
        with admin_database.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT id,scope_type,scope_id FROM retention_holds ORDER BY id"
            ).fetchall()
        self.assertEqual([(r["scope_type"],r["scope_id"]) for r in rows],
                         [("user","7001"),("subscription","88")])
        self.assertEqual(rows[1]["id"], new_hold)

    def test_old_customer_profile_is_minimized_without_deleting_account(self):
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO users(telegram_id,username,first_name,last_name,created_at,updated_at) "
                "VALUES(7001,'old_handle','Old','Customer','2025-01-01T00:00:00+00:00',"
                "'2025-01-01T00:00:00+00:00')"
            )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertIn(7001, plan["minimize_customer_profile_ids"])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["customer_profiles_minimized"], 1)
        with admin_database.connect(self.db) as conn:
            row = conn.execute(
                "SELECT telegram_id,username,first_name,last_name FROM users WHERE telegram_id=7001"
            ).fetchone()
        self.assertEqual(row["telegram_id"],7001)
        self.assertIsNone(row["username"])
        self.assertIsNone(row["first_name"])
        self.assertIsNone(row["last_name"])

    def test_customer_profile_minimization_respects_service_payment_vip_and_holds(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id,username,created_at) VALUES"
                         "(7002,'active_sub','2025-01-01T00:00:00+00:00'),"
                         "(7003,'pending_pay','2025-01-01T00:00:00+00:00'),"
                         "(7004,'vip_user','2025-01-01T00:00:00+00:00'),"
                         "(7005,'held_user','2025-01-01T00:00:00+00:00')")
            conn.execute(
                "INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status) "
                "VALUES(7002,'monthly','2026-12-01T00:00:00+00:00','2027-01-01T00:00:00+00:00','active')"
            )
            conn.execute(
                "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,status) "
                "VALUES(7003,'monthly','50','needs_review')"
            )
            conn.execute(
                "INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status) "
                "VALUES(7004,'monthly','2025-01-01T00:00:00+00:00','2025-02-01T00:00:00+00:00','expired')"
            )
            conn.execute(
                "INSERT INTO vip_memberships(telegram_id,subscription_id,status) "
                "VALUES(7004,1,'joined')"
            )
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="user", scope_id=7005,
            reason_code="legal_request", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(7002, plan["minimize_customer_profile_ids"])
        self.assertNotIn(7003, plan["minimize_customer_profile_ids"])
        self.assertNotIn(7004, plan["minimize_customer_profile_ids"])
        self.assertNotIn(7005, plan["minimize_customer_profile_ids"])

    def test_expired_vip_invite_urls_clear_only_after_resolved_expiry_and_no_hold(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id) VALUES(7101),(7102)")
            conn.execute(
                "INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status) "
                "VALUES(7101,'monthly','2025-01-01T00:00:00+00:00','2025-02-01T00:00:00+00:00','expired'),"
                "(7102,'monthly','2025-01-01T00:00:00+00:00','2025-02-01T00:00:00+00:00','expired')"
            )
            conn.execute(
                "INSERT INTO vip_memberships(telegram_id,subscription_id,invite_link,"
                "invite_expires_at_utc,status) VALUES"
                "(7101,1,'https://t.me/+expired1','2026-12-01T00:00:00+00:00','joined'),"
                "(7102,2,'https://t.me/+held','2026-12-01T00:00:00+00:00','removed')"
            )
            conn.execute(
                "INSERT INTO vip_membership_actions(action_key,subscription_id,telegram_id,"
                "action_type,status,invite_link,invite_expires_at_utc,completed_at_utc) "
                "VALUES('vip:7101:done',1,7101,'create_invite','done',"
                "'https://t.me/+action','2026-12-01T00:00:00+00:00','2026-12-01T00:00:00+00:00'),"
                "('vip:7102:uncertain',2,7102,'create_invite','uncertain',"
                "'https://t.me/+uncertain','2026-12-01T00:00:00+00:00',NULL)"
            )
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="vip_membership", scope_id=7102,
            reason_code="investigation", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertIn(7101, plan["clear_expired_vip_membership_invite_ids"])
        self.assertNotIn(7102, plan["clear_expired_vip_membership_invite_ids"])
        self.assertEqual(plan["clear_expired_vip_action_invite_ids"], [1])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["expired_vip_invite_urls_cleared"], 2)
        with admin_database.connect(self.db) as conn:
            memberships = conn.execute(
                "SELECT telegram_id,invite_link FROM vip_memberships ORDER BY telegram_id"
            ).fetchall()
            actions = conn.execute(
                "SELECT status,invite_link FROM vip_membership_actions ORDER BY id"
            ).fetchall()
        self.assertIsNone(memberships[0]["invite_link"])
        self.assertEqual(memberships[1]["invite_link"],"https://t.me/+held")
        self.assertIsNone(actions[0]["invite_link"])
        self.assertEqual(actions[1]["status"],"uncertain")
        self.assertEqual(actions[1]["invite_link"],"https://t.me/+uncertain")

    def test_expired_discount_codes_are_deactivated_not_deleted_and_holds_apply(self):
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO discount_codes(code,discount_percent,ends_at_utc,is_active) "
                "VALUES('EXPIRED10',10,'2026-12-01T00:00:00+00:00',1),"
                "('HELD10',10,'2026-12-01T00:00:00+00:00',1)"
            )
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="discount_code", scope_id=2,
            reason_code="legal_request", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertEqual(plan["deactivate_discount_code_ids"], [1])
        result = retention_manager.apply_test_retention(
            db_path=self.db, environment="test",
            confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
        )
        self.assertEqual(result["discount_codes_deactivated"], 1)
        with admin_database.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT code,is_active FROM discount_codes ORDER BY id"
            ).fetchall()
        self.assertEqual([(r["code"],r["is_active"]) for r in rows],
                         [("EXPIRED10",0),("HELD10",1)])

    def test_production_path_and_missing_confirmation_are_blocked(self):
        with self.assertRaises(PermissionError):
            retention_manager.apply_test_retention(
                db_path="/data/gold_ai_admin.sqlite3", environment="test",
                confirmation=retention_manager.APPLY_CONFIRMATION, now=self.now,
            )
        with self.assertRaises(PermissionError):
            retention_manager.apply_test_retention(
                db_path=self.db, environment="test", confirmation="wrong", now=self.now,
            )

    def test_only_active_owner_can_create_hold(self):
        with self.assertRaises(PermissionError):
            retention_manager.add_hold(
                owner_telegram_id=999, scope_type="global", scope_id=None,
                reason_code="legal_request", db_path=self.db, now=self.now,
            )


    def test_referral_reward_hold_blocks_both_referrer_and_referred_profiles(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id,created_at) VALUES(7203,'2025-01-01T00:00:00+00:00'),(7204,'2025-01-01T00:00:00+00:00')")
            conn.execute(
                "INSERT INTO referrals(referrer_telegram_id,referred_telegram_id,status) "
                "VALUES(7203,7204,'rewarded')"
            )
            referral_id = conn.execute(
                "SELECT id FROM referrals WHERE referrer_telegram_id=7203"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO referral_rewards(referral_id,beneficiary_telegram_id,reward_code) "
                "VALUES(?,7203,'REWARD7203')", (referral_id,)
            )
            reward_id = conn.execute(
                "SELECT id FROM referral_rewards WHERE reward_code='REWARD7203'"
            ).fetchone()[0]
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="referral_reward", scope_id=reward_id,
            reason_code="dispute", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(7203, plan["minimize_customer_profile_ids"])
        self.assertNotIn(7204, plan["minimize_customer_profile_ids"])

    def test_linked_referral_code_hold_blocks_profile_minimization(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id,created_at) VALUES(7202,'2025-01-01T00:00:00+00:00')")
            conn.execute(
                "INSERT INTO referral_codes(referrer_telegram_id,code,is_active) VALUES(7202,'REF7202',1)"
            )
            code_id = conn.execute(
                "SELECT id FROM referral_codes WHERE referrer_telegram_id=7202"
            ).fetchone()[0]
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="referral_code", scope_id=code_id,
            reason_code="legal_request", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(7202, plan["minimize_customer_profile_ids"])

    def test_linked_subscription_and_vip_action_holds_block_profile_minimization(self):
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO users(telegram_id,created_at) VALUES(7201,'2025-01-01T00:00:00+00:00')")
            conn.execute(
                "INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status) "
                "VALUES(7201,'monthly','2025-01-01T00:00:00+00:00','2025-02-01T00:00:00+00:00','expired')"
            )
            subscription_id = conn.execute("SELECT id FROM subscriptions WHERE telegram_id=7201").fetchone()[0]
            conn.execute(
                "INSERT INTO vip_membership_actions(action_key,subscription_id,telegram_id,action_type,status) "
                "VALUES('vip:7201:done',? ,7201,'create_invite','done')", (subscription_id,)
            )
            action_id = conn.execute("SELECT id FROM vip_membership_actions WHERE telegram_id=7201").fetchone()[0]
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="subscription", scope_id=subscription_id,
            reason_code="dispute", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(7201, plan["minimize_customer_profile_ids"])
        retention_manager.release_hold(
            owner_telegram_id=111, hold_id=1, db_path=self.db, now=self.now,
        )
        retention_manager.add_hold(
            owner_telegram_id=111, scope_type="vip_membership_action", scope_id=action_id,
            reason_code="investigation", db_path=self.db, now=self.now,
        )
        plan = retention_manager.plan_retention(db_path=self.db, now=self.now)
        self.assertNotIn(7201, plan["minimize_customer_profile_ids"])


if __name__ == "__main__":
    unittest.main()
