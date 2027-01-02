import asyncio
import importlib
import logging
import os
import json
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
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
        self.old_admin_db_path = os.environ.get("GOLD_AI_ADMIN_DB_PATH")
        os.environ["GOLD_AI_ADMIN_DB_PATH"] = str(Path(self.tmp.name) / "admin.sqlite3")
        bot.bot_performance_bridge.initialize()
        self.state_path = Path(self.tmp.name) / "gold_ai_state.json"
        self.old_state_file = bot.STATE_FILE
        self.old_guard = bot.PERSISTENCE_GUARD
        self.old_active_trade = bot.active_trade
        self.old_last_signal_candle = bot.last_signal_candle
        self.old_public_count = bot.PUBLIC_SIGNALS_SENT
        self.old_public_date = bot.PUBLIC_SIGNALS_DATE
        self.old_candles = bot.CANDLES
        self.old_current_candle = bot.current_candle
        self.old_market_builder = bot.MARKET_CANDLE_BUILDER
        self.old_market_gap_guard = bot.MARKET_GAP_GUARD
        self.old_smc_ict_candles = bot.SMC_ICT_CANDLES
        self.old_smc_ict_last_refresh = bot.SMC_ICT_LAST_REFRESH
        self.old_last_analyzed_m5 = bot.LAST_ANALYZED_M5_CANDLE

        bot.CANDLES = []
        bot.current_candle = None
        bot.SMC_ICT_CANDLES = None
        bot.SMC_ICT_LAST_REFRESH = None
        bot.LAST_ANALYZED_M5_CANDLE = None
        bot.MARKET_CANDLE_BUILDER = bot.MinuteCandleBuilder("XAUUSD")
        bot.MARKET_GAP_GUARD = bot.MarketGapGuard("XAUUSD")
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
        bot.CANDLES = self.old_candles
        bot.current_candle = self.old_current_candle
        bot.MARKET_CANDLE_BUILDER = self.old_market_builder
        bot.MARKET_GAP_GUARD = self.old_market_gap_guard
        bot.SMC_ICT_CANDLES = self.old_smc_ict_candles
        bot.SMC_ICT_LAST_REFRESH = self.old_smc_ict_last_refresh
        bot.LAST_ANALYZED_M5_CANDLE = self.old_last_analyzed_m5
        if self.old_admin_db_path is None:
            os.environ.pop("GOLD_AI_ADMIN_DB_PATH", None)
        else:
            os.environ["GOLD_AI_ADMIN_DB_PATH"] = self.old_admin_db_path
        self.tmp.cleanup()
        sys.modules.pop("bot", None)


    def test_load_state_restores_active_trade_quota_and_duplicate_signal_guard(self):
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "current_stop": 2001.0,
            "targets": [2011.0, 2016.0, 2021.0],
            "next_target": 1,
            "protection_stage": 1,
            "message_ids": {"-100vip": 101, "-100public": 202},
            "ledger_trade_id": bot.bot_performance_bridge.record_signal({
                "signal": "BUY", "entry": 2001.0, "entry_zone": [2000.0, 2002.0],
                "stop_loss": 1991.0, "take_profit": [2011.0, 2016.0, 2021.0],
            }, "2026-12-14T10:00:00+00:00"),
        }
        bot.last_signal_candle = "2026-12-14T10:00:00+00:00"
        bot.PUBLIC_SIGNALS_SENT = 2
        bot.PUBLIC_SIGNALS_DATE = date(2026, 12, 14)
        bot.save_state()

        bot.active_trade = None
        bot.last_signal_candle = None
        bot.PUBLIC_SIGNALS_SENT = 0
        bot.PUBLIC_SIGNALS_DATE = None
        bot.load_state()

        self.assertEqual(bot.active_trade["direction"], "BUY")
        self.assertEqual(bot.active_trade["current_stop"], 2001.0)
        self.assertEqual(bot.active_trade["next_target"], 1)
        self.assertEqual(bot.active_trade["protection_stage"], 1)
        self.assertEqual(bot.active_trade["message_ids"], {"-100vip": 101, "-100public": 202})
        self.assertEqual(bot.last_signal_candle, "2026-12-14T10:00:00+00:00")
        self.assertEqual(bot.PUBLIC_SIGNALS_SENT, 2)
        self.assertEqual(bot.PUBLIC_SIGNALS_DATE, date(2026, 12, 14))


    def test_live_bot_signal_target_and_tp1_be_flow_reaches_public_vip_reports(self):
        from datetime import datetime, timezone
        import performance_reports

        next_message_id = {"value": 1000}

        def accepted_message(**kwargs):
            next_message_id["value"] += 1
            return SimpleNamespace(message_id=next_message_id["value"])

        app = SimpleNamespace(bot=SimpleNamespace(
            send_message=mock.AsyncMock(side_effect=accepted_message),
            forward_message=mock.AsyncMock(side_effect=accepted_message),
        ))
        result = {
            "signal": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "take_profit": [2011.0, 2016.0, 2021.0],
            "rsi": 55,
            "atr": 2.0,
        }
        asyncio.run(bot.publish_signal(
            app, result, "2026-12-15T07:00:00+00:00", 2001.0
        ))
        trade_id = bot.active_trade["ledger_trade_id"]

        asyncio.run(bot.check_active_trade(app, 2011.0))
        self.assertEqual(bot.active_trade["protection_stage"], 1)
        asyncio.run(bot.check_active_trade(app, 2001.0))
        self.assertIsNone(bot.active_trade)

        history = bot.bot_performance_bridge.list_trade_history(limit=10)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["id"], trade_id)
        self.assertEqual(history[0]["final_outcome"], "TP1_BE")
        final_deliveries = [
            row for row in history[0]["notifications"]
            if row["notification_type"] == "final_result"
        ]
        self.assertEqual({row["channel_type"] for row in final_deliveries}, {"vip", "public"})
        self.assertTrue(all(row["status"] == "sent" for row in final_deliveries))

        report = performance_reports.aggregate_report(
            channel_type="public", period_type="daily",
            now=datetime.now(timezone.utc),
        )
        self.assertEqual(report["total_trades"], 1)
        self.assertEqual(report["winning_trades"], 1)
        self.assertEqual(report["profit_points"], 100)
        self.assertEqual(report["net_points"], 100)

    def test_persistence_failure_logs_do_not_include_exception_details(self):
        secret_detail = "SENSITIVE_FILESYSTEM_PATH_OR_TOKEN"
        with self.assertLogs(level="CRITICAL") as captured:
            with mock.patch.object(
                bot, "atomic_write_json",
                side_effect=PersistenceError(secret_detail),
            ):
                with self.assertRaises(PersistenceError):
                    bot.save_state()

        combined = "\\n".join(captured.output)
        self.assertNotIn(secret_detail, combined)
        self.assertIn("error_type=PersistenceError", combined)

    def test_startup_failure_log_does_not_include_exception_details(self):
        from startup_guard import StartupStateBlocked

        secret_detail = "SENSITIVE_STATE_PATH_OR_CONTENT"
        with self.assertLogs(level="ERROR") as captured:
            with mock.patch.object(bot, "StartupStateBlocked", StartupStateBlocked):
                with mock.patch.object(bot, "ensure_no_failure_marker"):
                    with mock.patch.object(
                        bot, "require_valid_startup_state",
                        side_effect=StartupStateBlocked(secret_detail),
                    ):
                        with self.assertRaisesRegex(RuntimeError, "startup blocked"):
                            bot.load_state()

        combined = "\\n".join(captured.output)
        self.assertNotIn(secret_detail, combined)
        self.assertIn("StartupStateBlocked", combined)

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

    def test_daily_quota_reset_failure_blocks_before_any_signal_send(self):
        bot.PUBLIC_SIGNALS_DATE = None
        app = SimpleNamespace(
            bot=SimpleNamespace(send_message=mock.AsyncMock())
        )
        result = {
            "signal": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "take_profit": [2011.0, 2016.0, 2021.0],
            "rsi": 55,
            "atr": 3.2,
        }
        with mock.patch.object(
            bot, "atomic_write_json", side_effect=PersistenceError("quota save failed")
        ):
            with self.assertRaises(PersistenceError):
                asyncio.run(
                    bot.publish_signal(app, result, "2026-12-14T10:00:00+00:00", 2001.0)
                )
        app.bot.send_message.assert_not_awaited()
        self.assertTrue(bot.PERSISTENCE_GUARD.failed)
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())

    def test_entry_state_failure_after_channel_delivery_latches_and_marks_uncertain(self):
        bot.PUBLIC_SIGNALS_DATE = None
        app = SimpleNamespace(
            bot=SimpleNamespace(
                send_message=mock.AsyncMock(
                    side_effect=[
                        SimpleNamespace(message_id=111),
                        SimpleNamespace(message_id=222),
                    ]
                )
            )
        )
        result = {
            "signal": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "take_profit": [2011.0, 2016.0, 2021.0],
            "rsi": 55,
            "atr": 3.2,
        }
        real_writer = bot.atomic_write_json
        writes = {"count": 0}

        def fail_third_write(path, state):
            writes["count"] += 1
            if writes["count"] == 3:
                raise PersistenceError("entry state write failed")
            return real_writer(path, state)

        with mock.patch.object(bot, "atomic_write_json", side_effect=fail_third_write):
            with self.assertRaises(PersistenceError):
                asyncio.run(
                    bot.publish_signal(app, result, "2026-12-14T10:00:00+00:00", 2001.0)
                )

        self.assertEqual(writes["count"], 3)
        # VIP accepted the message, but persisting that acknowledgement failed.
        # Public delivery must not proceed; the saved pending state is quarantined.
        self.assertEqual(app.bot.send_message.await_count, 1)
        self.assertIsNotNone(bot.active_trade)
        # In-memory state reflects the uncertain VIP acknowledgement; the
        # last durable snapshot remains pending and the failure marker blocks restart.
        self.assertEqual(bot.active_trade["entry_delivery_status"], "vip_sent")
        self.assertTrue(bot.PERSISTENCE_GUARD.failed)
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())
        persisted = __import__("json").loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNotNone(persisted["active_trade"])
        self.assertEqual(persisted["active_trade"]["entry_delivery_status"], "pending")

    def test_tp1_combined_alert_precedes_protection_state_failure(self):
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2000.0,
            "entry_zone": [1999.0, 2001.0],
            "stop_loss": 1990.0,
            "current_stop": 1990.0,
            "targets": [2010.0, 2015.0, 2020.0],
            "next_target": 0,
            "protection_stage": 0,
            "message_ids": {},
        }
        with mock.patch.object(bot, "send_trade_alert", new=mock.AsyncMock()) as alert:
            with mock.patch.object(
                bot, "atomic_write_json", side_effect=PersistenceError("TP1 state failed")
            ):
                with self.assertRaises(PersistenceError):
                    asyncio.run(bot.check_active_trade(None, 2011.0))
        self.assertEqual(bot.active_trade["next_target"], 1)
        self.assertEqual(bot.active_trade["protection_stage"], 1)
        self.assertEqual(bot.active_trade["current_stop"], 2000.0)
        self.assertEqual(alert.await_count, 1)
        self.assertIn("تم رفع وقف الخسارة إلى نقطة الدخول (BE)", alert.await_args.args[1])
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())

    def test_tp2_combined_alert_precedes_protection_state_failure(self):
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2000.0,
            "entry_zone": [1999.0, 2001.0],
            "stop_loss": 1990.0,
            "current_stop": 2000.0,
            "targets": [2010.0, 2015.0, 2020.0],
            "next_target": 1,
            "protection_stage": 1,
            "message_ids": {},
        }
        with mock.patch.object(bot, "send_trade_alert", new=mock.AsyncMock()) as alert:
            with mock.patch.object(
                bot, "atomic_write_json", side_effect=PersistenceError("TP2 state failed")
            ):
                with self.assertRaises(PersistenceError):
                    asyncio.run(bot.check_active_trade(None, 2016.0))
        self.assertEqual(bot.active_trade["next_target"], 2)
        self.assertEqual(bot.active_trade["protection_stage"], 2)
        self.assertEqual(bot.active_trade["current_stop"], 2010.0)
        self.assertEqual(alert.await_count, 1)
        self.assertIn("تم تحديث مستوى الحماية للصفقة إلى TP1", alert.await_args.args[1])
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())

    def test_shutdown_save_failure_is_caught_and_marked(self):
        with mock.patch.object(
            bot, "atomic_write_json", side_effect=PersistenceError("shutdown write failed")
        ):
            asyncio.run(bot.post_shutdown(types.SimpleNamespace(bot_data={})))
        self.assertTrue(bot.PERSISTENCE_GUARD.failed)
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())

    def test_stop_loss_close_state_failure_latches_after_result_alert(self):
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2000.0,
            "entry_zone": [1999.0, 2001.0],
            "stop_loss": 1990.0,
            "current_stop": 1990.0,
            "targets": [2010.0, 2015.0, 2020.0],
            "next_target": 0,
            "protection_stage": 0,
            "message_ids": {},
        }
        with mock.patch.object(bot, "send_trade_alert", new=mock.AsyncMock()) as alert:
            with mock.patch.object(
                bot, "atomic_write_json", side_effect=PersistenceError("close state failed")
            ):
                with self.assertRaises(PersistenceError):
                    asyncio.run(bot.check_active_trade(None, 1989.0))
        self.assertIsNone(bot.active_trade)
        alert.assert_awaited_once()
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())

    def test_final_trade_close_state_failure_latches_after_final_alert(self):
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2000.0,
            "entry_zone": [1999.0, 2001.0],
            "stop_loss": 1990.0,
            "current_stop": 1990.0,
            "targets": [2010.0, 2015.0, 2020.0],
            "next_target": 3,
            "protection_stage": 2,
            "message_ids": {},
        }
        with mock.patch.object(bot, "send_trade_alert", new=mock.AsyncMock()) as alert:
            with mock.patch.object(
                bot, "atomic_write_json", side_effect=PersistenceError("final state failed")
            ):
                with self.assertRaises(PersistenceError):
                    asyncio.run(bot.check_active_trade(None, 2000.0))
        self.assertIsNone(bot.active_trade)
        alert.assert_awaited_once()
        self.assertTrue(failure_marker_path(str(self.state_path)).exists())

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


    def test_post_init_does_not_send_channel_notice_by_default(self):
        app = types.SimpleNamespace(bot_data={})
        with mock.patch.dict("os.environ", {"GOLD_AI_SEND_STARTUP_NOTICE": "0"}):
            with mock.patch.object(bot, "test_channels", new=mock.AsyncMock()) as notice:
                with mock.patch.object(bot.asyncio, "create_task") as create_task:
                    asyncio.run(bot.post_init(app))
        notice.assert_not_awaited()
        self.assertEqual(create_task.call_count, 3)

    def test_post_init_sends_channel_notice_only_when_explicitly_enabled(self):
        app = types.SimpleNamespace(bot_data={})
        with mock.patch.dict("os.environ", {"GOLD_AI_SEND_STARTUP_NOTICE": "1"}):
            with mock.patch.object(bot, "test_channels", new=mock.AsyncMock()) as notice:
                with mock.patch.object(bot.asyncio, "create_task"):
                    asyncio.run(bot.post_init(app))
        notice.assert_awaited_once_with(app)


    def _mock_biquote_history(self, bars):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps({"bars": bars}, allow_nan=True).encode("utf-8")
        return mock.patch.object(bot.urllib.request, "urlopen", return_value=Response())

    def _valid_history_bars(self):
        start = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
        return [
            {
                "openTime": (start + timedelta(minutes=i)).isoformat().replace("+00:00", "Z"),
                "open": 2000.0, "high": 2002.0, "low": 1999.0, "close": 2001.0,
                "isOpen": False,
            }
            for i in range(200)
        ]

    def test_historical_loader_accepts_only_200_contiguous_valid_closed_candles(self):
        bars = self._valid_history_bars()
        with self._mock_biquote_history(bars):
            candles = bot.load_historical_candles()
        self.assertEqual(len(candles), 200)
        self.assertEqual(
            datetime.fromisoformat(candles[-1]["time"]) - datetime.fromisoformat(candles[0]["time"]),
            timedelta(minutes=199),
        )

    def test_historical_loader_rejects_naive_or_unaligned_timestamps(self):
        bars = self._valid_history_bars()
        bars[10]["openTime"] = "2026-12-14T10:10:00"
        with self._mock_biquote_history(bars):
            with self.assertRaisesRegex(RuntimeError, "must include a timezone"):
                bot.load_historical_candles()

        bars = self._valid_history_bars()
        bars[10]["openTime"] = "2026-12-14T10:10:15Z"
        with self._mock_biquote_history(bars):
            with self.assertRaisesRegex(RuntimeError, "align to a UTC minute"):
                bot.load_historical_candles()

    def test_historical_loader_rejects_missing_minute_without_automatic_backfill(self):
        bars = self._valid_history_bars()
        bars.pop(100)
        extra = self._valid_history_bars()[-1].copy()
        extra["openTime"] = "2026-12-14T13:20:00Z"
        bars.append(extra)
        with self._mock_biquote_history(bars):
            with mock.patch("biquote_history.urlopen") as backfill_fetch:
                with self.assertRaisesRegex(RuntimeError, "automatic backfill is disabled"):
                    bot.load_historical_candles()
        backfill_fetch.assert_not_called()

    def test_history_failure_falls_back_to_empty_live_collection(self):
        with mock.patch.object(
            bot, "load_historical_candles",
            side_effect=RuntimeError("history gap"),
        ):
            with self.assertLogs(level="ERROR"):
                self.assertEqual(bot.load_historical_candles_or_empty(), [])

    def test_historical_loader_rejects_missing_or_ambiguous_closed_state(self):
        for bad_value in (None, "false", 0, 1):
            bars = self._valid_history_bars()
            bars[25]["isOpen"] = bad_value
            with self._mock_biquote_history(bars):
                with self.assertRaisesRegex(RuntimeError, "explicit closed-state"):
                    bot.load_historical_candles()

        bars = self._valid_history_bars()
        del bars[25]["isOpen"]
        with self._mock_biquote_history(bars):
            with self.assertRaisesRegex(RuntimeError, "explicit closed-state"):
                bot.load_historical_candles()

    def test_historical_loader_rejects_non_object_candle_record(self):
        bars = self._valid_history_bars()
        bars[25] = None
        with self._mock_biquote_history(bars):
            with self.assertRaisesRegex(RuntimeError, "malformed candle record"):
                bot.load_historical_candles()

    def test_historical_loader_rejects_boolean_and_string_ohlc(self):
        for field in ("open", "high", "low", "close"):
            bars = self._valid_history_bars()
            bars[20][field] = True
            with self.subTest(field=field, value=True), self._mock_biquote_history(bars):
                with self.assertRaisesRegex(RuntimeError, "must be JSON numbers"):
                    bot.load_historical_candles()

        bars = self._valid_history_bars()
        bars[20]["close"] = "2001.0"
        with self._mock_biquote_history(bars):
            with self.assertRaisesRegex(RuntimeError, "must be JSON numbers"):
                bot.load_historical_candles()

    def test_historical_loader_rejects_non_finite_ohlc(self):
        bars = self._valid_history_bars()
        bars[20]["high"] = float("nan")
        with self._mock_biquote_history(bars):
            with self.assertRaisesRegex(RuntimeError, "non-finite"):
                bot.load_historical_candles()


    @staticmethod
    def _live_tick(timestamp, mid=2000.0, received_at=None):
        return {
            "symbol": "XAUUSD",
            "timestamp": timestamp,
            "received_at": received_at or timestamp,
            "bid": mid - 0.1,
            "ask": mid + 0.1,
            "mid": mid,
        }

    def _seed_history(self, last_time="2026-12-14T10:00:00Z"):
        bot.CANDLES = [{
            "time": last_time,
            "open": 1999.0,
            "high": 2001.0,
            "low": 1998.0,
            "close": 2000.0,
        }]

    def test_live_candle_uses_provider_timestamp_not_local_receive_time(self):
        self._seed_history()
        tick = self._live_tick(
            "2026-12-14T10:01:10Z",
            received_at="2026-12-14T10:05:10Z",
        )
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()):
            asyncio.run(bot.process_price(tick, None))
        self.assertEqual(bot.current_candle["open_time_utc"], "2026-12-14T10:01:00Z")
        self.assertFalse(bot.MARKET_GAP_GUARD.paused)

    def _prepare_fresh_m5_analysis_window(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        boundary = now.replace(second=0, microsecond=0)
        boundary -= timedelta(minutes=boundary.minute % 5)
        history_end = boundary - timedelta(minutes=2)
        bot.CANDLES = [
            {
                "time": (history_end - timedelta(minutes=199 - i)).isoformat().replace("+00:00", "Z"),
                "open": 1999.0, "high": 2001.0, "low": 1998.0, "close": 2000.0,
            }
            for i in range(200)
        ]
        m5 = [
            {
                "time": (boundary - timedelta(minutes=5 * (200 - i))).isoformat().replace("+00:00", "Z"),
                "open": 1999.0, "high": 2001.0, "low": 1998.0, "close": 2000.0,
            }
            for i in range(200)
        ]
        bot.SMC_ICT_CANDLES = {"H1": [], "M15": [], "M5": m5}
        bot.SMC_ICT_LAST_REFRESH = datetime.now(timezone.utc)
        bot.LAST_ANALYZED_M5_CANDLE = None
        return boundary, m5

    def test_live_entry_analysis_uses_closed_m5_once_and_never_repeats_same_bar(self):
        boundary, m5 = self._prepare_fresh_m5_analysis_window()
        first_tick = self._live_tick((boundary - __import__("datetime").timedelta(minutes=1) + __import__("datetime").timedelta(seconds=10)).isoformat().replace("+00:00", "Z"))
        closing_tick = self._live_tick((boundary + __import__("datetime").timedelta(seconds=10)).isoformat().replace("+00:00", "Z"))
        next_tick = self._live_tick((boundary + __import__("datetime").timedelta(minutes=1, seconds=10)).isoformat().replace("+00:00", "Z"))
        analysis_result = {"signal": "WAIT"}
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()):
            with mock.patch.object(bot, "analyze_gold", return_value=analysis_result) as analyze:
                with mock.patch.object(bot, "publish_signal", new=mock.AsyncMock()) as publish:
                    asyncio.run(bot.process_price(first_tick, None))
                    asyncio.run(bot.process_price(closing_tick, None))
                    analyze.assert_called_once()
                    supplied_m5 = analyze.call_args.args[0]
                    self.assertEqual(
                        [bar["time"] for bar in supplied_m5],
                        [bar["time"] for bar in m5],
                    )
                    self.assertEqual(analyze.call_args.kwargs["mtf_candles"], bot.SMC_ICT_CANDLES)
                    self.assertEqual(
                        bot.LAST_ANALYZED_M5_CANDLE,
                        m5[-1]["time"],
                    )
                    publish.assert_awaited_once_with(
                        None, analysis_result, m5[-1]["time"], closing_tick["mid"]
                    )
                    asyncio.run(bot.process_price(next_tick, None))
                    analyze.assert_called_once()
                    publish.assert_awaited_once()

    def test_failed_m5_analysis_does_not_consume_bar_and_retries_next_cycle(self):
        boundary, m5 = self._prepare_fresh_m5_analysis_window()
        first_tick = self._live_tick((boundary - __import__("datetime").timedelta(minutes=1) + __import__("datetime").timedelta(seconds=10)).isoformat().replace("+00:00", "Z"))
        closing_tick = self._live_tick((boundary + __import__("datetime").timedelta(seconds=10)).isoformat().replace("+00:00", "Z"))
        retry_tick = self._live_tick((boundary + __import__("datetime").timedelta(minutes=1, seconds=10)).isoformat().replace("+00:00", "Z"))
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()):
            with mock.patch.object(
                bot, "analyze_gold",
                side_effect=[RuntimeError("simulated analysis failure"), {"signal": "WAIT"}],
            ) as analyze:
                with mock.patch.object(bot, "publish_signal", new=mock.AsyncMock()) as publish:
                    asyncio.run(bot.process_price(first_tick, None))
                    with self.assertRaisesRegex(RuntimeError, "simulated analysis failure"):
                        asyncio.run(bot.process_price(closing_tick, None))
                    self.assertIsNone(bot.LAST_ANALYZED_M5_CANDLE)
                    asyncio.run(bot.process_price(retry_tick, None))
                    self.assertEqual(analyze.call_count, 2)
                    self.assertEqual(bot.LAST_ANALYZED_M5_CANDLE, m5[-1]["time"])
                    publish.assert_awaited_once()

    def test_entry_zone_miss_retries_same_closed_m5_until_zone_is_reached(self):
        boundary, m5 = self._prepare_fresh_m5_analysis_window()
        first_tick = self._live_tick(
            (boundary - timedelta(minutes=1) + timedelta(seconds=10)).isoformat().replace("+00:00", "Z"),
            mid=1999.0,
        )
        first_analysis_tick = self._live_tick(
            (boundary + timedelta(seconds=10)).isoformat().replace("+00:00", "Z"),
            mid=1998.0,
        )
        retry_tick = self._live_tick(
            (boundary + timedelta(minutes=1, seconds=10)).isoformat().replace("+00:00", "Z"),
            mid=2000.0,
        )
        analysis_result = {"signal": "BUY", "entry_zone": [1999.5, 2000.5]}
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()):
            with mock.patch.object(bot, "analyze_gold", return_value=analysis_result) as analyze:
                with mock.patch.object(
                    bot, "publish_signal", new=mock.AsyncMock(side_effect=[False, True])
                ) as publish:
                    asyncio.run(bot.process_price(first_tick, None))
                    asyncio.run(bot.process_price(first_analysis_tick, None))
                    self.assertIsNone(bot.LAST_ANALYZED_M5_CANDLE)
                    asyncio.run(bot.process_price(retry_tick, None))

        self.assertEqual(analyze.call_count, 2)
        self.assertEqual(bot.LAST_ANALYZED_M5_CANDLE, m5[-1]["time"])
        self.assertEqual(publish.await_count, 2)
        self.assertEqual(publish.await_args_list[0].args[2], m5[-1]["time"])
        self.assertEqual(publish.await_args_list[1].args[2], m5[-1]["time"])

    def test_publish_signal_does_not_consume_m5_when_live_price_is_outside_zone(self):
        result = {
            "signal": "BUY",
            "entry": 2000.0,
            "entry_zone": [1999.5, 2000.5],
            "stop_loss": 1990.0,
            "take_profit": [2010.0, 2015.0, 2020.0],
            "rsi": 55,
            "atr": 2.0,
        }
        with self.assertLogs(level="INFO"):
            consumed = asyncio.run(
                bot.publish_signal(None, result, "2026-12-29T10:00:00Z", 2001.0)
            )
        self.assertIs(consumed, False)

    def test_daily_maintenance_gap_does_not_pause_feed_guard(self):
        self._seed_history()
        bot.CANDLES[-1]["time"] = "2026-12-15T20:58:00Z"
        first = self._live_tick("2026-12-15T20:59:10Z")
        reopen = self._live_tick("2026-12-15T22:00:10Z", mid=2001.0)
        after_reopen = self._live_tick("2026-12-15T22:01:10Z", mid=2002.0)
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()) as monitor:
            with mock.patch.object(bot, "analyze_gold") as analyze:
                asyncio.run(bot.process_price(first, None))
                asyncio.run(bot.process_price(reopen, None))
                asyncio.run(bot.process_price(after_reopen, None))
        self.assertFalse(bot.MARKET_GAP_GUARD.paused)
        self.assertEqual(len(bot.CANDLES), 1)
        self.assertEqual(bot.CANDLES[0]["time"], "2026-12-15T22:00:00Z")
        self.assertEqual(monitor.await_count, 3)
        self.assertIsNone(monitor.await_args_list[1].args[2])
        analyze.assert_not_called()

    def test_scheduled_weekend_closure_does_not_trip_market_gap_guard(self):
        self._seed_history()
        bot.CANDLES[-1]["time"] = "2026-12-11T21:59:00Z"
        tick = self._live_tick("2026-12-13T23:00:10Z")
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()) as monitor:
            with mock.patch.object(bot, "analyze_gold") as analyze:
                asyncio.run(bot.process_price(tick, None))
        self.assertFalse(bot.MARKET_GAP_GUARD.paused)
        self.assertEqual(bot.CANDLES, [])
        self.assertEqual(bot.current_candle["open_time_utc"], "2026-12-13T23:00:00Z")
        monitor.assert_awaited_once_with(None, 2000.0, bot.CANDLES)
        analyze.assert_not_called()

    def test_startup_history_to_live_gap_discards_stale_baseline(self):
        self._seed_history()
        tick = self._live_tick("2026-12-14T10:03:10Z")
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()) as monitor:
            with mock.patch.object(bot, "analyze_gold") as analyze:
                asyncio.run(bot.process_price(tick, None))
        self.assertEqual(bot.CANDLES, [])
        self.assertTrue(bot.MARKET_GAP_GUARD.paused)
        self.assertEqual(
            bot.MARKET_GAP_GUARD.pending_gap["gap_from_utc"],
            "2026-12-14T10:01:00+00:00",
        )
        self.assertEqual(bot.current_candle["open_time_utc"], "2026-12-14T10:03:00Z")
        monitor.assert_awaited_once_with(None, 2000.0, None)
        analyze.assert_not_called()

    def test_reconnect_gap_pauses_entries_until_controlled_restart(self):
        self._seed_history()
        first = self._live_tick("2026-12-14T10:01:10Z")
        gap_tick = self._live_tick("2026-12-14T10:04:10Z", mid=2002.0)
        next_tick = self._live_tick("2026-12-14T10:05:10Z", mid=2003.0)
        second_gap = self._live_tick("2026-12-14T10:08:10Z", mid=2004.0)
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()) as monitor:
            with mock.patch.object(bot, "analyze_gold") as analyze:
                asyncio.run(bot.process_price(first, None))
                asyncio.run(bot.process_price(gap_tick, None))
                asyncio.run(bot.process_price(next_tick, None))
                asyncio.run(bot.process_price(second_gap, None))
        self.assertTrue(bot.MARKET_GAP_GUARD.paused)
        self.assertEqual(bot.MARKET_GAP_GUARD.pending_gap["gap_from_utc"],
                         "2026-12-14T10:02:00+00:00")
        self.assertEqual(bot.MARKET_GAP_GUARD.pending_gap["gap_to_utc"],
                         "2026-12-14T10:04:00+00:00")
        self.assertEqual(bot.CANDLES, [])
        self.assertEqual(bot.current_candle["open_time_utc"], "2026-12-14T10:08:00Z")
        self.assertEqual(monitor.await_count, 4)
        self.assertEqual(monitor.await_args_list[0].args[2], bot.CANDLES)
        self.assertIsNone(monitor.await_args_list[1].args[2])
        self.assertIsNone(monitor.await_args_list[2].args[2])
        self.assertIsNone(monitor.await_args_list[3].args[2])
        analyze.assert_not_called()

    def test_active_trade_monitoring_continues_while_history_is_discarded(self):
        self._seed_history()
        bot.MARKET_GAP_GUARD.observe({
            "missing_minutes": 2,
            "gap_from_utc": "2026-12-14T10:01:00Z",
            "gap_to_utc": "2026-12-14T10:03:00Z",
        })
        tick = self._live_tick("2026-12-14T10:03:10Z")
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()) as monitor:
            with mock.patch.object(bot, "analyze_gold") as analyze:
                asyncio.run(bot.process_price(tick, None))
        monitor.assert_awaited_once_with(None, 2000.0, None)
        analyze.assert_not_called()
        self.assertTrue(bot.MARKET_GAP_GUARD.paused)
        self.assertEqual(bot.CANDLES, [])

    def test_out_of_order_tick_is_ignored_before_trade_monitoring(self):
        self._seed_history()
        first = self._live_tick("2026-12-14T10:01:10Z")
        older = self._live_tick("2026-12-14T10:01:05Z", mid=2100.0)
        with mock.patch.object(bot, "check_active_trade", new=mock.AsyncMock()) as monitor:
            asyncio.run(bot.process_price(first, None))
            before = bot.current_candle
            asyncio.run(bot.process_price(older, None))
        monitor.assert_awaited_once_with(None, 2000.0, bot.CANDLES)
        self.assertEqual(bot.current_candle, before)


    def test_signal_pipeline_logs_engine_wait_reason(self):
        result = {"signal": "WAIT", "reason": "SMC/ICT multi-timeframe confirmation missing"}
        with self.assertLogs(level="INFO") as captured:
            asyncio.run(bot.publish_signal(None, result, "2026-12-29T10:00:00Z", 2000.0))
        self.assertTrue(any(
            "SIGNAL_PIPELINE_REJECTED stage=ENGINE" in line
            and "SMC/ICT multi-timeframe confirmation missing" in line
            for line in captured.output
        ))

    def test_signal_pipeline_logs_active_trade_block(self):
        bot.active_trade = {"ledger_trade_id": 77}
        result = {
            "signal": "BUY", "entry": 2000.0, "entry_zone": [1999.5, 2000.5],
            "stop_loss": 1990.0, "take_profit": [2010.0, 2015.0, 2020.0],
            "rsi": 55, "atr": 2.0,
        }
        with self.assertLogs(level="INFO") as captured:
            asyncio.run(bot.publish_signal(None, result, "2026-12-29T10:00:00Z", 2000.0))
        self.assertTrue(any(
            "SIGNAL_PIPELINE_REJECTED stage=ACTIVE_TRADE" in line
            and "ledger_trade_id=77" in line
            for line in captured.output
        ))

    def test_signal_pipeline_logs_duplicate_and_entry_zone_rejections(self):
        result = {
            "signal": "BUY", "entry": 2000.0, "entry_zone": [1999.5, 2000.5],
            "stop_loss": 1990.0, "take_profit": [2010.0, 2015.0, 2020.0],
            "rsi": 55, "atr": 2.0,
        }
        bot.last_signal_candle = "2026-12-29T10:00:00Z"
        with self.assertLogs(level="INFO") as duplicate_logs:
            asyncio.run(bot.publish_signal(None, result, bot.last_signal_candle, 2000.0))
        self.assertTrue(any("stage=DUPLICATE_CANDLE" in line for line in duplicate_logs.output))

        bot.last_signal_candle = None
        with self.assertLogs(level="INFO") as zone_logs:
            asyncio.run(bot.publish_signal(None, result, "2026-12-29T10:05:00Z", 2002.0))
        self.assertTrue(any("stage=ENTRY_ZONE" in line for line in zone_logs.output))


