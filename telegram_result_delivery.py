"""Dependency-light fallback policy for Telegram trade-result sends.

An explicit Telegram BadRequest rejects the request; a reply-based rejection
may be retried once without reply metadata. Transport/timeout errors propagate
because Telegram may have accepted the request before the response was lost.
"""
from __future__ import annotations

from typing import Any, Callable, Optional


def _is_bad_request(error: Exception) -> bool:
    # Avoid importing python-telegram-bot at module import time: the bot's
    # persistence tests deliberately load bot.py with lightweight Telegram stubs.
    return any(cls.__name__ == "BadRequest" for cls in type(error).__mro__)


async def send_result_message(
    bot: Any,
    *,
    chat_id: int | str,
    text: str,
    reply_to_message_id: Optional[int] = None,
    reply_parameters_factory: Optional[Callable[[int], Any]] = None,
):
    """Send a result, retrying an explicitly rejected reply as standalone.

    Returns the accepted Telegram Message, or None after a definitive
    BadRequest rejection. Any non-BadRequest exception is propagated.
    """
    kwargs = {"chat_id": chat_id, "text": text}
    if reply_to_message_id is not None:
        if reply_parameters_factory is None:
            raise ValueError("reply_parameters_factory is required for reply sends")
        kwargs["reply_parameters"] = reply_parameters_factory(message_id=reply_to_message_id)
    try:
        return await bot.send_message(**kwargs)
    except Exception as exc:
        if not _is_bad_request(exc):
            raise
        if reply_to_message_id is None:
            return None

    # The reply request was definitively rejected; retry exactly once without
    # reply metadata. Never retry a transport/timeout failure.
    try:
        return await bot.send_message(chat_id=chat_id, text=text)
    except Exception as exc:
        if _is_bad_request(exc):
            return None
        raise
