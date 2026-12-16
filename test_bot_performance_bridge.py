import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import admin_database
import bot_performance_bridge
import performance_reports


class LivePerformanceBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = os.environ.get("GOLD_AI_ADMIN_DB_PATH")
        self.db = str(Path(self.tmp.name) / "live-ledger.sqlite3")
        os.environ["GOLD_AI_ADMIN_DB_PATH"] = self.db
        admin_database.init_db(self.db)

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("GOLD_AI_ADMIN_DB_PATH", None)
        else:
            os.environ["GOLD_AI_ADMIN_DB_PATH"] = self.old_db
        self.tmp.cleanup()

    @staticmethod
    def signal():
        return {
            "signal": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "take_profit": [2011.0, 2016.0, 2021.0],
        }

    def test_live_signal_publication_result_and_full_history_are_recorded(self):
        trade_id = bot_performance_bridge.record_signal(
            self.signal(), "2026-12-15T06:00:00+00:00"
        )
        bot_performance_bridge.record_publication(
            trade_id, "vip", 101, "EXACT ENTRY TEMPLATE"
        )
        bot_performance_bridge.record_publication(
            trade_id, "public", 202, "EXACT ENTRY TEMPLATE"
        )
        bot_performance_bridge.record_event(
            trade_id=trade_id, event_key=f"trade:{trade_id}:target:1",
            event_type="tp1_reached", price=2011.0, points=100,
        )
        bot_performance_bridge.finalize_trade(
            trade_id=trade_id, outcome="TP1_BE", realized_pnl_usd=0,
            close_price=2001.0, close_reason="TP1_BE_PROTECTED",
            message_text="EXACT FINAL RESULT",
            event_key=f"trade:{trade_id}:final:TP1_BE",
            deliveries=[("vip", 303), ("public", 404)],
        )

        history = bot_performance_bridge.list_trade_history(limit=10)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["id"], trade_id)
        self.assertEqual(history[0]["final_outcome"], "TP1_BE")
        self.assertEqual(
            [event["event_type"] for event in history[0]["events"]],
            ["signal_created", "signal_published", "signal_published",
             "tp1_reached", "trade_closed"],
        )
        final_messages = [
            row for row in history[0]["notifications"]
            if row["notification_type"] == "final_result"
        ]
        self.assertEqual({row["channel_type"] for row in final_messages}, {"vip", "public"})
        self.assertTrue(all(row["status"] == "sent" for row in final_messages))
        self.assertTrue(all(row["message_text"] == "EXACT FINAL RESULT" for row in final_messages))

    def test_vip_only_entry_result_forwarding_does_not_count_as_public_entry(self):
        trade_id = bot_performance_bridge.record_signal(
            self.signal(), "2026-12-15T06:05:00+00:00"
        )
        bot_performance_bridge.record_publication(
            trade_id, "vip", 501, "VIP ENTRY TEMPLATE"
        )
        bot_performance_bridge.finalize_trade(
            trade_id=trade_id, outcome="TP2", realized_pnl_usd=15,
            close_price=2016.0, close_reason="TP2_REACHED",
            message_text="FORWARDED FINAL RESULT",
            event_key=f"trade:{trade_id}:final:TP2",
            deliveries=[("vip", 502), ("public", 503)],
        )
        report = performance_reports.aggregate_report(
            channel_type="public", period_type="daily",
            now=datetime.now(timezone.utc),
        )
        self.assertEqual(report["total_trades"], 0)
        self.assertEqual(report["winning_trades"], 0)
        self.assertEqual(report["profit_points"], 0)
        self.assertEqual(report["net_points"], 0)
        history = bot_performance_bridge.list_trade_history(limit=10)
        self.assertEqual(history[0]["publications"], [
            {"channel_type": "vip", "entry_message_id": 501, "entry_published": 1}
        ])

    def test_active_trade_reconciliation_rejects_orphan_ledger_trade(self):
        trade_id = bot_performance_bridge.record_signal(
            self.signal(), "2026-12-15T06:12:00+00:00"
        )
        with self.assertRaisesRegex(RuntimeError, "no active JSON trade"):
            bot_performance_bridge.assert_active_trade_reconciles(None)
        bot_performance_bridge.assert_active_trade_reconciles({
            "ledger_trade_id": trade_id
        })

    def test_active_trade_reconciliation_rejects_legacy_or_mismatched_state(self):
        with self.assertRaisesRegex(RuntimeError, "no verified"):
            bot_performance_bridge.assert_active_trade_reconciles({"entry": 2001.0})
        trade_id = bot_performance_bridge.record_signal(
            self.signal(), "2026-12-15T06:13:00+00:00"
        )
        with self.assertRaisesRegex(RuntimeError, "do not match"):
            bot_performance_bridge.assert_active_trade_reconciles({
                "ledger_trade_id": trade_id + 1
            })

    def test_history_access_requires_an_active_owner(self):
        self.assertFalse(bot_performance_bridge.is_active_owner(90001))
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO admins(telegram_id,role,is_active) VALUES(90001,'owner',1)"
            )
        self.assertTrue(bot_performance_bridge.is_active_owner(90001))
        self.assertFalse(bot_performance_bridge.is_active_owner(90002))

    def test_conflicting_duplicate_delivery_is_rejected(self):
        trade_id = bot_performance_bridge.record_signal(
            self.signal(), "2026-12-15T06:10:00+00:00"
        )
        bot_performance_bridge.record_publication(
            trade_id, "vip", 601, "ENTRY"
        )
        with self.assertRaises(ValueError):
            bot_performance_bridge.record_notification_sent(
                trade_id=trade_id, channel_type="vip",
                notification_type="entry",
                event_key=f"trade:{trade_id}:entry:vip",
                message_text="DIFFERENT ENTRY", message_id=601,
            )


    def test_maintenance_cancellation_is_recorded_without_customer_result_notifications(self):
        trade_id = bot_performance_bridge.record_signal(
            self.signal(), "2026-12-15T06:20:00+00:00"
        )
        bot_performance_bridge.record_publication(
            trade_id, "vip", 701, "EXACT ENTRY TEMPLATE"
        )
        bot_performance_bridge.finalize_trade(
            trade_id=trade_id, outcome="CANCELLED_MAINTENANCE",
            realized_pnl_usd=0, close_price=2001.0,
            close_reason="MAINTENANCE_CANCELLED",
            message_text="", event_key=f"trade:{trade_id}:final:CANCELLED_MAINTENANCE",
            deliveries=[],
        )
        history = bot_performance_bridge.list_trade_history(limit=10)
        self.assertEqual(history[0]["status"], "cancelled_maintenance")
        self.assertEqual(history[0]["final_outcome"], "CANCELLED_MAINTENANCE")
        self.assertEqual(history[0]["points"], 0)
        self.assertEqual(
            [event["event_type"] for event in history[0]["events"]],
            ["signal_created", "signal_published", "maintenance_cancelled"],
        )
        self.assertFalse([
            row for row in history[0]["notifications"]
            if row["notification_type"] == "final_result"
        ])


if __name__ == "__main__":
    unittest.main()
