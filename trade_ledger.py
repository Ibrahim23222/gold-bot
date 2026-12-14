"""Durable trade ledger primitives; deliberately not wired into live bot.py yet.

The ledger records immutable signal identity, append-only lifecycle events,
channel publication state, and a single final outcome. All operations are
idempotent so a future bot integration can safely recover after restarts.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any, Optional

import admin_database

UTC = timezone.utc
EVENT_TYPES = {
    "signal_created", "signal_published", "tp1_reached", "tp2_reached",
    "tp3_reached", "stop_loss_reached", "protection_activated",
    "early_exit", "friday_protection", "news_protection",
    "maintenance_cancelled", "trade_closed", "recovery_note",
}
OUTCOMES = {
    "TP1_BE", "TP2", "TP3", "SL", "EARLY_EXIT",
    "FRIDAY_PROTECTION", "NEWS_PROTECTION", "CANCELLED_MAINTENANCE",
}


def _required_text(value: str, field: str, limit: int = 200) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value or len(value) > limit:
        raise ValueError(f"Invalid {field}")
    return value


def _finite(value: Any, field: str, *, optional: bool = False) -> Optional[float]:
    if value is None and optional:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be a finite number")
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be positive and finite")
    return number


def _utc_iso(value: Optional[str] = None) -> str:
    if value is None:
        return datetime.now(UTC).isoformat()
    if not isinstance(value, str):
        raise ValueError("occurred_at_utc must be ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("occurred_at_utc must be ISO-8601")
    if parsed.tzinfo is None:
        raise ValueError("occurred_at_utc must include a timezone")
    return parsed.astimezone(UTC).isoformat()


def create_trade(*, signal_key: str, direction: str, entry_low: float,
                 entry_high: float, reference_entry: float, stop_loss: float,
                 tp1: float, tp2: float, tp3: float,
                 opened_at_utc: Optional[str] = None, symbol: str = "XAUUSD",
                 db_path: Optional[str] = None) -> dict:
    key = _required_text(signal_key, "signal_key")
    symbol = _required_text(symbol, "symbol", 32).upper()
    if direction not in {"BUY", "SELL"}:
        raise ValueError("direction must be BUY or SELL")
    low, high = _finite(entry_low, "entry_low"), _finite(entry_high, "entry_high")
    reference = _finite(reference_entry, "reference_entry")
    stop, one, two, three = (
        _finite(stop_loss, "stop_loss"), _finite(tp1, "tp1"),
        _finite(tp2, "tp2"), _finite(tp3, "tp3"),
    )
    if low > high or not low <= reference <= high:
        raise ValueError("Entry range/reference are inconsistent")
    levels = [stop, reference, one, two, three]
    if direction == "BUY" and not (stop < reference < one < two < three):
        raise ValueError("BUY risk levels must be strictly ordered")
    if direction == "SELL" and not (stop > reference > one > two > three):
        raise ValueError("SELL risk levels must be strictly ordered")
    opened = _utc_iso(opened_at_utc)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT OR IGNORE INTO trades(
            signal_key,symbol,direction,entry_low,entry_high,reference_entry,
            stop_loss,tp1,tp2,tp3,opened_at_utc,status
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,'open')""",
        (key, symbol, direction, low, high, reference, stop, one, two, three, opened))
        row = conn.execute("SELECT * FROM trades WHERE signal_key=?", (key,)).fetchone()
        if row is None:
            raise RuntimeError("Trade insert failed")
        expected = (symbol, direction, low, high, reference, stop, one, two, three, opened)
        actual = tuple(row[name] for name in (
            "symbol","direction","entry_low","entry_high","reference_entry",
            "stop_loss","tp1","tp2","tp3","opened_at_utc"))
        if actual != expected:
            raise ValueError("signal_key already exists with different trade data")
        return dict(row)


