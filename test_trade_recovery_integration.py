"""Process-restart integration tests for the isolated trade ledger/outbox.

These tests use a fake Telegram transport. They do not import bot.py, contact
Telegram, or touch FadeHost.
"""
import tempfile
import unittest
from pathlib import Path

import admin_database
import trade_outbox
import trade_runtime


class FakeTelegram:
    def __init__(self):
        self.next_message_id = 500
        self.accepted = []

    def send_message(self, notification):
        self.next_message_id += 1
        message_id = self.next_message_id
        self.accepted.append({
            "notification_id": notification["id"],
            "channel_type": notification["channel_type"],
            "text": notification["message_text"],
            "reply_to_message_id": notification["reply_to_message_id"],
            "message_id": message_id,
        })
        return message_id


class TradeRecoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "recovery.sqlite3")
        admin_database.init_db(self.db)
        self.telegram = FakeTelegram()

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def signal_result():
        return {
            "signal": "BUY", "entry": 2001, "entry_zone": [2000, 2002],
            "stop_loss": 1991, "take_profit": [2011, 2016, 2021],
        }

    def deliver_claimed(self, claimed):
        for item in claimed:
            message_id = self.telegram.send_message(item)
            self.assertTrue(trade_outbox.mark_sent(
                item["id"], item["claim_token"], message_id, db_path=self.db
            ))

    def test_entry_tp1_and_final_result_survive_process_restart(self):
        created = trade_runtime.create_signal_record(
            self.signal_result(), "2026-12-14T10:00:00Z",
            "EXACT ORIGINAL ENTRY TEMPLATE", public_allowed=True, db_path=self.db,
        )
        trade_id = created["trade"]["id"]

        first_claim = trade_outbox.claim_notifications(limit=1, db_path=self.db)
        self.assertEqual([x["channel_type"] for x in first_claim], ["vip"])
        self.deliver_claimed(first_claim)

        # New worker/process: the public entry is still durable and claimable.
        restarted_claim = trade_outbox.claim_notifications(limit=10, db_path=self.db)
        self.assertEqual([x["channel_type"] for x in restarted_claim], ["public"])
        self.deliver_claimed(restarted_claim)

        with admin_database.connect(self.db) as conn:
            pointers = {
                row["channel_type"]: row["entry_message_id"]
                for row in conn.execute(
                    "SELECT channel_type,entry_message_id FROM trade_publications WHERE trade_id=?",
                    (trade_id,),
                ).fetchall()
            }
        self.assertEqual(set(pointers), {"vip", "public"})

        tp1_rows = trade_runtime.enqueue_trade_update(
            trade_id=trade_id, event_key=f"trade:{trade_id}:tp1",
            event_type="tp1_reached", message_text="EXACT ORIGINAL TP1 TEMPLATE",
            price=2011, points=10, db_path=self.db,
        )
        self.assertEqual(
            {row["channel_type"]: row["reply_to_message_id"] for row in tp1_rows},
            pointers,
        )
        self.deliver_claimed(trade_outbox.claim_notifications(limit=10, db_path=self.db))

        final = trade_runtime.finalize_trade(
            trade_id=trade_id, outcome="TP1_BE", points=10, close_price=2001,
            close_reason="TP1 then protection", message_text="EXACT ORIGINAL FINAL TEMPLATE",
            db_path=self.db,
        )
        self.assertEqual(final["trade"]["status"], "closed")
        self.deliver_claimed(trade_outbox.claim_notifications(limit=10, db_path=self.db))

        with admin_database.connect(self.db) as conn:
            trade = conn.execute(
                "SELECT status,final_outcome,points FROM trades WHERE id=?", (trade_id,)
            ).fetchone()
            events = conn.execute(
                "SELECT COUNT(*) FROM trade_events WHERE trade_id=?", (trade_id,)
            ).fetchone()[0]
            notifications = conn.execute(
                "SELECT status,COUNT(*) AS n FROM trade_notifications GROUP BY status"
            ).fetchall()
        self.assertEqual(
            (trade["status"], trade["final_outcome"], trade["points"]),
            ("closed", "TP1_BE", 10),
        )
        self.assertGreaterEqual(events, 3)
        self.assertEqual(sum(row["n"] for row in notifications), 6)
        self.assertTrue(all(row["status"] == "sent" for row in notifications))

    def test_telegram_accepted_but_response_lost_requires_owner_reconciliation(self):
        created = trade_runtime.create_signal_record(
            self.signal_result(), "2026-12-14T11:00:00Z",
            "EXACT ENTRY TEMPLATE", public_allowed=False, db_path=self.db,
        )
        trade_id = created["trade"]["id"]
        claimed = trade_outbox.claim_notifications(limit=1, db_path=self.db)
        item = claimed[0]

        # Telegram accepted the message, but the client response was lost.
        actual_message_id = self.telegram.send_message(item)
        self.assertTrue(trade_outbox.mark_uncertain(
            item["id"], item["claim_token"], "Telegram response lost after acceptance",
            db_path=self.db,
        ))
        self.assertEqual(trade_outbox.claim_notifications(limit=10, db_path=self.db), [])
        self.assertEqual(
            trade_outbox.get_notification(item["id"], db_path=self.db)["status"],
            "uncertain",
        )

        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO admins(telegram_id,role,is_active) VALUES(9001,'owner',1)"
            )
        reconciled = trade_outbox.resolve_uncertain_as_sent(
            9001, item["id"], actual_message_id, db_path=self.db,
        )
        self.assertEqual(reconciled["status"], "sent")

        with admin_database.connect(self.db) as conn:
            pointer = conn.execute(
                "SELECT entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type='vip'",
                (trade_id,),
            ).fetchone()
        self.assertEqual(pointer["entry_message_id"], actual_message_id)

        updates = trade_runtime.enqueue_trade_update(
            trade_id=trade_id, event_key=f"trade:{trade_id}:recovered-tp1",
            event_type="tp1_reached", message_text="EXACT TP1 TEMPLATE",
            price=2011, points=10, db_path=self.db,
        )
        vip = next(row for row in updates if row["channel_type"] == "vip")
        public = next(row for row in updates if row["channel_type"] == "public")
        self.assertEqual(vip["reply_to_message_id"], actual_message_id)
        self.assertIsNone(public["reply_to_message_id"])

        # VIP-only entry signals must still publish their final result to
        # public, even though public has no entry message to reply to.
        final = trade_runtime.finalize_trade(
            trade_id=trade_id, outcome="TP1_BE", points=10, close_price=2001,
            close_reason="TP1 then protection", message_text="EXACT FINAL TEMPLATE",
            db_path=self.db,
        )
        self.assertEqual(final["trade"]["status"], "closed")
        with admin_database.connect(self.db) as conn:
            final_rows = conn.execute(
                "SELECT channel_type,reply_to_message_id FROM trade_notifications "
                "WHERE trade_id=? AND notification_type='final_result'",
                (trade_id,),
            ).fetchall()
        final_replies = {row["channel_type"]: row["reply_to_message_id"] for row in final_rows}
        self.assertEqual(final_replies, {"vip": actual_message_id, "public": None})


    def test_tp1_update_survives_restart_after_telegram_acceptance_without_duplicate(self):
        created = trade_runtime.create_signal_record(
            self.signal_result(), "2026-12-14T12:00:00Z",
            "EXACT ENTRY TEMPLATE", public_allowed=False, db_path=self.db,
        )
        trade_id = created["trade"]["id"]
        self.deliver_claimed(trade_outbox.claim_notifications(limit=1, db_path=self.db))

        update = trade_runtime.enqueue_trade_update(
            trade_id=trade_id, event_key=f"trade:{trade_id}:tp1-restart",
            event_type="tp1_reached", message_text="EXACT TP1 TEMPLATE",
            price=2011, points=10, db_path=self.db,
        )
        notification_id = update[0]["id"]
        claimed = trade_outbox.claim_notifications(limit=10, db_path=self.db)
        self.assertEqual(len(claimed), 2)
        notification_ids = {item["id"] for item in claimed}
        self.assertIn(notification_id, notification_ids)

        # Both channel sends were accepted remotely; the process died before
        # persisting acknowledgements, leaving both durable leases in "sending".
        for item in claimed:
            self.telegram.send_message(item)
        with admin_database.connect(self.db) as conn:
            for item_id in notification_ids:
                conn.execute(
                    "UPDATE trade_notifications SET lease_until_utc=? WHERE id=?",
                    ("2000-01-01T00:00:00+00:00", item_id),
                )

        # A restarted worker converts expired in-flight rows to uncertain;
        # it must not claim or send either row again.
        self.assertEqual(trade_outbox.claim_notifications(limit=10, db_path=self.db), [])
        repeated = trade_runtime.enqueue_trade_update(
            trade_id=trade_id, event_key=f"trade:{trade_id}:tp1-restart",
            event_type="tp1_reached", message_text="EXACT TP1 TEMPLATE",
            price=2011, points=10, db_path=self.db,
        )
        self.assertEqual({row["id"] for row in repeated}, notification_ids)
        self.assertTrue(all(
            trade_outbox.get_notification(item_id, db_path=self.db)["status"] == "uncertain"
            for item_id in notification_ids
        ))
        with admin_database.connect(self.db) as conn:
            event_count = conn.execute(
                "SELECT COUNT(*) FROM trade_events WHERE event_key=?",
                (f"trade:{trade_id}:tp1-restart",),
            ).fetchone()[0]
        self.assertEqual(event_count, 1)
        for item_id in notification_ids:
            self.assertEqual(
                len([x for x in self.telegram.accepted if x["notification_id"] == item_id]),
                1,
            )

    def test_final_close_is_durable_when_result_send_is_ambiguous_after_restart(self):
        created = trade_runtime.create_signal_record(
            self.signal_result(), "2026-12-14T13:00:00Z",
            "EXACT ENTRY TEMPLATE", public_allowed=False, db_path=self.db,
        )
        trade_id = created["trade"]["id"]
        self.deliver_claimed(trade_outbox.claim_notifications(limit=1, db_path=self.db))

        args = dict(
            trade_id=trade_id, outcome="TP1_BE", points=10, close_price=2001,
            close_reason="TP1 then protection", message_text="EXACT FINAL TEMPLATE",
            db_path=self.db,
        )
        final = trade_runtime.finalize_trade(**args)
        self.assertEqual(final["trade"]["status"], "closed")
        claimed = trade_outbox.claim_notifications(limit=10, db_path=self.db)
        self.assertEqual(len(claimed), 2)
        self.assertTrue(all(item["notification_type"] == "final_result" for item in claimed))
        notification_ids = {item["id"] for item in claimed}

        # Both channel sends were accepted remotely but the process died
        # before either Telegram message ID could be persisted.
        for item in claimed:
            self.telegram.send_message(item)
        with admin_database.connect(self.db) as conn:
            for item_id in notification_ids:
                conn.execute(
                    "UPDATE trade_notifications SET lease_until_utc=? WHERE id=?",
                    ("2000-01-01T00:00:00+00:00", item_id),
                )

        # Re-entering finalization after restart is idempotent and never
        # re-queues a second final message or changes the saved outcome.
        replay = trade_runtime.finalize_trade(**args)
        self.assertEqual(replay["trade"]["status"], "closed")
        self.assertEqual(replay["trade"]["final_outcome"], "TP1_BE")
        self.assertEqual(trade_outbox.claim_notifications(limit=10, db_path=self.db), [])
        with admin_database.connect(self.db) as conn:
            final_events = conn.execute(
                "SELECT COUNT(*) FROM trade_events WHERE trade_id=? AND event_type='trade_closed'",
                (trade_id,),
            ).fetchone()[0]
            final_rows = conn.execute(
                "SELECT id,status FROM trade_notifications WHERE trade_id=? AND notification_type='final_result'",
                (trade_id,),
            ).fetchall()
        self.assertEqual(final_events, 2)
        self.assertEqual(len(final_rows), 2)
        self.assertEqual({row["id"] for row in final_rows}, notification_ids)
        self.assertTrue(all(row["status"] == "uncertain" for row in final_rows))
        for notification_id in notification_ids:
            self.assertEqual(
                len([x for x in self.telegram.accepted if x["notification_id"] == notification_id]),
                1,
            )


    def test_worker_crash_before_send_requires_owner_authorized_retry(self):
        created = trade_runtime.create_signal_record(
            self.signal_result(), "2026-12-14T14:00:00Z",
            "EXACT ENTRY TEMPLATE", public_allowed=False, db_path=self.db,
        )
        trade_id = created["trade"]["id"]
        claimed = trade_outbox.claim_notifications(limit=1, db_path=self.db)
        item = claimed[0]

        # The worker dies after claiming but before calling Telegram.
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "UPDATE trade_notifications SET lease_until_utc=? WHERE id=?",
                ("2000-01-01T00:00:00+00:00", item["id"]),
            )
        self.assertEqual(trade_outbox.claim_notifications(limit=10, db_path=self.db), [])
        uncertain = trade_outbox.get_notification(item["id"], db_path=self.db)
        self.assertEqual(uncertain["status"], "uncertain")
        self.assertEqual(self.telegram.accepted, [])

        # Only an active owner who confirms the message is absent may release it.
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO admins(telegram_id,role,is_active) VALUES(9002,'owner',1)"
            )
        with self.assertRaises(PermissionError):
            trade_outbox.authorize_uncertain_retry(
                9002, item["id"], "NOT_CONFIRMED",
                "I did not inspect the channel", db_path=self.db,
            )
        authorized = trade_outbox.authorize_uncertain_retry(
            9002, item["id"], "I_CONFIRMED_NOT_SENT",
            "Inspected the private test channel; no message exists",
            db_path=self.db,
        )
        self.assertEqual(authorized["status"], "retryable")

        retry = trade_outbox.claim_notifications(limit=1, db_path=self.db)
        self.assertEqual([row["id"] for row in retry], [item["id"]])
        message_id = self.telegram.send_message(retry[0])
        self.assertTrue(trade_outbox.mark_sent(
            item["id"], retry[0]["claim_token"], message_id, db_path=self.db
        ))
        saved = trade_outbox.get_notification(item["id"], db_path=self.db)
        self.assertEqual(saved["status"], "sent")
        self.assertEqual(saved["telegram_message_id"], message_id)
        self.assertEqual(len(self.telegram.accepted), 1)
        with admin_database.connect(self.db) as conn:
            pointer = conn.execute(
                "SELECT entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type='vip'",
                (trade_id,),
            ).fetchone()
        self.assertEqual(pointer["entry_message_id"], message_id)


if __name__ == "__main__":
    unittest.main()
