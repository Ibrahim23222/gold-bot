"""Short, isolated inbound-update check for the dedicated Telegram test bot.

Polls for up to 90 seconds. It does not load bot.py, market data, trade state,
production configuration, or production channel IDs. It records only update
types and fixed test labels, never message bodies or user identifiers.
"""
import asyncio
import os
import time

from telegram import Bot
from telegram.error import TelegramError

TEST_PUBLIC_CHANNEL_ID = -1005654636122
TEST_VIP_CHANNEL_ID = -1005671788645
EXPECTED_TEXT = "RECEIVE_TEST"
WINDOW_SECONDS = 90


async def main() -> int:
    token = os.getenv("GOLD_AI_TEST_BOT_TOKEN")
    if not token:
        print("FAIL: GOLD_AI_TEST_BOT_TOKEN is missing.")
        return 2

    seen = set()
    offset = None
    deadline = time.monotonic() + WINDOW_SECONDS
    started_at = int(time.time())

    async with Bot(token=token) as bot:
        me = await bot.get_me()
        webhook = await bot.get_webhook_info()
        if webhook.url:
            print("FAIL: a webhook is configured; refusing to switch or alter update delivery.")
            return 3

        print(f"READY: @{me.username}; send RECEIVE_TEST in the bot's private chat and both test channels.")

        while time.monotonic() < deadline and len(seen) < 3:
            try:
                updates = await bot.get_updates(
                    offset=offset,
                    timeout=10,
                    read_timeout=15,
                    allowed_updates=["message", "channel_post"],
                )
            except TelegramError as exc:
                print(f"FAIL: Telegram polling error ({type(exc).__name__}).")
                return 4

            for update in updates:
                offset = update.update_id + 1
                effective_message = update.effective_message
                if (
                    effective_message is None
                    or int(effective_message.date.timestamp()) < started_at
                ):
                    continue

                message = update.message
                if message is not None:
                    if (
                        message.chat.type == "private"
                        and message.text == EXPECTED_TEXT
                    ):
                        seen.add("private")
                        await message.reply_text("تم استلام رسالة الاختبار بنجاح ✅")
                        print("PASS: private message received and acknowledged.")
                    continue

                post = update.channel_post
                if post is not None and post.text == EXPECTED_TEXT:
                    if post.chat.id == TEST_PUBLIC_CHANNEL_ID:
                        seen.add("public-test")
                        print("PASS: public test-channel post received.")
                    elif post.chat.id == TEST_VIP_CHANNEL_ID:
                        seen.add("vip-test")
                        print("PASS: VIP test-channel post received.")

        missing = {"private", "public-test", "vip-test"} - seen
        if missing:
            print("INCOMPLETE: missing " + ", ".join(sorted(missing)))
            return 1

    print("PASS: all three inbound update checks completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
