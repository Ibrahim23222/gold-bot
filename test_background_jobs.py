import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import admin_database
import trade_outbox
import background_jobs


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
