"""Strict, dependency-free contracts for AI analyst inputs and outputs."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


DIRECTIONS = {"BUY", "SELL", "WAIT"}
REQUIRED_DECISION_FIELDS = {
    "direction",
    "confidence",
    "market_bias",
    "setup_name",
    "timeframe_alignment",
    "evidence",
    "risks",
    "missing_data",
    "rationale",
}


@dataclass(frozen=True)
class AnalystDecision:
    direction: str
    confidence: float
    market_bias: str
    setup_name: str
    timeframe_alignment: str
    evidence: tuple[str, ...]
    risks: tuple[str, ...]
    missing_data: tuple[str, ...]
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "confidence": self.confidence,
            "market_bias": self.market_bias,
            "setup_name": self.setup_name,
            "timeframe_alignment": self.timeframe_alignment,
            "evidence": list(self.evidence),
            "risks": list(self.risks),
            "missing_data": list(self.missing_data),
            "rationale": self.rationale,
        }


class InvalidAnalystOutput(ValueError):
    """Raised when the model output does not satisfy the decision contract."""


def _text(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise InvalidAnalystOutput(f"{field} must be a string")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise InvalidAnalystOutput(f"{field} cannot be empty")
    return cleaned


def _text_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise InvalidAnalystOutput(f"{field} must be a list")
    if len(value) > 20:
        raise InvalidAnalystOutput(f"{field} contains too many items")
    return tuple(_text(item, field) for item in value)


def validate_decision(payload: Any) -> AnalystDecision:
    """Validate untrusted model output; malformed output must never be traded."""
    if not isinstance(payload, dict):
        raise InvalidAnalystOutput("decision must be a JSON object")
    if set(payload) != REQUIRED_DECISION_FIELDS:
        raise InvalidAnalystOutput("decision fields do not match the required schema")

    direction = _text(payload["direction"], "direction").upper()
    if direction not in DIRECTIONS:
        raise InvalidAnalystOutput("direction must be BUY, SELL, or WAIT")

    confidence = payload["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise InvalidAnalystOutput("confidence must be numeric")
    confidence = float(confidence)
    if not math.isfinite(confidence) or not 0 <= confidence <= 100:
        raise InvalidAnalystOutput("confidence must be between 0 and 100")

    market_bias = _text(payload["market_bias"], "market_bias").upper()
    if market_bias not in {"BULLISH", "BEARISH", "NEUTRAL", "MIXED", "UNKNOWN"}:
        raise InvalidAnalystOutput("invalid market_bias")

    alignment = _text(payload["timeframe_alignment"], "timeframe_alignment").upper()
    if alignment not in {"ALIGNED", "PARTIAL", "CONFLICTING", "UNKNOWN"}:
        raise InvalidAnalystOutput("invalid timeframe_alignment")

    missing_data = _text_list(payload["missing_data"], "missing_data")
    if direction != "WAIT" and missing_data:
        raise InvalidAnalystOutput("non-WAIT decisions cannot have missing required data")

    return AnalystDecision(
        direction=direction,
        confidence=confidence,
        market_bias=market_bias,
        setup_name=_text(payload["setup_name"], "setup_name"),
        timeframe_alignment=alignment,
        evidence=_text_list(payload["evidence"], "evidence"),
        risks=_text_list(payload["risks"], "risks"),
        missing_data=missing_data,
        rationale=_text(payload["rationale"], "rationale"),
    )
