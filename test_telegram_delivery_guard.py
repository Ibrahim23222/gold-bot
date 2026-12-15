"""Regression tests for Telegram accepted-then-client-error ambiguity."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import importlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from state_persistence import TradingPersistenceGuard, failure_marker_path


def _import_bot():
    telegram = types.ModuleType("telegram")
    telegram.Update = type("Update", (), {})
    telegram.ReplyParameters = type("ReplyParameters", (), {"__init__": lambda self, **kw: setattr(self, "kwargs", kw)})
    ext = types.ModuleType("telegram.ext")
    ext.Application = type("Application", (), {})
    ext.CommandHandler = type("CommandHandler", (), {})
    ext.ContextTypes = type("ContextTypes", (), {"DEFAULT_TYPE": object})
    with mock.patch.dict(sys.modules, {"telegram": telegram, "telegram.ext": ext}):
        sys.modules.pop("bot", None)
        return importlib.import_module("bot")


bot = _import_bot()


class AmbiguousTelegramDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db_path = os.environ.get("GOLD_AI_ADMIN_DB_PATH")
        os.environ["GOLD_AI_ADMIN_DB_PATH"] = str(Path(self.tmp.name) / "admin.sqlite3")
        bot.bot_performance_bridge.initialize()
        self.old = (bot.STATE_FILE, bot.PERSISTENCE_GUARD, bot.active_trade,
                    bot.last_signal_candle, bot.PUBLIC_SIGNALS_SENT, bot.PUBLIC_SIGNALS_DATE)
        bot.STATE_FILE = str(Path(self.tmp.name) / "state.json")
        bot.PERSISTENCE_GUARD = TradingPersistenceGuard()
        bot.active_trade = None
        bot.last_signal_candle = None
        bot.PUBLIC_SIGNALS_SENT = 0
        bot.PUBLIC_SIGNALS_DATE = None

    def tearDown(self):
        (bot.STATE_FILE, bot.PERSISTENCE_GUARD, bot.active_trade,
         bot.last_signal_candle, bot.PUBLIC_SIGNALS_SENT, bot.PUBLIC_SIGNALS_DATE) = self.old
        if self.old_db_path is None:
            os.environ.pop("GOLD_AI_ADMIN_DB_PATH", None)
        else:
            os.environ["GOLD_AI_ADMIN_DB_PATH"] = self.old_db_path
        self.tmp.cleanup()
        sys.modules.pop("bot", None)

    def test_vip_accepted_then_client_error_halts_before_public_send(self):
        accepted = {"count": 0}
        async def accepted_but_response_lost(**kwargs):
            accepted["count"] += 1
            raise TimeoutError("response lost after Telegram accepted request")
        sender = mock.AsyncMock(side_effect=accepted_but_response_lost)
        app = SimpleNamespace(bot=SimpleNamespace(send_message=sender))
        result = {"signal":"BUY", "entry":2001.0, "entry_zone":[2000.0,2002.0],
                  "stop_loss":1991.0, "take_profit":[2011.0,2016.0,2021.0],
                  "rsi":55, "atr":3.2}
        with self.assertRaises(bot.PersistenceError):
            asyncio.run(bot.publish_signal(app, result, "2026-12-14T10:00:00+00:00", 2001.0))
        self.assertEqual(accepted["count"], 1)
        self.assertEqual(sender.await_count, 1)
        self.assertTrue(bot.PERSISTENCE_GUARD.failed)
        self.assertTrue(failure_marker_path(bot.STATE_FILE).exists())
        self.assertIsNotNone(bot.active_trade)
        self.assertEqual(bot.active_trade["entry_delivery_status"], "pending")

    def test_signal_log_does_not_expose_channel_or_message_ids(self):
        sender = mock.AsyncMock(side_effect=[
            SimpleNamespace(message_id=101),
            SimpleNamespace(message_id=202),
        ])
        app = SimpleNamespace(bot=SimpleNamespace(send_message=sender))
        result = {
            "signal": "BUY", "entry": 2001.0, "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0, "take_profit": [2011.0, 2016.0, 2021.0],
            "rsi": 55, "atr": 3.2,
        }
        output = StringIO()
        with redirect_stdout(output):
            asyncio.run(bot.publish_signal(
                app, result, "2026-12-14T10:00:00+00:00", 2001.0
            ))
        rendered = output.getvalue()
        self.assertIn("Original signal publication references saved.", rendered)
        self.assertNotIn("101", rendered)
        self.assertNotIn("202", rendered)
        self.assertNotIn(str(bot.PUBLIC_CHANNEL), rendered)
        self.assertNotIn(str(bot.VIP_CHANNEL), rendered)
        self.assertEqual(sender.await_count, 2)

    def test_trade_result_accepted_then_client_error_stops_other_channel(self):
        bot.active_trade = {"message_ids": {str(bot.VIP_CHANNEL): 101}}
        accepted = {"count": 0}
        async def accepted_but_response_lost(**kwargs):
            accepted["count"] += 1
            raise ConnectionError("connection dropped after remote acceptance")
        sender = mock.AsyncMock(side_effect=accepted_but_response_lost)
        app = SimpleNamespace(bot=SimpleNamespace(send_message=sender))
        with self.assertRaises(bot.PersistenceError):
            asyncio.run(bot.send_trade_alert(app, "result text"))
        self.assertEqual(accepted["count"], 1)
        self.assertEqual(sender.await_count, 1)
        self.assertTrue(bot.PERSISTENCE_GUARD.failed)
        self.assertTrue(failure_marker_path(bot.STATE_FILE).exists())


if __name__ == "__main__":
    unittest.main()
