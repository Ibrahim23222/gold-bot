
import os
import sys
import json
import asyncio
import logging
import math
import urllib.request
import threading
import hashlib
import stat

from datetime import datetime, timezone, timedelta, date

from telegram import Update, ReplyParameters
from telegram_result_delivery import is_bad_request, send_result_message
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes
)

from config import PUBLIC_CHANNEL, VIP_CHANNEL, CHANNEL_MODE
from owner_console_runtime import activate_owner_console
import bot_performance_bridge
import trade_ledger
import report_scheduler
from analysis_engine import analyze_gold
from biquote_history import fetch_biquote_ohlc_backfill
from biquote_timeframes import fetch_smc_ict_timeframes
from market_candles import MinuteCandleBuilder
from m5_entry_gate import select_new_closed_m5_candle
from market_gap_guard import MarketGapGuard, is_expected_market_session_gap
from startup_guard import StartupStateBlocked, require_valid_startup_state, start_hold_enabled
from smart_early_exit import evaluate_smart_early_exit, should_execute_smart_early_exit
from legacy_state_importer import inspect_state_file
from state_persistence import (
    PersistenceError,
    TradingPersistenceGuard,
    atomic_write_json,
    ensure_no_failure_marker,
    write_failure_marker,
)


# ==========================================
# GOLD AI ELITE
# Version 3.6
# Entry Zone + Smart Entry Validation
# Reply-Based Trade Alerts
# Public Results for All Trades
# Persistent Trade State
# TICK Diagnostic Logs
# FadeHost Persistent Storage
# ==========================================

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

CANDLES = []
SMC_ICT_CANDLES = None
SMC_ICT_LAST_REFRESH = None
LAST_ANALYZED_M5_CANDLE = None
current_candle = None

# Provider timestamps, not local receive time, define UTC candle boundaries.
MARKET_CANDLE_BUILDER = MinuteCandleBuilder("XAUUSD")
MARKET_GAP_GUARD = MarketGapGuard("XAUUSD")

active_trade = None
last_signal_candle = None

PUBLIC_SIGNALS_SENT = 0
PUBLIC_SIGNALS_DATE = None
SIGNAL_DIAGNOSTIC_CANDLES = 0
SIGNAL_GATE_REJECTIONS = {}


SAUDI_TZ = timezone(timedelta(hours=3))

# FadeHost persistent storage
STATE_FILE = "/data/gold_ai_state.json"
PERSISTENCE_GUARD = TradingPersistenceGuard()

HISTORY_URL = (
    "https://biquote.io/api/XAUUSD/ohlc"
    "?interval=1m&limit=201"
)


# ==========================================
# PERSISTENT STATE
# ==========================================

def save_state():

    PERSISTENCE_GUARD.ensure_ready()

    state = {
        "active_trade": active_trade,
        "last_signal_candle": last_signal_candle,
        "public_signals_sent": PUBLIC_SIGNALS_SENT,
        "public_signals_date": (
            PUBLIC_SIGNALS_DATE.isoformat()
            if PUBLIC_SIGNALS_DATE else None
        )
    }

    try:
        atomic_write_json(STATE_FILE, state)
    except PersistenceError as exc:
        PERSISTENCE_GUARD.trip(exc)
        try:
            write_failure_marker(STATE_FILE, repr(exc))
        except PersistenceError:
            logging.critical(
                "Could not persist the failure marker; automatic restart safety "
                "cannot be guaranteed; error_type=%s",
                type(exc).__name__
            )
        logging.critical(
            "PERSISTENCE FAILURE: trading is latched off until process restart "
            "and successful state validation; error_type=%s",
            type(exc).__name__
        )
        raise

    logging.info("Persistent state saved successfully.")


def halt_on_ambiguous_telegram_delivery(channel, cause):
    """Fail closed when a transport error leaves Telegram acceptance uncertain.

    Explicit Telegram BadRequest rejections are handled by the result-delivery
    fallback. Other send exceptions may follow an accepted request whose response
    was lost, so never replay or advance lifecycle state automatically.
    """
    error = PersistenceError(
        "Telegram delivery outcome is uncertain; "
        "owner reconciliation is required before trading can resume"
    )
    PERSISTENCE_GUARD.trip(error)
    try:
        write_failure_marker(STATE_FILE, str(error))
    except PersistenceError:
        logging.critical(
            "Could not persist the Telegram uncertainty marker; an external "
            "restart gate is still required; error_type=%s",
            PersistenceError.__name__
        )
    logging.critical("Trading halted after ambiguous Telegram delivery; owner reconciliation required")
    raise error from cause

def _ledger_call(function, *args, **kwargs):
    """Fail closed if a durable performance-ledger write cannot be confirmed."""
    try:
        return function(*args, **kwargs)
    except PersistenceError:
        raise
    except Exception as exc:
        error = PersistenceError(
            "Performance ledger write failed; owner reconciliation is required"
        )
        PERSISTENCE_GUARD.trip(error)
        try:
            write_failure_marker(STATE_FILE, str(error))
        except PersistenceError:
            logging.critical("Could not persist performance-ledger failure marker")
        logging.critical(
            "Trading halted after performance-ledger failure; error_type=%s",
            type(exc).__name__,
        )
        raise error from exc


def log_read_only_persistence_diagnostics():
    """Log safe persistence diagnostics without changing files or allowing startup."""
    marker_path = STATE_FILE + ".persistence_failed"
    regular_files = {}
    for label, path in (("STATE", STATE_FILE), ("FAILURE_MARKER", marker_path)):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            logging.error("PERSISTENCE_DIAGNOSTIC %s=MISSING", label)
            continue
        except OSError as exc:
            logging.error("PERSISTENCE_DIAGNOSTIC %s=INSPECTION_ERROR:%s", label, type(exc).__name__)
            continue
        regular_files[label] = stat.S_ISREG(info.st_mode)
        if not regular_files[label]:
            logging.error("PERSISTENCE_DIAGNOSTIC %s=UNSAFE_FILE_TYPE", label)
        else:
            logging.error("PERSISTENCE_DIAGNOSTIC %s=PRESENT size_bytes=%s", label, info.st_size)

    if regular_files.get("STATE"):
        try:
            preview = inspect_state_file(STATE_FILE)
            logging.error(
                "PERSISTENCE_DIAGNOSTIC STATE_VALIDATION=OK active_trade=%s "
                "public_signals_sent=%s public_signals_date=%s sha256=%s",
                preview["active_trade"] is not None,
                preview["public_signals_sent"],
                preview["public_signals_date"],
                preview["source_sha256"],
            )

            diagnostic_trade = preview["active_trade"]
            if diagnostic_trade is not None:
                diagnostic_ledger_id = diagnostic_trade.get("ledger_trade_id")
                logging.error(
                    "PERSISTENCE_DIAGNOSTIC ACTIVE_TRADE_METADATA ledger_trade_id=%s "
                    "entry_delivery_status=%s message_channels=%s",
                    diagnostic_ledger_id,
                    diagnostic_trade.get("entry_delivery_status", "completed"),
                    sorted(diagnostic_trade.get("message_ids", {}).keys()),
                )
                try:
                    bot_performance_bridge.assert_active_trade_reconciles(diagnostic_trade)
                    logging.error(
                        "PERSISTENCE_DIAGNOSTIC ACTIVE_TRADE_LEDGER_RECONCILIATION=OK"
                    )
                except Exception as ledger_exc:
                    logging.error(
                        "PERSISTENCE_DIAGNOSTIC ACTIVE_TRADE_LEDGER_RECONCILIATION=FAILED "
                        "error_type=%s detail=%s",
                        type(ledger_exc).__name__,
                        str(ledger_exc)[:180],
                    )
                if type(diagnostic_ledger_id) is int and diagnostic_ledger_id > 0:
                    try:
                        diagnostic_row = bot_performance_bridge.trade_status(
                            diagnostic_ledger_id
                        )
                        logging.error(
                            "PERSISTENCE_DIAGNOSTIC LEDGER_ROW status=%s exists=%s",
                            diagnostic_row.get("status") if diagnostic_row else None,
                            diagnostic_row is not None,
                        )
                    except Exception as ledger_exc:
                        logging.error(
                            "PERSISTENCE_DIAGNOSTIC LEDGER_ROW=UNREADABLE error_type=%s",
                            type(ledger_exc).__name__,
                        )
        except Exception as exc:
            logging.error(
                "PERSISTENCE_DIAGNOSTIC STATE_VALIDATION=FAILED error_type=%s detail=%s",
                type(exc).__name__,
                str(exc)[:240],
            )
    else:
        logging.error("PERSISTENCE_DIAGNOSTIC STATE_VALIDATION=SKIPPED_UNSAFE_OR_MISSING")

    try:
        if not regular_files.get("FAILURE_MARKER"):
            raise FileNotFoundError
        with open(marker_path, "r", encoding="utf-8") as stream:
            marker = json.load(stream)
        marker_valid = (
            isinstance(marker, dict)
            and marker.get("status") == "PERSISTENCE_FAILURE"
            and marker.get("reason") == "Trading halted; owner reconciliation is required"
        )
        logging.error("PERSISTENCE_DIAGNOSTIC MARKER_CONTENT_VALID=%s", marker_valid)
    except FileNotFoundError:
        logging.error("PERSISTENCE_DIAGNOSTIC MARKER_CONTENT=MISSING")
    except Exception as exc:
        logging.error(
            "PERSISTENCE_DIAGNOSTIC MARKER_CONTENT=UNREADABLE error_type=%s",
            type(exc).__name__,
        )


