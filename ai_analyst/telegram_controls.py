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

    async def show_shadow_report(update, context):
        if not _is_authorized(update, owner_id):
            return
        from .shadow_store import get_latest_shadow_event
        mode = ai_mode_controller.get_mode().value
        await update.effective_message.reply_text(
            _format_shadow_report(get_latest_shadow_event(), mode)
        )

    from telegram.ext import CallbackQueryHandler, CommandHandler
    application.add_handler(CommandHandler("ai", show_modes))
    application.add_handler(CommandHandler("ai_shadow", show_shadow_report))
    application.add_handler(CallbackQueryHandler(change_mode, pattern=r"^ai:runtime:(OFF|SHADOW|PRIMARY)$"))
    return True


def _format_shadow_report(event: dict[str, Any] | None, mode: str) -> str:
    if event is None:
        return (
            "تقرير SHADOW\n"
            f"الوضع الحالي: {mode}\n"
            "لا توجد تحليلات مسجلة حتى الآن."
        )
    decision = event.get("decision")
    if not isinstance(decision, dict):
        decision = {}
    lines = [
        "GOLD AI ELITE — تقرير SHADOW",
        f"الوضع الحالي: {mode}",
        f"الحالة: {event.get('status', 'غير معروف')}",
        f"قرار AI: {event.get('direction', 'WAIT')}",
        f"السبب: {event.get('reason', 'غير متاح')}",
        f"قرار المحرك الفني: {event.get('deterministic_signal', 'غير مسجل')}",
    ]
    as_of = event.get("as_of_utc")
    if as_of:
        lines.append(f"وقت التحليل UTC: {as_of}")
    market_status = event.get("market_status")
    if isinstance(market_status, dict) and market_status.get("spread") is not None:
        lines.append(f"السبريد الحالي: {market_status['spread']} USD")
    if decision:
        lines.extend([
            f"اتجاه السوق: {decision.get('market_bias', 'غير متاح')}",
            f"توافق الأطر: {decision.get('timeframe_alignment', 'غير متاح')}",
            f"نوع النموذج: {decision.get('setup_name', 'غير متاح')}",
            f"الثقة الوصفية: {decision.get('confidence', 'غير متاح')}%",
            f"التفسير: {decision.get('rationale', 'غير متاح')}",
        ])
        for key, label in (("evidence", "الأدلة"), ("risks", "المخاطر"), ("missing_data", "البيانات الناقصة")):
            values = decision.get(key)
            if isinstance(values, (list, tuple)) and values:
                lines.append(label + ":")
                lines.extend(f"• {value}" for value in values[:5])
    else:
        lines.append("لم يُنفذ تحليل AI؛ بوابة البيانات منعت التشغيل أو لم تتوفر نتيجة.")
    lines.append("مستويات دخول/وقف/أهداف AI: غير متاحة في مخرجات المحلل الحالية.")
    lines.append("هذا تقرير مراقبة فقط؛ لا ينشر إشارات ولا ينفذ صفقات.")
    return "\n".join(lines)
