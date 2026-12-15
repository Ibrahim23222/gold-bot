
import os
import sys
import json
import asyncio
import logging
import urllib.request

from datetime import datetime, timezone, timedelta, date

from telegram import Update, ReplyParameters
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes
)

from config import PUBLIC_CHANNEL, VIP_CHANNEL
from analysis_engine import analyze_gold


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
current_candle = None

active_trade = None
last_signal_candle = None

PUBLIC_SIGNALS_SENT = 0
PUBLIC_SIGNALS_DATE = None

SAUDI_TZ = timezone(timedelta(hours=3))

# FadeHost persistent storage
STATE_FILE = "/data/gold_ai_state.json"

HISTORY_URL = (
    "https://biquote.io/api/XAUUSD/ohlc"
    "?interval=1m&limit=201"
)


# ==========================================
# PERSISTENT STATE
# ==========================================

def save_state():

    state = {
        "active_trade": active_trade,
        "last_signal_candle": last_signal_candle,
        "public_signals_sent": PUBLIC_SIGNALS_SENT,
        "public_signals_date": (
            PUBLIC_SIGNALS_DATE.isoformat()
            if PUBLIC_SIGNALS_DATE else None
        )
    }

    temporary_file = STATE_FILE + ".tmp"

    try:

        with open(
            temporary_file,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                state,
                file,
                ensure_ascii=False,
                indent=2
            )

        os.replace(
            temporary_file,
            STATE_FILE
        )

        logging.info(
            "Persistent state saved successfully."
        )

    except Exception:

        logging.exception(
            "Could not save persistent bot state"
        )

        try:
            if os.path.exists(temporary_file):
                os.remove(temporary_file)
        except OSError:
            pass


