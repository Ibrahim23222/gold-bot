import tempfile
import unittest
from pathlib import Path

import admin_database
import trade_outbox
import trade_ledger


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
                "SELECT action,details FROM admin_logs WHERE target_id=?", (str(row["id"]),)
            ).fetchone()
        self.assertEqual(audit["action"], "uncertain_notification_confirmed_sent")
        details=__import__("json").loads(audit["details"])
        self.assertTrue(details["telegram_message_id_recorded"])
        self.assertNotIn("telegram_message_id",details)


    def test_owner_reconciliation_of_entry_restores_publication_pointer(self):
        trade = trade_ledger.create_trade(
            signal_key="reconcile-entry-pointer", direction="BUY",
            entry_low=2000, entry_high=2002, reference_entry=2001,
            stop_loss=1991, tp1=2011, tp2=2016, tp3=2021,
            db_path=self.db,
        )
        row = trade_outbox.enqueue_notification(
            idempotency_key="reconcile-entry-pointer:vip", trade_id=trade["id"],
            channel_type="vip", notification_type="entry",
            message_text="entry message", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertTrue(trade_outbox.mark_uncertain(
            row["id"], claimed["claim_token"], "response lost", db_path=self.db
        ))
        self.add_admin(111)
        resolved = trade_outbox.resolve_uncertain_as_sent(
            111, row["id"], 9876, db_path=self.db
        )
        self.assertEqual(resolved["status"], "sent")
        self.assertEqual(resolved["telegram_message_id"], 9876)
        with admin_database.connect(self.db) as conn:
            publication = conn.execute(
                """SELECT entry_message_id,entry_published FROM trade_publications
                   WHERE trade_id=? AND channel_type='vip'""",
                (trade["id"],),
            ).fetchone()
        self.assertEqual((publication["entry_message_id"], publication["entry_published"]), (9876, 1))


    def test_owner_reconciliation_publication_conflict_rolls_back_acknowledgement(self):
        trade = trade_ledger.create_trade(
            signal_key="reconcile-entry-conflict", direction="BUY",
            entry_low=2000, entry_high=2002, reference_entry=2001,
            stop_loss=1991, tp1=2011, tp2=2016, tp3=2021,
            db_path=self.db,
        )
        trade_ledger.mark_published(
            trade_id=trade["id"], channel_type="vip",
            entry_message_id=111, db_path=self.db,
        )
        row = trade_outbox.enqueue_notification(
            idempotency_key="reconcile-entry-conflict:vip", trade_id=trade["id"],
            channel_type="vip", notification_type="entry",
            message_text="entry message", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertTrue(trade_outbox.mark_uncertain(
            row["id"], claimed["claim_token"], "response lost", db_path=self.db
        ))
        self.add_admin(111)
        with self.assertRaises(ValueError):
            trade_outbox.resolve_uncertain_as_sent(111, row["id"], 222, db_path=self.db)
        with admin_database.connect(self.db) as conn:
            notification = conn.execute(
                "SELECT status,telegram_message_id FROM trade_notifications WHERE id=?",
                (row["id"],),
            ).fetchone()
            publication = conn.execute(
                """SELECT entry_message_id,entry_published FROM trade_publications
                   WHERE trade_id=? AND channel_type='vip'""",
                (trade["id"],),
            ).fetchone()
        self.assertEqual((notification["status"], notification["telegram_message_id"]), ("uncertain", None))
        self.assertEqual((publication["entry_message_id"], publication["entry_published"]), (111, 1))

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
        self.assertEqual(updated["last_error"], "Owner authorized retry after manual inspection")
        with admin_database.connect(self.db) as conn:
            audit=conn.execute("SELECT details FROM admin_logs WHERE target_id=?",(str(row["id"]),)).fetchone()
        details=__import__("json").loads(audit["details"])
        self.assertTrue(details["reason_recorded"])
        self.assertNotIn("Manually checked VIP channel",audit["details"])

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


    def make_trade(self):
        return trade_ledger.create_trade(
            signal_key="atomic-publication-signal", direction="BUY",
            entry_low=2000, entry_high=2002, reference_entry=2001,
            stop_loss=1991, tp1=2011, tp2=2016, tp3=2021,
            opened_at_utc="2026-12-14T10:00:00Z", db_path=self.db,
        )

    def test_entry_ack_and_publication_pointer_commit_together(self):
        trade = self.make_trade()
        row = trade_outbox.enqueue_notification(
            idempotency_key="atomic-entry-vip", trade_id=trade["id"],
            channel_type="vip", notification_type="entry",
            message_text="exact entry", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertTrue(trade_outbox.mark_sent(
            row["id"], claimed["claim_token"], 4321, db_path=self.db
        ))
        with admin_database.connect(self.db) as conn:
            notification = conn.execute(
                "SELECT status,telegram_message_id FROM trade_notifications WHERE id=?",
                (row["id"],),
            ).fetchone()
            publication = conn.execute(
                "SELECT entry_published,entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type='vip'",
                (trade["id"],),
            ).fetchone()
        self.assertEqual((notification["status"], notification["telegram_message_id"]), ("sent", 4321))
        self.assertEqual((publication["entry_published"], publication["entry_message_id"]), (1, 4321))

    def test_publication_conflict_rolls_back_sent_acknowledgement(self):
        trade = self.make_trade()
        trade_ledger.mark_published(
            trade_id=trade["id"], channel_type="vip", entry_message_id=111,
            db_path=self.db,
        )
        row = trade_outbox.enqueue_notification(
            idempotency_key="conflicting-entry-vip", trade_id=trade["id"],
            channel_type="vip", notification_type="entry",
            message_text="exact entry", db_path=self.db,
        )
        claimed = trade_outbox.claim_notifications(db_path=self.db)[0]
        with self.assertRaises(ValueError):
            trade_outbox.mark_sent(row["id"], claimed["claim_token"], 222, db_path=self.db)
        with admin_database.connect(self.db) as conn:
            notification = conn.execute(
                "SELECT status,telegram_message_id FROM trade_notifications WHERE id=?",
                (row["id"],),
            ).fetchone()
            publication = conn.execute(
                "SELECT entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type='vip'",
                (trade["id"],),
            ).fetchone()
        self.assertEqual((notification["status"], notification["telegram_message_id"]), ("sending", None))
        self.assertEqual(publication["entry_message_id"], 111)


    def test_uncertain_notification_list_is_active_owner_only(self):
        row = self.make_uncertain("owner-list-uncertain")
        self.add_admin(222, role="support")
        with self.assertRaises(PermissionError):
            trade_outbox.list_uncertain_notifications(222, db_path=self.db)
        self.add_admin(111)
        listed = trade_outbox.list_uncertain_notifications(111, db_path=self.db)
        self.assertEqual([item["id"] for item in listed], [row["id"]])
        self.assertEqual(listed[0]["message_text"], "original entry")
        self.assertEqual(listed[0]["status"], "uncertain")

    def test_uncertain_notification_list_rejects_invalid_limits(self):
        self.add_admin(111)
        for limit in (0, 21, True):
            with self.assertRaises(ValueError):
                trade_outbox.list_uncertain_notifications(111, limit=limit, db_path=self.db)


    def test_stale_worker_cannot_ack_after_owner_authorizes_new_attempt(self):
        row = trade_outbox.enqueue_notification(
            idempotency_key="stale-worker-after-retry", channel_type="vip",
            notification_type="entry", message_text="original entry", db_path=self.db,
        )
        first_claim = trade_outbox.claim_notifications(db_path=self.db)[0]
        # The initial claim token is the worker that may return late.
        first_token = first_claim["claim_token"]
        self.assertTrue(trade_outbox.mark_uncertain(
            row["id"], first_token, "worker result ambiguous", db_path=self.db
        ))
        self.add_admin(111)
        trade_outbox.authorize_uncertain_retry(
            111, row["id"], "I_CONFIRMED_NOT_SENT",
            "Inspected the target channel; no message exists", db_path=self.db,
        )
        second_claim = trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertNotEqual(second_claim["claim_token"], first_token)

        # The old worker finally returns with a late acknowledgement. It must
        # not overwrite the new attempt or create a sent publication pointer.
        self.assertFalse(trade_outbox.mark_sent(
            row["id"], first_token, 7001, db_path=self.db
        ))
        still_sending = trade_outbox.get_notification(row["id"], db_path=self.db)
        self.assertEqual(still_sending["status"], "sending")
        self.assertIsNone(still_sending["telegram_message_id"])

        self.assertTrue(trade_outbox.mark_sent(
            row["id"], second_claim["claim_token"], 7002, db_path=self.db
        ))
        saved = trade_outbox.get_notification(row["id"], db_path=self.db)
        self.assertEqual(saved["status"], "sent")
        self.assertEqual(saved["telegram_message_id"], 7002)

    def test_two_workers_cannot_claim_the_same_notification(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        row = trade_outbox.enqueue_notification(
            idempotency_key="concurrent-claim-once", channel_type="vip",
            notification_type="entry", message_text="one exact entry",
            db_path=self.db,
        )
        barrier = Barrier(2)

        def claim_once():
            barrier.wait(timeout=5)
            return trade_outbox.claim_notifications(limit=1, db_path=self.db)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim_once(), range(2)))

        claimed = [item for batch in results for item in batch]
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["id"], row["id"])
        self.assertEqual(claimed[0]["status"], "sending")


    def test_trade_delivery_persistence_redacts_untrusted_error_text(self):
        trade_outbox.enqueue_notification(
            idempotency_key="privacy-check",channel_type="vip",
            notification_type="entry",message_text="test signal",db_path=self.db,
        )
        claimed=trade_outbox.claim_notifications(db_path=self.db)[0]
        sensitive="Authorization: Bearer TEST_SECRET echoed provider body"
        self.assertTrue(trade_outbox.mark_uncertain(
            claimed["id"],claimed["claim_token"],sensitive,db_path=self.db))
        row=trade_outbox.get_notification(claimed["id"],db_path=self.db)
        self.assertNotIn("TEST_SECRET",row["last_error"])
        self.assertNotIn("Authorization",row["last_error"])
        self.assertEqual(row["last_error"],
            "Telegram delivery failed; inspect protected operational logs")


    def test_dead_trade_delivery_persistence_redacts_untrusted_error_text(self):
        row=trade_outbox.enqueue_notification(
            idempotency_key="privacy-check-dead",channel_type="vip",
            notification_type="entry",message_text="test signal",db_path=self.db,
        )
        claimed=trade_outbox.claim_notifications(db_path=self.db)[0]
        sensitive="Authorization: Bearer DEAD_TEST_SECRET echoed response"
        self.assertTrue(trade_outbox.mark_dead(
            row["id"],claimed["claim_token"],sensitive,db_path=self.db))
        saved=trade_outbox.get_notification(row["id"],db_path=self.db)
        self.assertNotIn("DEAD_TEST_SECRET",saved["last_error"])
        self.assertNotIn("Authorization",saved["last_error"])
        self.assertEqual(saved["last_error"],
            "Telegram delivery failed; inspect protected operational logs")


if __name__ == "__main__":
    unittest.main()