class PublicResultForwardingTests(BotPersistenceFailureTests):
    def test_unpublished_public_entry_forwards_exact_vip_result_once(self):
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "current_stop": 1991.0,
            "targets": [2011.0, 2016.0, 2021.0],
            "next_target": 0,
            "protection_stage": 0,
            "message_ids": {str(bot.VIP_CHANNEL): 101},
        }
        app = SimpleNamespace(bot=SimpleNamespace(
            send_message=mock.AsyncMock(return_value=SimpleNamespace(message_id=501)),
            forward_message=mock.AsyncMock(return_value=SimpleNamespace(message_id=601)),
        ))
        asyncio.run(bot.send_trade_alert(app, "TP1 reached"))
        asyncio.run(bot.send_trade_alert(app, "TP1 reached"))
        app.bot.send_message.assert_awaited_once()
        app.bot.send_message.assert_awaited_with(
            chat_id=bot.VIP_CHANNEL,
            text="TP1 reached",
            reply_parameters=mock.ANY,
        )
        app.bot.forward_message.assert_awaited_once_with(
            chat_id=bot.PUBLIC_CHANNEL,
            from_chat_id=bot.VIP_CHANNEL,
            message_id=501,
        )
        event = next(iter(bot.active_trade["public_forward_events"].values()))
        self.assertEqual(event["status"], "completed")
        self.assertEqual(event["public_forward_message_id"], 601)

    def test_published_public_entry_keeps_existing_reply_delivery(self):
        bot.active_trade = {
            "message_ids": {
                str(bot.VIP_CHANNEL): 101,
                str(bot.PUBLIC_CHANNEL): 202,
            }
        }
        app = SimpleNamespace(bot=SimpleNamespace(
            send_message=mock.AsyncMock(),
            forward_message=mock.AsyncMock(),
        ))
        asyncio.run(bot.send_trade_alert(app, "TP2 reached"))
        self.assertEqual(app.bot.send_message.await_count, 2)
        app.bot.forward_message.assert_not_awaited()

    def test_interrupted_forward_state_blocks_startup(self):
        bot.last_signal_candle = "2026-12-14T10:00:00+00:00"
        bot.active_trade = {
            "direction": "BUY",
            "entry": 2001.0,
            "entry_zone": [2000.0, 2002.0],
            "stop_loss": 1991.0,
            "current_stop": 1991.0,
            "targets": [2011.0, 2016.0, 2021.0],
            "next_target": 0,
            "protection_stage": 0,
            "message_ids": {str(bot.VIP_CHANNEL): 101},
            "ledger_trade_id": bot.bot_performance_bridge.record_signal({
                "signal": "BUY", "entry": 2001.0, "entry_zone": [2000.0, 2002.0],
                "stop_loss": 1991.0, "take_profit": [2011.0, 2016.0, 2021.0],
            }, "2026-12-14T10:01:00+00:00"),
            "public_forward_events": {"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": {"status": "in_flight"}},
        }
        bot.save_state()
        bot.active_trade = None
        with self.assertRaisesRegex(RuntimeError, "unresolved public result forward"):
            bot.load_state()


    def test_fresh_closed_m5_analysis_does_not_wait_for_200_m1_candles(self):
        # The independent provider MTF cache already supplies the closed M5
        # history. One completed live M1 candle must not impose a second,
        # redundant 200-minute warm-up before M5 analysis.
        bot.SMC_ICT_CANDLES = {
            "H1": [],
            "M15": [],
            "M5": [{
                "time": "2026-12-14T10:00:00Z",
                "open": 2000.0, "high": 2002.0,
                "low": 1999.0, "close": 2001.0,
            }],
        }
        bot.SMC_ICT_LAST_REFRESH = datetime.now(timezone.utc)
        bot.MARKET_CANDLE_BUILDER = bot.MinuteCandleBuilder("XAUUSD")
        bot.CANDLES = []
        bot.LAST_ANALYZED_M5_CANDLE = None
        analysis = {"signal": "WAIT", "reason": "test"}
        with mock.patch.object(bot, "analyze_gold", return_value=analysis) as analyze, \
             mock.patch.object(bot, "publish_signal", new=mock.AsyncMock()) as publish:
            asyncio.run(bot.process_price({
                "symbol": "XAUUSD", "timestamp": "2026-12-14T10:05:10Z",
                "bid": 2000.0, "ask": 2000.2, "mid": 2000.1,
            }, None))
            asyncio.run(bot.process_price({
                "symbol": "XAUUSD", "timestamp": "2026-12-14T10:06:10Z",
                "bid": 2000.1, "ask": 2000.3, "mid": 2000.2,
            }, None))

        self.assertEqual(len(bot.CANDLES), 1)
        analyze.assert_called_once()
        publish.assert_awaited_once()
        self.assertEqual(publish.await_args.args[2], "2026-12-14T10:00:00Z")

