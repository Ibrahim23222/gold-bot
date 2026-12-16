import asyncio
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from types import SimpleNamespace

import admin_database
import trade_outbox
import trade_ledger
import trade_runtime
import background_jobs
import trade_runtime


class Forbidden(Exception):
    pass


class FakeBot:
    def __init__(self, error=None):
        self.calls=[]
        self.error=error
    async def send_message(self,**kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error("test delivery failure")
        return SimpleNamespace(message_id=9876)


class BackgroundJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=str(Path(self.tmp.name)/"jobs.sqlite3")
        admin_database.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def enqueue(self,key="job-1",reply=None):
        return trade_outbox.enqueue_notification(
            idempotency_key=key,channel_type="vip",notification_type="tp1",
            message_text="TP1 reached",reply_to_message_id=reply,db_path=self.db)

    def test_delivery_marks_sent_and_preserves_reply_target(self):
        row=self.enqueue(reply=123)
        bot=FakeBot()
        result=asyncio.run(background_jobs.deliver_trade_notifications(bot,db_path=self.db))
        self.assertEqual(result["sent"],1)
        self.assertEqual(bot.calls[0]["reply_parameters"],{"message_id":123})
        self.assertEqual(trade_outbox.get_notification(row["id"],db_path=self.db)["status"],"sent")


    def test_successful_entry_delivery_persists_message_id_for_replies(self):
        trade=trade_ledger.create_trade(signal_key="entry-pub",direction="BUY",
            entry_low=2000,entry_high=2002,reference_entry=2001,
            stop_loss=1991,tp1=2011,tp2=2016,tp3=2021,
            opened_at_utc="2026-12-14T10:00:00+00:00",db_path=self.db)
        trade_outbox.enqueue_notification(idempotency_key="entry-pub:vip",trade_id=trade["id"],
            channel_type="vip",notification_type="entry",message_text="signal",db_path=self.db)
        result=asyncio.run(background_jobs.deliver_trade_notifications(FakeBot(),db_path=self.db))
        self.assertEqual(result["sent"],1)
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT entry_published,entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type='vip'",(trade["id"],)).fetchone()
        self.assertEqual(row["entry_published"],1)
        self.assertEqual(row["entry_message_id"],9876)


    def test_reconciliation_recovers_publication_after_sent_marker(self):
        trade=trade_ledger.create_trade(signal_key="entry-sync",direction="BUY",
            entry_low=2000,entry_high=2002,reference_entry=2001,
            stop_loss=1991,tp1=2011,tp2=2016,tp3=2021,
            opened_at_utc="2026-12-14T10:00:00+00:00",db_path=self.db)
        row=trade_outbox.enqueue_notification(idempotency_key="entry-sync:vip",trade_id=trade["id"],
            channel_type="vip",notification_type="entry",message_text="signal",db_path=self.db)
        claimed=trade_outbox.claim_notifications(db_path=self.db)[0]
        self.assertTrue(trade_outbox.mark_sent(row["id"],claimed["claim_token"],6543,db_path=self.db))
        self.assertEqual(background_jobs.sync_entry_publications(db_path=self.db),1)
        with admin_database.connect(self.db) as conn:
            pub=conn.execute("SELECT entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type='vip'",(trade["id"],)).fetchone()
        self.assertEqual(pub["entry_message_id"],6543)


    def test_full_maintenance_cycle_runs_without_pending_work(self):
        bot=FakeBot()
        result=asyncio.run(background_jobs.run_maintenance_cycle(bot,db_path=self.db,limit=10,report_now=datetime(2026,8,1,1,30,tzinfo=ZoneInfo('Asia/Riyadh'))))
        self.assertEqual(result["expired_subscriptions"],0)
        self.assertEqual(result["expired_payment_requests"],0)
        self.assertEqual(result["membership_actions"]["errors"],0)
        self.assertEqual(result["trade_notifications"]["sent"],0)
        self.assertEqual(result["performance_reports"]["scheduled"],9)
        self.assertEqual(result["performance_reports"]["deliveries"]["sent"],9)
        self.assertEqual(len(bot.calls),9)
        self.assertEqual(result["synced_entry_publications"],0)

    def test_permanent_telegram_error_is_dead(self):
        row=self.enqueue()
        bot=FakeBot(Forbidden)
        result=asyncio.run(background_jobs.deliver_trade_notifications(bot,db_path=self.db))
        self.assertEqual(result["dead"],1)
        self.assertEqual(trade_outbox.get_notification(row["id"],db_path=self.db)["status"],"dead")

    def test_ambiguous_transport_failure_is_not_retried(self):
        row=self.enqueue()
        bot=FakeBot(TimeoutError)
        result=asyncio.run(background_jobs.deliver_trade_notifications(bot,db_path=self.db))
        self.assertEqual(result["uncertain"],1)
        saved=trade_outbox.get_notification(row["id"],db_path=self.db)
        self.assertEqual(saved["status"],"uncertain")
        self.assertIn("TimeoutError",saved["last_error"])
        self.assertNotIn("test delivery failure",saved["last_error"])
        self.assertEqual(trade_outbox.claim_notifications(db_path=self.db),[])



    def test_read_only_integrity_report_flags_missing_results_and_uncertain_sends(self):
        record = trade_runtime.create_signal_record(
            {"signal":"BUY","entry":2001,"entry_zone":[2000,2002],
             "stop_loss":1991,"take_profit":[2011,2016,2021]},
            "2026-12-14T10:00:00Z", "original entry", public_allowed=False,
            db_path=self.db,
        )
        trade_id = record["trade"]["id"]
        trade_ledger.close_trade(
            trade_id=trade_id, outcome="TP1_BE", points=10,
            close_price=2001, close_reason="TP1_BE_PROTECTED",
            db_path=self.db,
        )
        trade_outbox.enqueue_notification(
            idempotency_key="final-vip-pending", trade_id=trade_id,
            channel_type="vip", notification_type="final_result",
            message_text="original final template", db_path=self.db,
        )
        uncertain = self.enqueue("manual-check")
        claimed = next(
            row for row in trade_outbox.claim_notifications(db_path=self.db)
            if row["id"] == uncertain["id"]
        )
        self.assertTrue(trade_outbox.mark_uncertain(
            uncertain["id"], claimed["claim_token"], "response lost", db_path=self.db
        ))
        with admin_database.connect(self.db) as conn:
            before = conn.execute("SELECT COUNT(*) FROM trade_notifications").fetchone()[0]
        report = background_jobs.inspect_trade_delivery_integrity(db_path=self.db)
        self.assertTrue(report["read_only"])
        self.assertFalse(report["automatic_resend_performed"])
        self.assertFalse(report["automatic_repair_performed"])
        kinds = [item["type"] for item in report["anomalies"]]
        self.assertIn("missing_final_result_notification", kinds)
        self.assertIn("final_result_not_confirmed_sent", kinds)
        self.assertIn("uncertain_telegram_delivery", kinds)
        with admin_database.connect(self.db) as conn:
            after = conn.execute("SELECT COUNT(*) FROM trade_notifications").fetchone()[0]
        self.assertEqual(before, after)

    def test_maintenance_cancelled_trade_does_not_require_final_result_messages(self):
        record = trade_runtime.create_signal_record(
            {"signal":"BUY","entry":2001,"entry_zone":[2000,2002],
             "stop_loss":1991,"take_profit":[2011,2016,2021]},
            "2026-12-14T10:00:00Z", "original entry", public_allowed=False,
            db_path=self.db,
        )
        trade_id = record["trade"]["id"]
        trade_ledger.close_trade(
            trade_id=trade_id, outcome="CANCELLED_MAINTENANCE", points=0,
            close_price=2001, close_reason="MAINTENANCE_CANCELLED",
            db_path=self.db,
        )

        report = background_jobs.inspect_trade_delivery_integrity(db_path=self.db)

        self.assertTrue(report["healthy"])
        self.assertEqual(report["counts"]["open_trades"], 0)
        self.assertEqual(report["counts"]["closed_trades"], 1)
        self.assertFalse(any(
            item.get("trade_id") == trade_id
            and item["type"] in {
                "missing_final_result_notification",
                "final_result_not_confirmed_sent",
            }
            for item in report["anomalies"]
        ))

    def test_integrity_report_is_healthy_for_open_trade_with_creation_event(self):
        trade_runtime.create_signal_record(
            {"signal":"BUY","entry":2001,"entry_zone":[2000,2002],
             "stop_loss":1991,"take_profit":[2011,2016,2021]},
            "2026-12-14T10:00:00Z", "original entry", public_allowed=True,
            db_path=self.db,
        )
        report = background_jobs.inspect_trade_delivery_integrity(db_path=self.db)
        self.assertTrue(report["healthy"])
        self.assertEqual(report["counts"]["open_trades"], 1)


    def test_maintenance_cycle_delivers_both_entry_channels_once_and_reports_healthy(self):
        signal = {
            "signal": "BUY", "entry": 2001, "entry_zone": [2000, 2002],
            "stop_loss": 1991, "take_profit": [2011, 2016, 2021],
        }
        created = trade_runtime.create_signal_record(
            signal, "2026-12-14T10:00:00Z",
            "EXACT ENTRY TEMPLATE", public_allowed=True, db_path=self.db,
        )
        trade_id = created["trade"]["id"]
        bot = FakeBot()
        fixed_now = datetime(2026, 12, 14, 0, 5, tzinfo=ZoneInfo("Asia/Riyadh"))

        first = asyncio.run(background_jobs.run_maintenance_cycle(
            bot, db_path=self.db, limit=10, report_now=fixed_now
        ))
        self.assertEqual(first["trade_notifications"]["sent"], 2)
        self.assertEqual(first["trade_notifications"]["uncertain"], 0)
        self.assertEqual(first["synced_entry_publications"], 2)
        self.assertTrue(first["trade_delivery_integrity"]["healthy"])
        self.assertEqual(first["trade_delivery_integrity"]["counts"]["open_trades"], 1)
        self.assertEqual(len(bot.calls), 2)
        self.assertEqual({call["text"] for call in bot.calls}, {"EXACT ENTRY TEMPLATE"})

        # Re-running the orchestrator must not send either entry again.
        second = asyncio.run(background_jobs.run_maintenance_cycle(
            bot, db_path=self.db, limit=10, report_now=fixed_now
        ))
        self.assertEqual(second["trade_notifications"]["sent"], 0)
        self.assertEqual(len(bot.calls), 2)
        with admin_database.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT channel_type,status,telegram_message_id FROM trade_notifications "
                "WHERE trade_id=? AND notification_type='entry' ORDER BY channel_type",
                (trade_id,),
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["status"] == "sent" for row in rows))
        self.assertTrue(all(row["telegram_message_id"] == 9876 for row in rows))


if __name__=="__main__":
    unittest.main()
