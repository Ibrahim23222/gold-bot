"""Read-only reconciliation gate for legacy JSON state versus the trade ledger.

This module does not connect to SQLite, mutate either source, or authorize a
migration. It compares caller-supplied snapshots and fails closed whenever
runtime protection metadata is absent or inconsistent.
"""
from __future__ import annotations

import math
from typing import Any


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{field} must be a finite number")
    return result


def _same_number(left: Any, right: Any, field: str) -> bool:
    return math.isclose(_number(left, field), _number(right, field),
                        rel_tol=0.0, abs_tol=1e-8)


def build_reconciliation_preview(
    legacy_preview: dict,
    ledger_open_trades: list[dict],
    ledger_runtime_state: dict | None = None,
) -> dict:
    """Compare validated legacy preview and ledger snapshots without writes.

    A matching static trade is not sufficient: the ledger must also provide
    current stop, target progression, protection stage, and channel message
    IDs. Even a complete match remains preview-only and requires explicit
    human approval plus a separate migration implementation.
    """
    if not isinstance(legacy_preview, dict):
        raise ValueError("legacy_preview must be a dictionary")
    if legacy_preview.get("migration_mode") != "READ_ONLY_PREVIEW":
        raise ValueError("Legacy input must be a validated read-only preview")
    if not isinstance(ledger_open_trades, list):
        raise ValueError("ledger_open_trades must be a list")

    legacy_trade = legacy_preview.get("active_trade")
    if legacy_trade is None:
        if ledger_open_trades:
            return {
                "status": "CONFLICT_LEDGER_HAS_OPEN_TRADE",
                "migration_allowed": False,
                "legacy_active_trade": False,
                "ledger_open_trade_count": len(ledger_open_trades),
            }
        return {
            "status": "NO_ACTIVE_TRADE_MATCH",
            "migration_allowed": False,
            "legacy_active_trade": False,
            "ledger_open_trade_count": 0,
        }

    if not isinstance(legacy_trade, dict):
        raise ValueError("Legacy active_trade preview is invalid")
    if len(ledger_open_trades) != 1:
        return {
            "status": "CONFLICT_OPEN_TRADE_COUNT",
            "migration_allowed": False,
            "legacy_active_trade": True,
            "ledger_open_trade_count": len(ledger_open_trades),
        }

    ledger_trade = ledger_open_trades[0]
    if not isinstance(ledger_trade, dict) or ledger_trade.get("status") != "open":
        return {
            "status": "CONFLICT_LEDGER_TRADE_NOT_OPEN",
            "migration_allowed": False,
            "legacy_active_trade": True,
            "ledger_open_trade_count": 1,
        }

    try:
        comparisons = {
            "direction": legacy_trade["direction"] == ledger_trade["direction"],
            "entry": _same_number(legacy_trade["entry"], ledger_trade["reference_entry"], "entry"),
            "entry_low": _same_number(legacy_trade["entry_zone"][0], ledger_trade["entry_low"], "entry_low"),
            "entry_high": _same_number(legacy_trade["entry_zone"][1], ledger_trade["entry_high"], "entry_high"),
            "stop_loss": _same_number(legacy_trade["stop_loss"], ledger_trade["stop_loss"], "stop_loss"),
            "tp1": _same_number(legacy_trade["targets"][0], ledger_trade["tp1"], "tp1"),
            "tp2": _same_number(legacy_trade["targets"][1], ledger_trade["tp2"], "tp2"),
            "tp3": _same_number(legacy_trade["targets"][2], ledger_trade["tp3"], "tp3"),
        }
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        return {
            "status": "BLOCKED_INVALID_LEDGER_SNAPSHOT",
            "migration_allowed": False,
            "reason": str(exc),
        }

    mismatches = [name for name, matches in comparisons.items() if not matches]
    if mismatches:
        return {
            "status": "CONFLICT_TRADE_FIELDS",
            "migration_allowed": False,
            "mismatches": mismatches,
        }

    required_runtime = {
        "current_stop", "next_target", "protection_stage", "message_ids",
    }
    if not isinstance(ledger_runtime_state, dict) or not required_runtime.issubset(ledger_runtime_state):
        return {
            "status": "BLOCKED_RUNTIME_STATE_NOT_REPRESENTED",
            "migration_allowed": False,
            "static_trade_match": True,
            "missing_runtime_fields": sorted(
                required_runtime - set(ledger_runtime_state or {})
            ) if isinstance(ledger_runtime_state, dict) else sorted(required_runtime),
        }

    runtime_checks = {
        "current_stop": _same_number(
            legacy_trade["current_stop"], ledger_runtime_state["current_stop"], "current_stop"
        ),
        "next_target": legacy_trade["next_target"] == ledger_runtime_state["next_target"],
        "protection_stage": (
            legacy_trade["protection_stage"] == ledger_runtime_state["protection_stage"]
        ),
        "message_ids": legacy_trade["message_ids"] == ledger_runtime_state["message_ids"],
    }
    runtime_mismatches = [name for name, matches in runtime_checks.items() if not matches]
    if runtime_mismatches:
        return {
            "status": "CONFLICT_RUNTIME_STATE",
            "migration_allowed": False,
            "static_trade_match": True,
            "mismatches": runtime_mismatches,
        }

    return {
        "status": "MATCHED_READ_ONLY_ONLY",
        "migration_allowed": False,
        "static_trade_match": True,
        "runtime_state_match": True,
        "human_approval_required": True,
    }
