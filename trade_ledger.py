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

EVENT_DETAIL_FIELDS = {
    "signal_created": {"symbol", "direction"},
    "signal_published": {"channel_type", "message_id"},
    "tp1_reached": {"stage"},
    "tp2_reached": {"stage"},
    "tp3_reached": {"stage"},
    "stop_loss_reached": {"stage"},
    "protection_activated": {"protection"},
    "early_exit": {"outcome", "reason_code"},
    "friday_protection": {"outcome", "reason_code"},
    "news_protection": {"outcome", "reason_code"},
    "maintenance_cancelled": {"outcome", "reason_code"},
    "trade_closed": {"outcome", "reason_code"},
    "recovery_note": {"reason_code", "source"},
}
CLOSE_REASON_CODES = {
    "TP1_BE_PROTECTED", "TP2_REACHED", "TP3_REACHED", "STOP_LOSS",
    "EARLY_EXIT", "FRIDAY_PROTECTION", "NEWS_PROTECTION",
    "MAINTENANCE_CANCELLED",
}
OUTCOME_REASON_CODES = {
    "TP1_BE": "TP1_BE_PROTECTED",
    "TP2": "TP2_REACHED",
    "TP3": "TP3_REACHED",
    "SL": "STOP_LOSS",
    "EARLY_EXIT": "EARLY_EXIT",
    "FRIDAY_PROTECTION": "FRIDAY_PROTECTION",
    "NEWS_PROTECTION": "NEWS_PROTECTION",
    "CANCELLED_MAINTENANCE": "MAINTENANCE_CANCELLED",
}
EVENT_OUTCOME_BY_TYPE = {
    "early_exit": "EARLY_EXIT",
    "friday_protection": "FRIDAY_PROTECTION",
    "news_protection": "NEWS_PROTECTION",
    "maintenance_cancelled": "CANCELLED_MAINTENANCE",
}

REASON_CODES = CLOSE_REASON_CODES | {"WORKER_RESTART", "STATE_RECONCILIATION", "MANUAL_REVIEW"}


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


def _validate_event_details(event_type: str, details: Optional[dict]) -> dict:
    if details is None:
        return {}
    if not isinstance(details, dict):
        raise ValueError("details must be a dictionary")
    allowed = EVENT_DETAIL_FIELDS[event_type]
    if len(details) > len(allowed) or set(details) - allowed:
        raise ValueError("Unsupported trade event metadata fields")
    clean = {}
    for key, value in details.items():
        if key in {"symbol"}:
            if not isinstance(value, str) or not value or len(value) > 32 or not value.isascii():
                raise ValueError("Invalid trade event symbol")
            clean[key] = value.upper()
        elif key == "direction":
            if not isinstance(value, str) or value not in {"BUY", "SELL"}:
                raise ValueError("Invalid trade event direction")
            clean[key] = value
        elif key == "channel_type":
            if not isinstance(value, str) or value not in {"public", "vip"}:
                raise ValueError("Invalid trade event channel")
            clean[key] = value
        elif key == "message_id":
            if type(value) is not int or value <= 0:
                raise ValueError("Invalid trade event message id")
            clean[key] = value
        elif key == "stage":
            if type(value) is not int or value not in {1, 2, 3}:
                raise ValueError("Invalid trade event stage")
            clean[key] = value
        elif key == "protection":
            if not isinstance(value, str) or value not in {"BREAKEVEN", "TRAILING"}:
                raise ValueError("Invalid trade protection code")
            clean[key] = value
        elif key == "outcome":
            if not isinstance(value, str) or value not in OUTCOMES:
                raise ValueError("Invalid trade outcome metadata")
            expected_outcome = EVENT_OUTCOME_BY_TYPE.get(event_type)
            if expected_outcome is not None and value != expected_outcome:
                raise ValueError("Trade outcome does not match event type")
            clean[key] = value
        elif key == "reason_code":
            if not isinstance(value, str) or value not in REASON_CODES:
                raise ValueError("Invalid trade reason code")
            clean[key] = value
        elif key == "source":
            if not isinstance(value, str) or value not in {"BOT", "WORKER", "OWNER"}:
                raise ValueError("Invalid trade event source")
            clean[key] = value
    encoded = json.dumps(clean, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 512:
        raise ValueError("Trade event metadata is too large")
    return clean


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
    clean_details = _validate_event_details(event_type, details)
    details_json = json.dumps(clean_details, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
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
    reason = _required_text(close_reason, "close_reason", 40)
    if reason not in CLOSE_REASON_CODES:
        raise ValueError("Unsupported close reason code")
    if reason != OUTCOME_REASON_CODES[outcome]:
        raise ValueError("Close reason does not match final outcome")
    closed = _utc_iso(closed_at_utc)
    status = "cancelled_maintenance" if outcome == "CANCELLED_MAINTENANCE" else "closed"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        if row is None:
            raise ValueError("Trade not found")
        if row["status"] == "open":
            conn.execute("""UPDATE trades SET status=?,final_outcome=?,points=?,
                close_price=?,close_reason=?,closed_at_utc=? WHERE id=? AND status='open'""",
                (status,outcome,points_value,price,reason,closed,trade_id))
        else:
            if (row["final_outcome"], row["points"], row["close_price"], row["close_reason"]) != (
                outcome, points_value, price, reason
            ):
                raise ValueError("Trade is already finalized; refusing to overwrite its result")
            # On an idempotent retry, verify the canonical event against the
            # original close timestamp instead of returning before checking it.
            closed = row["closed_at_utc"]
        add_key = f"trade:{trade_id}:final:{outcome}"
        final_event_type = (
            "maintenance_cancelled"
            if outcome == "CANCELLED_MAINTENANCE" else "trade_closed"
        )
        final_details = json.dumps(
            {"outcome": outcome, "reason_code": reason},
            ensure_ascii=True, sort_keys=True, separators=(",", ":"),
        )
        conn.execute("""INSERT OR IGNORE INTO trade_events(
            trade_id,event_key,event_type,price,points,details_json,occurred_at_utc
        ) VALUES(?,?,?,?,?,?,?)""",
        (trade_id,add_key,final_event_type,price,points_value,final_details,closed))
        event = conn.execute(
            "SELECT * FROM trade_events WHERE event_key=?", (add_key,)
        ).fetchone()
        expected_event = (
            trade_id, final_event_type, price, points_value, final_details, closed
        )
        actual_event = (
            event["trade_id"], event["event_type"], event["price"],
            event["points"], event["details_json"], event["occurred_at_utc"],
        )
        if actual_event != expected_event:
            raise ValueError("Final trade event key already exists with different event data")
        final = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        return dict(final)
