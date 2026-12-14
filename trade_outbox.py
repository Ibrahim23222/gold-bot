"""Durable, idempotent notification outbox for GOLD AI ELITE.

This module is intentionally not wired into bot.py yet. Expired in-flight
sends become uncertain, not automatically retried, because Telegram may have
accepted a message before the process lost its response.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import admin_database

UTC = timezone.utc
MAX_ATTEMPTS = 8
MAX_BACKOFF_SECONDS = 3600


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _text(value: str, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    result = value.strip()
    if not result or len(result) > maximum:
        raise ValueError(f"Invalid {field} length")
    return result


def enqueue_notification(*, idempotency_key: str, channel_type: str,
                         notification_type: str, message_text: str,
                         trade_id: Optional[int] = None,
                         reply_to_message_id: Optional[int] = None,
                         db_path: Optional[str] = None) -> dict:
    key = _text(idempotency_key, "idempotency key", 200)
    kind = _text(notification_type, "notification type", 80)
    if not isinstance(message_text, str) or not message_text.strip() or len(message_text) > 4096:
        raise ValueError("Invalid message length")
    # Preserve the exact caller-supplied template, including intentional
    # leading/trailing whitespace and line breaks.
    message = message_text
    if channel_type not in {"public", "vip"}:
        raise ValueError("Unsupported channel type")
    if trade_id is not None and (type(trade_id) is not int or trade_id <= 0):
        raise ValueError("trade_id must be a positive integer")
    if reply_to_message_id is not None and (type(reply_to_message_id) is not int or reply_to_message_id <= 0):
        raise ValueError("reply_to_message_id must be a positive integer")
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT OR IGNORE INTO trade_notifications(
            idempotency_key,trade_id,channel_type,notification_type,message_text,
            reply_to_message_id,status,attempts,available_at_utc
        ) VALUES(?,?,?,?,?,?,'pending',0,?)""",
        (key, trade_id, channel_type, kind, message, reply_to_message_id, _iso(_now())))
        row = conn.execute("SELECT * FROM trade_notifications WHERE idempotency_key=?", (key,)).fetchone()
        expected = (trade_id,channel_type,kind,message,reply_to_message_id)
        actual = (row["trade_id"],row["channel_type"],row["notification_type"],
                  row["message_text"],row["reply_to_message_id"])
        if actual != expected:
            raise ValueError("idempotency_key already exists with different notification data")
        return dict(row)


def claim_notifications(*, limit: int = 10, lease_seconds: int = 60,
                        db_path: Optional[str] = None) -> list[dict]:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if type(lease_seconds) is not int or not 10 <= lease_seconds <= 900:
        raise ValueError("lease_seconds must be between 10 and 900")
    now = _now()
    now_text = _iso(now)
    lease_until = _iso(now + timedelta(seconds=lease_seconds))
    claimed = []
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""UPDATE trade_notifications SET status='uncertain',claim_token=NULL,
            lease_until_utc=NULL,last_error=COALESCE(last_error,'worker lease expired during send')
            WHERE status='sending' AND lease_until_utc<=?""", (now_text,))
        rows = conn.execute("""SELECT id FROM trade_notifications
            WHERE status IN ('pending','retryable') AND available_at_utc<=?
            ORDER BY id LIMIT ?""", (now_text, limit)).fetchall()
        for row in rows:
            token = uuid.uuid4().hex
            cur = conn.execute("""UPDATE trade_notifications SET status='sending',
                attempts=attempts+1,claim_token=?,lease_until_utc=?
                WHERE id=? AND status IN ('pending','retryable')""",
                (token, lease_until, row["id"]))
            if cur.rowcount == 1:
                item = conn.execute("SELECT * FROM trade_notifications WHERE id=?", (row["id"],)).fetchone()
                claimed.append(dict(item))
    return claimed


def mark_sent(notification_id: int, claim_token: str, telegram_message_id: int,
              *, db_path: Optional[str] = None) -> bool:
    if type(notification_id) is not int or notification_id <= 0:
        raise ValueError("Invalid notification ID")
    if type(telegram_message_id) is not int or telegram_message_id <= 0:
        raise ValueError("Invalid Telegram message ID")
    token = _text(claim_token, "claim token", 64)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute("""UPDATE trade_notifications SET status='sent',
            telegram_message_id=?,sent_at_utc=?,claim_token=NULL,
            lease_until_utc=NULL,last_error=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (telegram_message_id, _iso(_now()), notification_id, token))
        return cur.rowcount == 1


def mark_retryable(notification_id: int, claim_token: str, error: str,
                   *, db_path: Optional[str] = None) -> bool:
    token = _text(claim_token, "claim token", 64)
    reason = _text(error, "error", 500)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT attempts FROM trade_notifications
            WHERE id=? AND status='sending' AND claim_token=?""",
            (notification_id, token)).fetchone()
        if row is None:
            return False
        attempts = int(row["attempts"])
        if attempts >= MAX_ATTEMPTS:
            status, available = "dead", _iso(_now())
        else:
            status = "retryable"
            delay = min(30 * (2 ** max(0, attempts - 1)), MAX_BACKOFF_SECONDS)
            available = _iso(_now() + timedelta(seconds=delay))
        cur = conn.execute("""UPDATE trade_notifications SET status=?,available_at_utc=?,
            last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (status, available, reason, notification_id, token))
        return cur.rowcount == 1


def mark_uncertain(notification_id: int, claim_token: str, reason: str,
                   *, db_path: Optional[str] = None) -> bool:
    token = _text(claim_token, "claim token", 64)
    message = _text(reason, "uncertain reason", 500)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute("""UPDATE trade_notifications SET status='uncertain',
            last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (message, notification_id, token))
        return cur.rowcount == 1



def mark_dead(notification_id: int, claim_token: str, error: str,
              *, db_path: Optional[str] = None) -> bool:
    token = _text(claim_token, "claim token", 64)
    reason = _text(error, "error", 500)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute("""UPDATE trade_notifications SET status='dead',
            last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (reason, notification_id, token))
        return cur.rowcount == 1

def get_notification(notification_id: int, *, db_path: Optional[str] = None) -> Optional[dict]:
    with admin_database.connect(db_path) as conn:
        row = conn.execute("SELECT * FROM trade_notifications WHERE id=?", (notification_id,)).fetchone()
        return dict(row) if row else None
