"""Isolated Shadow Mode: analyze snapshots and record assessments, never publish."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
import math
from typing import Any, Awaitable, Callable

from .agent import analyze_market
from .decision_engine import assess_for_review
from .market_context import validate_market_context


_REQUIRED_COVERAGE_TIMEFRAMES = {"D1", "H1", "M15", "M5", "M1"}


def _has_verified_session_coverage(market_context: dict[str, Any]) -> bool:
    """Require the adapter's complete, versioned session-calendar attestation."""
    quality = market_context.get("source_quality")
    if not isinstance(quality, dict):
        return False
    version = quality.get("calendar_version")
    reports = quality.get("timeframes")
    if (
        quality.get("complete") is not True
        or quality.get("gaps_detected") is not False
        or quality.get("verification") != "session-calendar coverage verified"
        or not isinstance(version, str)
        or not version.strip()
        or not isinstance(reports, dict)
        or set(reports) != _REQUIRED_COVERAGE_TIMEFRAMES
    ):
        return False
    for name in _REQUIRED_COVERAGE_TIMEFRAMES:
        report = reports.get(name)
        if (
            not isinstance(report, dict)
            or report.get("timeframe", name) != name
            or report.get("complete") is not True
            or report.get("gaps_detected") is not False
            or report.get("calendar_version") != version
        ):
            return False
        expected = report.get("expected_count")
        observed = report.get("observed_count")
        if expected is not None and expected != observed:
            return False
    return True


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


async def run_biquote_shadow_assessment(
    market_context: dict[str, Any],
    *,
    analyzer: Callable[[dict], Awaitable[Any]] = analyze_market,
    recorder: Callable[[dict], None] | None = None,
    status_fetcher: Callable[[], dict] | None = None,
    max_spread_usd: float | None = None,
) -> dict:
    """Run Shadow only with a fresh quote, approved spread limit, and verified calendar."""
    from biquote_market_status import fetch_market_status

    fetch_status = status_fetcher or fetch_market_status
    try:
        market_status = fetch_status()
        reason = None
        if not isinstance(market_status, dict) or market_status.get("analysis_eligible") is not True:
            reason = (
                market_status.get("reason", "INVALID_MARKET_STATUS")
                if isinstance(market_status, dict) else "INVALID_MARKET_STATUS"
            )
        elif market_status.get("calendar_verified") is not True:
            reason = "SESSION_CALENDAR_NOT_VERIFIED"
        elif not _has_verified_session_coverage(market_context):
            reason = "SESSION_COVERAGE_REPORT_MISSING_OR_INCOMPLETE"
        elif (
            isinstance(max_spread_usd, bool)
            or not isinstance(max_spread_usd, (int, float))
            or not math.isfinite(float(max_spread_usd))
            or float(max_spread_usd) <= 0
        ):
            reason = "SPREAD_LIMIT_NOT_CONFIGURED"
        else:
            spread = market_status.get("spread")
            if (
                isinstance(spread, bool)
                or not isinstance(spread, (int, float))
                or not math.isfinite(float(spread))
                or float(spread) < 0
            ):
                reason = "INVALID_SPREAD"
            elif float(spread) > float(max_spread_usd):
                reason = "SPREAD_TOO_WIDE"

        if reason is not None:
            record = {
                "mode": "SHADOW",
                "status": "SHADOW_BLOCKED",
                "direction": "WAIT",
                "reason": reason,
                "market_status": market_status if isinstance(market_status, dict) else None,
                "published": False,
                "trade_execution": False,
            }
        else:
            record = await run_shadow_assessment(
                market_context, analyzer=analyzer, recorder=None,
            )
            record["market_status"] = market_status
            record["spread_limit_usd"] = float(max_spread_usd)
    except Exception as exc:
        record = {
            "mode": "SHADOW",
            "status": "SHADOW_BLOCKED",
            "direction": "WAIT",
            "reason": "MARKET_STATUS_UNAVAILABLE",
            "error_type": type(exc).__name__,
            "published": False,
            "trade_execution": False,
        }
    if recorder is not None:
        recorder(record)
    return record
