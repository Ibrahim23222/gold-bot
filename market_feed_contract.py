"""Validated BiQuote tick normalization.

The provider's `timestamp` is the source quote time in UTC. `received_at`
is separately recorded as the local process receive time; never substitute
one for the other when checking feed continuity.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

SYMBOL = "XAUUSD"


def _utc_timestamp(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be timezone-aware ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be timezone-aware ISO-8601 text") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_tick(data: Any, *, received_at: str | None = None) -> dict:
    if not isinstance(data, dict) or data.get("symbol") != SYMBOL:
        raise ValueError("Unsupported or missing market symbol")
    values = {}
    for field in ("bid", "ask", "mid"):
        value = data.get(field)
        if isinstance(value, bool):
            raise ValueError(f"{field} must be positive and finite")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{field} must be positive and finite") from exc
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"{field} must be positive and finite")
        values[field] = number
    if values["bid"] > values["ask"]:
        raise ValueError("bid cannot exceed ask")
    if not values["bid"] <= values["mid"] <= values["ask"]:
        raise ValueError("mid must be between bid and ask")

    provider_timestamp = _utc_timestamp(data.get("timestamp"), "provider timestamp")
    process_received_at = _utc_timestamp(
        received_at or datetime.now(timezone.utc).isoformat(), "received_at"
    )
    return {
        "symbol": SYMBOL,
        **values,
        "timestamp": provider_timestamp,
        "received_at": process_received_at,
    }
