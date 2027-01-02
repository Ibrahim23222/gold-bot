import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import admin_database
import trade_ledger
import performance_reports
import trade_outbox


class PerformanceReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=str(Path(self.tmp.name)/"reports.sqlite3")
        admin_database.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def add_closed(self,key,outcome,points,close_time,channel="vip"):
        trade=trade_ledger.create_trade(
            signal_key=key,direction="BUY",entry_low=2000,entry_high=2002,
            reference_entry=2001,stop_loss=1991,tp1=2011,tp2=2016,tp3=2021,
            opened_at_utc="2026-12-01T00:00:00+00:00",db_path=self.db)
        trade_ledger.mark_published(trade_id=trade["id"],channel_type=channel,entry_message_id=trade["id"]+100,db_path=self.db)
        reason_code = {
            "TP1_BE":"TP1_BE_PROTECTED","TP2":"TP2_REACHED","TP3":"TP3_REACHED",
            "SL":"STOP_LOSS","EARLY_EXIT":"EARLY_EXIT",
            "FRIDAY_PROTECTION":"FRIDAY_PROTECTION","NEWS_PROTECTION":"NEWS_PROTECTION",
            "CANCELLED_MAINTENANCE":"MAINTENANCE_CANCELLED",
        }[outcome]
        target_stage = {"TP1_BE": 1, "TP2": 2, "TP3": 3}.get(outcome)
        if target_stage is not None:
            milestone_points = (100, 150, 200)[target_stage - 1]
            trade_ledger.add_trade_event(
                trade_id=trade["id"],
                event_key=f"trade:{trade['id']}:target:{target_stage}",
                event_type=f"tp{target_stage}_reached",
                price=(2011, 2016, 2021)[target_stage - 1],
                points=milestone_points,
                db_path=self.db,
            )
        trade_ledger.close_trade(trade_id=trade["id"],outcome=outcome,points=points,
            close_price=2001,close_reason=reason_code,closed_at_utc=close_time,db_path=self.db)
        note=trade_outbox.enqueue_notification(
            idempotency_key=f"final:{key}:{channel}",trade_id=trade["id"],
            channel_type=channel,notification_type="final_result",
            message_text="test final result",db_path=self.db)
        claimed=trade_outbox.claim_notifications(db_path=self.db)
        delivery=next(row for row in claimed if row["id"]==note["id"])
        self.assertTrue(trade_outbox.mark_sent(note["id"],delivery["claim_token"],
            trade["id"]+500,db_path=self.db))

    def test_saudi_daily_weekly_monthly_period_boundaries(self):
        now=datetime(2026,12,14,20,30,tzinfo=timezone.utc)
        start,end=performance_reports.period_bounds("daily",now)
        self.assertEqual(start.isoformat(),"2026-12-13T21:00:00+00:00")
        self.assertEqual(end.isoformat(),"2026-12-14T21:00:00+00:00")
        ws,we=performance_reports.period_bounds("weekly",now)
        self.assertEqual((ws.astimezone(ZoneInfo('Asia/Riyadh')).weekday(),we-ws),(6,timedelta(days=6)))
        ms,me=performance_reports.period_bounds("monthly",now)
        self.assertEqual(ms.astimezone(ZoneInfo('Asia/Riyadh')).day,1)
        self.assertEqual(me.astimezone(ZoneInfo('Asia/Riyadh')).day,1)

    def test_tp1_be_counts_as_win_and_channel_scope_is_respected(self):
        self.add_closed("win","TP1_BE",0,"2026-12-14T10:00:00+00:00","vip")
        self.add_closed("loss","SL",-10,"2026-12-14T11:00:00+00:00","vip")
        self.add_closed("public-win","TP2",15,"2026-12-14T12:00:00+00:00","public")
        now=datetime(2026,12,14,15,0,tzinfo=timezone.utc)
        vip=performance_reports.aggregate_report(channel_type="vip",period_type="daily",now=now,db_path=self.db)
        public=performance_reports.aggregate_report(channel_type="public",period_type="daily",now=now,db_path=self.db)
        self.assertEqual((vip["total_trades"],vip["winning_trades"],vip["losing_trades"]),(2,1,1))
        self.assertEqual(vip["profit_points"],100)
        self.assertEqual(vip["loss_points"],100)
        self.assertEqual(vip["net_points"],0)
        self.assertEqual(public["total_trades"],1)
        self.assertEqual(public["profit_points"],150)
        self.assertEqual(public["net_points"],150)



    def test_stop_loss_always_credits_fixed_minus_100_points(self):
        self.add_closed("fixed-sl","SL",-2,"2026-12-14T09:00:00+00:00")
        report=performance_reports.aggregate_report(
            channel_type="vip",period_type="daily",
            now=datetime(2026,12,14,15,0,tzinfo=timezone.utc),db_path=self.db)
        self.assertEqual(report["loss_points"],100)
        self.assertEqual(report["net_points"],-100)

    def test_realized_dollar_pnl_conversion_is_separate_from_tp1_be_win_label(self):
        self.add_closed("tp1-zero-exit","TP1_BE",0,"2026-12-14T10:00:00+00:00")
        self.add_closed("tp2-dollar","TP2",15,"2026-12-14T11:00:00+00:00")
        self.add_closed("tp3-dollar","TP3",20,"2026-12-14T12:00:00+00:00")
        report=performance_reports.aggregate_report(
            channel_type="vip",period_type="daily",
            now=datetime(2026,12,14,15,0,tzinfo=timezone.utc),db_path=self.db)
        self.assertEqual(report["winning_trades"],3)
        self.assertEqual(report["profit_points"],450)
        self.assertEqual(report["net_points"],450)

    def test_protected_exit_after_tp2_credits_150_not_100(self):
        trade=trade_ledger.create_trade(
            signal_key="tp2-protected-exit",direction="BUY",
            entry_low=2000,entry_high=2002,reference_entry=2001,
            stop_loss=1991,tp1=2011,tp2=2016,tp3=2021,
            opened_at_utc="2026-12-01T00:00:00+00:00",db_path=self.db)
        trade_ledger.mark_published(
            trade_id=trade["id"],channel_type="vip",entry_message_id=997,db_path=self.db)
        trade_ledger.add_trade_event(
            trade_id=trade["id"],event_key=f"trade:{trade['id']}:target:1",
            event_type="tp1_reached",price=2011,points=100,db_path=self.db)
        trade_ledger.add_trade_event(
            trade_id=trade["id"],event_key=f"trade:{trade['id']}:target:2",
            event_type="tp2_reached",price=2016,points=150,db_path=self.db)
        trade_ledger.close_trade(
            trade_id=trade["id"],outcome="EARLY_EXIT",points=10,
            close_price=2011,close_reason="EARLY_EXIT",
            closed_at_utc="2026-12-14T10:00:00+00:00",db_path=self.db)
        note=trade_outbox.enqueue_notification(
            idempotency_key="tp2-protected-final",trade_id=trade["id"],
            channel_type="vip",notification_type="final_result",
            message_text="test final result",db_path=self.db)
        claimed=trade_outbox.claim_notifications(db_path=self.db)
        delivery=next(row for row in claimed if row["id"]==note["id"])
        self.assertTrue(trade_outbox.mark_sent(
            note["id"],delivery["claim_token"],999,db_path=self.db))
        report=performance_reports.aggregate_report(
            channel_type="vip",period_type="daily",
            now=datetime(2026,12,14,15,0,tzinfo=timezone.utc),db_path=self.db)
        self.assertEqual(report["profit_points"],150)
        self.assertEqual(report["net_points"],150)

    def test_public_report_excludes_vip_only_entry_even_if_result_is_sent_publicly(self):
        trade=trade_ledger.create_trade(
            signal_key="vip-only-entry-public-result",direction="BUY",
            entry_low=2000,entry_high=2002,reference_entry=2001,
            stop_loss=1991,tp1=2011,tp2=2016,tp3=2021,
            opened_at_utc="2026-12-01T00:00:00+00:00",db_path=self.db)
        trade_ledger.close_trade(trade_id=trade["id"],outcome="TP2",points=15,
            close_price=2016,close_reason="TP2_REACHED",closed_at_utc="2026-12-14T12:00:00+00:00",
            db_path=self.db)
        note=trade_outbox.enqueue_notification(
            idempotency_key="public-result-without-entry",trade_id=trade["id"],
            channel_type="public",notification_type="final_result",
            message_text="standalone result",db_path=self.db)
        claimed=trade_outbox.claim_notifications(db_path=self.db)
        delivery=next(row for row in claimed if row["id"]==note["id"])
        self.assertTrue(trade_outbox.mark_sent(note["id"],delivery["claim_token"],888,db_path=self.db))
        report=performance_reports.aggregate_report(
            channel_type="public",period_type="daily",
            now=datetime(2026,12,14,15,0,tzinfo=timezone.utc),db_path=self.db)
        self.assertEqual(report["total_trades"],0)
        self.assertEqual(report["winning_trades"],0)
        self.assertEqual(report["net_points"],0)

    def test_report_save_and_sent_marker_are_idempotent(self):
        self.add_closed("report-win","TP1_BE",10,"2026-12-14T10:00:00+00:00")
        now=datetime(2026,12,14,15,0,tzinfo=timezone.utc)
        report=performance_reports.aggregate_report(channel_type="vip",period_type="daily",now=now,db_path=self.db)
        saved=performance_reports.save_report(report,db_path=self.db)
        again=performance_reports.save_report(report,db_path=self.db)
        self.assertEqual(saved["id"],again["id"])
        sent=performance_reports.mark_report_sent(report_id=saved["id"],telegram_message_id=777,db_path=self.db)
        again_sent=performance_reports.mark_report_sent(report_id=saved["id"],telegram_message_id=777,db_path=self.db)
        self.assertEqual(again_sent["telegram_message_id"],777)
        with self.assertRaises(ValueError):
            performance_reports.mark_report_sent(report_id=saved["id"],telegram_message_id=778,db_path=self.db)

    def test_cancelled_maintenance_not_counted(self):
        trade=trade_ledger.create_trade(signal_key="cancel",direction="BUY",entry_low=2000,entry_high=2002,
            reference_entry=2001,stop_loss=1991,tp1=2011,tp2=2016,tp3=2021,
            opened_at_utc="2026-12-01T00:00:00+00:00",db_path=self.db)
        trade_ledger.mark_published(trade_id=trade["id"],channel_type="vip",entry_message_id=999,db_path=self.db)
        trade_ledger.close_trade(trade_id=trade["id"],outcome="CANCELLED_MAINTENANCE",points=0,
            close_price=2001,close_reason="MAINTENANCE_CANCELLED",db_path=self.db)
        report=performance_reports.aggregate_report(channel_type="vip",period_type="monthly",
            now=datetime(2026,12,14,tzinfo=timezone.utc),db_path=self.db)
        self.assertEqual(report["total_trades"],0)


    def test_report_save_rejects_inconsistent_point_totals_and_win_rate(self):
        self.add_closed("consistent","TP2",15,"2026-12-14T10:00:00+00:00")
        report=performance_reports.aggregate_report(
            channel_type="vip",period_type="daily",
            now=datetime(2026,12,14,15,0,tzinfo=timezone.utc),db_path=self.db)
        bad_net=dict(report)
        bad_net["net_points"]=999
        with self.assertRaises(ValueError):
            performance_reports.save_report(bad_net,db_path=self.db)
        bad_rate=dict(report)
        bad_rate["win_rate"]=0
        with self.assertRaises(ValueError):
            performance_reports.save_report(bad_rate,db_path=self.db)

    def test_report_refuses_outcome_with_contradictory_point_sign(self):
        self.add_closed("bad-tp","TP2",-5,"2026-12-14T10:00:00+00:00")
        with self.assertRaisesRegex(ValueError,"negative dollar P/L"):
            performance_reports.aggregate_report(
                channel_type="vip",period_type="daily",
                now=datetime(2026,12,14,15,0,tzinfo=timezone.utc),db_path=self.db)


    def test_report_metrics_freeze_after_delivery_becomes_uncertain(self):
        self.add_closed("frozen-first","TP2",15,"2026-12-14T10:00:00+00:00")
        now=datetime(2026,12,14,15,0,tzinfo=timezone.utc)
        report=performance_reports.aggregate_report(
            channel_type="vip",period_type="daily",now=now,db_path=self.db)
        saved=performance_reports.save_report(report,db_path=self.db)
        with admin_database.connect(self.db) as conn:
            conn.execute("""INSERT INTO performance_report_deliveries(
                report_id,status,available_at_utc
            ) VALUES(?,'uncertain',?)""",
                (saved["id"],now.isoformat()))
        self.add_closed("frozen-second","TP2",20,"2026-12-14T11:00:00+00:00")
        refreshed=performance_reports.aggregate_report(
            channel_type="vip",period_type="daily",now=now,db_path=self.db)
        self.assertEqual(refreshed["total_trades"],2)
        frozen=performance_reports.save_report(refreshed,db_path=self.db)
        self.assertEqual(frozen["total_trades"],1)
        self.assertEqual(frozen["net_points"],150)


    def test_target_milestones_override_dollar_conversion_in_all_report_periods(self):
        close_times = [
            "2026-12-14T10:00:00+00:00",
            "2026-12-14T10:01:00+00:00",
            "2026-12-14T10:02:00+00:00",
            "2026-12-14T10:03:00+00:00",
            "2026-12-14T10:04:00+00:00",
            "2026-12-14T10:05:00+00:00",
            "2026-12-14T10:06:00+00:00",
        ]
        cases = [
            ("tp1-reached-protected-at-entry", "TP1_BE", 0),
            ("one-dollar", "EARLY_EXIT", 1),
            ("five-dollars", "TP2", 5),
            ("ten-dollars", "TP2", 10),
            ("fifteen-dollars", "TP3", 15),
            ("twenty-dollars", "TP3", 20),
            ("ten-dollar-loss", "SL", -10),
        ]
        for (key, outcome, realized_dollars), closed_at in zip(cases, close_times):
            self.add_closed(key, outcome, realized_dollars, closed_at)

        expected = {
            "total_trades": 7,
            "winning_trades": 6,
            "losing_trades": 1,
            "breakeven_trades": 0,
            "profit_points": 810,
            "loss_points": 100,
            "net_points": 710,
        }
        now = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
        for period in ("daily", "weekly", "monthly"):
            with self.subTest(period=period):
                report = performance_reports.aggregate_report(
                    channel_type="vip", period_type=period,
                    now=now, db_path=self.db,
                )
                for field, value in expected.items():
                    self.assertEqual(report[field], value, field)
                self.assertAlmostEqual(report["win_rate"], 6 / 7 * 100)



if __name__=="__main__":
    unittest.main()
