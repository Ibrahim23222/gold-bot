"""Closed M5 entry-candle selection for the live signal path."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def _utc(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("candle time must be ISO-8601 text")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("candle time must include timezone")
    return stamp.astimezone(timezone.utc)


def select_new_closed_m5_candle(
    mtf_candles: Any,
    now: datetime | str,
    last_analyzed_time: str | None = None,
    *,
    max_age_seconds: int = 360,
) -> dict | None:
    """Return the newest provider-built closed M5 candle once, never a forming/stale bar."""
    if not isinstance(mtf_candles, dict):
        return None
    candles = mtf_candles.get("M5")
    if not isinstance(candles, list) or not candles:
        return None
    try:
        now_utc = _utc(now) if isinstance(now, str) else now.astimezone(timezone.utc)
        candle = candles[-1]
        open_time = _utc(candle.get("time"))
        if open_time.minute % 5 or open_time.second or open_time.microsecond:
            return None
        close_time = open_time + timedelta(minutes=5)
        age = (now_utc - close_time).total_seconds()
        if age < 0 or age > max_age_seconds:
            return None
        if last_analyzed_time == candle.get("time"):
            return None
        return candle
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
