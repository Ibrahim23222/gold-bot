"""Isolated Shadow Mode: analyze snapshots and record assessments, never publish."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from .agent import analyze_market
from .decision_engine import assess_for_review
from .market_context import validate_market_context


async def run_shadow_assessment(
    market_context: dict[str, Any],
    *,
    analyzer: Callable[[dict], Awaitable[Any]] = analyze_market,
    recorder: Callable[[dict], None] | None = None,
) -> dict:
    """Run one advisory-only analysis. No Telegram or trading interfaces exist."""
    snapshot = validate_market_context(market_context)
    record = {
        "mode": "SHADOW",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbol": snapshot["symbol"],
        "as_of_utc": snapshot["as_of_utc"],
    }
    try:
        decision = await analyzer(snapshot)
        assessment = assess_for_review(decision)
        record.update({
            "status": assessment.status,
            "direction": assessment.direction,
            "reason": assessment.reason,
            "decision": asdict(decision) if is_dataclass(decision) else decision,
            "published": False,
            "trade_execution": False,
        })
    except Exception as exc:
        record.update({
            "status": "SHADOW_ERROR",
            "direction": "WAIT",
            "reason": type(exc).__name__,
            "published": False,
            "trade_execution": False,
        })
    if recorder is not None:
        recorder(record)
    return record
