"""Fail-closed boundary between AI analysis and any future risk validation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .schemas import AnalystDecision


@dataclass(frozen=True)
class AnalystAssessment:
    status: str
    direction: str
    reason: str
    decision: Optional[AnalystDecision] = None


def assess_for_review(decision: AnalystDecision) -> AnalystAssessment:
    """Return an advisory assessment only; never authorize or execute a trade."""
    if decision.direction == "WAIT":
        return AnalystAssessment(
            status="WAIT",
            direction="WAIT",
            reason="The primary analyst did not identify an actionable setup.",
            decision=decision,
        )
    if decision.missing_data:
        return AnalystAssessment(
            status="WAIT",
            direction="WAIT",
            reason="Required market data is missing.",
            decision=decision,
        )
    if decision.timeframe_alignment == "CONFLICTING":
        return AnalystAssessment(
            status="REVIEW_REQUIRED",
            direction="WAIT",
            reason="Timeframes conflict; manual or deterministic review is required.",
            decision=decision,
        )
    return AnalystAssessment(
        status="ANALYST_PROPOSAL_ONLY",
        direction=decision.direction,
        reason="Proposal only. A separate risk gate and backtest approval are mandatory.",
        decision=decision,
    )
