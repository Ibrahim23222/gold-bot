"""Regression tests for Telegram accepted-then-client-error ambiguity."""
import asyncio
import importlib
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
        self.assertIsNone(bot.active_trade)

    def test_trade_result_accepted_then_client_error_stops_other_channel(self):
        bot.active_trade = {"message_ids": {}}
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
