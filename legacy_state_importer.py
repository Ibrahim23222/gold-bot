"""Read-only, fail-closed validator for legacy GOLD AI ELITE JSON state.

This module never writes the source file or imports data into SQLite. It
produces a normalized preview for human review before any migration.
"""
from __future__ import annotations

import json
import hashlib
import re
import math
from datetime import date, datetime
from pathlib import Path
from typing import Any

OPTIONAL_TRADE_KEYS = {"public_forward_events", "entry_delivery_status", "ledger_trade_id"}

REQUIRED_TRADE_KEYS = (
    "direction", "entry", "entry_zone", "stop_loss", "current_stop",
    "targets", "next_target", "protection_stage", "message_ids",
)


def _price(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite positive number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite positive number") from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{field} must be a finite positive number")
    return result


def _aware_iso(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be timezone-aware ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be valid ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.isoformat()


def validate_legacy_state(state: Any) -> dict:
    if not isinstance(state, dict):
        raise ValueError("State root must be an object")
    allowed = {"active_trade", "last_signal_candle", "public_signals_sent", "public_signals_date"}
    unknown = set(state) - allowed
    if unknown:
        raise ValueError(f"Unknown top-level state keys: {sorted(unknown)}")
    if "active_trade" not in state or "last_signal_candle" not in state:
        raise ValueError("Required top-level state fields are missing")

    trade = state["active_trade"]
    normalized_trade = None
    if trade is not None:
        if not isinstance(trade, dict):
            raise ValueError("active_trade must be an object or null")
        missing = set(REQUIRED_TRADE_KEYS) - set(trade)
        if missing:
            raise ValueError(f"Active trade is incomplete: {sorted(missing)}")
        unknown_trade_keys = set(trade) - set(REQUIRED_TRADE_KEYS) - OPTIONAL_TRADE_KEYS
        if unknown_trade_keys:
            raise ValueError(f"Unknown active-trade state keys: {sorted(unknown_trade_keys)}")
        if trade["direction"] not in {"BUY", "SELL"}:
            raise ValueError("Invalid active trade direction")

        entry = _price(trade["entry"], "entry")
        stop = _price(trade["stop_loss"], "stop_loss")
        current_stop = _price(trade["current_stop"], "current_stop")
        zone = trade["entry_zone"]
        targets = trade["targets"]
        if not isinstance(zone, list) or len(zone) != 2:
            raise ValueError("entry_zone must contain exactly two prices")
        low, high = (_price(v, "entry_zone") for v in zone)
        if low >= high or not low <= entry <= high:
            raise ValueError("Entry price must be inside a valid entry zone")
        if not isinstance(targets, list) or len(targets) != 3:
            raise ValueError("targets must contain exactly three prices")
        target_values = [_price(v, "targets") for v in targets]

        if trade["direction"] == "BUY":
            if not stop < entry < target_values[0] < target_values[1] < target_values[2]:
                raise ValueError("BUY stop/entry/targets ordering is inconsistent")
            expected_stops = (stop, entry, target_values[0])
        else:
            if not stop > entry > target_values[0] > target_values[1] > target_values[2]:
                raise ValueError("SELL stop/entry/targets ordering is inconsistent")
            expected_stops = (stop, entry, target_values[0])

        next_target = trade["next_target"]
        protection = trade["protection_stage"]
        if isinstance(next_target, bool) or not isinstance(next_target, int) or not 0 <= next_target <= 2:
            raise ValueError("next_target must be an integer from 0 to 2 in persisted active state")
        if isinstance(protection, bool) or not isinstance(protection, int) or not 0 <= protection <= 2:
            raise ValueError("protection_stage must be an integer from 0 to 2")
        if next_target != protection:
            raise ValueError("next_target and protection_stage are inconsistent")
        if not math.isclose(current_stop, expected_stops[protection], rel_tol=0.0, abs_tol=1e-8):
            raise ValueError("current_stop does not match the saved protection stage")

        ids = trade["message_ids"]
        if not isinstance(ids, dict):
            raise ValueError("message_ids must be an object")
        normalized_ids = {}
        for channel, message_id in ids.items():
            if not isinstance(channel, str) or not channel.strip():
                raise ValueError("message_ids channel keys must be non-empty strings")
            if isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
                raise ValueError("Telegram message IDs must be positive integers")
            normalized_ids[channel] = message_id

        ledger_trade_id = trade.get("ledger_trade_id")
        if ledger_trade_id is not None and (
            isinstance(ledger_trade_id, bool)
            or not isinstance(ledger_trade_id, int)
            or ledger_trade_id <= 0
        ):
            raise ValueError("ledger_trade_id must be a positive integer when present")

        entry_delivery_status = trade.get("entry_delivery_status", "completed")
        if entry_delivery_status not in {"pending", "vip_sent", "public_sent", "completed"}:
            raise ValueError("Invalid entry delivery status")

        forward_events = trade.get("public_forward_events", {})
        if not isinstance(forward_events, dict) or len(forward_events) > 1000:
            raise ValueError("public_forward_events must be an object with at most 1000 events")
        normalized_forward_events = {}
        for event_key, event in forward_events.items():
            if not isinstance(event_key, str) or re.fullmatch(r"[0-9a-f]{64}", event_key) is None:
                raise ValueError("Invalid public-forward event key")
            if not isinstance(event, dict):
                raise ValueError("Invalid public-forward event")
            status = event.get("status")
            if status == "in_flight":
                if set(event) != {"status"}:
                    raise ValueError("Invalid in-flight public-forward event")
                normalized_forward_events[event_key] = {"status": status}
            elif status in {"vip_sent", "completed"}:
                expected_fields = {"status", "vip_result_message_id"}
                if status == "completed":
                    expected_fields.add("public_forward_message_id")
                if set(event) != expected_fields:
                    raise ValueError("Invalid public-forward event fields")
                vip_id = event["vip_result_message_id"]
                if isinstance(vip_id, bool) or not isinstance(vip_id, int) or vip_id <= 0:
                    raise ValueError("Invalid VIP result message ID")
                normalized_event = {"status": status, "vip_result_message_id": vip_id}
                if status == "completed":
                    public_id = event["public_forward_message_id"]
                    if isinstance(public_id, bool) or not isinstance(public_id, int) or public_id <= 0:
                        raise ValueError("Invalid public forwarded message ID")
                    normalized_event["public_forward_message_id"] = public_id
                normalized_forward_events[event_key] = normalized_event
            else:
                raise ValueError("Invalid public-forward event status")

        normalized_trade = {
            "direction": trade["direction"], "entry": entry,
            "entry_zone": [low, high], "stop_loss": stop,
            "current_stop": current_stop, "targets": target_values,
            "next_target": next_target, "protection_stage": protection,
            "message_ids": normalized_ids,
            "public_forward_events": normalized_forward_events,
            "entry_delivery_status": entry_delivery_status,
            **({"ledger_trade_id": ledger_trade_id} if ledger_trade_id is not None else {}),
        }

    last_candle = state["last_signal_candle"]
    if last_candle is not None:
        last_candle = _aware_iso(last_candle, "last_signal_candle")
    if normalized_trade is not None and last_candle is None:
        raise ValueError("An active trade requires last_signal_candle for duplicate-signal protection")

    count = state.get("public_signals_sent", 0)
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 2:
        raise ValueError("public_signals_sent must be an integer from 0 to 2")
    day = state.get("public_signals_date")
    if day is not None:
        if not isinstance(day, str):
            raise ValueError("public_signals_date must be an ISO date")
        try:
            day = date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise ValueError("public_signals_date must be an ISO date") from exc
    if count > 0 and day is None:
        raise ValueError("public_signals_date is required when public_signals_sent is non-zero")

    return {
        "active_trade": normalized_trade,
        "last_signal_candle": last_candle,
        "public_signals_sent": count,
        "public_signals_date": day,
        "migration_mode": "READ_ONLY_PREVIEW",
    }


def inspect_state_file(path: str | Path) -> dict:
    source = Path(path)
    raw_bytes = source.read_bytes()
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Legacy state file is not valid UTF-8 JSON") from exc
    result = validate_legacy_state(raw)
    result["source_path"] = str(source)
    result["source_sha256"] = hashlib.sha256(raw_bytes).hexdigest()
    return result
