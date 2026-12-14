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


if __name__ == "__main__":
    unittest.main()
