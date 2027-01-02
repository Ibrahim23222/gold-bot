import asyncio
import tempfile
import unittest
from pathlib import Path


import admin_database
import trade_delivery
import trade_runtime
import trade_outbox


class RetryAfter(Exception):
    pass


class FakeBot:
    def __init__(self):
        self.calls = []
        self.next_message_id = 1000
        self.fail_send = None
        self.fail_forward = None

    async def send_message(self, **kwargs):
        self.calls.append(("send", kwargs))
        if self.fail_send is not None:
            error, self.fail_send = self.fail_send, None
            raise error
        self.next_message_id += 1
        return type("Message", (), {"message_id": self.next_message_id})()

    async def forward_message(self, **kwargs):
        self.calls.append(("forward", kwargs))
        if self.fail_forward is not None:
            error, self.fail_forward = self.fail_forward, None
            raise error
        self.next_message_id += 1
        return type("Message", (), {"message_id": self.next_message_id})()


class TradeDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "delivery.sqlite3")
        admin_database.init_db(self.db)
        self.bot = FakeBot()
        self.signal = {
            "signal": "BUY", "entry": 2001, "entry_zone": [2000, 2002],
            "stop_loss": 1991, "take_profit": [2011, 2016, 2021],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def create_trade(self, public_allowed):
        return trade_runtime.create_signal_record(
            self.signal, "2026-12-14T10:00:00Z", "exact original entry template",
            public_allowed=public_allowed, db_path=self.db,
        )

    def close_trade(self, trade_id):
        return trade_runtime.finalize_trade(
            trade_id=trade_id, outcome="TP2", points=15,
            close_price=2016, close_reason="TP2_REACHED",
            message_text="exact original final-result template", db_path=self.db,
        )

    def test_public_result_is_forwarded_when_public_entry_was_withheld(self):
        record = self.create_trade(public_allowed=False)
        entry = asyncio.run(trade_delivery.run_delivery_cycle(
            self.bot, limit=5, db_path=self.db
        ))
        self.assertEqual(entry["outcomes"]["sent"], 1)
        self.close_trade(record["trade"]["id"])

        result = asyncio.run(trade_delivery.run_delivery_cycle(
            self.bot, limit=5, db_path=self.db
        ))
        self.assertEqual(result["outcomes"]["sent"], 2)
        forwards = [call for call in self.bot.calls if call[0] == "forward"]
        self.assertEqual(len(forwards), 1)
        vip_final = next(
            call for call in self.bot.calls
            if call[0] == "send" and call[1]["text"] == "exact original final-result template"
        )
        self.assertEqual(
            forwards[0][1]["message_id"],
            1002,
        )
        self.assertEqual(vip_final[1]["text"], "exact original final-result template")
        with admin_database.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT channel_type,status FROM trade_notifications "
                "WHERE notification_type='final_result' ORDER BY id"
            ).fetchall()
        self.assertEqual([(r["channel_type"], r["status"]) for r in rows],
                         [("vip", "sent"), ("public", "sent")])

    def test_public_result_replies_to_existing_public_entry(self):
        self.create_trade(public_allowed=True)
        entry = asyncio.run(trade_delivery.run_delivery_cycle(
            self.bot, limit=5, db_path=self.db
        ))
        self.assertEqual(entry["outcomes"]["sent"], 2)
        self.close_trade(1)
        result = asyncio.run(trade_delivery.run_delivery_cycle(
            self.bot, limit=5, db_path=self.db
        ))
        self.assertEqual(result["outcomes"]["sent"], 2)
        self.assertFalse(any(call[0] == "forward" for call in self.bot.calls))
        final_calls = [
            call for call in self.bot.calls
            if call[0] == "send" and call[1]["text"] == "exact original final-result template"
        ]
        self.assertEqual(len(final_calls), 2)
        self.assertTrue(all(
            (
                call[1]["reply_parameters"].get("message_id")
                if isinstance(call[1]["reply_parameters"], dict)
                else call[1]["reply_parameters"].message_id
            ) > 0
            for call in final_calls
        ))

    def test_uncertain_vip_result_blocks_public_forward(self):
        record = self.create_trade(public_allowed=False)
        asyncio.run(trade_delivery.run_delivery_cycle(self.bot, limit=5, db_path=self.db))
        self.close_trade(record["trade"]["id"])
        self.bot.fail_send = TimeoutError("ambiguous transport")
        result = asyncio.run(trade_delivery.run_delivery_cycle(
            self.bot, limit=5, db_path=self.db
        ))
        self.assertEqual(result["outcomes"]["uncertain"], 2)
        self.assertFalse(any(call[0] == "forward" for call in self.bot.calls))
        with admin_database.connect(self.db) as conn:
            rows = conn.execute(
                "SELECT channel_type,status FROM trade_notifications "
                "WHERE notification_type='final_result' ORDER BY id"
            ).fetchall()
        self.assertEqual([row["status"] for row in rows], ["uncertain", "uncertain"])

    def test_rate_limit_is_retryable_without_duplicate_send(self):
        self.create_trade(public_allowed=False)
        self.bot.fail_send = RetryAfter(5)
        result = asyncio.run(trade_delivery.run_delivery_cycle(
            self.bot, limit=1, db_path=self.db
        ))
        self.assertEqual(result["outcomes"]["retryable"], 1)
        with admin_database.connect(self.db) as conn:
            row = conn.execute("SELECT status,attempts FROM trade_notifications").fetchone()
        self.assertEqual((row["status"], row["attempts"]), ("retryable", 1))
        self.assertEqual(len(self.bot.calls), 1)

    def test_missing_vip_counterpart_quarantines_public_delivery(self):
        record = self.create_trade(public_allowed=False)
        asyncio.run(trade_delivery.run_delivery_cycle(self.bot, limit=5, db_path=self.db))
        self.close_trade(record["trade"]["id"])
        with admin_database.connect(self.db) as conn:
            conn.execute(
                "DELETE FROM trade_notifications WHERE channel_type='vip' "
                "AND notification_type='final_result'"
            )
        claimed = trade_outbox.claim_notifications(limit=5, db_path=self.db)
        claimed = [row for row in claimed if row["notification_type"] == "final_result"]
        calls_before_public = len(self.bot.calls)
        result = asyncio.run(trade_delivery.deliver_claimed_notification(
            self.bot, claimed[0], db_path=self.db
        ))
        self.assertEqual(result["outcome"], "uncertain")
        self.assertEqual(len(self.bot.calls), calls_before_public)


if __name__ == "__main__":
    unittest.main()
