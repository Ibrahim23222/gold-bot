"""Durable, idempotent notification outbox for GOLD AI ELITE.

This module is intentionally not wired into bot.py yet. Expired in-flight
sends become uncertain, not automatically retried, because Telegram may have
accepted a message before the process lost its response.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import admin_database

UTC = timezone.utc
MAX_ATTEMPTS = 8
MAX_BACKOFF_SECONDS = 3600
_SAFE_EXCEPTION_TYPES = {"RetryAfter","Forbidden","BadRequest","ChatMigrated","RuntimeError","TimeoutError","ConnectionError","TimedOut","NetworkError","TelegramError"}


def _safe_delivery_error(error: str) -> str:
    """Persist only a known exception class paired with a fixed description."""
    if isinstance(error,str):
        exception_type,separator,description=error.partition(": ")
        if separator and description=="Telegram delivery failed" and exception_type in _SAFE_EXCEPTION_TYPES:
            return f"{exception_type}: Telegram delivery failed"
    return "Telegram delivery failed; inspect protected operational logs"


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
        if cur.rowcount != 1:
            return False
        notification = conn.execute(
            "SELECT trade_id,channel_type,notification_type FROM trade_notifications WHERE id=?",
            (notification_id,),
        ).fetchone()
        # Entry delivery acknowledgement and its publication pointer are one
        # DB transaction. A conflict rolls both writes back for manual review.
        if notification["notification_type"] == "entry" and notification["trade_id"] is not None:
            conn.execute("""INSERT INTO trade_publications(
                trade_id,channel_type,entry_message_id,entry_published
            ) VALUES(?,?,?,1)
            ON CONFLICT(trade_id,channel_type) DO UPDATE SET
                entry_message_id=COALESCE(trade_publications.entry_message_id,excluded.entry_message_id),
                entry_published=1""",
            (notification["trade_id"],notification["channel_type"],telegram_message_id))
            publication = conn.execute(
                "SELECT entry_message_id FROM trade_publications WHERE trade_id=? AND channel_type=?",
                (notification["trade_id"],notification["channel_type"]),
            ).fetchone()
            if publication["entry_message_id"] != telegram_message_id:
                raise ValueError("A different entry message is already recorded for this channel")
            runtime = conn.execute(
                "SELECT message_ids_json FROM trade_runtime_state WHERE trade_id=?",
                (notification["trade_id"],),
            ).fetchone()
            if runtime is None:
                raise ValueError("Trade operational runtime state is missing")
            try:
                message_ids = json.loads(runtime["message_ids_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError("Trade operational message IDs are invalid") from exc
            if not isinstance(message_ids, dict):
                raise ValueError("Trade operational message IDs are invalid")
            previous_id = message_ids.get(notification["channel_type"])
            if previous_id not in (None, telegram_message_id):
                raise ValueError("Trade operational message ID conflicts with publication")
            message_ids[notification["channel_type"]] = telegram_message_id
            conn.execute(
                "UPDATE trade_runtime_state SET message_ids_json=?,updated_at_utc=? WHERE trade_id=?",
                (json.dumps(message_ids, sort_keys=True, separators=(",", ":")),
                 _iso(_now()), notification["trade_id"]),
            )
        return True


def mark_retryable(notification_id: int, claim_token: str, error: str,
                   *, db_path: Optional[str] = None) -> bool:
    token = _text(claim_token, "claim token", 64)
    reason = _safe_delivery_error(error)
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
    message = _safe_delivery_error(reason)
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
    reason = _safe_delivery_error(error)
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


def list_uncertain_notifications(owner_telegram_id: int, *, limit: int = 5,
                                 db_path: Optional[str] = None) -> list[dict]:
    """List ambiguous trade-notification sends for the active owner only."""
    if type(owner_telegram_id) is not int or owner_telegram_id <= 0:
        raise PermissionError("An active owner account is required")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    with admin_database.connect(db_path) as conn:
        owner = conn.execute(
            "SELECT 1 FROM admins WHERE telegram_id=? AND role='owner' AND is_active=1",
            (owner_telegram_id,),
        ).fetchone()
        if owner is None:
            raise PermissionError("Only the active owner may inspect uncertain notifications")
        rows = conn.execute(
            """SELECT id,trade_id,channel_type,notification_type,message_text,status,
                      attempts,last_error,created_at_utc
               FROM trade_notifications WHERE status='uncertain'
               ORDER BY id LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]