def recover_approved_test_trade_maintenance():
    """One-time owner-approved cancellation of the exact TEST trade #9."""
    marker_path = STATE_FILE + ".persistence_failed"
    if not os.path.lexists(marker_path):
        return
    if CHANNEL_MODE != "test":
        raise RuntimeError("Maintenance recovery is restricted to TEST channel mode.")

    def require_regular_file(path, label):
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError(f"Maintenance recovery blocked: {label} is not a regular file.")

    def close_value_matches(actual, expected):
        try:
            return math.isclose(
                float(actual), float(expected), rel_tol=0.0, abs_tol=1e-8
            )
        except (TypeError, ValueError, OverflowError):
            return False

    require_regular_file(STATE_FILE, "state")
    require_regular_file(marker_path, "failure marker")
    with open(marker_path, "r", encoding="utf-8") as stream:
        marker = json.load(stream)
    if marker != {
        "status": "PERSISTENCE_FAILURE",
        "reason": "Trading halted; owner reconciliation is required",
    }:
        raise RuntimeError("Maintenance recovery blocked: failure marker is not recognized.")

    preview = inspect_state_file(STATE_FILE)
    with open(STATE_FILE, "rb") as stream:
        raw_state = json.loads(stream.read().decode("utf-8"))
    if not isinstance(raw_state, dict):
        raise RuntimeError("Maintenance recovery blocked: state payload is invalid.")

    trade_id = 9
    ledger_row = bot_performance_bridge.trade_status(trade_id)
    if ledger_row is None:
        raise RuntimeError("Maintenance recovery blocked: TEST trade #9 is missing from ledger.")

    expected = {
        "direction": "BUY",
        "entry": 3632.38,
        "entry_low": 3631.81,
        "entry_high": 3632.94,
        "stop_loss": 3622.38,
        "tp1": 3642.38,
        "tp2": 3647.38,
        "tp3": 3652.38,
    }

    trade = preview["active_trade"]
    if trade is not None:
        if preview.get("source_sha256") != "f15e5dc6190c8493cedeeb97a8f670d82c78b5ec272868adcbc4e463aa72d550":
            raise RuntimeError(
                "Maintenance recovery blocked: active TEST state is not the owner-approved trade #9 (fingerprint mismatch)."
            )
        if (
            trade.get("ledger_trade_id") != trade_id
            or trade.get("direction") != expected["direction"]
            or trade.get("entry_delivery_status") != "completed"
            or trade.get("message_ids") != {"-1005671788645": 44}
            or trade.get("entry_zone") != [expected["entry_low"], expected["entry_high"]]
            or trade.get("next_target") != 1
            or trade.get("protection_stage") != 1
            or not close_value_matches(trade.get("entry"), expected["entry"])
            or not close_value_matches(trade.get("current_stop"), expected["entry"])
            or not close_value_matches(trade.get("stop_loss"), expected["stop_loss"])
            or trade.get("targets") != [
                expected["tp1"], expected["tp2"], expected["tp3"]
            ]
        ):
            raise RuntimeError(
                "Maintenance recovery blocked: active TEST state is not the owner-approved trade #9."
            )

    ledger_expected = {
        "direction": expected["direction"],
        "entry_low": expected["entry_low"],
        "entry_high": expected["entry_high"],
        "reference_entry": expected["entry"],
        "stop_loss": expected["stop_loss"],
        "tp1": expected["tp1"],
        "tp2": expected["tp2"],
        "tp3": expected["tp3"],
    }
    for field, value in ledger_expected.items():
        if field == "direction":
            matches = ledger_row.get(field) == value
        else:
            matches = close_value_matches(ledger_row.get(field), value)
        if not matches:
            raise RuntimeError(
                f"Maintenance recovery blocked: ledger trade #9 field {field} differs."
            )

    if ledger_row.get("status") == "open":
        trade_ledger.close_trade(
            trade_id=trade_id,
            outcome="CANCELLED_MAINTENANCE",
            points=0,
            close_price=expected["entry"],
            close_reason="MAINTENANCE_CANCELLED",
        )
    elif ledger_row.get("status") == "cancelled_maintenance":
        if (
            ledger_row.get("final_outcome") != "CANCELLED_MAINTENANCE"
            or not close_value_matches(ledger_row.get("points"), 0)
            or not close_value_matches(ledger_row.get("close_price"), expected["entry"])
            or ledger_row.get("close_reason") != "MAINTENANCE_CANCELLED"
        ):
            raise RuntimeError(
                "Maintenance recovery blocked: prior cancellation of trade #9 does not match."
            )
    else:
        raise RuntimeError(
            "Maintenance recovery blocked: trade #9 is already finalized with another outcome."
        )

    if trade is not None:
        raw_state["active_trade"] = None
        atomic_write_json(STATE_FILE, raw_state)

    verified_state = inspect_state_file(STATE_FILE)
    if verified_state["active_trade"] is not None:
        raise RuntimeError("Maintenance recovery blocked: active trade remains after state save.")

    verified_ledger = bot_performance_bridge.trade_status(trade_id)
    if (
        verified_ledger is None
        or verified_ledger.get("status") != "cancelled_maintenance"
        or verified_ledger.get("final_outcome") != "CANCELLED_MAINTENANCE"
        or not close_value_matches(verified_ledger.get("points"), 0)
        or not close_value_matches(verified_ledger.get("close_price"), expected["entry"])
        or verified_ledger.get("close_reason") != "MAINTENANCE_CANCELLED"
    ):
        raise RuntimeError("Maintenance recovery blocked: cancelled trade #9 failed verification.")

    # This also ensures no other open ledger trade is silently orphaned.
    bot_performance_bridge.assert_active_trade_reconciles(None)
    require_regular_file(marker_path, "failure marker")
    os.unlink(marker_path)
    logging.warning(
        "Owner-approved TEST trade #9 recorded as CANCELLED_MAINTENANCE (0 points); "
        "active state cleared and persistence marker removed."
    )

def load_state():

    global active_trade
    global last_signal_candle
    global PUBLIC_SIGNALS_SENT
    global PUBLIC_SIGNALS_DATE

    # A missing state file is not silently treated as a fresh install.
    # The owner must explicitly set GOLD_AI_ALLOW_EMPTY_STATE=1 for that case.
    allow_empty_state = os.getenv("GOLD_AI_ALLOW_EMPTY_STATE") == "1"

    log_read_only_persistence_diagnostics()
    ensure_no_failure_marker(STATE_FILE)

    try:
        preview = require_valid_startup_state(
            STATE_FILE,
            allow_missing=allow_empty_state
        )
    except StartupStateBlocked:
        logging.error(
            "Unsafe or missing trade state; refusing to start signal generation; "
            "error_type=%s",
            StartupStateBlocked.__name__
        )
        raise RuntimeError(
            "GOLD AI ELITE startup blocked: trade state is missing, malformed, or inconsistent."
        )

    active_trade = preview["active_trade"]
    bot_performance_bridge.assert_active_trade_reconciles(active_trade)
    if active_trade is not None and active_trade.get("ledger_trade_id") is not None:
        ledger_row = bot_performance_bridge.trade_status(active_trade["ledger_trade_id"])
        if ledger_row is None or ledger_row.get("status") != "open":
            logging.critical(
                "Startup blocked: active JSON trade and performance ledger do not reconcile."
            )
            raise RuntimeError(
                "GOLD AI ELITE startup blocked: active trade ledger reconciliation is required."
            )
    if active_trade is not None:
        if active_trade.get("entry_delivery_status", "completed") != "completed":
            logging.critical("Startup blocked: interrupted entry publication requires owner reconciliation")
            raise RuntimeError("GOLD AI ELITE startup blocked: unresolved entry publication.")
        forward_events = active_trade.get("public_forward_events", {})
        if not isinstance(forward_events, dict):
            raise RuntimeError("GOLD AI ELITE startup blocked: invalid public-forward state.")
        if any(
            not isinstance(event, dict)
            or event.get("status") not in {"completed"}
            for event in forward_events.values()
        ):
            logging.critical(
                "Startup blocked: an interrupted public result forward requires owner reconciliation"
            )
            raise RuntimeError(
                "GOLD AI ELITE startup blocked: unresolved public result forward."
            )
    last_signal_candle = preview["last_signal_candle"]
    PUBLIC_SIGNALS_SENT = preview["public_signals_sent"]
    saved_date = preview["public_signals_date"]
    PUBLIC_SIGNALS_DATE = date.fromisoformat(saved_date) if saved_date else None

    if preview["startup_mode"] == "EXPLICIT_EMPTY_INSTALL":
        print(
            "No previous state file. Starting fresh by explicit operator approval.",
            flush=True
        )
    else:
        print(
            "Persistent state validated and loaded successfully.",
            flush=True
        )

    if active_trade is not None:
        print(
            "An active trade was restored.",
            flush=True
        )

    print(
        f"Restored public signals count: {PUBLIC_SIGNALS_SENT}/2",
        flush=True
    )


