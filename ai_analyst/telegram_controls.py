"""Private owner Telegram controls for the in-process AI mode controller."""
from __future__ import annotations

import logging
import os
from typing import Any

from .mode_controller import AIMode, ai_mode_controller


def _is_authorized(update: Any, owner_id: int) -> bool:
    user = getattr(update, "effective_user", None)
    chat = getattr(update, "effective_chat", None)
    return bool(
        user and chat
        and getattr(chat, "type", None) == "private"
        and type(getattr(user, "id", None)) is int
        and user.id == owner_id
    )


def _keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("إيقاف AI", callback_data="ai:runtime:OFF"),
            InlineKeyboardButton("اختبار SHADOW", callback_data="ai:runtime:SHADOW"),
        ],
        [
            InlineKeyboardButton("PRIMARY — اقتراح فقط", callback_data="ai:runtime:PRIMARY"),
        ],
    ])


def register_ai_mode_controls(application: Any) -> bool:
    """Register /ai controls only in production and only with an explicit owner ID."""
    from config import CHANNEL_MODE
    if CHANNEL_MODE != "production":
        return False
    raw_owner_id = os.getenv("GOLD_AI_OWNER_TELEGRAM_ID", "")
    if not raw_owner_id.isascii() or not raw_owner_id.isdigit() or int(raw_owner_id) <= 0:
        logging.warning("AI owner controls disabled: GOLD_AI_OWNER_TELEGRAM_ID is not configured")
        return False
    owner_id = int(raw_owner_id)

    async def show_modes(update, context):
        if not _is_authorized(update, owner_id):
            return
        mode = ai_mode_controller.get_mode().value
        await update.effective_message.reply_text(
            "التحكم بمحلل GOLD AI ELITE\n"
            f"الوضع الحالي: {mode}\n"
            "SHADOW لا ينشر إشارات AI. PRIMARY يبقى WAIT حتى اعتماد بوابة المخاطر.",
            reply_markup=_keyboard(),
        )

    async def change_mode(update, context):
        query = update.callback_query
        if not _is_authorized(update, owner_id):
            await query.answer("غير مصرح", show_alert=True)
            return
        requested = (query.data or "").split(":")[-1]
        try:
            snapshot = ai_mode_controller.set_mode(requested)
        except ValueError:
            await query.answer("وضع غير صالح", show_alert=True)
            return
        await query.answer("تم تحديث الوضع")
        await query.edit_message_text(
            "تم تحديث وضع محلل GOLD AI ELITE\n"
            f"الوضع الحالي: {snapshot.mode.value}\n"
            "تنبيه: لا تُرسل إشارات AI ولا تُنفذ صفقات من هذه الوحدة. "
            "PRIMARY ينتظر اعتماد بوابة المخاطر.",
            reply_markup=_keyboard(),
        )

    from telegram.ext import CallbackQueryHandler, CommandHandler
    application.add_handler(CommandHandler("ai", show_modes))
    application.add_handler(CallbackQueryHandler(change_mode, pattern=r"^ai:runtime:(OFF|SHADOW|PRIMARY)$"))
    return True