def load_state():

    global active_trade
    global last_signal_candle
    global PUBLIC_SIGNALS_SENT
    global PUBLIC_SIGNALS_DATE

    if not os.path.exists(STATE_FILE):

        print(
            "No previous state file. Starting fresh.",
            flush=True
        )

        return

    try:

        with open(
            STATE_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            state = json.load(file)

        if not isinstance(state, dict):
            raise ValueError("Invalid state file format")

        saved_trade = state.get("active_trade")

        if isinstance(saved_trade, dict):

            required_keys = (
                "direction",
                "entry",
                "entry_zone",
                "stop_loss",
                "current_stop",
                "targets",
                "next_target",
                "protection_stage",
                "message_ids"
            )

            if all(key in saved_trade for key in required_keys):

                active_trade = saved_trade

            else:

                logging.error(
                    "Saved trade state is incomplete. "
                    "Active trade was not restored."
                )

        last_signal_candle = state.get(
            "last_signal_candle"
        )

        saved_count = state.get(
            "public_signals_sent",
            0
        )

        PUBLIC_SIGNALS_SENT = max(
            0,
            min(2, int(saved_count))
        )

        saved_date = state.get(
            "public_signals_date"
        )

        if saved_date:

            PUBLIC_SIGNALS_DATE = date.fromisoformat(
                saved_date
            )

        print(
            "Persistent state loaded successfully.",
            flush=True
        )

        if active_trade is not None:

            print(
                "An active trade was restored.",
                flush=True
            )

        print(
            f"Restored public signals count: "
            f"{PUBLIC_SIGNALS_SENT}/2",
            flush=True
        )

    except Exception:

        logging.exception(
            "Could not load persistent bot state"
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

        if bar.get("isOpen") is True:
            continue

        candle_time = datetime.fromisoformat(
            bar["openTime"].replace("Z", "+00:00")
        )

        if candle_time.tzinfo is None:

            candle_time = candle_time.replace(
                tzinfo=timezone.utc
            )

        candle_time = candle_time.astimezone(
            timezone.utc
        ).replace(second=0, microsecond=0)

        historical.append({

            "time": candle_time.isoformat(),

            "open": float(bar["open"]),

            "high": float(bar["high"]),

            "low": float(bar["low"]),

            "close": float(bar["close"])
        })

    historical.sort(
        key=lambda candle: candle["time"]
    )

    historical = historical[-200:]

    if len(historical) != 200:

        raise RuntimeError(
            f"Expected 200 closed candles, got {len(historical)}"
        )

    return historical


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

        except Exception:

            logging.exception(
                "Could not send test message to %s",
                channel
            )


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

    global active_trade
    global last_signal_candle
    global PUBLIC_SIGNALS_SENT
    global PUBLIC_SIGNALS_DATE

    if result.get("signal") not in ("BUY", "SELL"):
        return

    if active_trade is not None:

        print(
            "Signal skipped: another trade is active",
            flush=True
        )

        return

    if candle_time == last_signal_candle:
        return

    if not validate_entry_zone(result, live_price):
        return

    today = datetime.now(SAUDI_TZ).date()

    if PUBLIC_SIGNALS_DATE != today:

        PUBLIC_SIGNALS_DATE = today
        PUBLIC_SIGNALS_SENT = 0

        save_state()

    message = format_signal(result)

    message_ids = {}

    # VIP CHANNEL
    # VIP receives every new entry signal.

    try:

        sent_message = await app.bot.send_message(
            chat_id=VIP_CHANNEL,
            text=message
        )

        message_ids[VIP_CHANNEL] = sent_message.message_id

        print(
            "Signal sent to VIP",
            flush=True
        )

    except Exception:

        logging.exception(
            "VIP signal delivery failed"
        )

    # PUBLIC CHANNEL
    # Maximum two entry signals per Saudi calendar day.

    if PUBLIC_SIGNALS_SENT < 2:

        try:

            sent_message = await app.bot.send_message(
                chat_id=PUBLIC_CHANNEL,
                text=message
            )

            message_ids[PUBLIC_CHANNEL] = sent_message.message_id

            PUBLIC_SIGNALS_SENT += 1

            save_state()

            print(
                f"Public signals today: {PUBLIC_SIGNALS_SENT}/2",
                flush=True
            )

        except Exception:

            logging.exception(
                "Public signal delivery failed"
            )

    if not message_ids:

        print(
            "Signal was not delivered to any channel",
            flush=True
        )

        return

    # INITIAL TRADE STATE
    # All levels use the zone midpoint as reference entry.

    active_trade = {

        "direction": result["signal"],

        "entry": float(result["entry"]),

        "entry_zone": [
            float(result["entry_zone"][0]),
            float(result["entry_zone"][1])
        ],

        "stop_loss": float(result["stop_loss"]),

        "current_stop": float(result["stop_loss"]),

        "targets": [
            float(target)
            for target in result["take_profit"]
        ],

        "next_target": 0,

        "protection_stage": 0,

        "message_ids": message_ids
    }

    last_signal_candle = candle_time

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
        f"Original signal message IDs: {message_ids}",
        flush=True
    )


# ==========================================
# SEND TRADE ALERTS
# REPLY IF ENTRY MESSAGE EXISTS
# OTHERWISE SEND STANDALONE RESULT
# ==========================================

async def send_trade_alert(app, message):

    if active_trade is None:
        return

    message_ids = active_trade.get(
        "message_ids",
        {}
    )

    # Both channels receive every trade result.
    # If Telegram rejects reply metadata, retry once as a standalone
    # message so a bad reply reference does not block trade finalization.
    channels = (VIP_CHANNEL, PUBLIC_CHANNEL)

    for channel in channels:

        original_message_id = message_ids.get(
            channel,
            message_ids.get(str(channel))
        )

        try:

            if original_message_id is not None:
                try:
                    await app.bot.send_message(
                        chat_id=channel,
                        text=message,
                        reply_parameters=ReplyParameters(
                            message_id=original_message_id
                        )
                    )
                except BadRequest as exc:
                    logging.warning(
                        "Telegram rejected trade-result reply to %s; "
                        "retrying as standalone message; error=%s",
                        channel,
                        exc
                    )
                    await app.bot.send_message(
                        chat_id=channel,
                        text=message
                    )
            else:
                await app.bot.send_message(
                    chat_id=channel,
                    text=message
                )

        except BadRequest:
            logging.exception(
                "Telegram rejected standalone trade result to %s",
                channel
            )

        except Exception:
            logging.exception(
                "Trade result delivery failed to %s",
                channel
            )


# ==========================================
# TRADE MANAGEMENT & PROFIT PROTECTION
# ==========================================

async def check_active_trade(app, price):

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
                "🛑 تم الوصول إلى وقف الخسارة الأصلي SL\n"
                f"السعر الحالي: {price:.2f}"
            )

            print(
                "Original stop loss reached",
                flush=True
            )

        else:

            message = (
                "🛡️ تم إغلاق متابعة الصفقة عند مستوى الحماية.\n"
                "الصفقة حققت أهدافاً سابقة وتمت حماية أرباحها.\n"
                f"مستوى الحماية: {current_stop:.2f}\n"
                f"السعر الحالي: {price:.2f}"
            )

            print(
                "Protected trade exit reached",
                flush=True
            )

        await send_trade_alert(
            app,
            message
        )

        active_trade = None

        save_state()

        return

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

        await send_trade_alert(
            app,
            "🎯 تم تحقيق الهدف TP" + str(index + 1) + " ✅\n"
            f"السعر الحالي: {price:.2f}"
        )

        trade["next_target"] += 1

        # AFTER TP1: MOVE STOP TO ENTRY

        if index == 0:

            trade["current_stop"] = trade["entry"]

            trade["protection_stage"] = 1

            await send_trade_alert(
                app,
                "🛡️ تم تفعيل حماية الصفقة بعد TP1.\n"
                "وقف الحماية انتقل إلى نقطة الدخول.\n"
                f"مستوى الحماية: {trade['current_stop']:.2f}"
            )

            print(
                "Protection activated at break-even",
                flush=True
            )

        # AFTER TP2: MOVE STOP TO TP1

        elif index == 1:

            trade["current_stop"] = targets[0]

            trade["protection_stage"] = 2

            await send_trade_alert(
                app,
                "🛡️ تم رفع مستوى حماية الأرباح بعد TP2.\n"
                "وقف الحماية انتقل إلى TP1.\n"
                f"مستوى الحماية: {trade['current_stop']:.2f}"
            )

            print(
                "Protection moved to TP1",
                flush=True
            )

        save_state()

    # AFTER TP3: COMPLETE TRADE

    if trade["next_target"] == 3:

        await send_trade_alert(
            app,
            "🏆 تم تحقيق جميع الأهداف TP1 وTP2 وTP3 ✅\n"
            "اكتملت متابعة الصفقة بنجاح."
        )

        print(
            "All targets reached",
            flush=True
        )

        active_trade = None

        save_state()


