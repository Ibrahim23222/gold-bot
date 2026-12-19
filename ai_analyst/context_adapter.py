"""Read-only bridge from verified BiQuote candles to the isolated AI analyst."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from analysis_engine import analyze_gold
from ai_analyst.market_context import InvalidMarketContext, validate_market_context


TIMEFRAME_MINIMUMS = {"D1": 20, "H1": 20, "M15": 10, "M5": 10}
INDICATOR_FIELDS = (
    "adx", "plus_di", "minus_di", "rsi", "rsi_divergence", "atr",
    "ema9", "ema21", "ema50", "ema100", "ema200", "base_setup",
)


def _utc_iso(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidMarketContext("candle time must be ISO-8601 text")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidMarketContext("invalid candle time") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise InvalidMarketContext("candle time must include a timezone")
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _convert_candles(candles: Any, timeframe: str, minimum: int) -> list[dict]:
    if not isinstance(candles, list) or len(candles) < minimum:
        raise InvalidMarketContext(f"{timeframe} requires at least {minimum} closed candles")
    converted = []
    previous = None
    for candle in candles:
        if not isinstance(candle, dict):
            raise InvalidMarketContext(f"{timeframe} candle must be an object")
        if candle.get("is_closed") is not True:
            raise InvalidMarketContext(f"{timeframe} candle is not explicitly confirmed closed")
        stamp = _utc_iso(candle.get("time", candle.get("timestamp_utc")))
        if previous is not None and stamp <= previous:
            raise InvalidMarketContext(f"{timeframe} timestamps must be strictly increasing")
        previous = stamp
        converted.append({
            "timestamp_utc": stamp,
            "is_closed": True,
            "open": candle.get("open"),
            "high": candle.get("high"),
            "low": candle.get("low"),
            "close": candle.get("close"),
        })
    return converted


def build_analyst_context(
    m1_candles: list[dict],
    timeframe_candles: dict[str, list[dict]],
    *,
    as_of_utc: str,
    source_quality_verified: bool = False,
) -> dict:
    """Build an advisory snapshot; quality must be attested by a session-aware upstream guard.

    This function does not infer gap-free history from candle count or timestamps.
    Until an upstream guard verifies provider coverage against the gold-market
    session calendar, the default quality state remains unapproved and the AI
    context validator will reject it.
    """
    if not isinstance(timeframe_candles, dict):
        raise InvalidMarketContext("timeframe_candles must be an object")
    converted = {
        name: _convert_candles(
            timeframe_candles.get(name), name, TIMEFRAME_MINIMUMS[name]
        )
        for name in TIMEFRAME_MINIMUMS
    }
    m1 = _convert_candles(m1_candles, "M1", 200)
    mtf = {
        name: [
            {key: candle[key] for key in ("open", "high", "low", "close")}
            for candle in converted[name]
        ]
        for name in ("H1", "M15", "M5")
    }

    deterministic = analyze_gold(
        [{key: candle[key] for key in ("open", "high", "low", "close")} for candle in m1],
        mtf_candles=mtf,
    )
    indicators = {
        key: deterministic[key]
        for key in INDICATOR_FIELDS
        if key in deterministic
    }
    smc_ict = deterministic.get("smc_ict")
    if not isinstance(smc_ict, dict):
        raise InvalidMarketContext("deterministic SMC/ICT diagnostics are unavailable")

    quality_approved = source_quality_verified is True
    context = {
        "symbol": "XAUUSD",
        "as_of_utc": _utc_iso(as_of_utc),
        "timeframes": converted,
        "technical_indicators": indicators,
        "smc_ict": smc_ict,
        "deterministic_analysis": {
            "signal": deterministic.get("signal", "WAIT"),
            "reason": deterministic.get("reason"),
            "base_setup": deterministic.get("base_setup"),
        },
        "source_quality": {
            "complete": quality_approved,
            "gaps_detected": not quality_approved,
            "verification": (
                "session-aware upstream verification supplied"
                if quality_approved
                else "unverified: session-aware market coverage is not established"
            ),
        },
    }
    return validate_market_context(context)
