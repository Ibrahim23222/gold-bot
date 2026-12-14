import tempfile
import unittest
from pathlib import Path

import admin_database
import trade_outbox


class TradeOutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "outbox.sqlite3")
        admin_database.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_enqueue_is_idempotent(self):
        first = trade_outbox.enqueue_notification(
            idempotency_key="trade-1:tp1:vip", channel_type="vip",
            notification_type="tp1", message_text="TP1 reached", db_path=self.db,
        )
        second = trade_outbox.enqueue_notification(
            idempotency_key="trade-1:tp1:vip", channel_type="vip",
            notification_type="tp1", message_text="TP1 reached", db_path=self.db,
        )
        self.assertEqual(first["id"], second["id"])

    def test_idempotency_key_collision_with_changed_message_is_rejected(self):
        trade_outbox.enqueue_notification(
            idempotency_key="immutable-message",channel_type="vip",
            notification_type="tp1",message_text="TP1 reached",db_path=self.db,
        )
        with self.assertRaises(ValueError):
            trade_outbox.enqueue_notification(
                idempotency_key="immutable-message",channel_type="vip",
                notification_type="tp1",message_text="Different TP1 text",db_path=self.db,
            )

    def test_message_text_is_preserved_exactly(self):
        message="\n  GOLD AI ELITE\nTP1 reached  \n"
        row=trade_outbox.enqueue_notification(
            idempotency_key="exact-message",channel_type="vip",
            notification_type="tp1",message_text=message,db_path=self.db,
        )
        self.assertEqual(row["message_text"],message)

    def test_claim_and_acknowledge(self):
        row = trade_outbox.enqueue_notification(
            idempotency_key="trade-2:sl:public", channel_type="public",
            notification_type="stop_loss", message_text="SL reached", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["id"], row["id"])
        self.assertTrue(trade_outbox.mark_sent(row["id"], claimed[0]["claim_token"], 1234, db_path=self.db))
        self.assertEqual(trade_outbox.get_notification(row["id"], db_path=self.db)["status"], "sent")
        self.assertEqual(trade_outbox.claim_notifications(db_path=self.db), [])

    def test_expired_send_lease_becomes_uncertain_not_resent(self):
        row = trade_outbox.enqueue_notification(
            idempotency_key="trade-3:tp2:vip", channel_type="vip",
            notification_type="tp2", message_text="TP2 reached", db_path=self.db,
        )
        trade_outbox.claim_notifications(db_path=self.db, lease_seconds=10)
        with admin_database.connect(self.db) as conn:
            conn.execute("UPDATE trade_notifications SET lease_until_utc='2000-01-01T00:00:00+00:00' WHERE id=?", (row["id"],))
        self.assertEqual(trade_outbox.claim_notifications(db_path=self.db), [])
        self.assertEqual(trade_outbox.get_notification(row["id"], db_path=self.db)["status"], "uncertain")

    def test_stale_worker_cannot_acknowledge(self):
        row = trade_outbox.enqueue_notification(
            idempotency_key="trade-4:tp3:vip", channel_type="vip",
            notification_type="tp3", message_text="TP3 reached", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)
        self.assertFalse(trade_outbox.mark_sent(row["id"], "wrong-token", 99, db_path=self.db))
        self.assertTrue(trade_outbox.mark_uncertain(row["id"], claimed[0]["claim_token"], "network result unknown", db_path=self.db))


    def add_admin(self, telegram_id, role="owner", active=1):
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO admins(telegram_id,role,is_active) VALUES(?,?,?)",
                (telegram_id, role, active),
            )

    def make_uncertain(self, key="uncertain-owner"):
        row = trade_outbox.enqueue_notification(
            idempotency_key=key, channel_type="vip",
            notification_type="entry", message_text="original entry", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertTrue(trade_outbox.mark_uncertain(
            row["id"], claimed["claim_token"], "response lost", db_path=self.db
        ))
        return row

    def test_only_active_owner_can_resolve_uncertain_as_sent(self):
        row = self.make_uncertain()
        self.add_admin(222, role="support")
        with self.assertRaises(PermissionError):
            trade_outbox.resolve_uncertain_as_sent(222, row["id"], 777, db_path=self.db)
        self.add_admin(111)
        updated = trade_outbox.resolve_uncertain_as_sent(111, row["id"], 777, db_path=self.db)
        self.assertEqual(updated["status"], "sent")
        self.assertEqual(updated["telegram_message_id"], 777)
        with admin_database.connect(self.db) as conn:
            audit = conn.execute(
                "SELECT action FROM admin_logs WHERE target_id=?", (str(row["id"]),)
            ).fetchone()
        self.assertEqual(audit["action"], "uncertain_notification_confirmed_sent")

    def test_owner_must_explicitly_confirm_not_sent_before_retry(self):
        row = self.make_uncertain("uncertain-retry")
        self.add_admin(111)
        with self.assertRaises(PermissionError):
            trade_outbox.authorize_uncertain_retry(
                111, row["id"], "maybe", "checked channel", db_path=self.db
            )
        updated = trade_outbox.authorize_uncertain_retry(
            111, row["id"], "I_CONFIRMED_NOT_SENT", "Manually checked VIP channel",
            db_path=self.db,
        )
        self.assertEqual(updated["status"], "retryable")
        self.assertIn("Owner-authorized retry", updated["last_error"])

    def test_owner_cannot_reconcile_non_uncertain_notification(self):
        row = trade_outbox.enqueue_notification(
            idempotency_key="still-pending", channel_type="vip",
            notification_type="tp1", message_text="TP1", db_path=self.db,
        )
        self.add_admin(111)
        with self.assertRaises(ValueError):
            trade_outbox.resolve_uncertain_as_sent(111, row["id"], 888, db_path=self.db)
        with self.assertRaises(ValueError):
            trade_outbox.authorize_uncertain_retry(
                111, row["id"], "I_CONFIRMED_NOT_SENT", "not sent", db_path=self.db
            )


if __name__ == "__main__":
    unittest.main()
