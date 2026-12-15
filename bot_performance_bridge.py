"""Bridge the legacy live Telegram bot into the durable performance ledger.

The live bot keeps its established Telegram templates and delivery ordering. This
module records the exact signal, lifecycle events, and messages actually accepted
by Telegram, without running a second notification worker or sending duplicates.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Optional

import admin_database
import trade_ledger


def initialize() -> str:
    """Initialize/migrate the persistent operational database before bot startup."""
    return admin_database.init_db()


def record_signal(result: dict, candle_time: str) -> int:
    direction = result["signal"]
    zone = result["entry_zone"]
    targets = result["take_profit"]
    signal_key = f"XAUUSD:{candle_time}"
    trade = trade_ledger.create_trade(
        signal_key=signal_key,
        direction=direction,
        entry_low=float(zone[0]),
        entry_high=float(zone[1]),
        reference_entry=float(result["entry"]),
        stop_loss=float(result["stop_loss"]),
        tp1=float(targets[0]),
        tp2=float(targets[1]),
        tp3=float(targets[2]),
        opened_at_utc=candle_time,
    )
    trade_id = int(trade["id"])
    trade_ledger.add_trade_event(
        trade_id=trade_id,
        event_key=f"{signal_key}:created",
        event_type="signal_created",
        price=float(result["entry"]),
        details={"symbol": "XAUUSD", "direction": direction},
        occurred_at_utc=candle_time,
    )
    return trade_id


def record_publication(trade_id: int, channel_type: str, message_id: int, message_text: str) -> None:
    trade_ledger.mark_published(
        trade_id=trade_id, channel_type=channel_type,
        entry_message_id=message_id,
    )
    trade_ledger.add_trade_event(
        trade_id=trade_id,
        event_key=f"trade:{trade_id}:published:{channel_type}",
        event_type="signal_published",
        details={"channel_type": channel_type, "message_id": message_id},
    )
    record_notification_sent(
        trade_id=trade_id,
        channel_type=channel_type,
        notification_type="entry",
        event_key=f"trade:{trade_id}:entry:{channel_type}",
        message_text=message_text,
        message_id=message_id,
    )


def record_notification_sent(*, trade_id: int, channel_type: str,
                             notification_type: str, event_key: str,
                             message_text: str, message_id: int) -> dict:
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be positive")
    if channel_type not in {"public", "vip"}:
        raise ValueError("Unsupported channel type")
    if type(message_id) is not int or message_id <= 0:
        raise ValueError("Telegram message ID must be positive")
    if not isinstance(event_key, str) or not event_key.strip() or len(event_key) > 200:
        raise ValueError("Invalid notification idempotency key")
    if not isinstance(message_text, str) or len(message_text) > 4096:
        raise ValueError("Invalid notification message")
    sent_at = datetime.now(timezone.utc).isoformat()
    with admin_database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT OR IGNORE INTO trade_notifications(
            idempotency_key,trade_id,channel_type,notification_type,message_text,
            status,attempts,telegram_message_id,sent_at_utc,available_at_utc
        ) VALUES(?,?,?,?,?,'sent',1,?,?,?)""",
        (event_key, trade_id, channel_type, notification_type,
         message_text, message_id, sent_at, sent_at))
        row = conn.execute(
            "SELECT * FROM trade_notifications WHERE idempotency_key=?",
            (event_key,),
        ).fetchone()
        expected = (trade_id, channel_type, notification_type, message_text, message_id)
        actual = (row["trade_id"], row["channel_type"], row["notification_type"],
                  row["message_text"], row["telegram_message_id"])
        if actual != expected or row["status"] != "sent":
            raise ValueError("Recorded Telegram delivery conflicts with existing ledger data")
        return dict(row)


def record_event(*, trade_id: int, event_key: str, event_type: str,
                 price: float, points: float) -> None:
    trade_ledger.add_trade_event(
        trade_id=trade_id, event_key=event_key, event_type=event_type,
        price=price, points=points,
    )


