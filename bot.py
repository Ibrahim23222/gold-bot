
import os
import sys
import json
import asyncio
import logging
import urllib.request

from datetime import datetime, timezone, timedelta

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes
)

from config import PUBLIC_CHANNEL, VIP_CHANNEL
from analysis_engine import analyze_gold


logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

CANDLES = []
current_candle = None

active_trade = None
last_signal_candle = None

PUBLIC_SIGNALS_SENT = 0
PUBLIC_SIGNALS_DATE = None

SAUDI_TZ = timezone(timedelta(hours=3))

HISTORY_URL = (
    "https://biquote.io/api/XAUUSD/ohlc"
    "?interval=1m&limit=201"
)


def load_historical_candles():
    request = urllib.request.Request(
        HISTORY_URL,
        headers={"User-Agent": "GOLD-AI-ELITE"}
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))

    bars = payload.get("bars")

    if not isinstance(bars, list):
        raise RuntimeError("Invalid BiQuote candle response")

    historical = []

    for bar in bars:
        if bar.get("isOpen") is True:
            continue

        candle_time = datetime.fromisoformat(
            bar["openTime"].replace("Z", "+00:00")
        )

        if candle_time.tzinfo is None:
            candle_time = candle_time.replace(tzinfo=timezone.utc)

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

    historical.sort(key=lambda c: c["time"])
    historical = historical[-200:]

    if len(historical) != 200:
        raise RuntimeError(
            f"Expected 200 closed candles, got {len(historical)}"
        )

    return historical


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
                "Could not send test message to %s", channel
            )


def format_signal(result):
    targets = result["take_profit"]

    return (
        "🥇 GOLD AI ELITE\n"
        "━━━━━━━━━━━━━━\n"
        f"🔴 إشارة بيع XAUUSD\n"
        f"📍 الدخول: {result['entry']}\n"
        f"🛑 وقف الخسارة: {result['stop_loss']}\n"
        f"🎯 TP1: {targets[0]}\n"
        f"🎯 TP2: {targets[1]}\n"
        f"🎯 TP3: {targets[2]}\n"
        "━━━━━━━━━━━━━━\n"
        f"RSI: {result['rsi']}\n"
        f"ATR: {result['atr']}\n"
        "⚠️ إدارة المخاطر مسؤولية المتداول."
        if result["signal"] == "SELL"
        else
        "🥇 GOLD AI ELITE\n"
        "━━━━━━━━━━━━━━\n"
        f"🟢 إشارة شراء XAUUSD\n"
        f"📍 الدخول: {result['entry']}\n"
        f"🛑 وقف الخسارة: {result['stop_loss']}\n"
        f"🎯 TP1: {targets[0]}\n"
        f"🎯 TP2: {targets[1]}\n"
        f"🎯 TP3: {targets[2]}\n"
        "━━━━━━━━━━━━━━\n"
        f"RSI: {result['rsi']}\n"
        f"ATR: {result['atr']}\n"
        "⚠️ إدارة المخاطر مسؤولية المتداول."
    )


async def publish_signal(app, result, candle_time):
    global active_trade
    global last_signal_candle
    global PUBLIC_SIGNALS_SENT
    global PUBLIC_SIGNALS_DATE

    if result.get("signal") not in ("BUY", "SELL"):
        return

    if active_trade is not None:
        print("Signal skipped: another trade is active", flush=True)
        return

    if candle_time == last_signal_candle:
        return

    today = datetime.now(SAUDI_TZ).date()

    if PUBLIC_SIGNALS_DATE != today:
        PUBLIC_SIGNALS_DATE = today
        PUBLIC_SIGNALS_SENT = 0

    message = format_signal(result)
    recipients = []

    # VIP receives every valid signal.
    try:
        await app.bot.send_message(
            chat_id=VIP_CHANNEL,
            text=message
        )
        recipients.append(VIP_CHANNEL)
        print("Signal sent to VIP", flush=True)
    except Exception:
        logging.exception("VIP signal delivery failed")

    # Public channel: maximum two signals per Saudi day.
    if PUBLIC_SIGNALS_SENT < 2:
        try:
            await app.bot.send_message(
                chat_id=PUBLIC_CHANNEL,
                text=message
            )
            recipients.append(PUBLIC_CHANNEL)
            PUBLIC_SIGNALS_SENT += 1
            print(
                f"Public signals today: {PUBLIC_SIGNALS_SENT}/2",
                flush=True
            )
        except Exception:
            logging.exception("Public signal delivery failed")

    if not recipients:
        print("Signal was not delivered to any channel", flush=True)
        return

    active_trade = {
        "direction": result["signal"],
        "entry": float(result["entry"]),
        "stop_loss": float(result["stop_loss"]),
        "targets": [float(x) for x in result["take_profit"]],
        "next_target": 0,
        "recipients": recipients
    }

    last_signal_candle = candle_time

    print("Trade monitoring started", flush=True)


