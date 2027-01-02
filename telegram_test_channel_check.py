"""Safe Telegram test-channel preflight.

This script only verifies that the dedicated test bot can access the two
configured test channels and is an administrator there. It does not send
messages, start market data, load trade state, or touch production channels.

Required environment variable: GOLD_AI_TEST_BOT_TOKEN
"""
import asyncio
import os
import sys

from telegram import Bot


TEST_PUBLIC_CHANNEL_ID = -1005654636122
TEST_VIP_CHANNEL_ID = -1005671788645


async def main() -> int:
    token = os.getenv("GOLD_AI_TEST_BOT_TOKEN")
    if not token:
        print("ERROR: GOLD_AI_TEST_BOT_TOKEN is not set.")
        return 2

    async with Bot(token=token) as bot:
        me = await bot.get_me()
        print(f"Test bot authenticated: @{me.username}")

        for label, chat_id in (
            ("PUBLIC_TEST", TEST_PUBLIC_CHANNEL_ID),
            ("VIP_TEST", TEST_VIP_CHANNEL_ID),
        ):
            chat = await bot.get_chat(chat_id)
            if chat.id != chat_id:
                print(f"ERROR: {label} returned an unexpected chat ID.")
                return 1

            member = await bot.get_chat_member(chat_id, me.id)
            if member.status not in ("administrator", "creator"):
                print(
                    f"ERROR: {label}: test bot is not an administrator "
                    f"(status={member.status})."
                )
                return 1

            print(
                f"OK: {label}: chat_id={chat.id}; "
                f"type={chat.type}; bot_status={member.status}"
            )

    print("PASS: both test channels are accessible to the test bot.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as exc:
        # Do not print exception details that might contain request metadata.
        print(f"ERROR: Telegram test-channel check failed ({type(exc).__name__}).")
        raise SystemExit(1)