# ==========================================
# LIVE CANDLE PROCESSING
# ==========================================

async def process_price(data, app):

    global current_candle

    price = float(data["mid"])

    await check_active_trade(
        app,
        price
    )

    now = datetime.now(timezone.utc)

    minute = now.replace(
        second=0,
        microsecond=0
    )

    if current_candle is None:

        current_candle = {

            "time": minute.isoformat(),

            "open": price,

            "high": price,

            "low": price,

            "close": price
        }

        return

    candle_time = datetime.fromisoformat(
        current_candle["time"]
    )

    if minute == candle_time:

        current_candle["high"] = max(
            current_candle["high"],
            price
        )

        current_candle["low"] = min(
            current_candle["low"],
            price
        )

        current_candle["close"] = price

        return

    if minute > candle_time:

        closed_candle = current_candle.copy()

        CANDLES.append(
            closed_candle
        )

        if len(CANDLES) > 200:
            CANDLES.pop(0)

        print(
            f"Candle closed: {closed_candle}",
            flush=True
        )

        if len(CANDLES) >= 200:

            result = analyze_gold(CANDLES)

            print(
                f"Gold analysis: {result}",
                flush=True
            )

            await publish_signal(
                app,
                result,
                closed_candle["time"],
                price
            )

        else:

            print(
                f"Waiting for candles: {len(CANDLES)}/200",
                flush=True
            )

        current_candle = {

            "time": minute.isoformat(),

            "open": price,

            "high": price,

            "low": price,

            "close": price
        }


# ==========================================
# MARKET DATA MONITOR
# ==========================================

async def monitor_market_data(app):

    while True:

        process = None

        try:

            if len(CANDLES) < 200:

                print(
                    "Loading historical gold candles...",
                    flush=True
                )

                historical = await asyncio.to_thread(
                    load_historical_candles
                )

                CANDLES.clear()

                CANDLES.extend(
                    historical
                )

                print(
                    f"Historical candles loaded: {len(CANDLES)}/200",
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

                except (ValueError, KeyError, TypeError):

                    logging.exception(
                        "Error processing market data"
                    )

                    continue

            await process.wait()

            print(
                f"Market feed stopped: {process.returncode}",
                flush=True
            )

        except asyncio.CancelledError:

            raise

        except Exception:

            logging.exception(
                "Market data error"
            )

        finally:

            if process and process.returncode is None:

                process.terminate()

                await process.wait()

        await asyncio.sleep(5)


# ==========================================
# APPLICATION STARTUP
# ==========================================

async def post_init(app):

    await test_channels(app)

    app.bot_data["market_task"] = asyncio.create_task(
        monitor_market_data(app)
    )


async def post_shutdown(app):

    task = app.bot_data.get(
        "market_task"
    )

    if task:

        task.cancel()

        await asyncio.gather(
            task,
            return_exceptions=True
        )

    save_state()


# ==========================================
# MAIN
# ==========================================

def main():

    token = os.getenv("BOT_TOKEN")

    if not token:

        raise RuntimeError(
            "BOT_TOKEN is missing"
        )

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

    print(
        "GOLD AI ELITE Version 3.6 is running...",
        flush=True
    )

    app.run_polling()


if __name__ == "__main__":

    main()