async def send_trade_alert(app, message):
    if active_trade is None:
        return

    for channel in active_trade["recipients"]:
        try:
            await app.bot.send_message(
                chat_id=channel,
                text=message
            )
        except Exception:
            logging.exception(
                "Trade alert delivery failed to %s", channel
            )


async def check_active_trade(app, price):
    global active_trade

    if active_trade is None:
        return

    trade = active_trade
    direction = trade["direction"]

    # Check stop loss first.
    if (
        direction == "BUY"
        and price <= trade["stop_loss"]
    ) or (
        direction == "SELL"
        and price >= trade["stop_loss"]
    ):
        await send_trade_alert(
            app,
            "🛑 GOLD AI ELITE\n"
            "تم الوصول إلى وقف الخسارة SL\n"
            f"السعر الحالي: {price:.2f}"
        )

        print("Stop loss reached", flush=True)
        active_trade = None
        return

    targets = trade["targets"]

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

        await send_trade_alert(
            app,
            "🎯 GOLD AI ELITE\n"
            f"تم تحقيق الهدف TP{target_number} ✅\n"
            f"السعر الحالي: {price:.2f}"
        )

        print(f"TP{target_number} reached", flush=True)

        trade["next_target"] += 1

    if trade["next_target"] == 3:
        await send_trade_alert(
            app,
            "🏆 GOLD AI ELITE\n"
            "تم تحقيق جميع الأهداف TP1 وTP2 وTP3 ✅"
        )

        print("All targets reached", flush=True)
        active_trade = None


async def process_price(data, app):
    global current_candle

    price = float(data["mid"])

    # Monitor active trade on every incoming price tick.
    await check_active_trade(app, price)

    now = datetime.now(timezone.utc)
    minute = now.replace(second=0, microsecond=0)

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
            current_candle["high"], price
        )
        current_candle["low"] = min(
            current_candle["low"], price
        )
        current_candle["close"] = price
        return

    if minute > candle_time:
        closed_candle = current_candle.copy()
        CANDLES.append(closed_candle)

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
                closed_candle["time"]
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
                CANDLES.extend(historical)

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

            print("Gold price feed started", flush=True)

            while True:
                line = await process.stdout.readline()

                if not line:
                    break

                message = line.decode(
                    errors="replace"
                ).strip()

                try:
                    data = json.loads(message)

                    if data.get("symbol") == "XAUUSD":
                        await process_price(data, app)

                except (json.JSONDecodeError, ValueError, KeyError):
                    continue

            await process.wait()

            print(
                f"Market feed stopped: {process.returncode}",
                flush=True
            )

        except asyncio.CancelledError:
            raise

        except Exception:
            logging.exception("Market data error")

        finally:
            if process and process.returncode is None:
                process.terminate()
                await process.wait()

        await asyncio.sleep(5)


async def post_init(app):
    await test_channels(app)

    app.bot_data["market_task"] = asyncio.create_task(
        monitor_market_data(app)
    )


async def post_shutdown(app):
    task = app.bot_data.get("market_task")

    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def main():
    token = os.getenv("BOT_TOKEN")

    if not token:
        raise RuntimeError("BOT_TOKEN is missing")

    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", start))

    print("GOLD AI ELITE is running...", flush=True)

    app.run_polling()


if __name__ == "__main__":
    main()
