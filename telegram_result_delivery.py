"""Safe fallback policy for Telegram trade-result sends.

Telegram BadRequest is an explicit API rejection: retry without reply metadata
once, then report a terminal rejection. Transport/timeout errors propagate so
the caller can preserve its existing fail-closed reconciliation behavior.
"""
from __future__ import annotations

from typing import Any, Optional

from telegram import ReplyParameters
from telegram.error import BadRequest


async def send_result_message(
    bot: Any,
    *,
    chat_id: int | str,
    text: str,
    reply_to_message_id: Optional[int] = None,
):
    """Send a result, retrying an explicitly rejected reply as standalone.

    Returns the accepted Telegram Message, or None after a definitive
    BadRequest rejection. Any non-BadRequest exception is propagated because
    Telegram may have accepted the request before the transport failed.
    """
    kwargs = {"chat_id": chat_id, "text": text}
    if reply_to_message_id is not None:
        kwargs["reply_parameters"] = ReplyParameters(
            message_id=reply_to_message_id
        )
    try:
        return await bot.send_message(**kwargs)
    except BadRequest:
        if reply_to_message_id is None:
            return None

    # The reply request was definitively rejected; retry exactly once without
    # reply metadata. Never retry a transport/timeout failure.
    try:
        return await bot.send_message(chat_id=chat_id, text=text)
    except BadRequest:
        return None
