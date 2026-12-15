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
        with admin_database.connect(self.db) as conn:
            conn.execute("INSERT INTO admins(telegram_id,role,is_active) VALUES(9001,'owner',1)")
        self.now=datetime(2026,8,1,1,30,tzinfo=report_scheduler.SAUDI)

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
        before_daily=datetime(2026,11,2,0,59,tzinfo=report_scheduler.SAUDI)
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=before_daily,db_path=self.db),0)
        daily_due=datetime(2026,11,2,1,0,tzinfo=report_scheduler.SAUDI)
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=daily_due,db_path=self.db),2)

    def test_weekly_report_is_scheduled_saturday_at_0130_for_completed_sunday_friday_week(self):
        before=datetime(2026,11,7,1,29,tzinfo=report_scheduler.SAUDI)
        # The daily report is already due at 01:00; weekly is not due yet.
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=before,db_path=self.db),2)
        due=datetime(2026,11,7,1,30,tzinfo=report_scheduler.SAUDI)
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=due,db_path=self.db),2)
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT period_start_utc,period_end_utc FROM performance_reports WHERE period_type='weekly' LIMIT 1").fetchone()
        start=datetime.fromisoformat(row["period_start_utc"]).astimezone(report_scheduler.SAUDI)
        end=datetime.fromisoformat(row["period_end_utc"]).astimezone(report_scheduler.SAUDI)
        self.assertEqual(start.date().isoformat(),"2026-11-01")
        self.assertEqual(end.date().isoformat(),"2026-11-07")

    def test_monthly_report_waits_until_first_day_at_0130(self):
        before=datetime(2026,11,1,1,29,tzinfo=report_scheduler.SAUDI)
        # The daily report is already due at 01:00; monthly is not due yet.
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=before,db_path=self.db),2)
        due=datetime(2026,11,1,1,30,tzinfo=report_scheduler.SAUDI)
        self.assertEqual(report_scheduler.schedule_completed_reports(
            now=due,db_path=self.db),2)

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
            row=conn.execute("SELECT status,last_error FROM performance_report_deliveries ORDER BY id LIMIT 1").fetchone()
        self.assertEqual(row["status"],"uncertain")
        self.assertIn("RuntimeError",row["last_error"])
        self.assertNotIn("response lost after acceptance",row["last_error"])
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


    def test_owner_reconciles_uncertain_report_as_delivered(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        bot=FakeBot()
        bot.accept_then_raise=True
        result=asyncio.run(report_scheduler.deliver_next_report(bot,now=self.now,db_path=self.db))
        self.assertEqual(result["outcome"],"uncertain")
        rows=report_scheduler.list_uncertain_deliveries(9001,db_path=self.db)
        self.assertEqual(len(rows),1)
        fixed=report_scheduler.reconcile_uncertain_delivery(
            9001,rows[0]["id"],"delivered","Verified the report in the public channel",
            telegram_message_id=777,db_path=self.db)
        self.assertEqual(fixed["status"],"sent")
        with admin_database.connect(self.db) as conn:
            delivery=conn.execute("SELECT status,telegram_message_id FROM performance_report_deliveries WHERE id=?",
                (rows[0]["id"],)).fetchone()
            report=conn.execute("SELECT sent_at_utc,telegram_message_id FROM performance_reports WHERE id=?",
                (rows[0]["report_id"],)).fetchone()
        self.assertEqual(delivery["status"],"sent")
        self.assertEqual(delivery["telegram_message_id"],777)
        self.assertEqual(report["telegram_message_id"],777)
        self.assertIsNotNone(report["sent_at_utc"])
        with admin_database.connect(self.db) as conn:
            audit=conn.execute("SELECT details FROM admin_logs WHERE target_type='performance_report_delivery'").fetchone()
        details=__import__("json").loads(audit["details"])
        self.assertNotIn("reason",details)
        self.assertNotIn("telegram_message_id",details)
        self.assertTrue(details["telegram_message_id_recorded"])
        self.assertTrue(details["reason_recorded"])

    def test_owner_authorizes_retry_after_manual_non_delivery_check(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        bot=FakeBot()
        bot.accept_then_raise=True
        asyncio.run(report_scheduler.deliver_next_report(bot,now=self.now,db_path=self.db))
        row=report_scheduler.list_uncertain_deliveries(9001,db_path=self.db)[0]
        fixed=report_scheduler.reconcile_uncertain_delivery(
            9001,row["id"],"retry","Verified no message exists in the target channel",db_path=self.db)
        self.assertEqual(fixed["status"],"retryable")
        self.assertIsNotNone(report_scheduler.claim_next_delivery(now=self.now,db_path=self.db))

    def test_non_owner_cannot_reconcile_report_delivery(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        bot=FakeBot()
        bot.accept_then_raise=True
        asyncio.run(report_scheduler.deliver_next_report(bot,now=self.now,db_path=self.db))
        row=report_scheduler.list_uncertain_deliveries(9001,db_path=self.db)[0]
        with self.assertRaises(PermissionError):
            report_scheduler.reconcile_uncertain_delivery(
                7001,row["id"],"retry","Not the owner",db_path=self.db)



    def test_report_delivery_persistence_redacts_untrusted_error_text(self):
        report_scheduler.schedule_completed_reports(now=self.now,db_path=self.db)
        claimed=report_scheduler.claim_next_delivery(now=self.now,db_path=self.db)
        self.assertIsNotNone(claimed)
        sensitive="Authorization: Bearer TEST_SECRET response body"
        self.assertTrue(report_scheduler._mark_terminal(
            claimed,"uncertain",sensitive,db_path=self.db))
        with admin_database.connect(self.db) as conn:
            row=conn.execute("SELECT last_error FROM performance_report_deliveries WHERE id=?",
                (claimed["id"],)).fetchone()
        self.assertNotIn("TEST_SECRET",row["last_error"])
        self.assertNotIn("Authorization",row["last_error"])
        self.assertEqual(row["last_error"],
            "Telegram report delivery failed; inspect protected operational logs")


if __name__=="__main__":
    unittest.main(verbosity=2)
