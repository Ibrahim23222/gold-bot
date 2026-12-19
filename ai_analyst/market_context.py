"""Fail-closed validation for the market context supplied to the analyst."""
from __future__ import annotations

from datetime import datetime
import math
from typing import Any


class InvalidMarketContext(ValueError):
    """Raised when market context is incomplete, stale, or malformed."""


REQUIRED_TIMEFRAMES = ("D1", "H1", "M15", "M5")
OHLC_FIELDS = ("open", "high", "low", "close")


def _parse_utc(value: Any) -> datetime:
    if not isinstance(value, str):
        raise InvalidMarketContext("timestamp_utc must be an ISO-8601 string")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidMarketContext("invalid timestamp_utc") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise InvalidMarketContext("timestamp_utc must include a timezone")
    return stamp


def validate_market_context(context: Any) -> dict[str, Any]:
    """Validate a JSON-compatible snapshot without fetching or changing data."""
    if not isinstance(context, dict):
        raise InvalidMarketContext("market context must be an object")
    if context.get("symbol") != "XAUUSD":
        raise InvalidMarketContext("only XAUUSD is accepted")
    _parse_utc(context.get("as_of_utc"))

    timeframes = context.get("timeframes")
    if not isinstance(timeframes, dict):
        raise InvalidMarketContext("timeframes must be an object")

    for timeframe in REQUIRED_TIMEFRAMES:
        candles = timeframes.get(timeframe)
        if not isinstance(candles, list) or len(candles) < 5:
            raise InvalidMarketContext(f"{timeframe} requires at least 5 candles")
        for candle in candles:
            if not isinstance(candle, dict):
                raise InvalidMarketContext(f"{timeframe} candle must be an object")
            _parse_utc(candle.get("timestamp_utc"))
            if candle.get("is_closed") is not True:
                raise InvalidMarketContext(f"{timeframe} contains an unconfirmed candle")
            values = []
            for field in OHLC_FIELDS:
                value = candle.get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise InvalidMarketContext(f"{timeframe}.{field} must be numeric")
                value = float(value)
                if not math.isfinite(value) or value <= 0:
                    raise InvalidMarketContext(f"{timeframe}.{field} must be positive and finite")
                values.append(value)
            opening, high, low, close = values
            if low > min(opening, close) or high < max(opening, close) or low > high:
                raise InvalidMarketContext(f"{timeframe} has invalid OHLC relationships")

    if not isinstance(context.get("technical_indicators"), dict):
        raise InvalidMarketContext("technical_indicators must be an object")
    if not isinstance(context.get("smc_ict"), dict):
        raise InvalidMarketContext("smc_ict must be an object")
    if not isinstance(context.get("source_quality"), dict):
        raise InvalidMarketContext("source_quality must be an object")

    quality = context["source_quality"]
    if quality.get("complete") is not True or quality.get("gaps_detected") is not False:
        raise InvalidMarketContext("market source quality is not approved")

    return context