def record_update(*, trade_id: int, event_key: str, event_type: str,
                  price: float, points: float, message_text: str,
                  deliveries: list[tuple[str, int]]) -> None:
    trade_ledger.add_trade_event(
        trade_id=trade_id, event_key=event_key, event_type=event_type,
        price=price, points=points,
    )
    for channel_type, message_id in deliveries:
        record_notification_sent(
            trade_id=trade_id, channel_type=channel_type,
            notification_type="trade_update",
            event_key=f"{event_key}:{channel_type}",
            message_text=message_text, message_id=message_id,
        )


def finalize_trade(*, trade_id: int, outcome: str, realized_pnl_usd: float,
                   close_price: float, close_reason: str,
                   message_text: str, event_key: str,
                   deliveries: list[tuple[str, int]]) -> None:
    trade_ledger.close_trade(
        trade_id=trade_id, outcome=outcome, points=realized_pnl_usd,
        close_price=close_price, close_reason=close_reason,
    )
    for channel_type, message_id in deliveries:
        record_notification_sent(
            trade_id=trade_id, channel_type=channel_type,
            notification_type="final_result",
            event_key=f"{event_key}:{channel_type}",
            message_text=message_text, message_id=message_id,
        )


def is_active_owner(telegram_id: int) -> bool:
    if type(telegram_id) is not int or telegram_id <= 0:
        return False
    with admin_database.connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM admins WHERE telegram_id=? AND role='owner' AND is_active=1",
            (telegram_id,),
        ).fetchone()
        return row is not None


def assert_active_trade_reconciles(active_trade: Optional[dict]) -> None:
    """Block startup if JSON active-trade state and durable ledger disagree."""
    with admin_database.connect() as conn:
        open_rows = conn.execute(
            "SELECT id FROM trades WHERE status='open' ORDER BY id"
        ).fetchall()
    open_ids = [int(row["id"]) for row in open_rows]

    if active_trade is None:
        if open_ids:
            raise RuntimeError(
                "Startup blocked: open performance-ledger trades have no active JSON trade."
            )
        return

    ledger_id = active_trade.get("ledger_trade_id")
    if type(ledger_id) is not int or ledger_id <= 0:
        raise RuntimeError(
            "Startup blocked: active JSON trade has no verified performance-ledger reference."
        )
    if open_ids != [ledger_id]:
        raise RuntimeError(
            "Startup blocked: active JSON trade and open performance-ledger trades do not match."
        )


def trade_status(trade_id: int) -> Optional[dict]:
    with admin_database.connect() as conn:
        row = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        return dict(row) if row is not None else None


def list_trade_history(*, limit: int = 100, before_id: Optional[int] = None) -> list[dict]:
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    with admin_database.connect() as conn:
        params: list[object] = []
        where = ""
        if before_id is not None:
            if type(before_id) is not int or before_id <= 0:
                raise ValueError("before_id must be positive")
            where = "WHERE id < ?"
            params.append(before_id)
        params.append(limit)
        trades = conn.execute(
            f"SELECT * FROM trades {where} ORDER BY id DESC LIMIT ?", params
        ).fetchall()
        result = []
        for trade in trades:
            item = dict(trade)
            item["events"] = [
                dict(row) for row in conn.execute(
                    "SELECT event_type,price,points,details_json,occurred_at_utc "
                    "FROM trade_events WHERE trade_id=? ORDER BY occurred_at_utc,id",
                    (trade["id"],),
                ).fetchall()
            ]
            item["publications"] = [
                dict(row) for row in conn.execute(
                    "SELECT channel_type,entry_message_id,entry_published "
                    "FROM trade_publications WHERE trade_id=? ORDER BY channel_type",
                    (trade["id"],),
                ).fetchall()
            ]
            item["notifications"] = [
                dict(row) for row in conn.execute(
                    "SELECT channel_type,notification_type,message_text,telegram_message_id,"
                    "status,sent_at_utc FROM trade_notifications WHERE trade_id=? "
                    "ORDER BY id",
                    (trade["id"],),
                ).fetchall()
            ]
            result.append(item)
        return result
