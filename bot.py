import os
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

def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN is missing")

    app = Application.builder().token(token).post_init(test_channels).build()
    app.add_handler(CommandHandler("start", start))
    print("GOLD AI ELITE is running...")
    app.run_polling()

if __name__ == "__main__":
    main()
