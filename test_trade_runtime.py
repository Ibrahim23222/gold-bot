import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import admin_database
import trade_runtime
import trade_ledger


class TradeRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=str(Path(self.tmp.name)/"runtime.sqlite3")
        admin_database.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def result(self):
        return {"signal":"BUY","entry":2001,"entry_zone":[2000,2002],
            "stop_loss":1991,"take_profit":[2011,2016,2021]}

    def test_signal_recording_is_idempotent_and_preserves_exact_message(self):
        message="🥇 GOLD AI ELITE\nقالب الإشارة الأصلي"
        first=trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00Z",message,public_allowed=True,db_path=self.db)
        second=trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00+00:00",message,public_allowed=True,db_path=self.db)
        self.assertEqual(first["trade"]["id"],second["trade"]["id"])
        self.assertEqual(first["queued_channels"],["vip","public"])
        with admin_database.connect(self.db) as conn:
            trades=conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
            notifications=conn.execute("SELECT channel_type,message_text FROM trade_notifications ORDER BY channel_type").fetchall()
        self.assertEqual(trades,1)
        self.assertEqual(len(notifications),2)
        self.assertTrue(all(row["message_text"]==message for row in notifications))

    def test_updates_reply_only_to_channels_with_saved_entry_message(self):
        record=trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00Z","original",public_allowed=True,db_path=self.db)
        trade_id=record["trade"]["id"]
        trade_ledger.mark_published(trade_id=trade_id,channel_type="vip",entry_message_id=1234,db_path=self.db)
        queued=trade_runtime.enqueue_trade_update(
            trade_id=trade_id,event_key="signal:tp1",event_type="tp1_reached",
            message_text="🎯 TP1 original result template",price=2011,points=10,db_path=self.db)
        self.assertEqual(len(queued),2)
        vip=next(row for row in queued if row["channel_type"]=="vip")
        public=next(row for row in queued if row["channel_type"]=="public")
        self.assertEqual(vip["reply_to_message_id"],1234)
        self.assertIsNone(public["reply_to_message_id"])

    def test_final_result_is_idempotent_and_queued_to_published_channels(self):
        record=trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00Z","original",public_allowed=True,db_path=self.db)
        trade_id=record["trade"]["id"]
        trade_ledger.mark_published(trade_id=trade_id,channel_type="vip",entry_message_id=100,db_path=self.db)
        trade_ledger.mark_published(trade_id=trade_id,channel_type="public",entry_message_id=200,db_path=self.db)
        first=trade_runtime.finalize_trade(trade_id=trade_id,outcome="TP1_BE",points=0,
            close_price=2001,close_reason="TP1_BE_PROTECTED",message_text="existing final template",db_path=self.db)
        second=trade_runtime.finalize_trade(trade_id=trade_id,outcome="TP1_BE",points=0,
            close_price=2001,close_reason="TP1_BE_PROTECTED",message_text="existing final template",db_path=self.db)
        self.assertEqual(first["queued_channels"],["vip","public"])
        self.assertEqual(len(second["queued_channels"]),2)
        with admin_database.connect(self.db) as conn:
            rows=conn.execute("SELECT COUNT(*) FROM trade_notifications WHERE notification_type='final_result'").fetchone()[0]
        self.assertEqual(rows,2)



    def test_trade_event_metadata_rejects_arbitrary_free_text(self):
        record=trade_runtime.create_signal_record(
            self.result(),"2026-12-14T10:00:00Z","entry",
            public_allowed=True,db_path=self.db)
        with self.assertRaises(ValueError):
            trade_runtime.enqueue_trade_update(
                trade_id=record["trade"]["id"],event_key="unsafe:tp1",
                event_type="tp1_reached",message_text="exact",
                details={"stage":1,"customer_note":"sensitive text"},db_path=self.db)

    def test_finalize_supports_all_protection_and_maintenance_outcomes(self):
        cases = (
            ("EARLY_EXIT", "EARLY_EXIT", "early_exit"),
            ("FRIDAY_PROTECTION", "FRIDAY_PROTECTION", "friday_protection"),
            ("NEWS_PROTECTION", "NEWS_PROTECTION", "news_protection"),
            ("CANCELLED_MAINTENANCE", "MAINTENANCE_CANCELLED", "maintenance_cancelled"),
        )
        for index, (outcome, reason, event_type) in enumerate(cases):
            with self.subTest(outcome=outcome):
                record = trade_runtime.create_signal_record(
                    self.result(), f"2026-12-14T10:0{index}:00Z", "entry",
                    public_allowed=False, db_path=self.db,
                )
                result = trade_runtime.finalize_trade(
                    trade_id=record["trade"]["id"], outcome=outcome, points=2,
                    close_price=2003, close_reason=reason,
                    message_text="exact final template", db_path=self.db,
                )
                expected_status = (
                    "cancelled_maintenance"
                    if outcome == "CANCELLED_MAINTENANCE" else "closed"
                )
                self.assertEqual(result["trade"]["status"], expected_status)
                expected_channels = (
                    [] if outcome == "CANCELLED_MAINTENANCE"
                    else ["vip", "public"]
                )
                self.assertEqual(result["queued_channels"], expected_channels)
                with admin_database.connect(self.db) as conn:
                    event = conn.execute(
                        "SELECT event_type,details_json FROM trade_events "
                        "WHERE trade_id=? AND event_type=?",
                        (record["trade"]["id"], event_type),
                    ).fetchone()
                    queued = conn.execute(
                        "SELECT COUNT(*) FROM trade_notifications "
                        "WHERE trade_id=? AND notification_type='final_result'",
                        (record["trade"]["id"],),
                    ).fetchone()[0]
                self.assertIsNotNone(event)
                self.assertIn(outcome, event["details_json"])
                self.assertEqual(queued, 0 if outcome == "CANCELLED_MAINTENANCE" else 2)

    def test_finalize_rejects_close_reason_that_conflicts_with_outcome(self):
        record = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "entry",
            public_allowed=False, db_path=self.db,
        )
        with self.assertRaisesRegex(ValueError, "does not match"):
            trade_runtime.finalize_trade(
                trade_id=record["trade"]["id"], outcome="SL", points=-10,
                close_price=1991, close_reason="TP1_BE_PROTECTED",
                message_text="exact result", db_path=self.db,
            )

    def test_event_outcome_must_match_specialized_event_type(self):
        record = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "entry",
            public_allowed=False, db_path=self.db,
        )
        with self.assertRaisesRegex(ValueError, "does not match"):
            trade_runtime.enqueue_trade_update(
                trade_id=record["trade"]["id"], event_key="mismatched:exit",
                event_type="early_exit", message_text="exact result",
                details={"outcome": "FRIDAY_PROTECTION", "reason_code": "EARLY_EXIT"},
                db_path=self.db,
            )

    def test_finalize_requires_controlled_close_reason_code(self):
        record=trade_runtime.create_signal_record(
            self.result(),"2026-12-14T10:00:00Z","entry",
            public_allowed=True,db_path=self.db)
        with self.assertRaises(ValueError):
            trade_runtime.finalize_trade(
                trade_id=record["trade"]["id"],outcome="TP1_BE",points=10,
                close_price=2001,close_reason="free form operator note",
                message_text="exact result",db_path=self.db)


    def test_naive_candle_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00","message",public_allowed=False,db_path=self.db)

    def test_retry_repairs_entry_outbox_after_injected_failure(self):
        with patch.object(trade_runtime, "_enqueue", side_effect=RuntimeError("simulated failure")):
            with self.assertRaises(RuntimeError):
                trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00Z","exact entry",public_allowed=True,db_path=self.db)
        repaired=trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00Z","exact entry",public_allowed=True,db_path=self.db)
        self.assertEqual(repaired["queued_channels"],["vip","public"])
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0],1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_events").fetchone()[0],1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_notifications").fetchone()[0],2)

    def test_retry_repairs_final_outbox_after_trade_close(self):
        record=trade_runtime.create_signal_record(self.result(),"2026-12-14T10:00:00Z","entry",public_allowed=True,db_path=self.db)
        trade_id=record["trade"]["id"]
        args=dict(trade_id=trade_id,outcome="TP1_BE",points=10,close_price=2001,close_reason="TP1_BE_PROTECTED",message_text="exact final template",db_path=self.db)
        with patch.object(trade_runtime, "_enqueue", side_effect=RuntimeError("simulated failure")):
            with self.assertRaises(RuntimeError):
                trade_runtime.finalize_trade(**args)
        repaired=trade_runtime.finalize_trade(**args)
        self.assertEqual(repaired["trade"]["status"],"closed")
        with admin_database.connect(self.db) as conn:
            count=conn.execute("SELECT COUNT(*) FROM trade_notifications WHERE notification_type=?",("final_result",)).fetchone()[0]
        self.assertEqual(count,2)

    def test_atomic_entry_rolls_back_trade_event_and_both_outbox_rows(self):
        original = trade_runtime._enqueue
        calls = {"count": 0}
        def fail_second(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("injected second channel failure")
            return original(*args, **kwargs)
        with patch.object(trade_runtime, "_enqueue", side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                trade_runtime.create_signal_record(
                    self.result(), "2026-12-14T10:00:00Z", "exact entry",
                    public_allowed=True, db_path=self.db,
                )
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_events").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_notifications").fetchone()[0], 0)
        repaired = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "exact entry",
            public_allowed=True, db_path=self.db,
        )
        self.assertEqual(repaired["queued_channels"], ["vip", "public"])

    def test_atomic_update_rolls_back_event_and_both_channel_rows(self):
        record = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "entry",
            public_allowed=True, db_path=self.db,
        )
        original = trade_runtime._enqueue
        calls = {"count": 0}
        def fail_second(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("injected update failure")
            return original(*args, **kwargs)
        with patch.object(trade_runtime, "_enqueue", side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                trade_runtime.enqueue_trade_update(
                    trade_id=record["trade"]["id"], event_key="atomic:tp1",
                    event_type="tp1_reached", message_text="exact TP1",
                    price=2011, points=10, db_path=self.db,
                )
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM trade_events WHERE event_key='atomic:tp1'"
            ).fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM trade_notifications WHERE idempotency_key LIKE 'atomic:tp1:%'"
            ).fetchone()[0], 0)
        self.assertEqual(len(trade_runtime.enqueue_trade_update(
            trade_id=record["trade"]["id"], event_key="atomic:tp1",
            event_type="tp1_reached", message_text="exact TP1",
            price=2011, points=10, db_path=self.db,
        )), 2)

    def test_conflicting_canonical_final_event_key_rolls_back_finalization(self):
        record = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "entry",
            public_allowed=True, db_path=self.db,
        )
        trade_id = record["trade"]["id"]
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO trade_events(trade_id,event_key,event_type,price,points,details_json,occurred_at_utc) "
                "VALUES(?,?,?,?,?,?,?)",
                (trade_id, f"trade:{trade_id}:final:TP1_BE", "trade_closed",
                 2002, 10, '{"outcome":"TP2","reason_code":"TP2_REACHED"}',
                 "2026-12-14T10:10:00+00:00"),
            )
        with self.assertRaisesRegex(ValueError, "event_key already exists"):
            trade_runtime.finalize_trade(
                trade_id=trade_id, outcome="TP1_BE", points=10,
                close_price=2001, close_reason="TP1_BE_PROTECTED",
                message_text="exact final", db_path=self.db,
            )
        with admin_database.connect(self.db) as conn:
            row = conn.execute("SELECT status,final_outcome FROM trades WHERE id=?", (trade_id,)).fetchone()
            self.assertEqual(row["status"], "open")
            self.assertIsNone(row["final_outcome"])
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM trade_notifications WHERE notification_type='final_result'"
            ).fetchone()[0], 0)

    def test_atomic_finalization_rolls_back_close_event_and_both_results(self):
        record = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "entry",
            public_allowed=True, db_path=self.db,
        )
        original = trade_runtime._enqueue
        calls = {"count": 0}
        def fail_second(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("injected final result failure")
            return original(*args, **kwargs)
        args = dict(
            trade_id=record["trade"]["id"], outcome="TP1_BE", points=10,
            close_price=2001, close_reason="TP1_BE_PROTECTED",
            message_text="exact final", db_path=self.db,
        )
        with patch.object(trade_runtime, "_enqueue", side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                trade_runtime.finalize_trade(**args)
        with admin_database.connect(self.db) as conn:
            trade = conn.execute("SELECT status FROM trades WHERE id=?", (record["trade"]["id"],)).fetchone()
            self.assertEqual(trade["status"], "open")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM trade_notifications WHERE notification_type='final_result'"
            ).fetchone()[0], 0)
        result = trade_runtime.finalize_trade(**args)
        self.assertEqual(result["trade"]["status"], "closed")
        with admin_database.connect(self.db) as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM trade_notifications WHERE notification_type='final_result'"
            ).fetchone()[0], 2)


    def test_operational_state_tracks_protection_and_exact_channel_message_ids(self):
        record = trade_runtime.create_signal_record(
            self.result(), "2026-12-14T10:00:00Z", "entry exact",
            public_allowed=True, db_path=self.db,
        )
        trade_id = record["trade"]["id"]
        with admin_database.connect(self.db) as conn:
            state = conn.execute("SELECT * FROM trade_runtime_state WHERE trade_id=?", (trade_id,)).fetchone()
        self.assertEqual((state["current_stop"], state["next_target"], state["protection_stage"]), (1991, 0, 0))
        import trade_outbox, json
        claimed = trade_outbox.claim_notifications(limit=2, db_path=self.db)
        self.assertEqual({item["channel_type"] for item in claimed}, {"vip", "public"})
        for item in claimed:
            self.assertTrue(trade_outbox.mark_sent(item["id"], item["claim_token"],
                7001 if item["channel_type"] == "vip" else 7002, db_path=self.db))
        with admin_database.connect(self.db) as conn:
            state = conn.execute("SELECT message_ids_json FROM trade_runtime_state WHERE trade_id=?", (trade_id,)).fetchone()
        self.assertEqual(json.loads(state["message_ids_json"]), {"public": 7002, "vip": 7001})
        first = trade_runtime.advance_trade_protection(trade_id=trade_id, stage=1, price=2011,
            points=10, message_text="exact TP1 template", db_path=self.db)
        self.assertEqual(first["runtime_state"]["current_stop"], 2001)
        self.assertEqual(first["runtime_state"]["protection_stage"], 1)
        self.assertEqual({row["reply_to_message_id"] for row in first["queued"]}, {7001, 7002})
        replay = trade_runtime.advance_trade_protection(trade_id=trade_id, stage=1, price=2011,
            points=10, message_text="exact TP1 template", db_path=self.db)
        self.assertEqual({row["id"] for row in replay["queued"]}, {row["id"] for row in first["queued"]})
        second = trade_runtime.advance_trade_protection(trade_id=trade_id, stage=2, price=2016,
            points=15, message_text="exact TP2 template", db_path=self.db)
        self.assertEqual(second["runtime_state"]["current_stop"], 2011)
        self.assertEqual(second["runtime_state"]["protection_stage"], 2)
        again = trade_runtime.create_signal_record(self.result(), "2026-12-14T10:00:00+00:00",
            "entry exact", public_allowed=True, db_path=self.db)
        self.assertEqual(again["trade"]["id"], trade_id)
        with admin_database.connect(self.db) as conn:
            state = conn.execute("SELECT current_stop,protection_stage FROM trade_runtime_state WHERE trade_id=?", (trade_id,)).fetchone()
        self.assertEqual((state["current_stop"], state["protection_stage"]), (2011, 2))

    def test_operational_protection_rejects_skipped_or_unreached_target_and_rolls_back(self):
        record = trade_runtime.create_signal_record(self.result(), "2026-12-14T10:00:00Z",
            "entry", public_allowed=False, db_path=self.db)
        trade_id = record["trade"]["id"]
        with self.assertRaisesRegex(ValueError, "exactly once"):
            trade_runtime.advance_trade_protection(trade_id=trade_id, stage=2, price=2016,
                points=15, message_text="TP2", db_path=self.db)
        with self.assertRaisesRegex(ValueError, "has not reached"):
            trade_runtime.advance_trade_protection(trade_id=trade_id, stage=1, price=2010,
                points=9, message_text="TP1", db_path=self.db)
        with admin_database.connect(self.db) as conn:
            state = conn.execute("SELECT current_stop,protection_stage FROM trade_runtime_state WHERE trade_id=?", (trade_id,)).fetchone()
            events = conn.execute("SELECT COUNT(*) FROM trade_events WHERE trade_id=? AND event_type='tp1_reached'", (trade_id,)).fetchone()[0]
        self.assertEqual((state["current_stop"], state["protection_stage"]), (1991, 0))
        self.assertEqual(events, 0)


if __name__=="__main__":
    unittest.main()