# ==========================================
# HISTORICAL MARKET DATA
# ==========================================

def load_historical_candles():

    request = urllib.request.Request(
        HISTORY_URL,
        headers={"User-Agent": "GOLD-AI-ELITE"}
    )

    with urllib.request.urlopen(request, timeout=20) as response:

        payload = json.loads(
            response.read().decode("utf-8")
        )

    bars = payload.get("bars")

    if not isinstance(bars, list):

        raise RuntimeError(
            "Invalid BiQuote candle response"
        )

    historical = []

    for bar in bars:

        if not isinstance(bar, dict):
            raise RuntimeError("BiQuote returned a malformed candle record")

        # Only an explicit boolean closed-state is trusted. Missing, null,
        # numeric, or string values are ambiguous and must not enter analysis.
        if type(bar.get("isOpen")) is not bool:
            raise RuntimeError("BiQuote candle is missing an explicit closed-state flag")

        if bar["isOpen"]:
            continue

        try:
            candle_time = datetime.fromisoformat(
                bar["openTime"].replace("Z", "+00:00")
            )
        except (AttributeError, TypeError, ValueError) as exc:
            raise RuntimeError("BiQuote returned an invalid candle timestamp") from exc

        if candle_time.tzinfo is None or candle_time.utcoffset() is None:
            raise RuntimeError("BiQuote candle timestamp must include a timezone")

        if candle_time.second or candle_time.microsecond:
            raise RuntimeError("BiQuote candle timestamp must align to a UTC minute")

        candle_time = candle_time.astimezone(timezone.utc)

        raw_values = {
            "open": bar.get("open"),
            "high": bar.get("high"),
            "low": bar.get("low"),
            "close": bar.get("close"),
        }
        if any(type(value) not in (int, float) for value in raw_values.values()):
            raise RuntimeError("BiQuote candle OHLC values must be JSON numbers")
        values = {name: float(value) for name, value in raw_values.items()}
        if any(not math.isfinite(value) or value <= 0 for value in values.values()):
            raise RuntimeError("BiQuote returned a non-finite or non-positive OHLC value")
        if values["high"] < max(values["open"], values["close"], values["low"]):
            raise RuntimeError("BiQuote returned inconsistent candle high")
        if values["low"] > min(values["open"], values["close"], values["high"]):
            raise RuntimeError("BiQuote returned inconsistent candle low")

        historical.append({
            "time": candle_time.isoformat(),
            **values,
        })

    historical.sort(key=lambda candle: candle["time"])
    closed_candle_count = len(historical)
    historical = historical[-200:]

    if len(historical) != 200:
        raise RuntimeError(
            "BiQuote historical candle count validation failed; "
            f"received_bars={len(bars)} closed_candles={closed_candle_count} "
            "required_closed_candles=200"
        )

    # Repair only exact gaps using real, explicitly closed provider candles.
    # The adapter rejects incomplete, duplicate, open, malformed, or oversized
    # responses; no synthetic candle is ever created.
    initial_times = [
        datetime.fromisoformat(candle["time"].replace("Z", "+00:00"))
        for candle in historical
    ]
    if len(initial_times) != len(set(initial_times)):
        raise RuntimeError(
            "BiQuote historical candles contain duplicate timestamps; "
            "automatic gap backfill is not safe"
        )

    gap_ranges = [
        (previous + timedelta(minutes=1), current)
        for previous, current in zip(initial_times, initial_times[1:])
        if current - previous > timedelta(minutes=1)
    ]
    backfilled_count = 0
    for gap_start, gap_end in gap_ranges:
        try:
            backfill = fetch_biquote_ohlc_backfill(
                gap_from_utc=gap_start.isoformat(),
                gap_to_utc=gap_end.isoformat(),
                symbol="XAUUSD",
                timeout=20,
            )
        except Exception as exc:
            raise RuntimeError(
                "BiQuote historical gap backfill failed; incomplete history rejected"
            ) from exc

        historical.extend({
            "time": candle["open_time_utc"],
            "open": candle["open"],
            "high": candle["high"],
            "low": candle["low"],
            "close": candle["close"],
        } for candle in backfill)
        backfilled_count += len(backfill)

    historical.sort(key=lambda candle: candle["time"])
    historical = historical[-200:]

    # Re-validate the final exact 200-bar window after any backfill.
    parsed_times = [
        datetime.fromisoformat(candle["time"].replace("Z", "+00:00"))
        for candle in historical
    ]
    duplicate_count = len(parsed_times) - len(set(parsed_times))
    duplicate_samples = []
    gap_count = 0
    gap_samples = []
    irregular_count = 0
    irregular_samples = []
    for previous, current in zip(parsed_times, parsed_times[1:]):
        delta = current - previous
        if delta == timedelta(minutes=0):
            if len(duplicate_samples) < 5:
                duplicate_samples.append(f"{previous.isoformat()}->{current.isoformat()}")
        elif delta == timedelta(minutes=1):
            continue
        elif delta > timedelta(minutes=1):
            gap_count += 1
            if len(gap_samples) < 5:
                gap_samples.append(
                    f"{previous.isoformat()}->{current.isoformat()} "
                    f"delta_seconds={int(delta.total_seconds())}"
                )
        else:
            irregular_count += 1
            if len(irregular_samples) < 5:
                irregular_samples.append(
                    f"{previous.isoformat()}->{current.isoformat()} "
                    f"delta_seconds={int(delta.total_seconds())}"
                )

    if len(historical) != 200 or duplicate_count or gap_count or irregular_count:
        raise RuntimeError(
            "BiQuote historical candles are not unique and contiguous; "
            f"received_bars={len(bars)} closed_candles={closed_candle_count} "
            f"selected_candles={len(historical)} backfilled_candles={backfilled_count} "
            f"duplicate_timestamps={duplicate_count} "
            f"duplicate_samples={duplicate_samples} "
            f"gap_intervals={gap_count} "
            f"other_irregular_intervals={irregular_count} "
            f"gap_samples={gap_samples} "
            f"irregular_samples={irregular_samples}"
        )

    if backfilled_count:
        logging.info(
            "BiQuote historical gaps repaired with %s verified provider candles.",
            backfilled_count,
        )

    return historical


def load_historical_candles_or_empty():
    """Try history once; use live-only collection if history is unsafe."""
    try:
        return load_historical_candles()
    except Exception as exc:
        logging.exception(
            "Historical candles rejected; live-only collection will be used; "
            "error_type=%s",
            type(exc).__name__,
        )
        return []


# ==========================================
# TELEGRAM COMMANDS
# ==========================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    await update.message.reply_text(
        "🥇 GOLD AI ELITE\n"
        "Gold trading bot is online!\n"
        "بوت الذهب جاهز لاستقبال الأوامر."
    )


async def test_channels(app):

    message = (
        "🥇 GOLD AI ELITE\n\n"
        "قنواتنا متصلة بنجاح ✅"
    )

    for channel in (PUBLIC_CHANNEL, VIP_CHANNEL):

        try:

            await app.bot.send_message(
                chat_id=channel,
                text=message
            )

        except Exception as exc:

            logging.error(
                "Could not send startup notice; error_type=%s",
                type(exc).__name__
            )


