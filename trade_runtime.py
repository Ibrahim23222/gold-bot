"""Atomic trade lifecycle + notification outbox transaction boundary.

This module is deliberately not wired into bot.py. Each lifecycle mutation,
its append-only event(s), and all channel outbox rows commit or roll back as
one SQLite transaction. Telegram network calls must happen after commit.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Optional

import admin_database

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
EVENT_TYPES = {
    "signal_created", "signal_published", "tp1_reached", "tp2_reached",
    "tp3_reached", "stop_loss_reached", "protection_activated",
    "early_exit", "friday_protection", "news_protection",
    "maintenance_cancelled", "trade_closed", "recovery_note",
}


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


def _utc_iso(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("timestamp must be ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _positive(value, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be positive and finite")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be positive and finite") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be positive and finite")
    return number


def _finite_points(value) -> float:
    if isinstance(value, bool):
        raise ValueError("points must be finite")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("points must be finite") from exc
    if not math.isfinite(number):
        raise ValueError("points must be finite")
    return number


def _message(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError("Invalid message length")
    return value  # Preserve exact Arabic template bytes/text; never trim.


def _event(conn, *, trade_id: int, event_key: str, event_type: str,
           price=None, points=None, details=None, occurred_at_utc=None) -> dict:
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be a positive integer")
    if event_type not in EVENT_TYPES:
        raise ValueError("Unsupported trade event type")
    if conn.execute("SELECT 1 FROM trades WHERE id=?", (trade_id,)).fetchone() is None:
        raise ValueError("Trade not found")
    event_price = None if price is None else _positive(price, "price")
    point_value = None if points is None else _finite_points(points)
    clean_details = _validate_event_details(event_type, details)
    details_json = json.dumps(clean_details, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    occurred = _utc_iso(occurred_at_utc) if occurred_at_utc is not None else datetime.now(timezone.utc).isoformat()
    conn.execute("""INSERT OR IGNORE INTO trade_events(
        trade_id,event_key,event_type,price,points,details_json,occurred_at_utc
    ) VALUES(?,?,?,?,?,?,?)""",
    (trade_id, event_key, event_type, event_price, point_value, details_json, occurred))
    row = conn.execute("SELECT * FROM trade_events WHERE event_key=?", (event_key,)).fetchone()
    expected_time = row["occurred_at_utc"] if occurred_at_utc is None else occurred
    expected = (trade_id, event_type, event_price, point_value, details_json, expected_time)
    actual = (row["trade_id"], row["event_type"], row["price"], row["points"],
              row["details_json"], row["occurred_at_utc"])
    if actual != expected:
        raise ValueError("event_key already exists with different event data")
    return dict(row)


def _enqueue(conn, *, idempotency_key: str, trade_id: Optional[int],
             channel_type: str, notification_type: str, message_text: str,
             reply_to_message_id: Optional[int] = None) -> dict:
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key.strip()) > 200:
        raise ValueError("Invalid idempotency key")
    if channel_type not in {"vip", "public"}:
        raise ValueError("Unsupported channel type")
    if not isinstance(notification_type, str) or not notification_type.strip() or len(notification_type.strip()) > 80:
        raise ValueError("Invalid notification type")
    message = _message(message_text)
    if trade_id is not None and (type(trade_id) is not int or trade_id <= 0):
        raise ValueError("trade_id must be a positive integer")
    if reply_to_message_id is not None and (type(reply_to_message_id) is not int or reply_to_message_id <= 0):
        raise ValueError("reply_to_message_id must be a positive integer")
    conn.execute("""INSERT OR IGNORE INTO trade_notifications(
        idempotency_key,trade_id,channel_type,notification_type,message_text,
        reply_to_message_id,status,attempts,available_at_utc
    ) VALUES(?,?,?,?,?,?,'pending',0,?)""",
    (idempotency_key.strip(), trade_id, channel_type, notification_type.strip(),
     message, reply_to_message_id, datetime.now(timezone.utc).isoformat()))
    row = conn.execute("SELECT * FROM trade_notifications WHERE idempotency_key=?",
                       (idempotency_key.strip(),)).fetchone()
    expected = (trade_id, channel_type, notification_type.strip(), message, reply_to_message_id)
    actual = (row["trade_id"], row["channel_type"], row["notification_type"],
              row["message_text"], row["reply_to_message_id"])
    if actual != expected:
        raise ValueError("idempotency_key already exists with different notification data")
    return dict(row)


def _publication_map(conn, trade_id: int, *, published_only: bool = False) -> dict:
    sql = "SELECT channel_type,entry_message_id FROM trade_publications WHERE trade_id=?"
    if published_only:
        sql += " AND entry_published=1"
    return {row["channel_type"]: row["entry_message_id"]
            for row in conn.execute(sql, (trade_id,)).fetchall()}


def create_signal_record(result: dict, candle_time: str, message_text: str,
                         *, public_allowed: bool,
                         db_path: Optional[str] = None) -> dict:
    if not isinstance(result, dict):
        raise ValueError("result must be a dictionary")
    direction = result.get("signal")
    if direction not in {"BUY", "SELL"}:
        raise ValueError("Only BUY/SELL results can be recorded")
    zone = result.get("entry_zone")
    targets = result.get("take_profit")
    if not isinstance(zone, (list, tuple)) or len(zone) != 2:
        raise ValueError("Signal entry_zone must contain two prices")
    if not isinstance(targets, (list, tuple)) or len(targets) != 3:
        raise ValueError("Signal must contain exactly three take-profit levels")
    if type(public_allowed) is not bool:
        raise ValueError("public_allowed must be boolean")
    message = _message(message_text)
    candle = _utc_iso(candle_time)
    low, high = _positive(zone[0], "entry_low"), _positive(zone[1], "entry_high")
    reference = _positive(result.get("entry"), "reference_entry")
    stop = _positive(result.get("stop_loss"), "stop_loss")
    one, two, three = (_positive(targets[i], f"tp{i+1}") for i in range(3))
    if low > high or not low <= reference <= high:
        raise ValueError("Entry range/reference are inconsistent")
    if direction == "BUY" and not stop < reference < one < two < three:
        raise ValueError("BUY risk levels must be strictly ordered")
    if direction == "SELL" and not stop > reference > one > two > three:
        raise ValueError("SELL risk levels must be strictly ordered")

    signal_key = f"XAUUSD:{candle}"
    channels = ["vip"] + (["public"] if public_allowed else [])
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT OR IGNORE INTO trades(
            signal_key,symbol,direction,entry_low,entry_high,reference_entry,
            stop_loss,tp1,tp2,tp3,opened_at_utc,status
        ) VALUES(?,'XAUUSD',?,?,?,?,?,?,?, ?,?,'open')""",
        (signal_key, direction, low, high, reference, stop, one, two, three, candle))
        row = conn.execute("SELECT * FROM trades WHERE signal_key=?", (signal_key,)).fetchone()
        expected = ("XAUUSD", direction, low, high, reference, stop, one, two, three, candle)
        actual = tuple(row[name] for name in (
            "symbol", "direction", "entry_low", "entry_high", "reference_entry",
            "stop_loss", "tp1", "tp2", "tp3", "opened_at_utc"))
        if actual != expected:
            raise ValueError("signal_key already exists with different trade data")
        trade = dict(row)
        conn.execute(
            """INSERT OR IGNORE INTO trade_runtime_state(
                trade_id,current_stop,next_target,protection_stage,message_ids_json
            ) VALUES(?,?,0,0,'{}')""",
            (trade["id"], stop),
        )
        runtime_state = conn.execute(
            "SELECT current_stop,next_target,protection_stage,message_ids_json "
            "FROM trade_runtime_state WHERE trade_id=?",
            (trade["id"],),
        ).fetchone()
        if runtime_state is None:
            raise ValueError("Trade operational runtime state could not be initialized")
        stage = runtime_state["protection_stage"]
        if (
            stage not in {0, 1, 2}
            or runtime_state["next_target"] != stage
            or not math.isclose(
                float(runtime_state["current_stop"]),
                (stop, reference, one)[stage],
                rel_tol=0.0, abs_tol=1e-8,
            )
        ):
            raise ValueError("Existing trade runtime state conflicts with trade protection levels")
        try:
            saved_message_ids = json.loads(runtime_state["message_ids_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Existing trade runtime message IDs are invalid") from exc
        if not isinstance(saved_message_ids, dict):
            raise ValueError("Existing trade runtime message IDs are invalid")
        _event(conn, trade_id=trade["id"], event_key=f"{signal_key}:created",
               event_type="signal_created", price=reference,
               details={"symbol": "XAUUSD", "direction": direction},
               occurred_at_utc=candle)
        for channel in channels:
            _enqueue(conn, idempotency_key=f"trade:{trade['id']}:entry:{channel}",
                     trade_id=trade["id"], channel_type=channel,
                     notification_type="entry", message_text=message)
        return {"trade": trade, "queued_channels": channels, "signal_key": signal_key}


def advance_trade_protection(*, trade_id: int, stage: int, price: float,
                            points: float, message_text: str,
                            db_path: Optional[str] = None) -> dict:
    """Atomically persist TP1/TP2 protection progression and channel notices."""
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be positive")
    if type(stage) is not int or stage not in {1, 2}:
        raise ValueError("stage must be 1 (TP1) or 2 (TP2)")
    message = _message(message_text)
    hit_price = _positive(price, "price")
    point_value = _finite_points(points)
    event_type = "tp1_reached" if stage == 1 else "tp2_reached"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        trade = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        state = conn.execute(
            "SELECT * FROM trade_runtime_state WHERE trade_id=?", (trade_id,)
        ).fetchone()
        if trade is None or state is None:
            raise ValueError("Trade or operational runtime state not found")
        if trade["status"] != "open":
            raise ValueError("Cannot advance protection for a closed trade")
        target = float(trade["tp1"] if stage == 1 else trade["tp2"])
        reached = (
            hit_price >= target if trade["direction"] == "BUY"
            else hit_price <= target
        )
        if not reached:
            raise ValueError("Reported price has not reached the requested target")
        if state["protection_stage"] == stage:
            # Idempotent replay: only return the existing queued notices if the
            # canonical event and exact message already match.
            event_key = f"trade:{trade_id}:protection:{stage}"
            event = conn.execute(
                "SELECT event_type,price,points,details_json FROM trade_events WHERE event_key=?",
                (event_key,),
            ).fetchone()
            expected_details = json.dumps({"stage": stage}, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
            if event is None or (
                event["event_type"], event["price"], event["points"], event["details_json"]
            ) != (event_type, hit_price, point_value, expected_details):
                raise ValueError("Protection stage replay conflicts with saved event")
            rows = conn.execute(
                "SELECT * FROM trade_notifications WHERE idempotency_key IN (?,?) ORDER BY channel_type",
                (f"{event_key}:vip", f"{event_key}:public"),
            ).fetchall()
            if len(rows) != 2 or any(row["message_text"] != message for row in rows):
                raise ValueError("Protection stage replay conflicts with saved notifications")
            return {"runtime_state": dict(state), "queued": [dict(row) for row in rows]}
        if state["protection_stage"] != stage - 1:
            raise ValueError("Protection stages must advance exactly once in order")
        expected_stop = float(trade["reference_entry"] if stage == 1 else trade["tp1"])
        conn.execute(
            """UPDATE trade_runtime_state SET current_stop=?,next_target=?,
                protection_stage=?,updated_at_utc=?
                WHERE trade_id=? AND protection_stage=?""",
            (expected_stop, stage, stage, datetime.now(timezone.utc).isoformat(),
             trade_id, stage - 1),
        )
        _event(
            conn, trade_id=trade_id, event_key=f"trade:{trade_id}:protection:{stage}",
            event_type=event_type, price=hit_price, points=point_value,
            details={"stage": stage},
        )
        publications = _publication_map(conn, trade_id, published_only=True)
        queued = [
            _enqueue(
                conn, idempotency_key=f"trade:{trade_id}:protection:{stage}:{channel}",
                trade_id=trade_id, channel_type=channel, notification_type=event_type,
                message_text=message, reply_to_message_id=publications.get(channel),
            )
            for channel in ("vip", "public")
        ]
        saved = conn.execute(
            "SELECT * FROM trade_runtime_state WHERE trade_id=?", (trade_id,)
        ).fetchone()
        return {"runtime_state": dict(saved), "queued": queued}


def enqueue_trade_update(*, trade_id: int, event_key: str, event_type: str,
                         message_text: str, price: Optional[float] = None,
                         points: Optional[float] = None,
                         details: Optional[dict] = None,
                         db_path: Optional[str] = None) -> list[dict]:
    message = _message(message_text)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _event(conn, trade_id=trade_id, event_key=event_key, event_type=event_type,
               price=price, points=points, details=details)
        publications = _publication_map(conn, trade_id, published_only=True)
        return [
            _enqueue(conn, idempotency_key=f"{event_key}:{channel}",
                     trade_id=trade_id, channel_type=channel,
                     notification_type=event_type, message_text=message,
                     reply_to_message_id=publications.get(channel))
            for channel in ("vip", "public")
        ]


def finalize_trade(*, trade_id: int, outcome: str, points: float,
                   close_price: float, close_reason: str,
                   message_text: str,
                   db_path: Optional[str] = None) -> dict:
    if type(trade_id) is not int or trade_id <= 0:
        raise ValueError("trade_id must be positive")
    if outcome not in OUTCOMES:
        raise ValueError("Unsupported final outcome")
    point_value = _finite_points(points)
    price = _positive(close_price, "close_price")
    if not isinstance(close_reason, str) or close_reason not in CLOSE_REASON_CODES:
        raise ValueError("Unsupported close reason code")
    if close_reason != OUTCOME_REASON_CODES[outcome]:
        raise ValueError("Close reason does not match final outcome")
    reason = close_reason
    message = _message(message_text)
    status = "cancelled_maintenance" if outcome == "CANCELLED_MAINTENANCE" else "closed"
    event_type = {
        "EARLY_EXIT": "early_exit",
        "FRIDAY_PROTECTION": "friday_protection",
        "NEWS_PROTECTION": "news_protection",
        "CANCELLED_MAINTENANCE": "maintenance_cancelled",
    }.get(outcome, "trade_closed")
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        if row is None:
            raise ValueError("Trade not found")
        if row["status"] == "open":
            closed = datetime.now(timezone.utc).isoformat()
            conn.execute("""UPDATE trades SET status=?,final_outcome=?,points=?,
                close_price=?,close_reason=?,closed_at_utc=? WHERE id=? AND status='open'""",
                (status, outcome, point_value, price, reason, closed, trade_id))
            canonical_type = "maintenance_cancelled" if outcome == "CANCELLED_MAINTENANCE" else "trade_closed"
            canonical_key = f"trade:{trade_id}:final:{outcome}"
            _event(
                conn, trade_id=trade_id, event_key=canonical_key,
                event_type=canonical_type, price=price, points=point_value,
                details={"outcome": outcome, "reason_code": reason},
                occurred_at_utc=closed,
            )
        elif (row["final_outcome"], row["points"], row["close_price"], row["close_reason"]) != (
            outcome, point_value, price, reason
        ):
            raise ValueError("Trade is already finalized; refusing to overwrite its result")
        _event(conn, trade_id=trade_id,
               event_key=f"trade:{trade_id}:outcome:{outcome}",
               event_type=event_type, price=price, points=point_value,
               details={"outcome": outcome, "reason_code": reason})
        # Maintenance cancellation is an internal/test lifecycle action,
        # not a customer trading outcome. Keep its immutable audit event and
        # closed ledger status, but do not create customer-facing result notices.
        queued_channels = []
        if outcome != "CANCELLED_MAINTENANCE":
            publications = _publication_map(conn, trade_id)
            for channel in ("vip", "public"):
                _enqueue(conn, idempotency_key=f"trade:{trade_id}:final:{outcome}:{channel}",
                         trade_id=trade_id, channel_type=channel,
                         notification_type="final_result", message_text=message,
                         reply_to_message_id=publications.get(channel))
            queued_channels = ["vip", "public"]
        final_row = conn.execute("SELECT * FROM trades WHERE id=?", (trade_id,)).fetchone()
        return {"trade": dict(final_row), "queued_channels": queued_channels}
