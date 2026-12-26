import tempfile
import unittest
from pathlib import Path

import admin_database
import trade_ledger


class TradeLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "trades.sqlite3")
        admin_database.init_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def make_trade(self, key="signal-001"):
        return trade_ledger.create_trade(
            signal_key=key, direction="BUY", entry_low=2000, entry_high=2002,
            reference_entry=2001, stop_loss=1991, tp1=2011, tp2=2016, tp3=2021,
            opened_at_utc="2026-12-14T10:00:00+00:00", db_path=self.db,
        )

    def test_create_trade_is_idempotent_and_rejects_key_collision(self):
        first = self.make_trade()
        second = self.make_trade()
        self.assertEqual(first["id"], second["id"])
        with self.assertRaises(ValueError):
            trade_ledger.create_trade(
                signal_key="signal-001", direction="BUY", entry_low=2000,
                entry_high=2002, reference_entry=2001, stop_loss=1990,
                tp1=2011, tp2=2016, tp3=2021,
                opened_at_utc="2026-12-14T10:00:00+00:00", db_path=self.db,
            )

    def test_event_and_publication_are_idempotent(self):
        trade = self.make_trade()
        event1 = trade_ledger.add_trade_event(
            trade_id=trade["id"], event_key="signal-001:tp1", event_type="tp1_reached",
            price=2011, points=10, details={"stage":1}, db_path=self.db,
        )
        event2 = trade_ledger.add_trade_event(
            trade_id=trade["id"], event_key="signal-001:tp1", event_type="tp1_reached",
            price=2011, points=10, details={"stage":1}, db_path=self.db,
        )
        self.assertEqual(event1["id"], event2["id"])
        pub1 = trade_ledger.mark_published(trade_id=trade["id"],channel_type="vip",entry_message_id=77,db_path=self.db)
        pub2 = trade_ledger.mark_published(trade_id=trade["id"],channel_type="vip",entry_message_id=77,db_path=self.db)
        self.assertEqual(pub1["id"],pub2["id"])

    def test_tp1_protection_result_is_recorded_as_win_label_not_recomputed(self):
        trade = self.make_trade()
        closed = trade_ledger.close_trade(
            trade_id=trade["id"],outcome="TP1_BE",points=10,close_price=2001,
            close_reason="TP1_BE_PROTECTED",db_path=self.db,
        )
        self.assertEqual(closed["final_outcome"],"TP1_BE")
        self.assertEqual(closed["points"],10)
        self.assertEqual(trade_ledger.close_trade(
            trade_id=trade["id"],outcome="TP1_BE",points=10,close_price=2001,
            close_reason="TP1_BE_PROTECTED",db_path=self.db,
        )["status"],"closed")
        with self.assertRaises(ValueError):
            trade_ledger.close_trade(
                trade_id=trade["id"],outcome="SL",points=-10,close_price=1991,
                close_reason="STOP_LOSS",db_path=self.db,
            )


    def test_event_metadata_rejects_free_text_urls_nested_values_and_unknown_keys(self):
        trade=self.make_trade()
        for payload in (
            {"stage":1,"customer_note":"hello"},
            {"stage":1,"url":"https://example.com"},
            {"stage":1,"extra":{"nested":"value"}},
            {"stage":1,"reason":"free-form"},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                trade_ledger.add_trade_event(
                    trade_id=trade["id"],event_key="unsafe-"+str(len(payload))+str(list(payload)),
                    event_type="tp1_reached",details=payload,db_path=self.db)

    def test_conflicting_final_event_key_rolls_back_close(self):
        trade = self.make_trade()
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "INSERT INTO trade_events(trade_id,event_key,event_type,price,points,details_json,occurred_at_utc) "
                "VALUES(?,?,?,?,?,?,?)",
                (trade["id"], f"trade:{trade['id']}:final:TP1_BE", "trade_closed",
                 2002, 10, '{"outcome":"TP2","reason_code":"TP2_REACHED"}',
                 "2026-12-14T10:10:00+00:00"),
            )
        with self.assertRaisesRegex(ValueError, "Final trade event key"):
            trade_ledger.close_trade(
                trade_id=trade["id"], outcome="TP1_BE", points=10,
                close_price=2001, close_reason="TP1_BE_PROTECTED",
                db_path=self.db,
            )
        with admin_database.connect(self.db) as conn:
            row = conn.execute(
                "SELECT status,final_outcome FROM trades WHERE id=?", (trade["id"],)
            ).fetchone()
            self.assertEqual(row["status"], "open")
            self.assertIsNone(row["final_outcome"])

    def test_idempotent_close_retry_detects_canonical_event_tampering(self):
        trade = self.make_trade()
        args = dict(
            trade_id=trade["id"], outcome="TP1_BE", points=10,
            close_price=2001, close_reason="TP1_BE_PROTECTED",
            db_path=self.db,
        )
        trade_ledger.close_trade(**args)
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "UPDATE trade_events SET price=2002 WHERE event_key=?",
                (f"trade:{trade['id']}:final:TP1_BE",),
            )
        with self.assertRaisesRegex(ValueError, "Final trade event key"):
            trade_ledger.close_trade(**args)

    def test_close_reason_must_match_outcome(self):
        trade = self.make_trade()
        with self.assertRaisesRegex(ValueError, "does not match"):
            trade_ledger.close_trade(
                trade_id=trade["id"], outcome="SL", points=-10,
                close_price=1991, close_reason="TP1_BE_PROTECTED",
                db_path=self.db,
            )

    def test_specialized_protection_events_accept_matching_outcomes(self):
        trade = self.make_trade()
        cases = (
            ("early_exit", "EARLY_EXIT", "EARLY_EXIT"),
            ("friday_protection", "FRIDAY_PROTECTION", "FRIDAY_PROTECTION"),
            ("news_protection", "NEWS_PROTECTION", "NEWS_PROTECTION"),
            ("maintenance_cancelled", "CANCELLED_MAINTENANCE", "MAINTENANCE_CANCELLED"),
        )
        for index, (event_type, outcome, reason) in enumerate(cases):
            with self.subTest(event_type=event_type):
                event = trade_ledger.add_trade_event(
                    trade_id=trade["id"], event_key=f"matching:{index}",
                    event_type=event_type,
                    details={"outcome": outcome, "reason_code": reason},
                    db_path=self.db,
                )
                self.assertEqual(event["event_type"], event_type)

    def test_specialized_event_outcome_must_match_event_type(self):
        trade = self.make_trade()
        with self.assertRaisesRegex(ValueError, "does not match"):
            trade_ledger.add_trade_event(
                trade_id=trade["id"], event_key="mismatched-exit",
                event_type="early_exit",
                details={"outcome": "FRIDAY_PROTECTION", "reason_code": "EARLY_EXIT"},
                db_path=self.db,
            )

    def test_close_reason_must_be_controlled_code(self):
        trade=self.make_trade()
        with self.assertRaises(ValueError):
            trade_ledger.close_trade(
                trade_id=trade["id"],outcome="TP1_BE",points=10,
                close_price=2001,close_reason="customer wrote this text",db_path=self.db)


    def test_event_key_collision_with_changed_payload_is_rejected(self):
        trade=self.make_trade()
        trade_ledger.add_trade_event(
            trade_id=trade["id"],event_key="immutable-event",
            event_type="tp1_reached",price=2011,points=10,
            details={"stage":1},occurred_at_utc="2026-12-14T10:10:00+00:00",
            db_path=self.db,
        )
        with self.assertRaises(ValueError):
            trade_ledger.add_trade_event(
                trade_id=trade["id"],event_key="immutable-event",
                event_type="tp1_reached",price=2012,points=11,
                details={"stage":1},occurred_at_utc="2026-12-14T10:10:00+00:00",
                db_path=self.db,
            )

    def test_rejects_invalid_price_levels_and_event_key_collision(self):
        with self.assertRaises(ValueError):
            trade_ledger.create_trade(
                signal_key="bad",direction="BUY",entry_low=2000,entry_high=2002,
                reference_entry=2001,stop_loss=2010,tp1=2011,tp2=2016,tp3=2021,
                db_path=self.db,
            )
        trade=self.make_trade()
        trade_ledger.add_trade_event(trade_id=trade["id"],event_key="same",
            event_type="tp1_reached",db_path=self.db)
        with self.assertRaises(ValueError):
            trade_ledger.add_trade_event(trade_id=trade["id"],event_key="same",
                event_type="tp2_reached",db_path=self.db)


if __name__ == "__main__":
    unittest.main()
