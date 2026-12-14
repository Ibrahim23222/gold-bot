import asyncio
import tempfile
import unittest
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
        result=asyncio.run(background_jobs.run_maintenance_cycle(FakeBot(),db_path=self.db,limit=5))
        self.assertEqual(result["expired_subscriptions"],0)
        self.assertEqual(result["expired_payment_requests"],0)
        self.assertEqual(result["membership_actions"]["errors"],0)
        self.assertEqual(result["trade_notifications"]["sent"],0)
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
        self.assertEqual(trade_outbox.get_notification(row["id"],db_path=self.db)["status"],"uncertain")
        self.assertEqual(trade_outbox.claim_notifications(db_path=self.db),[])


if __name__=="__main__":
    unittest.main()
