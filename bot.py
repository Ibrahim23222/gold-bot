
import os
import sys
import asyncio

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from config import PUBLIC_CHANNEL, VIP_CHANNEL


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🥇 GOLD AI ELITE\n"
        "Gold trading bot is online!\n"
        "بوت الذهب جاهز لاستقبال الأوامر."
    )


async def test_channels(app):
    message = "🥇 GOLD AI ELITE\n\nقنواتنا متصلة بنجاح ✅"
    for channel in (PUBLIC_CHANNEL, VIP_CHANNEL):
        await app.bot.send_message(chat_id=channel, text=message)


async def monitor_market_data(app):
    while True:
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "market_data.py",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT
            )

            notified = False

            while True:
                line = await process.stdout.readline()
                if not line:
                    break

                message = line.decode(errors="replace").strip()

                if message.startswith("XAUUSD |") and not notified:
                    notice = (
                        "🥇 GOLD AI ELITE\n"
                        "📡 تم استقبال أول تحديث لسعر الذهب بنجاح\n\n"
                        f"{message}\n"
                        "هذه رسالة اختبار وليست إشارة تداول."
                    )

                    for channel in (PUBLIC_CHANNEL, VIP_CHANNEL):
                        await app.bot.send_message(
                            chat_id=channel,
                            text=notice
                        )

                    notified = True

            await process.wait()

        except Exception as error:
            print(f"Market data error: {error}", flush=True)

        await asyncio.sleep(10)


async def post_init(app):
    await test_channels(app)
    app.bot_data["market_task"] = asyncio.create_task(
        monitor_market_data(app)
    )


def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN is missing")

    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))

    print("GOLD AI ELITE is running...", flush=True)
    app.run_polling()


if __name__ == "__main__":
    main()
