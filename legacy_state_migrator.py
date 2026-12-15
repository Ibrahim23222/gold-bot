"""Explicit, fail-closed import of legacy JSON runtime state into SQLite.

This module is never called by bot.py. It requires an exact preview hash,
an explicit owner approval, an active owner identity, an explicit channel map,
and an explicit database path. The source JSON is read-only.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import admin_database
from legacy_state_importer import inspect_state_file

UTC = timezone.utc


def _utc_timestamp(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Legacy candle timestamp must include a timezone")
    return parsed.astimezone(UTC).isoformat()


def _validate_channel_map(channel_map: dict) -> dict:
    if not isinstance(channel_map, dict) or set(channel_map) != {"public", "vip"}:
        raise ValueError("channel_map must contain exactly public and vip destinations")
    normalized = {}
    for kind, destination in channel_map.items():
        if not isinstance(destination, str) or not destination.strip():
            raise ValueError("Channel destinations must be non-empty text")
        normalized[kind] = destination.strip()
    if normalized["public"] == normalized["vip"]:
        raise ValueError("Public and VIP destinations must be different")
    return normalized


def migrate_legacy_state_file(
    *,
    source_path: str | Path,
    expected_sha256: str,
    db_path: str,
    channel_map: dict,
    owner_telegram_id: int,
    owner_approved: bool = False,
) -> dict:
    """Import one reviewed legacy state snapshot atomically; never edit source JSON."""
    if owner_approved is not True:
        raise PermissionError("Explicit owner approval is required")
    if not isinstance(db_path, str) or not db_path.strip():
        raise ValueError("An explicit SQLite database path is required")
    if type(owner_telegram_id) is not int or owner_telegram_id <= 0:
        raise PermissionError("A valid owner Telegram ID is required")
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise ValueError("A reviewed SHA-256 preview fingerprint is required")
    if any(ch not in "0123456789abcdef" for ch in expected_sha256):
        raise ValueError("Invalid preview SHA-256 fingerprint")

    destinations = _validate_channel_map(channel_map)
    preview = inspect_state_file(source_path)
    if preview.get("source_sha256") != expected_sha256:
        raise ValueError("Legacy state changed after preview; inspect it again before migration")
    if preview.get("migration_mode") != "READ_ONLY_PREVIEW":
        raise ValueError("A validated read-only preview is required")

    legacy_trade = preview["active_trade"]
    if legacy_trade is not None:
        if legacy_trade.get("entry_delivery_status") != "completed":
            raise ValueError("Interrupted entry publication requires manual reconciliation")
        forward_events = legacy_trade.get("public_forward_events", {})
        if any(event.get("status") != "completed" for event in forward_events.values()):
            raise ValueError("Unresolved public result forwarding requires manual reconciliation")
        supplied_channels = set(legacy_trade["message_ids"])
        unknown_channels = supplied_channels - set(destinations.values())
        if unknown_channels:
            raise ValueError("Legacy entry references do not match the explicit channel map")
        if destinations["vip"] not in legacy_trade["message_ids"]:
            raise ValueError("The legacy active trade has no confirmed VIP entry message")
        if legacy_trade["protection_stage"] not in {0, 1, 2}:
            raise ValueError("Unsupported legacy protection stage")

    candle = preview["last_signal_candle"]
    candle_utc = _utc_timestamp(candle) if candle else None
    now = datetime.now(UTC).isoformat()

    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        owner = conn.execute(
            "SELECT 1 FROM admins WHERE telegram_id=? AND role='owner' AND is_active=1",
            (owner_telegram_id,),
        ).fetchone()
        if owner is None:
            raise PermissionError("Only the active owner may authorize legacy-state migration")

        existing_runtime = conn.execute(
            "SELECT legacy_state_sha256 FROM bot_runtime_state WHERE id=1"
        ).fetchone()
        if existing_runtime is not None:
            if existing_runtime["legacy_state_sha256"] == expected_sha256:
                existing_trade = None
                if legacy_trade is not None:
                    existing_trade = conn.execute(
                        "SELECT id FROM trades WHERE signal_key=?",
                        (f"XAUUSD:{candle_utc}",),
                    ).fetchone()
                if legacy_trade is not None:
                    if existing_trade is None:
                        raise RuntimeError("Previously imported active trade is missing; migration state is inconsistent")
                    runtime = conn.execute(
                        "SELECT 1 FROM trade_runtime_state WHERE trade_id=?",
                        (existing_trade["id"],),
                    ).fetchone()
                    if runtime is None:
                        raise RuntimeError("Previously imported trade runtime state is missing")
                    imported_forward_count = conn.execute(
                        "SELECT COUNT(*) FROM trade_forward_events WHERE trade_id=?",
                        (existing_trade["id"],),
                    ).fetchone()[0]
                    if imported_forward_count != len(legacy_trade["public_forward_events"]):
                        raise RuntimeError("Previously imported public-forward history is incomplete")
                return {
                    "status": "already_imported",
                    "source_sha256": expected_sha256,
                    "trade_id": existing_trade["id"] if existing_trade else None,
                }
            raise RuntimeError("A different legacy state has already been imported")

        for table in ("trades", "trade_events", "trade_publications",
                      "trade_runtime_state", "trade_forward_events", "trade_notifications"):
            count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if count:
                raise RuntimeError("Target trade database is not empty; migration refused")

        trade_id = None
        if legacy_trade is not None:
            signal_key = f"XAUUSD:{candle_utc}"
            direction = legacy_trade["direction"]
            low, high = legacy_trade["entry_zone"]
            entry = legacy_trade["entry"]
            stop = legacy_trade["stop_loss"]
            tp1, tp2, tp3 = legacy_trade["targets"]
            conn.execute(
                """INSERT INTO trades(
                    signal_key,symbol,direction,entry_low,entry_high,reference_entry,
                    stop_loss,tp1,tp2,tp3,opened_at_utc,status
                ) VALUES(?,'XAUUSD',?,?,?,?,?,?,?, ?,?,'open')""",
                (signal_key, direction, low, high, entry, stop, tp1, tp2, tp3, candle_utc),
            )
            trade_id = conn.execute(
                "SELECT id FROM trades WHERE signal_key=?", (signal_key,)
            ).fetchone()["id"]

            message_ids = {}
            for channel_type, destination in destinations.items():
                message_id = legacy_trade["message_ids"].get(destination)
                if message_id is not None:
                    message_ids[channel_type] = message_id
                    conn.execute(
                        """INSERT INTO trade_publications(
                            trade_id,channel_type,entry_message_id,entry_published
                        ) VALUES(?,?,?,1)""",
                        (trade_id, channel_type, message_id),
                    )

            conn.execute(
                """INSERT INTO trade_runtime_state(
                    trade_id,current_stop,next_target,protection_stage,message_ids_json
                ) VALUES(?,?,?,?,?)""",
                (trade_id, legacy_trade["current_stop"], legacy_trade["next_target"],
                 legacy_trade["protection_stage"],
                 json.dumps(message_ids, sort_keys=True, separators=(",", ":"))),
            )
            created_details = json.dumps(
                {"symbol": "XAUUSD", "direction": direction},
                sort_keys=True, separators=(",", ":"),
            )
            conn.execute(
                """INSERT INTO trade_events(
                    trade_id,event_key,event_type,price,details_json,occurred_at_utc
                ) VALUES(?,?,'signal_created',?,?,?)""",
                (trade_id, f"legacy:{expected_sha256}:signal_created",
                 entry, created_details, candle_utc),
            )
            for channel_type, message_id in message_ids.items():
                published_details = json.dumps(
                    {"channel_type": channel_type, "message_id": message_id},
                    sort_keys=True, separators=(",", ":"),
                )
                conn.execute(
                    """INSERT INTO trade_events(
                        trade_id,event_key,event_type,price,details_json,occurred_at_utc
                    ) VALUES(?,?,'signal_published',?,?,?)""",
                    (trade_id, f"legacy:{expected_sha256}:published:{channel_type}",
                     entry, published_details, candle_utc),
                )

            for event_key, event in legacy_trade["public_forward_events"].items():
                conn.execute(
                    """INSERT INTO trade_forward_events(
                        trade_id,event_key,status,vip_result_message_id,
                        public_forward_message_id,created_at_utc,updated_at_utc
                    ) VALUES(?,?,'completed',?,?,?,?)""",
                    (trade_id, event_key, event["vip_result_message_id"],
                     event["public_forward_message_id"], now, now),
                )

        conn.execute(
            """INSERT INTO bot_runtime_state(
                id,last_signal_candle,public_signals_sent,public_signals_date,
                legacy_state_sha256,migration_completed_at_utc
            ) VALUES(1,?,?,?,?,?)""",
            (candle_utc, preview["public_signals_sent"],
             preview["public_signals_date"], expected_sha256, now),
        )
        admin_database.append_audit_record(
            conn, owner_telegram_id, "legacy_trade_state_imported",
            "legacy_state", expected_sha256,
            json.dumps({
                "active_trade_imported": legacy_trade is not None,
                "public_signals_sent": preview["public_signals_sent"],
                "forward_events_imported": (
                    len(legacy_trade["public_forward_events"]) if legacy_trade else 0
                ),
            }, sort_keys=True, separators=(",", ":")),
            now,
        )
        return {
            "status": "imported",
            "source_sha256": expected_sha256,
            "trade_id": trade_id,
            "forward_events_imported": (
                len(legacy_trade["public_forward_events"]) if legacy_trade else 0
            ),
        }