def add_trade_event(*, trade_id: int, event_key: str, event_type: str,
                    price: Optional[float] = None, points: Optional[float] = None,
                    details: Optional[dict] = None,
                    occurred_at_utc: Optional[str] = None,
                    db_path: Optional[str] = None) -> dict:
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be a positive integer")
    key = _required_text(event_key, "event_key")
    if event_type not in EVENT_TYPES:
        raise ValueError("Unsupported trade event type")
    event_price = _finite(price, "price", optional=True)
    if points is not None:
        if isinstance(points, bool):
            raise ValueError("points must be finite")
        try:
            points = float(points)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("points must be finite")
        if not math.isfinite(points):
            raise ValueError("points must be finite")
    if details is not None and not isinstance(details, dict):
        raise ValueError("details must be a dictionary")
    details_json = json.dumps(details or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    occurred = _utc_iso(occurred_at_utc)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM trades WHERE id=?", (trade_id,)).fetchone() is None:
            raise ValueError("Trade not found")
        conn.execute("""INSERT OR IGNORE INTO trade_events(
            trade_id,event_key,event_type,price,points,details_json,occurred_at_utc
        ) VALUES(?,?,?,?,?,?,?)""", (trade_id,key,event_type,event_price,points,details_json,occurred))
        row = conn.execute("SELECT * FROM trade_events WHERE event_key=?", (key,)).fetchone()
        # When the caller omits the event timestamp, retries should retain
        # the first persisted timestamp rather than conflict with a fresh now().
        expected_time = row["occurred_at_utc"] if occurred_at_utc is None else occurred
        expected = (trade_id,event_type,event_price,points,details_json,expected_time)
        actual = (row["trade_id"],row["event_type"],row["price"],row["points"],
                  row["details_json"],row["occurred_at_utc"])
        if actual != expected:
            raise ValueError("event_key already exists with different event data")
        return dict(row)


def mark_published(*, trade_id: int, channel_type: str,
                   entry_message_id: int, db_path: Optional[str] = None) -> dict:
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be positive")
    if channel_type not in {"public", "vip"}:
        raise ValueError("Unsupported channel")
    if type(entry_message_id) is not int or entry_message_id <= 0:
        raise ValueError("entry_message_id must be positive")
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT INTO trade_publications(
            trade_id,channel_type,entry_message_id,entry_published
        ) VALUES(?,?,?,1)
        ON CONFLICT(trade_id,channel_type) DO UPDATE SET
            entry_message_id=COALESCE(trade_publications.entry_message_id,excluded.entry_message_id),
            entry_published=1""", (trade_id,channel_type,entry_message_id))
        row = conn.execute("SELECT * FROM trade_publications WHERE trade_id=? AND channel_type=?",
                           (trade_id,channel_type)).fetchone()
        if row["entry_message_id"] != entry_message_id:
            raise ValueError("A different entry message is already recorded for this channel")
        return dict(row)


def close_trade(*, trade_id: int, outcome: str, points: float,
                close_price: float, close_reason: str,
                closed_at_utc: Optional[str] = None,
                db_path: Optional[str] = None) -> dict:
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be positive")
    if outcome not in OUTCOMES:
        raise ValueError("Unsupported final outcome")
    if isinstance(points, bool):
        raise ValueError("points must be finite")
    try:
        points_value = float(points)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("points must be finite")
    if not math.isfinite(points_value):
        raise ValueError("points must be finite")
    price = _finite(close_price, "close_price")
    reason = _required_text(close_reason, "close_reason", 500)
    closed = _utc_iso(closed_at_utc)
    status = "cancelled_maintenance" if outcome == "CANCELLED_MAINTENANCE" else "closed"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        if row is None:
            raise ValueError("Trade not found")
        if row["status"] != "open":
            if (row["final_outcome"], row["points"], row["close_price"], row["close_reason"]) == (
                outcome, points_value, price, reason
            ):
                return dict(row)
            raise ValueError("Trade is already finalized; refusing to overwrite its result")
        conn.execute("""UPDATE trades SET status=?,final_outcome=?,points=?,
            close_price=?,close_reason=?,closed_at_utc=? WHERE id=? AND status='open'""",
            (status,outcome,points_value,price,reason,closed,trade_id))
        add_key = f"trade:{trade_id}:final:{outcome}"
        conn.execute("""INSERT OR IGNORE INTO trade_events(
            trade_id,event_key,event_type,price,points,details_json,occurred_at_utc
        ) VALUES(?,?,?,?,?,?,?)""",
        (trade_id,add_key,
         "maintenance_cancelled" if outcome == "CANCELLED_MAINTENANCE" else "trade_closed",
         price,points_value,json.dumps({"outcome":outcome,"reason":reason},sort_keys=True),closed))
        final = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        return dict(final)
