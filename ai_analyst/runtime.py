"""Fail-closed integration between the live candle loop and the optional AI analyst."""
from __future__ import annotations

import logging
from typing import Any, Callable

from .context_adapter import build_analyst_context
from .mode_controller import AIMode, AIModeController, ai_mode_controller
from .shadow_mode import run_biquote_shadow_assessment


async def apply_ai_mode(
    deterministic_analysis: dict[str, Any],
    m1_candles: list[dict],
    timeframe_candles: dict[str, list[dict]] | None,
    *,
    as_of_utc: str,
    coverage_report: dict | None = None,
    max_spread_usd: float | None = None,
    controller: AIModeController = ai_mode_controller,
    analyzer: Callable | None = None,
    status_fetcher: Callable | None = None,
    recorder: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Apply the selected AI mode without granting publish or execution access.

    OFF returns the deterministic result untouched. SHADOW records AI analysis
    only when every data gate passes and always returns the deterministic result.
    PRIMARY is fail-closed: it may create an advisory proposal, but returns WAIT
    until a separately approved risk/entry adapter exists.
    """
    mode = controller.get_mode()
    if mode is AIMode.OFF:
        return deterministic_analysis

    def record_event(event: dict) -> None:
        logging.info(
            "AI_MODE_EVENT mode=%s status=%s reason=%s",
            event.get("mode"), event.get("status"), event.get("reason"),
        )
        if recorder is not None:
            recorder(event)

    try:
        if not isinstance(timeframe_candles, dict):
            raise ValueError("MULTI_TIMEFRAME_DATA_UNAVAILABLE")
        context = build_analyst_context(
            m1_candles,
            timeframe_candles,
            as_of_utc=as_of_utc,
            coverage_report=coverage_report,
        )
    except Exception as exc:
        event = {
            "mode": mode.value,
            "status": "AI_BLOCKED",
            "direction": "WAIT",
            "reason": (
                "SESSION_COVERAGE_NOT_VERIFIED"
                if coverage_report is None
                else type(exc).__name__
            ),
            "published": False,
            "trade_execution": False,
        }
        record_event(event)
        if mode is AIMode.SHADOW:
            return deterministic_analysis
        return {
            "signal": "WAIT",
            "reason": "AI_PRIMARY_BLOCKED: " + event["reason"],
            "ai_mode": mode.value,
            "ai_status": event["status"],
        }

    kwargs: dict[str, Any] = {
        "max_spread_usd": max_spread_usd,
        "recorder": record_event,
    }
    if analyzer is not None:
        kwargs["analyzer"] = analyzer
    if status_fetcher is not None:
        kwargs["status_fetcher"] = status_fetcher

    event = await run_biquote_shadow_assessment(context, **kwargs)
    if mode is AIMode.SHADOW:
        return deterministic_analysis

    # The model currently has no approved bridge to the bot's entry-zone,
    # fixed-SL/TP and trade-state risk gate. Never translate a direction into a
    # live signal here; preserve the proposal only for review.
    return {
        "signal": "WAIT",
        "reason": "AI_PRIMARY_PROPOSAL_ONLY: separate risk gate is not yet approved",
        "ai_mode": mode.value,
        "ai_status": event.get("status", "UNKNOWN"),
        "ai_proposal": event.get("decision"),
        "ai_proposed_direction": event.get("direction", "WAIT"),
    }
