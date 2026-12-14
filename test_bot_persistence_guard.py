import asyncio
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from state_persistence import (
    PersistenceError,
    TradingPersistenceGuard,
    ensure_no_failure_marker,
    failure_marker_path,
)


def import_bot_with_telegram_stubs():
    telegram = types.ModuleType("telegram")

    class Update:
        pass

    class ReplyParameters:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    telegram.Update = Update
    telegram.ReplyParameters = ReplyParameters

    telegram_ext = types.ModuleType("telegram.ext")

    class Application:
        pass

    class CommandHandler:
        pass

    class ContextTypes:
        DEFAULT_TYPE = object

    telegram_ext.Application = Application
    telegram_ext.CommandHandler = CommandHandler
    telegram_ext.ContextTypes = ContextTypes

    with mock.patch.dict(
        sys.modules,
        {"telegram": telegram, "telegram.ext": telegram_ext},
    ):
        sys.modules.pop("bot", None)
        return importlib.import_module("bot")


bot = import_bot_with_telegram_stubs()


class BotPersistenceFailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmp.name) / "gold_ai_state.json"
        self.old_state_file = bot.STATE_FILE
        self.old_guard = bot.PERSISTENCE_GUARD
        self.old_active_trade = bot.active_trade
        self.old_last_signal_candle = bot.last_signal_candle
        self.old_public_count = bot.PUBLIC_SIGNALS_SENT
        self.old_public_date = bot.PUBLIC_SIGNALS_DATE

        bot.STATE_FILE = str(self.state_path)
        bot.PERSISTENCE_GUARD = TradingPersistenceGuard()
        bot.active_trade = None
        bot.last_signal_candle = None
        bot.PUBLIC_SIGNALS_SENT = 0
        bot.PUBLIC_SIGNALS_DATE = None

    def tearDown(self):
        bot.STATE_FILE = self.old_state_file
        bot.PERSISTENCE_GUARD = self.old_guard
        bot.active_trade = self.old_active_trade
        bot.last_signal_candle = self.old_last_signal_candle
        bot.PUBLIC_SIGNALS_SENT = self.old_public_count
        bot.PUBLIC_SIGNALS_DATE = self.old_public_date
        self.tmp.cleanup()
        sys.modules.pop("bot", None)

    def test_save_failure_latches_bot_and_writes_startup_block_marker(self):
        with mock.patch.object(
            bot, "atomic_write_json", side_effect=PersistenceError("disk failed")
        ):
            with self.assertRaises(PersistenceError):
                bot.save_state()

        self.assertTrue(bot.PERSISTENCE_GUARD.failed)
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())
        with self.assertRaises(PersistenceError):
            ensure_no_failure_marker(str(self.state_path))

    def test_latched_bot_rejects_price_trade_and_signal_processing(self):
        bot.PERSISTENCE_GUARD.trip(OSError("previous disk failure"))

        with self.assertRaises(PersistenceError):
            asyncio.run(bot.process_price({"mid": 2000.0}, None))

        with self.assertRaises(PersistenceError):
            asyncio.run(bot.check_active_trade(None, 2000.0))

        with self.assertRaises(PersistenceError):
            asyncio.run(bot.publish_signal(None, {}, "2026-12-14T00:00:00+00:00", 2000.0))

    def test_latched_save_does_not_attempt_another_write(self):
        bot.PERSISTENCE_GUARD.trip(OSError("previous disk failure"))
        with mock.patch.object(bot, "atomic_write_json") as writer:
            with self.assertRaises(PersistenceError):
                bot.save_state()
        writer.assert_not_called()

    def test_market_monitor_does_not_start_or_reconnect_after_latch(self):
        bot.PERSISTENCE_GUARD.trip(OSError("previous disk failure"))
        with mock.patch.object(bot.asyncio, "create_subprocess_exec") as spawn:
            with self.assertRaises(PersistenceError):
                asyncio.run(bot.monitor_market_data(None))
        spawn.assert_not_called()

    def test_shutdown_skips_state_write_after_latch(self):
        bot.PERSISTENCE_GUARD.trip(OSError("previous disk failure"))
        with mock.patch.object(bot, "atomic_write_json") as writer:
            asyncio.run(bot.post_shutdown(types.SimpleNamespace(bot_data={})))
        writer.assert_not_called()

    def test_startup_refuses_to_load_state_while_marker_exists(self):
        bot.write_failure_marker(str(self.state_path), "unresolved lifecycle write")
        with self.assertRaises(PersistenceError):
            bot.load_state()
