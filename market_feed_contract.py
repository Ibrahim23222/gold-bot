"""Validated BiQuote tick normalization with an explicit receive timestamp.

BiQuote provider timestamps are not assumed. ``received_at`` is the UTC time
this process received the tick, not the exchange/provider event time.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

SYMBOL = "XAUUSD"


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

    stamp = received_at or datetime.now(timezone.utc).isoformat()
    if not isinstance(stamp, str):
        raise ValueError("received_at must be timezone-aware ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("received_at must be timezone-aware ISO-8601 text") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("received_at must include a timezone")
    return {
        "symbol": SYMBOL,
        **values,
        "received_at": parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
