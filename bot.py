
import os
import sys
import json
import asyncio
import logging
import urllib.request
from datetime import datetime, timezone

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

    historical.sort(key=lambda c: c["time"])

    # Keep exactly the latest 200 closed candles.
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
    message = "🥇 GOLD AI ELITE\n\nقنواتنا متصلة بنجاح ✅"

    for channel in (PUBLIC_CHANNEL, VIP_CHANNEL):
        await app.bot.send_message(
            chat_id=channel,
            text=message
        )


def process_price(data):
    global current_candle

    price = float(data["mid"])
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
                        process_price(data)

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