async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Owner-only paginated full signal, lifecycle, and Telegram delivery history."""
    user = getattr(update, "effective_user", None)
    chat = getattr(update, "effective_chat", None)
    message = getattr(update, "effective_message", None)
    if (
        user is None or chat is None or message is None
        or getattr(chat, "type", None) != "private"
        or not bot_performance_bridge.is_active_owner(user.id)
    ):
        return

    before_id = None
    try:
        if context.args:
            before_id = int(context.args[0])
            if before_id <= 0:
                raise ValueError
    except (TypeError, ValueError):
        await message.reply_text("الاستخدام: /history أو /history <رقم_الصفقة_الأقدم>")
        return

    rows = bot_performance_bridge.list_trade_history(limit=5, before_id=before_id)
    if not rows:
        await message.reply_text("لا توجد صفقات مسجلة في هذا الجزء من السجل.")
        return

    labels = {
        "TP1_BE": "TP1 ثم حماية الدخول",
        "TP2": "TP2",
        "TP3": "TP3",
        "SL": "وقف الخسارة",
        "EARLY_EXIT": "خروج مبكر",
        "FRIDAY_PROTECTION": "حماية الجمعة",
        "NEWS_PROTECTION": "حماية الأخبار",
        "CANCELLED_MAINTENANCE": "إلغاء صيانة — مستبعدة من الإحصائيات",
    }
    await message.reply_text("📚 سجل إشارات ونتائج GOLD AI ELITE — الأحدث أولاً")
    for trade in rows:
        opened = datetime.fromisoformat(
            trade["opened_at_utc"].replace("Z", "+00:00")
        ).astimezone(SAUDI_TZ)
        outcome_code = trade.get("final_outcome")
        outcome = labels.get(
            outcome_code, "مفتوحة" if trade["status"] == "open" else str(outcome_code)
        )
        pnl = trade.get("points")
        pnl_text = "—" if pnl is None else f"{float(pnl):+.2f} دولار"
        if outcome_code == "TP1_BE":
            report_points_text = "+100 نقطة (سياسة TP1 ثم BE)"
        elif outcome_code == "CANCELLED_MAINTENANCE":
            report_points_text = "مستبعدة من الإحصائيات"
        elif pnl is None:
            report_points_text = "—"
        else:
            report_points_text = f"{int(round(float(pnl) * 10)):+d} نقطة"

        section = [
            f"#{trade['id']} | {trade['direction']} | {opened:%Y-%m-%d %H:%M} بتوقيت السعودية",
            f"منطقة الدخول: {float(trade['entry_low']):.2f} – {float(trade['entry_high']):.2f}",
            f"الدخول المرجعي: {float(trade['reference_entry']):.2f}",
            f"وقف الخسارة: {float(trade['stop_loss']):.2f}",
            f"الأهداف: TP1 {float(trade['tp1']):.2f} | TP2 {float(trade['tp2']):.2f} | TP3 {float(trade['tp3']):.2f}",
            f"سعر الإغلاق المسجل: {trade.get('close_price') if trade.get('close_price') is not None else '—'}",
            f"الحالة: {trade['status']} | النتيجة: {outcome}",
            f"المحصلة الفعلية: {pnl_text} | نقاط الإحصائيات: {report_points_text}",
            "الأحداث:",
        ]
        if trade["events"]:
            for event in trade["events"]:
                event_price = "—" if event.get("price") is None else f"{float(event['price']):.2f}"
                event_points = "—" if event.get("points") is None else f"{float(event['points']):+g}"
                section.append(
                    f"- {event['event_type']} | السعر {event_price} | النقاط {event_points}"
                )
        else:
            section.append("- لا توجد أحداث مسجلة.")
        section.append("رسائل Telegram المسجلة:")
        if trade["notifications"]:
            for item in trade["notifications"]:
                section.append(
                    f"[{item['channel_type']} / {item['notification_type']} / "
                    f"{item['status']} / msg {item['telegram_message_id'] or '—'}]"
                )
                section.append(item["message_text"])
        else:
            section.append("- لا توجد رسائل مسجلة.")
        payload = "\n".join(section)
        for offset in range(0, len(payload), 3500):
            await message.reply_text(payload[offset:offset + 3500])

    next_cursor = rows[-1]["id"]
    await message.reply_text(f"للسجلات الأقدم: /history {next_cursor}")


# ==========================================
# SIGNAL MESSAGE
# ==========================================

def format_signal(result):

    direction = result["signal"]

    zone_low, zone_high = result["entry_zone"]

    stop = result["stop_loss"]

    tp1, tp2, tp3 = result["take_profit"]

    if direction == "BUY":
        title = "🟢 إشارة شراء XAUUSD"
    else:
        title = "🔴 إشارة بيع XAUUSD"

    return (
        "🥇 GOLD AI ELITE\n"
        "━━━━━━━━━━━━━━\n"
        f"{title}\n"
        f"📍 منطقة الدخول: {zone_low:.2f} – {zone_high:.2f}\n"
        f"🛑 وقف الخسارة: {stop:.2f}\n"
        f"🎯 TP1: {tp1:.2f}\n"
        f"🎯 TP2: {tp2:.2f}\n"
        f"🎯 TP3: {tp3:.2f}\n"
        "━━━━━━━━━━━━━━\n"
        f"RSI: {result['rsi']}\n"
        f"ATR: {result['atr']}\n"
        "⚠️ إدارة المخاطر مسؤولية المتداول."
    )


# ==========================================
# SMART ENTRY VALIDATION
# ==========================================

def validate_entry_zone(result, live_price):

    zone = result.get("entry_zone")

    if not isinstance(zone, (list, tuple)) or len(zone) != 2:
        return False

    zone_low = float(zone[0])
    zone_high = float(zone[1])
    live_price = float(live_price)

    if zone_low >= zone_high:
        return False

    if not zone_low <= live_price <= zone_high:

        print(
            "Smart Entry Validation: signal cancelled. "
            f"Live price {live_price:.2f} is outside "
            f"entry zone {zone_low:.2f}-{zone_high:.2f}",
            flush=True
        )

        return False

    print(
        "Smart Entry Validation: passed. "
        f"Live price {live_price:.2f} is inside "
        f"entry zone {zone_low:.2f}-{zone_high:.2f}",
        flush=True
    )

    return True


# ==========================================
# SEND NEW SIGNAL
# ==========================================

async def publish_signal(app, result, candle_time, live_price):

    PERSISTENCE_GUARD.ensure_ready()

    global active_trade
    global last_signal_candle
    global PUBLIC_SIGNALS_SENT
    global PUBLIC_SIGNALS_DATE

    if result.get("signal") not in ("BUY", "SELL"):
        logging.info(
            "SIGNAL_PIPELINE_REJECTED stage=ENGINE signal=%s reason=%s candle=%s",
            result.get("signal"),
            str(result.get("reason", "No BUY/SELL decision")).replace("\n", " ")[:180],
            candle_time,
        )
        return True

    if active_trade is not None:
        logging.info(
            "SIGNAL_PIPELINE_REJECTED stage=ACTIVE_TRADE candle=%s ledger_trade_id=%s",
            candle_time,
            active_trade.get("ledger_trade_id") if isinstance(active_trade, dict) else None,
        )
        print(
            "Signal skipped: another trade is active",
            flush=True
        )
        return True

    if candle_time == last_signal_candle:
        logging.info(
            "SIGNAL_PIPELINE_REJECTED stage=DUPLICATE_CANDLE candle=%s",
            candle_time,
        )
        return True

    if not validate_entry_zone(result, live_price):
        logging.info(
            "SIGNAL_PIPELINE_REJECTED stage=ENTRY_ZONE signal=%s candle=%s "
            "live_price=%s entry_zone=%s",
            result.get("signal"),
            candle_time,
            live_price,
            result.get("entry_zone"),
        )
        # Keep this closed M5 candle eligible for another check on the next
        # completed M1 candle; the setup expires when a newer M5 bar arrives.
        return False

    logging.info(
        "SIGNAL_PIPELINE_ACCEPTED signal=%s candle=%s live_price=%s entry_zone=%s",
        result.get("signal"),
        candle_time,
        live_price,
        result.get("entry_zone"),
    )

    today = datetime.now(SAUDI_TZ).date()

    if PUBLIC_SIGNALS_DATE != today:

        PUBLIC_SIGNALS_DATE = today
        PUBLIC_SIGNALS_SENT = 0

        save_state()

    message = format_signal(result)
    ledger_trade_id = _ledger_call(bot_performance_bridge.record_signal, result, candle_time)

    # Persist the trade before the first Telegram request. Interrupted publication
    # is blocked on next startup until owner reconciliation.
    active_trade = {
        "direction": result["signal"],
        "entry": float(result["entry"]),
        "entry_zone": [float(result["entry_zone"][0]), float(result["entry_zone"][1])],
        "stop_loss": float(result["stop_loss"]),
        "current_stop": float(result["stop_loss"]),
        "targets": [float(target) for target in result["take_profit"]],
        "next_target": 0,
        "protection_stage": 0,
        "early_exit_best_price": float(result["entry"]),
        "message_ids": {},
        "entry_delivery_status": "pending",
        "ledger_trade_id": ledger_trade_id,
    }
    last_signal_candle = candle_time
    save_state()

    try:
        sent_message = await app.bot.send_message(chat_id=VIP_CHANNEL, text=message)
        active_trade["message_ids"][str(VIP_CHANNEL)] = sent_message.message_id
        _ledger_call(
            bot_performance_bridge.record_publication,
            ledger_trade_id, "vip", sent_message.message_id, message
        )
        active_trade["entry_delivery_status"] = "vip_sent"
        save_state()
        print("Signal sent to VIP", flush=True)
    except PersistenceError:
        raise
    except Exception as exc:
        logging.error("VIP signal delivery failed; outcome uncertain; error_type=%s", type(exc).__name__)
        halt_on_ambiguous_telegram_delivery(VIP_CHANNEL, exc)

    if PUBLIC_SIGNALS_SENT < 2:
        try:
            sent_message = await app.bot.send_message(chat_id=PUBLIC_CHANNEL, text=message)
            active_trade["message_ids"][str(PUBLIC_CHANNEL)] = sent_message.message_id
            _ledger_call(
                bot_performance_bridge.record_publication,
                ledger_trade_id, "public", sent_message.message_id, message
            )
            PUBLIC_SIGNALS_SENT += 1
            active_trade["entry_delivery_status"] = "public_sent"
            save_state()
            print(f"Public signals today: {PUBLIC_SIGNALS_SENT}/2", flush=True)
        except PersistenceError:
            raise
        except Exception as exc:
            logging.error("Public signal delivery failed; outcome uncertain; error_type=%s", type(exc).__name__)
            halt_on_ambiguous_telegram_delivery(PUBLIC_CHANNEL, exc)

    active_trade["entry_delivery_status"] = "completed"
    save_state()

    print(
        "Trade monitoring started",
        flush=True
    )

    print(
        f"Reference entry: {active_trade['entry']:.2f} | "
        f"Entry zone: {active_trade['entry_zone']}",
        flush=True
    )

    print(
        "Original signal publication references saved.",
        flush=True
    )
    return True


# ==========================================
# SEND TRADE ALERTS
# REPLY IF ENTRY MESSAGE EXISTS
# OTHERWISE SEND STANDALONE RESULT
# ==========================================

async def send_trade_alert(app, message, *, ledger_event=None, ledger_final=None):

    if active_trade is None:
        return

    trade = active_trade
    trade_id = trade.get("ledger_trade_id")
    message_ids = trade.get("message_ids", {})
    vip_entry_id = message_ids.get(VIP_CHANNEL, message_ids.get(str(VIP_CHANNEL)))
    public_entry_id = message_ids.get(PUBLIC_CHANNEL, message_ids.get(str(PUBLIC_CHANNEL)))
    deliveries = []
    notification_type = "final_result" if ledger_final else "trade_update"
    event_key = None

    if trade_id is not None:
        event_key = (
            ledger_event.get("event_key") if ledger_event
            else ledger_final.get("event_key") if ledger_final
            else "trade:" + str(trade_id) + ":message:" +
                 hashlib.sha256(message.encode("utf-8")).hexdigest()
        )
        if ledger_event:
            _ledger_call(
                bot_performance_bridge.record_event,
                trade_id=trade_id,
                event_key=event_key,
                event_type=ledger_event["event_type"],
                price=ledger_event["price"],
                points=ledger_event.get("points", 0),
            )

    def record_delivery(channel_type, sent_message):
        message_id = getattr(sent_message, "message_id", None)
        if trade_id is not None:
            _ledger_call(
                bot_performance_bridge.record_notification_sent,
                trade_id=trade_id,
                channel_type=channel_type,
                notification_type=notification_type,
                event_key=f"{event_key}:{channel_type}",
                message_text=message,
                message_id=message_id,
            )
        deliveries.append((channel_type, message_id))

    # A Telegram BadRequest is an explicit rejection, not an ambiguous send.
    # Retry once without reply metadata (the common invalid-reply case). If
    # Telegram rejects that too, record the trade result and continue closing it.
    if public_entry_id is not None:
        for channel_type, channel in (("vip", VIP_CHANNEL), ("public", PUBLIC_CHANNEL)):
            original_message_id = message_ids.get(channel, message_ids.get(str(channel)))
            try:
                sent = await send_result_message(
                    app.bot, chat_id=channel, text=message,
                    reply_to_message_id=original_message_id,
                    reply_parameters_factory=ReplyParameters,
                )
                if sent is None:
                    logging.error(
                        "Telegram explicitly rejected final result; channel_type=%s",
                        channel_type,
                    )
                    continue
                record_delivery(channel_type, sent)
            except PersistenceError:
                raise
            except Exception as exc:
                # Telegram BadRequest is a definitive rejection, not an
                # ambiguous delivery. Do not trip the process-wide trading
                # circuit breaker for an explicitly rejected test result.
                if is_bad_request(exc):
                    logging.error(
                        "Telegram explicitly rejected trade result; "
                        "channel_type=%s; continuing trade finalization",
                        channel_type,
                    )
                    continue
                logging.error(
                    "Trade result delivery failed; outcome uncertain; error_type=%s",
                    type(exc).__name__,
                )
                halt_on_ambiguous_telegram_delivery(channel, exc)
    else:
        # Public entry was withheld by the daily quota: send VIP then forward
        # that exact accepted Telegram message to the public channel.
        if vip_entry_id is None:
            error = PersistenceError("VIP entry reference is missing for public result forwarding")
            PERSISTENCE_GUARD.trip(error)
            try:
                write_failure_marker(STATE_FILE, str(error))
            except PersistenceError:
                logging.critical("Could not persist missing VIP reference marker")
            raise error

        forward_key = hashlib.sha256(
            f"{vip_entry_id}|{message}".encode("utf-8")
        ).hexdigest()
        events = trade.setdefault("public_forward_events", {})
        event = events.get(forward_key)
        if isinstance(event, dict) and event.get("status") == "completed":
            logging.info("Public result already forwarded; duplicate suppressed")
            if trade_id is not None and ledger_final:
                _ledger_call(
                    bot_performance_bridge.finalize_trade,
                    trade_id=trade_id,
                    outcome=ledger_final["outcome"],
                    realized_pnl_usd=ledger_final["realized_pnl_usd"],
                    close_price=ledger_final["close_price"],
                    close_reason=ledger_final["close_reason"],
                    message_text=message,
                    event_key=ledger_final["event_key"],
                    deliveries=[
                        ("vip", event["vip_result_message_id"]),
                        ("public", event["public_forward_message_id"]),
                    ],
                )
            return
        if event is not None:
            error = PersistenceError("Public result forwarding requires owner reconciliation")
            PERSISTENCE_GUARD.trip(error)
            try:
                write_failure_marker(STATE_FILE, str(error))
            except PersistenceError:
                logging.critical("Could not persist public-forward reconciliation marker")
            raise error

        events[forward_key] = {"status": "in_flight"}
        save_state()
        try:
            vip_result = await send_result_message(
                app.bot, chat_id=VIP_CHANNEL, text=message,
                reply_to_message_id=vip_entry_id,
                reply_parameters_factory=ReplyParameters,
            )
            if vip_result is None:
                logging.error(
                    "VIP result was explicitly rejected; attempting a standalone public result"
                )
                public_result = await send_result_message(
                    app.bot, chat_id=PUBLIC_CHANNEL, text=message,
                )
                if public_result is not None:
                    record_delivery("public", public_result)
                else:
                    logging.error("Telegram explicitly rejected standalone public final result")
                events[forward_key] = {"status": "completed_without_vip"}
                save_state()
                # Continue to the common ledger finalization below.
                vip_result = None
            else:
                record_delivery("vip", vip_result)
        except PersistenceError:
            raise
        except Exception as exc:
            logging.error(
                "VIP result delivery failed; outcome uncertain; error_type=%s",
                type(exc).__name__,
            )
            halt_on_ambiguous_telegram_delivery(VIP_CHANNEL, exc)

        if vip_result is not None:
            events[forward_key] = {
                "status": "vip_sent",
                "vip_result_message_id": vip_result.message_id,
            }
            save_state()
            public_result_id = None
            try:
                forwarded = await app.bot.forward_message(
                    chat_id=PUBLIC_CHANNEL, from_chat_id=VIP_CHANNEL,
                    message_id=vip_result.message_id,
                )
                record_delivery("public", forwarded)
                public_result_id = forwarded.message_id
            except PersistenceError:
                raise
            except Exception as exc:
                # Telegram's explicit rejection means the forward did not
                # happen; try one standalone public result. Network failures
                # remain ambiguous and still trip the fail-closed guard.
                if is_bad_request(exc):
                    try:
                        public_result = await send_result_message(
                            app.bot, chat_id=PUBLIC_CHANNEL, text=message,
                        )
                        if public_result is not None:
                            record_delivery("public", public_result)
                            public_result_id = public_result.message_id
                        else:
                            logging.error("Telegram rejected standalone public final result")
                    except Exception as fallback_exc:
                        logging.error(
                            "Standalone public result delivery failed; outcome uncertain; "
                            "error_type=%s", type(fallback_exc).__name__,
                        )
                        halt_on_ambiguous_telegram_delivery(PUBLIC_CHANNEL, fallback_exc)
                else:
                    logging.error(
                        "Public result forward failed; outcome uncertain; error_type=%s",
                        type(exc).__name__,
                    )
                    halt_on_ambiguous_telegram_delivery(PUBLIC_CHANNEL, exc)

            events[forward_key] = {
                "status": "completed" if public_result_id is not None else "public_rejected",
                "vip_result_message_id": vip_result.message_id,
                "public_forward_message_id": public_result_id,
            }
            save_state()

    if trade_id is not None and ledger_final:
        _ledger_call(
            bot_performance_bridge.finalize_trade,
            trade_id=trade_id,
            outcome=ledger_final["outcome"],
            realized_pnl_usd=ledger_final["realized_pnl_usd"],
            close_price=ledger_final["close_price"],
            close_reason=ledger_final["close_reason"],
            message_text=message,
            event_key=ledger_final["event_key"],
            deliveries=deliveries,
        )


# ==========================================
# TRADE MANAGEMENT & PROFIT PROTECTION
# ==========================================

async def check_active_trade(app, price, candles=None):

    PERSISTENCE_GUARD.ensure_ready()

    global active_trade

    if active_trade is None:
        return

    trade = active_trade

    direction = trade["direction"]

    current_stop = trade["current_stop"]

    # CHECK CURRENT PROTECTIVE STOP

    stopped = (
        price <= current_stop
        if direction == "BUY"
        else price >= current_stop
    )

    if stopped:

        if trade["protection_stage"] == 0:

            message = (
                "🥇 GOLD AI ELITE\n"
                "🛑 تم ضرب وقف الخسارة SL\n"
                "📉 نقاط الخسارة: −100 نقطة\n"
                "🔚 انتهت متابعة الصفقة.\n"
                "━━━━━━━━━━━━━━"
            )

            print(
                "Original stop loss reached",
                flush=True
            )

        else:

            protected_points = (0, 100, 150)[min(int(trade["protection_stage"]), 2)]
            message = (
                "🛡️ تم إغلاق متابعة الصفقة عند مستوى الحماية.\n"
                "الصفقة حققت أهدافاً سابقة وتمت حماية أرباحها.\n"
                f"النتيجة: ربح +{protected_points} نقطة\n"
                f"مستوى الحماية: {current_stop:.2f}\n"
                f"السعر الحالي: {price:.2f}"
            )

            print(
                "Protected trade exit reached",
                flush=True
            )

        ledger_final = None
        if trade.get("ledger_trade_id") is not None:
            if trade["protection_stage"] == 0:
                outcome, reason, close_price = "SL", "STOP_LOSS", current_stop
            elif trade["protection_stage"] == 1:
                outcome, reason, close_price = "TP1_BE", "TP1_BE_PROTECTED", trade["entry"]
            else:
                outcome, reason, close_price = "EARLY_EXIT", "EARLY_EXIT", current_stop
            direction_sign = 1 if direction == "BUY" else -1
            ledger_final = {
                "outcome": outcome,
                "realized_pnl_usd": (close_price - trade["entry"]) * direction_sign,
                "close_price": close_price,
                "close_reason": reason,
                "event_key": f"trade:{trade['ledger_trade_id']}:final:{outcome}",
            }

        await send_trade_alert(app, message, ledger_final=ledger_final)

        active_trade = None

        save_state()

        return

    # TP1 has priority over the early-exit evaluator. This prevents a
    # best-price persistence write from interrupting target/protection handling.
    targets = trade["targets"]
    tp1_reached = (
        price >= targets[0]
        if direction == "BUY"
        else price <= targets[0]
    )
    if not tp1_reached:
        # Conservative pre-TP1 Smart Early Exit. Missing candle data fails closed.
        early = evaluate_smart_early_exit(trade, candles or [], price)
        saved_best = trade.get("early_exit_best_price", trade["entry"])
        best_candidate = early["best_favorable_price"]
        persist_step = 0.5
        best_advanced = (
            best_candidate - saved_best
            if direction == "BUY"
            else saved_best - best_candidate
        )
        # Persist only after a meaningful $0.50 favorable move. This reduces
        # disk writes on every market tick; the saved watermark remains
        # conservative by at most one step after an abrupt reversal.
        if best_advanced >= persist_step:
            trade["early_exit_best_price"] = best_candidate
            save_state()

        if early["should_exit"]:
            if should_execute_smart_early_exit(early):
                profit = (price - trade["entry"]) * (1 if direction == "BUY" else -1)
                points = profit * 10.0
                message = (
                    "🥇 GOLD AI ELITE\n"
                    "🛡️ خروج مبكر ذكي لحماية الربح\n"
                    f"📈 الربح المحقق: +{points:.0f} نقطة\n"
                    f"💰 سعر الإغلاق: {price:.2f}\n"
                    "📉 السبب: تراجع من القمة مع تأكيد ضعف/انعكاس الحركة قبل TP1.\n"
                    "🔚 انتهت متابعة الصفقة.\n"
                    "━━━━━━━━━━━━━━"
                )
                ledger_final = None
                if trade.get("ledger_trade_id") is not None:
                    ledger_final = {
                        "outcome": "EARLY_EXIT",
                        "realized_pnl_usd": profit,
                        "close_price": price,
                        "close_reason": "EARLY_EXIT",
                        "event_key": f"trade:{trade['ledger_trade_id']}:final:EARLY_EXIT",
                    }
                await send_trade_alert(app, message, ledger_final=ledger_final)
                active_trade = None
                save_state()
                logging.info(
                    "SMART_EARLY_EXIT executed: profit=%.2f pullback=%.2f confirmations=%s",
                    profit, early["pullback"], early["confirmations"],
                )
                return
            logging.info(
                "SMART_EARLY_EXIT shadow recommendation: profit=%.2f pullback=%.2f confirmations=%s",
                (price - trade["entry"]) * (1 if direction == "BUY" else -1),
                early["pullback"], early["confirmations"],
            )

    targets = trade["targets"]

    # CHECK TARGETS IN ORDER

    while trade["next_target"] < len(targets):

        index = trade["next_target"]

        target = targets[index]

        reached = (
            price >= target
            if direction == "BUY"
            else price <= target
        )

        if not reached:
            break

        target_number = index + 1
        target_points = (100, 150, 200)[index]
        if index == 0:
            target_message = (
                "🥇 GOLD AI ELITE\n"
                "🎯 تم تحقيق الهدف الأول TP1\n"
                "📈 نقاط الإنجاز: +100 نقطة\n"
                "🛡️ تم رفع وقف الخسارة إلى نقطة الدخول (BE).\n"
                "🔒 الصفقة الآن محمية من الخسارة.\n"
                "━━━━━━━━━━━━━━"
            )
        elif index == 1:
            target_message = (
                "🥇 GOLD AI ELITE\n"
                "🎯 تم تحقيق الهدف الثاني TP2\n"
                "📈 نقاط الإنجاز: +150 نقطة\n"
                "🛡️ تم تحديث مستوى الحماية للصفقة إلى TP1.\n"
                "━━━━━━━━━━━━━━"
            )
        else:
            target_message = None

        ledger_event = None
        if trade.get("ledger_trade_id") is not None:
            ledger_event = {
                "event_key": f"trade:{trade['ledger_trade_id']}:target:{target_number}",
                "event_type": f"tp{target_number}_reached",
                "price": price,
                "points": target_points,
            }
        if index < 2:
            await send_trade_alert(app, target_message, ledger_event=ledger_event)
        elif ledger_event is not None:
            _ledger_call(
                bot_performance_bridge.record_event,
                trade_id=trade["ledger_trade_id"],
                event_key=ledger_event["event_key"],
                event_type=ledger_event["event_type"],
                price=ledger_event["price"],
                points=ledger_event["points"],
            )

        trade["next_target"] += 1

        # AFTER TP1: MOVE STOP TO ENTRY

        if index == 0:

            trade["current_stop"] = trade["entry"]

            trade["protection_stage"] = 1

            if trade.get("ledger_trade_id") is not None:
                _ledger_call(
                    bot_performance_bridge.record_event,
                    trade_id=trade["ledger_trade_id"],
                    event_key=f"trade:{trade['ledger_trade_id']}:protection:1",
                    event_type="protection_activated",
                    price=trade["current_stop"],
                    points=0,
                )

            print(
                "Protection activated at break-even",
                flush=True
            )

        # AFTER TP2: MOVE STOP TO TP1

        elif index == 1:

            trade["current_stop"] = targets[0]

            trade["protection_stage"] = 2

            if trade.get("ledger_trade_id") is not None:
                _ledger_call(
                    bot_performance_bridge.record_event,
                    trade_id=trade["ledger_trade_id"],
                    event_key=f"trade:{trade['ledger_trade_id']}:protection:2",
                    event_type="protection_activated",
                    price=trade["current_stop"],
                    points=100,
                )

            print(
                "Protection moved to TP1",
                flush=True
            )

        save_state()

    # AFTER TP3: COMPLETE TRADE

    if trade["next_target"] == 3:

        completion_message = (
            "🥇 GOLD AI ELITE\n"
            "🏆 تم تحقيق الهدف الثالث TP3\n"
            "📈 نقاط الإنجاز: +200 نقطة\n"
            "✅ اكتملت جميع الأهداف بنجاح.\n"
            "🔚 انتهت متابعة الصفقة.\n"
            "━━━━━━━━━━━━━━"
        )
        ledger_final = None
        if trade.get("ledger_trade_id") is not None:
            close_price = targets[2]
            direction_sign = 1 if direction == "BUY" else -1
            ledger_final = {
                "outcome": "TP3",
                "realized_pnl_usd": (close_price - trade["entry"]) * direction_sign,
                "close_price": close_price,
                "close_reason": "TP3_REACHED",
                "event_key": f"trade:{trade['ledger_trade_id']}:final:TP3",
            }
        await send_trade_alert(app, completion_message, ledger_final=ledger_final)

        print(
            "All targets reached",
            flush=True
        )

        active_trade = None

        save_state()


# ==========================================
# LIVE CANDLE PROCESSING
# ==========================================

def _utc_minute_from_text(value):
    if not isinstance(value, str):
        raise ValueError("market timestamp must be ISO-8601 text")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("market timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).replace(second=0, microsecond=0)


def _record_initial_feed_gap(tick_minute):
    """Trip the process-lifetime entry pause when startup history is not contiguous."""
    if not CANDLES:
        return False
    last_history_minute = _utc_minute_from_text(CANDLES[-1]["time"])
    expected_minute = last_history_minute + timedelta(minutes=1)
    if tick_minute <= last_history_minute:
        return False
    missing = int((tick_minute - expected_minute).total_seconds() // 60)
    if missing <= 0:
        return False

    gap_from_utc = expected_minute.isoformat().replace("+00:00", "Z")
    gap_to_utc = tick_minute.isoformat().replace("+00:00", "Z")
    if (
        not MARKET_GAP_GUARD.paused
        and is_expected_market_session_gap(gap_from_utc, gap_to_utc)
    ):
        CANDLES.clear()
        logging.info(
            "STARTUP MARKET SESSION GAP: scheduled closure accepted; "
            "fresh M1 buffer will rebuild after reopen; missing_minutes=%s",
            missing,
        )
        return True

    observation = MARKET_GAP_GUARD.observe({
        "missing_minutes": missing,
        "gap_from_utc": gap_from_utc,
        "gap_to_utc": gap_to_utc,
    })
    CANDLES.clear()
    logging.critical(
        "STARTUP MARKET GAP: entry analysis paused for this process; "
        "missing_minutes=%s pending_gap=%s",
        missing,
        observation.get("pending_gap", MARKET_GAP_GUARD.pending_gap),
    )
    return True


def _analysis_candle_from_live(candle):
    return {
        "time": candle["open_time_utc"],
        "open": candle["open"],
        "high": candle["high"],
        "low": candle["low"],
        "close": candle["close"],
    }


async def process_price(data, app):
    PERSISTENCE_GUARD.ensure_ready()

    global current_candle

    # Reject stale ticks against the historical baseline before they can
    # affect trade monitoring or seed the live candle builder.
    tick_minute = _utc_minute_from_text(data.get("timestamp"))
    if CANDLES:
        latest_history_minute = _utc_minute_from_text(CANDLES[-1]["time"])
        if tick_minute <= latest_history_minute:
            logging.warning("Ignoring provider tick at or before latest closed history candle")
            return

    result = MARKET_CANDLE_BUILDER.ingest(data)
    if result["status"] == "out_of_order":
        logging.warning("Ignoring out-of-order provider tick")
        return

    price = float(data["mid"])
    current_candle = MARKET_CANDLE_BUILDER.current_candle

    if result["status"] == "started":
        _record_initial_feed_gap(tick_minute)
        # Price-only protection remains active; stale M1 candles cannot drive
        # Smart Early Exit while the feed is paused.
        await check_active_trade(
            app, price, None if MARKET_GAP_GUARD.paused else CANDLES
        )
        return

    if result["missing_minutes"]:
        if (
            not MARKET_GAP_GUARD.paused
            and is_expected_market_session_gap(
                result.get("gap_from_utc"), result.get("gap_to_utc")
            )
        ):
            CANDLES.clear()
            logging.info(
                "MARKET SESSION GAP: scheduled closure accepted; "
                "fresh M1 buffer will rebuild after reopen; missing_minutes=%s",
                result["missing_minutes"],
            )
            await check_active_trade(app, price, None)
            return

        observation = MARKET_GAP_GUARD.observe(result)
        if observation.get("additional_gap"):
            logging.warning(
                "MARKET FEED ADDITIONAL GAP while entry analysis remains paused; "
                "additional_from=%s additional_to=%s original_pending_gap=%s",
                observation.get("additional_gap_from_utc"),
                observation.get("additional_gap_to_utc"),
                observation.get("pending_gap"),
            )
        elif observation.get("gap_detected"):
            logging.critical(
                "MARKET FEED GAP: entry analysis paused for this process; "
                "missing_minutes=%s pending_gap=%s",
                result["missing_minutes"],
                observation.get("pending_gap"),
            )
        CANDLES.clear()
        # Continue SL/TP monitoring from the live price, but fail closed on
        # candle-dependent early-exit evidence after a continuity break.
        await check_active_trade(app, price, None)
        return

    # Continue SL/TP monitoring during a pause, but never use the pre-gap
    # candle buffer for Smart Early Exit or new-entry analysis.
    await check_active_trade(
        app, price, None if MARKET_GAP_GUARD.paused else CANDLES
    )

    if MARKET_GAP_GUARD.paused:
        return

    closed = result.get("completed_candle")
    if closed is None:
        return

    closed_candle = _analysis_candle_from_live(closed)
    CANDLES.append(closed_candle)

    if len(CANDLES) > 200:
        CANDLES.pop(0)

    print(
        f"Candle closed: {closed_candle}",
        flush=True
    )

    # Entry readiness comes from the independently validated H1/M15/M5 feed
    # and the closed-M5 selector below. The rolling M1 buffer is retained for
    # feed continuity and trade management, not as a second 200-minute warm-up.
    global LAST_ANALYZED_M5_CANDLE
    mtf_candles = None
    mtf_age_seconds = None
    mtf_cache_status = "MISSING"
    if SMC_ICT_CANDLES is not None and SMC_ICT_LAST_REFRESH is not None:
        mtf_age_seconds = (
            datetime.now(timezone.utc) - SMC_ICT_LAST_REFRESH
        ).total_seconds()
        if 0 <= mtf_age_seconds <= 180:
            mtf_candles = SMC_ICT_CANDLES
            mtf_cache_status = "FRESH"
        else:
            mtf_cache_status = "STALE"

    if mtf_candles is None:
        logging.warning(
            "ENTRY_GATE_BLOCKED reason=MTF_CACHE_%s age_seconds=%s "
            "live_m1_closed=%s; waiting for fresh H1/M15/M5 provider candles",
            mtf_cache_status,
            round(mtf_age_seconds, 1) if mtf_age_seconds is not None else None,
            len(CANDLES),
        )

    m5_candle = select_new_closed_m5_candle(
        mtf_candles,
        data.get("timestamp"),
        LAST_ANALYZED_M5_CANDLE,
    )
    if m5_candle is None:
        latest_m5_time = None
        if isinstance(mtf_candles, dict) and isinstance(mtf_candles.get("M5"), list) and mtf_candles["M5"]:
            latest_m5_time = mtf_candles["M5"][-1].get("time")
        logging.info(
            "ENTRY_GATE_BLOCKED reason=NO_FRESH_CLOSED_M5 "
            "tick_timestamp=%s latest_m5_open_time=%s last_analyzed_m5=%s "
            "mtf_cache_status=%s mtf_age_seconds=%s live_m1_closed=%s",
            data.get("timestamp"),
            latest_m5_time,
            LAST_ANALYZED_M5_CANDLE,
            mtf_cache_status,
            round(mtf_age_seconds, 1) if mtf_age_seconds is not None else None,
            len(CANDLES),
        )
        return

    # Analyze first. If the analysis itself raises, leave this candle
    # eligible for the next valid processing cycle instead of silently
    # consuming it. Once analysis returns, mark it before any Telegram send.
    # TEST-only signal-frequency profile selected from historical replay comparisons.
    # It relaxes indicator confluence while preserving DI, the closed-M5 candle,
    # full H1/M15/M5 SMC confirmation, entry-zone validation and unchanged risk.
    analysis = analyze_gold([
        {
            "time": candle["time"],
            "open": candle["open"],
            "high": candle["high"],
            "low": candle["low"],
            "close": candle["close"],
        } for candle in mtf_candles["M5"]
    ], mtf_candles=mtf_candles,
       adx_minimum=18,
       rsi_buy_range=(50, 70),
       rsi_sell_range=(30, 50),
       ema_alignment_mode="FAST_WITH_200")
    diagnostics = analysis.get("diagnostics", {})
    gate_failures = diagnostics.get("gate_failures", {})
    global SIGNAL_DIAGNOSTIC_CANDLES
    SIGNAL_DIAGNOSTIC_CANDLES += 1
    for side, failures in gate_failures.items():
        if not isinstance(failures, list):
            continue
        for gate in failures:
            key = f"{side}.{gate}"
            SIGNAL_GATE_REJECTIONS[key] = SIGNAL_GATE_REJECTIONS.get(key, 0) + 1
    smc_diagnostics = diagnostics.get("smc_ict_gate", {})
    logging.info(
        "SIGNAL_DIAGNOSTICS candle=%s signal=%s base_setup=%s "
        "gate_failures=%s smc=%s",
        m5_candle["time"],
        analysis.get("signal"),
        analysis.get("base_setup"),
        json.dumps(gate_failures, sort_keys=True, separators=(",", ":")),
        json.dumps({
            "ready": smc_diagnostics.get("ready"),
            "reason": smc_diagnostics.get("reason"),
            "bias": smc_diagnostics.get("bias"),
            "m15_trigger_count": smc_diagnostics.get("m15_trigger_count"),
            "m5_structure_bias": smc_diagnostics.get("m5_structure_bias"),
            "m5_bos": smc_diagnostics.get("m5_bos"),
            "m5_choch": smc_diagnostics.get("m5_choch"),
            "confirmation_checks": smc_diagnostics.get("confirmation_checks"),
        }, sort_keys=True, separators=(",", ":")),
    )
    logging.info(
        "SIGNAL_GATE_REJECTION_COUNTS evaluated_m5=%s counts=%s",
        SIGNAL_DIAGNOSTIC_CANDLES,
        json.dumps(SIGNAL_GATE_REJECTIONS, sort_keys=True, separators=(",", ":")),
    )
    logging.info(
        "SIGNAL_PROFILE=TEST_FAST_EMA200_ADX18_RSI50_70_BUY_30_50_SELL "
        "risk_sl_usd=10 smc_policy=FULL_H1_M15_M5"
    )
    print(
        f"Gold analysis (M5 entry candle {m5_candle['time']}): {analysis}",
        flush=True
    )
    consumed = await publish_signal(
        app,
        analysis,
        m5_candle["time"],
        price
    )
    if consumed is False:
        logging.info(
            "ENTRY_GATE_PENDING reason=WAITING_FOR_ENTRY_ZONE m5_candle=%s "
            "live_price=%s entry_zone=%s; retrying on the next completed M1 candle",
            m5_candle["time"],
            price,
            analysis.get("entry_zone"),
        )
        return
    LAST_ANALYZED_M5_CANDLE = m5_candle["time"]


async def smc_ict_timeframe_loop():
    """Refresh provider-built closed H1/M15/M5 candles off the tick-processing path."""
    global SMC_ICT_CANDLES, SMC_ICT_LAST_REFRESH
    while True:
        try:
            refreshed = await asyncio.to_thread(fetch_smc_ict_timeframes)
            SMC_ICT_CANDLES = refreshed
            SMC_ICT_LAST_REFRESH = datetime.now(timezone.utc)
            logging.info(
                "SMC/ICT_TIMEFRAME_CACHE_REFRESHED counts=H1:%s,M15:%s,M5:%s "
                "latest_open_times=H1:%s,M15:%s,M5:%s",
                len(refreshed.get("H1", [])),
                len(refreshed.get("M15", [])),
                len(refreshed.get("M5", [])),
                refreshed.get("H1", [])[-1].get("time") if refreshed.get("H1") else None,
                refreshed.get("M15", [])[-1].get("time") if refreshed.get("M15") else None,
                refreshed.get("M5", [])[-1].get("time") if refreshed.get("M5") else None,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.warning(
                "SMC/ICT timeframe refresh failed; cached data expires after 180 seconds; "
                "error_type=%s detail=%s",
                type(exc).__name__,
                str(exc).replace("\\n", " ")[:180],
            )
        await asyncio.sleep(60)


# MARKET DATA MONITOR
# ==========================================

async def monitor_market_data(app):

    history_attempted = False

    while True:

        PERSISTENCE_GUARD.ensure_ready()
        process = None

        try:

            if len(CANDLES) < 200 and not history_attempted:
                history_attempted = True

                print(
                    "Loading historical gold candles...",
                    flush=True
                )

                historical = await asyncio.to_thread(
                    load_historical_candles_or_empty
                )

                CANDLES.clear()
                CANDLES.extend(historical)

                if historical:
                    print(
                        f"Historical candles loaded: {len(CANDLES)}/200",
                        flush=True
                    )
                else:
                    print(
                        "Historical M1 candles unavailable or invalid; "
                        "continuing live feed. Entry analysis requires the "
                        "independent validated H1/M15/M5 cache and 200 closed M5 candles.",
                        flush=True
                    )

            process = await asyncio.create_subprocess_exec(

                sys.executable,

                "market_data.py",

                stdout=asyncio.subprocess.PIPE,

                stderr=asyncio.subprocess.STDOUT
            )

            print(
                "Gold price feed started",
                flush=True
            )

            while True:

                line = await process.stdout.readline()

                if not line:
                    break

                message = line.decode(
                    errors="replace"
                ).strip()

                try:

                    data = json.loads(message)

                    if (
                        isinstance(data, dict)
                        and data.get("symbol") == "XAUUSD"
                    ):

                        await process_price(
                            data,
                            app
                        )

                except json.JSONDecodeError:

                    if "TICK |" in message:

                        print(
                            message,
                            flush=True
                        )

                    continue

                except (ValueError, KeyError, TypeError) as exc:

                    logging.error(
                        "Error processing market data; error_type=%s",
                        type(exc).__name__
                    )

                    continue

            await process.wait()

            print(
                f"Market feed stopped: {process.returncode}",
                flush=True
            )

        except asyncio.CancelledError:

            raise

        except PersistenceError:

            logging.critical(
                "Market monitor stopped permanently after a persistence failure."
            )
            return

        except Exception as exc:

            logging.exception(
                "Market data error; error_type=%s",
                type(exc).__name__
            )

        finally:

            if process and process.returncode is None:

                process.terminate()

                await process.wait()

        await asyncio.sleep(5)


# ==========================================
# APPLICATION STARTUP
# ==========================================

async def performance_report_loop(app):
    """Run the idempotent Saudi-time report scheduler once per minute."""
    while True:
        try:
            result = await report_scheduler.run_report_cycle(app.bot, limit=6)
            if result["scheduled"] or any(result["deliveries"].values()):
                logging.info("Performance report cycle completed: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.exception(
                "Performance report cycle failed; error_type=%s",
                type(exc).__name__,
            )
        await asyncio.sleep(60)


async def post_init(app):

    # Avoid publishing duplicate connectivity notices on every automatic restart.
    # An owner may explicitly request the existing notice during a controlled check.
    if os.getenv("GOLD_AI_SEND_STARTUP_NOTICE") == "1":
        await test_channels(app)

    # Keep owner controls opt-in and test-only; abort before feed startup on
    # invalid owner configuration or database/bootstrap state.
    try:
        admin_task = activate_owner_console(app)
    except Exception:
        logging.exception("Owner console activation failed; refusing partial activation")
        raise
    if admin_task is not None:
        app.bot_data["admin_maintenance_task"] = admin_task
    else:
        # The owner maintenance worker already runs the same idempotent report
        # cycle; avoid starting a duplicate scheduler when that worker is active.
        app.bot_data["report_task"] = asyncio.create_task(
            performance_report_loop(app)
        )
    app.bot_data["smc_ict_task"] = asyncio.create_task(
        smc_ict_timeframe_loop()
    )
    app.bot_data["market_task"] = asyncio.create_task(
        monitor_market_data(app)
    )


async def post_shutdown(app):

    task = app.bot_data.get(
        "market_task"
    )

    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    smc_task = app.bot_data.get("smc_ict_task")
    if smc_task:
        smc_task.cancel()
        await asyncio.gather(smc_task, return_exceptions=True)

    report_task = app.bot_data.get("report_task")
    if report_task:
        report_task.cancel()
        await asyncio.gather(report_task, return_exceptions=True)

    admin_task = app.bot_data.get("admin_maintenance_task")
    if admin_task:
        admin_task.cancel()
        await asyncio.gather(admin_task, return_exceptions=True)

    if not PERSISTENCE_GUARD.failed:
        try:
            save_state()
        except PersistenceError:
            logging.critical(
                "Final shutdown save failed; trading state requires owner review."
            )
    else:
        logging.critical(
            "Shutdown save skipped because persistence failure is already latched."
        )


# ==========================================
# MAIN
# ==========================================

def main():

    # FadeHost operator-controlled environment hold. Set GOLD_AI_START_HOLD=1
    # in the host control plane before starting the app to keep the process
    # alive without loading state, connecting Telegram, or generating signals.
    if start_hold_enabled():
        logging.critical(
            "GOLD AI ELITE START HOLD is active; Telegram and trading startup are disabled."
        )
        threading.Event().wait()
        return

    token = os.getenv("BOT_TOKEN")

    if not token:

        raise RuntimeError(
            "BOT_TOKEN is missing"
        )

    bot_performance_bridge.initialize()
    logging.info("Persistent performance ledger initialized.")
    recover_approved_test_trade_maintenance()
    load_state()

    app = (

        Application.builder()

        .token(token)

        .post_init(post_init)

        .post_shutdown(post_shutdown)

        .build()
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("history", history)
    )

    print(
        "GOLD AI ELITE Version 3.6 is running...",
        flush=True
    )

    # Explicitly request callback_query updates; Telegram may retain a prior allowed_updates filter.
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":

    main()
