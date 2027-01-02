"""Telegram delivery worker for the durable trade notification outbox.

This module is intentionally not wired into bot.py yet. It preserves the
existing channel behavior: reply to published entries, and forward the exact
VIP result/update to the public channel when no public entry was published.
"""
from __future__ import annotations

from typing import Any, Optional

import admin_database
import trade_outbox
from config import PUBLIC_CHANNEL, VIP_CHANNEL

CHANNELS = {"public": PUBLIC_CHANNEL, "vip": VIP_CHANNEL}


def _reply_parameters(message_id: int):
    # Keep the module importable in the dependency-free unit-test matrix.
    # Production bot.py already requires python-telegram-bot and receives its
    # native ReplyParameters object here.
    try:
        from telegram import ReplyParameters
    except ImportError:
        return {"message_id": message_id}
    return ReplyParameters(message_id=message_id)
TERMINAL_TELEGRAM_ERRORS = {"Forbidden", "BadRequest", "ChatMigrated"}


def _vip_counterpart(row: dict, *, db_path: Optional[str] = None) -> Optional[dict]:
    key = row.get("idempotency_key")
    if not isinstance(key, str) or not key.endswith(":public"):
        return None
    vip_key = key[:-len(":public")] + ":vip"
    with admin_database.connect(db_path) as conn:
        result = conn.execute(
            "SELECT * FROM trade_notifications WHERE idempotency_key=?",
            (vip_key,),
        ).fetchone()
    return dict(result) if result is not None else None


def _defer_public_row(row: dict, vip_row: Optional[dict], *,
                      db_path: Optional[str] = None) -> dict:
    if vip_row is None:
        trade_outbox.mark_uncertain(
            row["id"], row["claim_token"],
            "RuntimeError: Telegram notification delivery failed",
            db_path=db_path,
        )
        return {"notification_id": row["id"], "outcome": "uncertain",
                "reason": "missing_vip_counterpart"}

    status = vip_row["status"]
    if status == "sent" and type(vip_row["telegram_message_id"]) is int:
        return {"notification_id": row["id"], "outcome": "ready_to_forward",
                "vip_message_id": vip_row["telegram_message_id"]}
    if status in {"pending", "retryable", "sending"}:
        trade_outbox.mark_retryable(
            row["id"], row["claim_token"],
            "RuntimeError: Telegram notification delivery failed",
            db_path=db_path,
        )
        return {"notification_id": row["id"], "outcome": "deferred",
                "reason": "vip_delivery_not_confirmed"}
    if status == "uncertain":
        trade_outbox.mark_uncertain(
            row["id"], row["claim_token"],
            "RuntimeError: Telegram notification delivery failed",
            db_path=db_path,
        )
        return {"notification_id": row["id"], "outcome": "uncertain",
                "reason": "vip_delivery_uncertain"}
    trade_outbox.mark_dead(
        row["id"], row["claim_token"],
        "RuntimeError: Telegram notification delivery failed",
        db_path=db_path,
    )
    return {"notification_id": row["id"], "outcome": "dead",
            "reason": "vip_delivery_terminal"}


async def deliver_claimed_notification(bot: Any, row: dict, *,
                                       db_path: Optional[str] = None) -> dict:
    """Deliver one already-claimed outbox row and persist its exact outcome."""
    notification_id = row["id"]
    token = row["claim_token"]
    channel_type = row["channel_type"]
    if channel_type not in CHANNELS:
        trade_outbox.mark_dead(
            notification_id, token,
            "BadRequest: Telegram notification delivery failed",
            db_path=db_path,
        )
        return {"notification_id": notification_id, "outcome": "dead",
                "reason": "unsupported_channel"}

    try:
        if channel_type == "public" and row["notification_type"] != "entry" \
                and row["reply_to_message_id"] is None:
            dependency = _defer_public_row(
                row, _vip_counterpart(row, db_path=db_path), db_path=db_path
            )
            if dependency["outcome"] != "ready_to_forward":
                return dependency
            message = await bot.forward_message(
                chat_id=PUBLIC_CHANNEL,
                from_chat_id=VIP_CHANNEL,
                message_id=dependency["vip_message_id"],
            )
        else:
            kwargs = {
                "chat_id": CHANNELS[channel_type],
                "text": row["message_text"],
            }
            if row["reply_to_message_id"] is not None:
                kwargs["reply_parameters"] = _reply_parameters(
                    row["reply_to_message_id"]
                )
            message = await bot.send_message(**kwargs)

        message_id = getattr(message, "message_id", None)
        if type(message_id) is not int or message_id <= 0:
            trade_outbox.mark_uncertain(
                notification_id, token,
                "RuntimeError: Telegram notification delivery failed",
                db_path=db_path,
            )
            return {"notification_id": notification_id, "outcome": "uncertain",
                    "reason": "missing_telegram_message_id"}

        if not trade_outbox.mark_sent(
            notification_id, token, message_id, db_path=db_path
        ):
            return {"notification_id": notification_id, "outcome": "stale_claim"}
        return {"notification_id": notification_id, "outcome": "sent",
                "telegram_message_id": message_id}

    except Exception as exc:
        kind = type(exc).__name__
        safe_error = f"{kind}: Telegram notification delivery failed"
        if kind == "RetryAfter":
            trade_outbox.mark_retryable(
                notification_id, token, safe_error, db_path=db_path
            )
            outcome = "retryable"
        elif kind in TERMINAL_TELEGRAM_ERRORS:
            trade_outbox.mark_dead(
                notification_id, token, safe_error, db_path=db_path
            )
            outcome = "dead"
        else:
            trade_outbox.mark_uncertain(
                notification_id, token, safe_error, db_path=db_path
            )
            outcome = "uncertain"
        return {"notification_id": notification_id, "outcome": outcome,
                "error_type": kind}


async def run_delivery_cycle(bot: Any, *, limit: int = 10,
                             db_path: Optional[str] = None) -> dict:
    """Claim and process a bounded FIFO batch; uncertain sends are never replayed."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    claimed = trade_outbox.claim_notifications(limit=limit, db_path=db_path)
    results = []
    for row in claimed:
        results.append(await deliver_claimed_notification(bot, row, db_path=db_path))
    counts = {name: 0 for name in (
        "sent", "retryable", "deferred", "uncertain", "dead", "stale_claim"
    )}
    for result in results:
        counts[result["outcome"]] += 1
    return {"claimed": len(claimed), "outcomes": counts, "results": results}
