import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import admin_database
import report_scheduler


class RetryAfter(Exception):
    pass


class FakeBot:
    def __init__(self):
        self.calls=[]
        self.failure=None
        self.accept_then_raise=False
    async def send_message(self,**kwargs):
        self.calls.append(kwargs)
        if self.accept_then_raise:
            raise RuntimeError("response lost after acceptance")
        if self.failure:
            raise self.failure
        return type("Message",(),{"message_id":9001})()


class ReportSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=str(Path(self.tmp.name)/"reports.sqlite3")
        admin_database.init_db(self.db)
        self.now=datetime(2026,11,1,0,30,tzinfo=report_scheduler.SAUDI)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schedule_completed_reports_is_idempotent(self):
        first=report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        second=report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        self.assertEqual(first,6)
        self.assertEqual(second,0)
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM performance_reports").fetchone()[0],6)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM performance_report_deliveries").fetchone()[0],6)


    def test_schedule_waits_for_defined_saudi_times(self):
        before_daily=datetime(2026,11,2,0,5,tzinfo=report_scheduler.SAUDI)
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=before_daily,db_path=self.db),0)
        daily_due=datetime(2026,11,2,0,10,tzinfo=report_scheduler.SAUDI)
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=daily_due,db_path=self.db),2)

    def test_report_delivery_success_acknowledges_both_rows_atomically(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        bot=FakeBot()
        result=asyncio.run(report_scheduler.deliver_next_report(bot,now=self.now,db_path=self.db))
        self.assertEqual(result["outcome"],"sent")
        with admin_database.connect(self.db) as conn:
            delivery=conn.execute("SELECT status,telegram_message_id FROM performance_report_deliveries").fetchone()
            report=conn.execute("SELECT sent_at_utc,telegram_message_id FROM performance_reports WHERE id=(SELECT report_id FROM performance_report_deliveries LIMIT 1)").fetchone()
        self.assertEqual(delivery["status"],"sent")
        self.assertEqual(delivery["telegram_message_id"],9001)
        self.assertEqual(report["telegram_message_id"],9001)
        self.assertIsNotNone(report["sent_at_utc"])

    def test_ambiguous_telegram_acceptance_is_quarantined(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        bot=FakeBot()
        bot.accept_then_raise=True
        result=asyncio.run(report_scheduler.deliver_next_report(bot,now=self.now,db_path=self.db))
        self.assertEqual(result["outcome"],"uncertain")
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT status FROM performance_report_deliveries ORDER BY id LIMIT 1").fetchone()
        self.assertEqual(row["status"],"uncertain")
        self.assertEqual(len(bot.calls),1)
        next_delivery=report_scheduler.claim_next_delivery(now=self.now,db_path=self.db)
        self.assertIsNotNone(next_delivery)
        self.assertNotEqual(next_delivery["id"],result["delivery_id"])

    def test_expired_worker_lease_becomes_uncertain_not_retryable(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        claimed=report_scheduler.claim_next_delivery(now=self.now,db_path=self.db)
        self.assertIsNotNone(claimed)
        later=self.now+timedelta(seconds=91)
        next_delivery=report_scheduler.claim_next_delivery(now=later,db_path=self.db)
        self.assertIsNotNone(next_delivery)
        self.assertNotEqual(next_delivery["id"],claimed["id"])
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT status FROM performance_report_deliveries WHERE id=?",(claimed["id"],)).fetchone()
        self.assertEqual(row["status"],"uncertain")

    def test_explicit_rate_limit_is_retryable(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        bot=FakeBot()
        bot.failure=RetryAfter("slow down")
        result=asyncio.run(report_scheduler.deliver_next_report(bot,now=self.now,db_path=self.db))
        self.assertEqual(result["outcome"],"retryable")
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT status,attempts FROM performance_report_deliveries ORDER BY id LIMIT 1").fetchone()
        self.assertEqual(row["status"],"retryable")
        self.assertEqual(row["attempts"],1)


if __name__=="__main__":
    unittest.main(verbosity=2)
