"""Read-only bridge from verified BiQuote candles to the isolated AI analyst."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any

from analysis_engine import analyze_gold
from ai_analyst.market_context import InvalidMarketContext, validate_market_context


TIMEFRAME_MINIMUMS = {"D1": 20, "H1": 20, "M15": 10, "M5": 10}
TIMEFRAME_MINUTES = {"D1": 1440, "H1": 60, "M15": 15, "M5": 5}
INDICATOR_FIELDS = (
    "adx", "plus_di", "minus_di", "rsi", "rsi_divergence", "atr",
    "ema9", "ema21", "ema50", "ema100", "ema200", "base_setup",
)


def _utc(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise InvalidMarketContext(f"{field} must be ISO-8601 text")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidMarketContext(f"{field} is invalid") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise InvalidMarketContext(f"{field} must include a timezone")
    return stamp.astimezone(timezone.utc)


def _convert_candles(
    candles: Any,
    timeframe: str,
    minimum: int,
    *,
    as_of: datetime,
    require_contiguous: bool = False,
) -> list[dict]:
    if not isinstance(candles, list) or len(candles) < minimum:
        raise InvalidMarketContext(f"{timeframe} requires at least {minimum} closed candles")
    converted = []
    previous = None
    interval = TIMEFRAME_MINUTES.get(timeframe, 1)
    for index, candle in enumerate(candles):
        if not isinstance(candle, dict):
            raise InvalidMarketContext(f"{timeframe} candle must be an object")
        if candle.get("is_closed") is not True:
            raise InvalidMarketContext(f"{timeframe} candle is not explicitly confirmed closed")
        stamp = _utc(candle.get("time", candle.get("timestamp_utc")), f"{timeframe}[{index}].time")
        if stamp >= as_of:
            raise InvalidMarketContext(f"{timeframe} contains a candle not closed by as_of_utc")
        if stamp.second or stamp.microsecond or stamp.minute % interval:
            raise InvalidMarketContext(f"{timeframe} candle timestamp is not interval-aligned")
        if timeframe == "D1" and (stamp.hour != 0 or stamp.minute != 0):
            raise InvalidMarketContext("D1 candle timestamp must be UTC midnight")
        if timeframe == "H1" and stamp.minute != 0:
            raise InvalidMarketContext("H1 candle timestamp must be on the hour")
        if previous is not None:
            if stamp <= previous:
                raise InvalidMarketContext(f"{timeframe} timestamps must be strictly increasing")
            if require_contiguous and stamp - previous != timedelta(minutes=interval):
                raise InvalidMarketContext(f"{timeframe} history contains a time gap")
        previous = stamp

        values = {}
        for key in ("open", "high", "low", "close"):
            value = candle.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise InvalidMarketContext(f"{timeframe}[{index}].{key} must be numeric")
            value = float(value)
            if not math.isfinite(value) or value <= 0:
                raise InvalidMarketContext(f"{timeframe}[{index}].{key} is invalid")
            values[key] = value
        if (values["high"] < max(values["open"], values["close"], values["low"])
                or values["low"] > min(values["open"], values["close"], values["high"])):
            raise InvalidMarketContext(f"{timeframe}[{index}] has inconsistent OHLC")

        converted.append({
            "timestamp_utc": stamp.isoformat().replace("+00:00", "Z"),
            "is_closed": True,
            **values,
        })
    return converted


def build_analyst_context(
    m1_candles: list[dict],
    timeframe_candles: dict[str, list[dict]],
    *,
    as_of_utc: str,
    coverage_report: dict | None = None,
) -> dict:
    """Build an advisory snapshot; quality requires session-aware upstream attestation.

    This adapter validates timestamp ordering, interval alignment, closed state,
    OHLC integrity, and M1 continuity. It intentionally does not infer that
    higher-timeframe history is gap-free: weekends and gold-market sessions
    require a separate session-calendar-aware provider coverage check.
    """
    as_of = _utc(as_of_utc, "as_of_utc")
    if not isinstance(timeframe_candles, dict):
        raise InvalidMarketContext("timeframe_candles must be an object")

    converted = {
        name: _convert_candles(
            timeframe_candles.get(name), name, TIMEFRAME_MINIMUMS[name],
            as_of=as_of,
        )
        for name in TIMEFRAME_MINIMUMS
    }
    if not isinstance(m1_candles, list) or len(m1_candles) != 200:
        raise InvalidMarketContext("M1 requires exactly 200 verified candles")
    m1 = _convert_candles(
        m1_candles, "M1", 200, as_of=as_of,
    )
    required_coverage = {"D1", "H1", "M15", "M5", "M1"}
    reports = coverage_report.get("timeframes") if isinstance(coverage_report, dict) else None
    calendar_version = (
        coverage_report.get("calendar_version")
        if isinstance(coverage_report, dict) else None
    )
    quality_approved = (
        isinstance(reports, dict)
        and set(reports) == required_coverage
        and isinstance(calendar_version, str)
        and bool(calendar_version.strip())
        and coverage_report.get("complete") is True
        and coverage_report.get("gaps_detected") is False
        and all(
            isinstance(reports[name], dict)
            and reports[name].get("timeframe", name) == name
            and reports[name].get("complete") is True
            and reports[name].get("gaps_detected") is False
            and reports[name].get("calendar_version", calendar_version) == calendar_version
            and (
                reports[name].get("expected_count") is None
                or reports[name].get("expected_count") == reports[name].get("observed_count")
            )
            for name in required_coverage
        )
    )
    if not quality_approved:
        raise InvalidMarketContext("session-aware coverage report is missing or incomplete")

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

    context = {
        "symbol": "XAUUSD",
        "as_of_utc": as_of.isoformat().replace("+00:00", "Z"),
        "timeframes": converted,
        "technical_indicators": indicators,
        "smc_ict": smc_ict,
        "deterministic_analysis": {
            "signal": deterministic.get("signal", "WAIT"),
            "reason": deterministic.get("reason"),
            "base_setup": deterministic.get("base_setup"),
        },
        "source_quality": {
            "complete": True,
            "gaps_detected": False,
            "verification": "session-calendar coverage verified",
            "calendar_version": calendar_version,
            "timeframes": reports,
        },
    }
    return validate_market_context(context)