def _require_owner_and_audit(conn, owner_telegram_id: int, action: str,
                             notification_id: int, details: dict) -> None:
    if type(owner_telegram_id) is not int or owner_telegram_id <= 0:
        raise PermissionError("An active owner account is required")
    owner = conn.execute(
        "SELECT 1 FROM admins WHERE telegram_id=? AND role='owner' AND is_active=1",
        (owner_telegram_id,),
    ).fetchone()
    if owner is None:
        raise PermissionError("Only the active owner may reconcile uncertain notifications")
    admin_database.append_audit_record(
        conn, owner_telegram_id, action, "trade_notification", str(notification_id),
        json.dumps(details, ensure_ascii=False, sort_keys=True), _iso(_now()),
    )


def resolve_uncertain_as_sent(owner_telegram_id: int, notification_id: int,
                              telegram_message_id: int, *,
                              db_path: Optional[str] = None) -> dict:
    """Owner confirms a message exists in Telegram and records its message ID."""
    if type(notification_id) is not int or notification_id <= 0:
        raise ValueError("Invalid notification ID")
    if type(telegram_message_id) is not int or telegram_message_id <= 0:
        raise ValueError("Invalid Telegram message ID")
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_owner_and_audit(
            conn, owner_telegram_id, "uncertain_notification_confirmed_sent",
            notification_id, {"telegram_message_id_recorded": True},
        )
        row = conn.execute(
            """SELECT status,telegram_message_id,trade_id,channel_type,notification_type
               FROM trade_notifications WHERE id=?""",
            (notification_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Notification not found")
        if row["status"] != "uncertain":
            raise ValueError("Only uncertain notifications can be reconciled as sent")
        if row["telegram_message_id"] is not None and row["telegram_message_id"] != telegram_message_id:
            raise ValueError("Notification already has a different Telegram message ID")
        conn.execute(
            """UPDATE trade_notifications SET status='sent',telegram_message_id=?,
                sent_at_utc=?,claim_token=NULL,lease_until_utc=NULL,last_error=NULL
                WHERE id=? AND status='uncertain'""",
            (telegram_message_id, _iso(_now()), notification_id),
        )
        # Manual acknowledgement must restore the entry publication pointer
        # just like a normal worker acknowledgement, so later trade updates
        # reply to the original entry message. Both writes share this transaction.
        if row["notification_type"] == "entry" and row["trade_id"] is not None:
            conn.execute(
                """INSERT INTO trade_publications(
                    trade_id,channel_type,entry_message_id,entry_published
                ) VALUES(?,?,?,1)
                ON CONFLICT(trade_id,channel_type) DO UPDATE SET
                    entry_message_id=COALESCE(trade_publications.entry_message_id,excluded.entry_message_id),
                    entry_published=1""",
                (row["trade_id"], row["channel_type"], telegram_message_id),
            )
            publication = conn.execute(
                """SELECT entry_message_id FROM trade_publications
                   WHERE trade_id=? AND channel_type=?""",
                (row["trade_id"], row["channel_type"]),
            ).fetchone()
            if publication["entry_message_id"] != telegram_message_id:
                raise ValueError("A different entry message is already recorded for this channel")
        updated = conn.execute(
            "SELECT * FROM trade_notifications WHERE id=?", (notification_id,)
        ).fetchone()
        return dict(updated)


def authorize_uncertain_retry(owner_telegram_id: int, notification_id: int,
                              confirmation: str, reason: str, *,
                              db_path: Optional[str] = None) -> dict:
    """Owner-only retry after manually confirming the message was not delivered.

    The explicit confirmation phrase is a guard against accidental retries.
    It does not replace the owner's required manual channel inspection.
    """
    if type(notification_id) is not int or notification_id <= 0:
        raise ValueError("Invalid notification ID")
    if confirmation != "I_CONFIRMED_NOT_SENT":
        raise PermissionError("Explicit not-sent confirmation is required")
    explanation = _text(reason, "owner reconciliation reason", 500)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _require_owner_and_audit(
            conn, owner_telegram_id, "uncertain_notification_retry_authorized",
            notification_id, {"reason_recorded": True, "manual_not_sent_confirmation": True},
        )
        row = conn.execute(
            "SELECT status FROM trade_notifications WHERE id=?", (notification_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Notification not found")
        if row["status"] != "uncertain":
            raise ValueError("Only uncertain notifications can be authorized for retry")
        conn.execute(
            """UPDATE trade_notifications SET status='retryable',available_at_utc=?,
                claim_token=NULL,lease_until_utc=NULL,last_error=?
                WHERE id=? AND status='uncertain'""",
            (_iso(_now()), "Owner authorized retry after manual inspection", notification_id),
        )
        updated = conn.execute(
            "SELECT * FROM trade_notifications WHERE id=?", (notification_id,)
        ).fetchone()
        return dict(updated)