class SignalProfileIsolationTests(unittest.TestCase):
    def test_test_mode_uses_experimental_frequency_profile(self):
        candles = [{"close": 2000.0}]
        mtf = {"M5": candles, "M15": [], "H1": []}
        expected = {
            "adx_minimum": 18,
            "rsi_buy_range": (50, 70),
            "rsi_sell_range": (30, 50),
            "ema_alignment_mode": "FAST_WITH_200",
        }
        with mock.patch.object(bot, "CHANNEL_MODE", "test"):
            with mock.patch.object(bot, "analyze_gold", return_value={"signal": "WAIT"}) as engine:
                result = bot.analyze_live_entry(candles, mtf)
        self.assertEqual(result["signal"], "WAIT")
        engine.assert_called_once_with(candles, mtf_candles=mtf, **expected)

    def test_production_mode_uses_strict_engine_defaults_without_overrides(self):
        candles = [{"close": 2000.0}]
        mtf = {"M5": candles, "M15": [], "H1": []}
        with mock.patch.object(bot, "CHANNEL_MODE", "production"):
            with mock.patch.object(bot, "analyze_gold", return_value={"signal": "WAIT"}) as engine:
                result = bot.analyze_live_entry(candles, mtf)
        self.assertEqual(result["signal"], "WAIT")
        engine.assert_called_once_with(candles, mtf_candles=mtf)

    def test_unknown_mode_refuses_to_select_a_signal_profile(self):
        with mock.patch.object(bot, "CHANNEL_MODE", "unknown"):
            with mock.patch.object(bot, "analyze_gold") as engine:
                with self.assertRaisesRegex(RuntimeError, "Unknown channel mode"):
                    bot.analyze_live_entry([], {})
        engine.assert_not_called()

