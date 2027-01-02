"""Market-regime diagnostics for GOLD AI ELITE.

This module is descriptive only: it never creates, blocks, or changes a trade.
It uses completed OHLC candles and already-calculated directional indicators.
"""
from __future__ import annotations

from math import isfinite
from typing import Any


def _valid_candles(raw: Any, minimum: int = 40) -> list[dict[str, float]]:
    if not isinstance(raw, list) or len(raw) < minimum:
        return []
    result = []
    for candle in raw:
        if not isinstance(candle, dict):
            return []
        try:
            values = [candle[key] for key in ("open", "high", "low", "close")]
            if any(isinstance(value, bool) for value in values):
                return []
            opening, high, low, close = (float(value) for value in values)
        except (KeyError, TypeError, ValueError, OverflowError):
            return []
        if not all(isfinite(value) for value in (opening, high, low, close)):
            return []
        if low <= 0 or high < max(opening, close, low) or low > min(opening, close, high):
            return []
        result.append({"open": opening, "high": high, "low": low, "close": close})
    return result


def _true_ranges(candles: list[dict[str, float]]) -> list[float]:
    ranges = []
    for index in range(1, len(candles)):
        current = candles[index]
        previous_close = candles[index - 1]["close"]
        ranges.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous_close),
            abs(current["low"] - previous_close),
        ))
    return ranges


def analyze_market_regime(
    raw_candles: Any,
    adx_data: Any = None,
    ema_fast: Any = None,
    ema_slow: Any = None,
    lookback: int = 20,
) -> dict:
    """Classify trend/range/chop and volatility without influencing signals."""
    empty = {
        "regime": "UNKNOWN",
        "direction": "NEUTRAL",
        "volatility": "UNKNOWN",
        "adx": None,
        "volatility_ratio": None,
        "ready": False,
    }
    if type(lookback) is not int or lookback < 10:
        return empty
    candles = _valid_candles(raw_candles, minimum=max(lookback + 2, 40))
    if not candles or not isinstance(adx_data, dict):
        return empty
    try:
        adx = float(adx_data["adx"])
        plus_di = float(adx_data["plus_di"])
        minus_di = float(adx_data["minus_di"])
        fast = float(ema_fast)
        slow = float(ema_slow)
    except (KeyError, TypeError, ValueError, OverflowError):
        return empty
    if not all(isfinite(value) for value in (adx, plus_di, minus_di, fast, slow)):
        return empty
    if min(adx, plus_di, minus_di) < 0:
        return empty

    ranges = _true_ranges(candles)
    if len(ranges) < lookback + 20:
        return empty
    recent = sum(ranges[-lookback:]) / lookback
    baseline_values = ranges[-(lookback + 40):-lookback]
    baseline = sum(baseline_values) / len(baseline_values)
    if baseline <= 0:
        return empty
    volatility_ratio = recent / baseline

    if volatility_ratio >= 1.6:
        volatility = "HIGH"
    elif volatility_ratio <= 0.65:
        volatility = "LOW"
    else:
        volatility = "NORMAL"

    bullish = fast > slow and plus_di > minus_di
    bearish = fast < slow and minus_di > plus_di
    if adx >= 25 and bullish:
        regime, direction = "TRENDING", "BULLISH"
    elif adx >= 25 and bearish:
        regime, direction = "TRENDING", "BEARISH"
    elif adx < 18:
        regime, direction = "RANGING", "NEUTRAL"
    else:
        regime, direction = "CHOPPY", "NEUTRAL"

    return {
        "regime": regime,
        "direction": direction,
        "volatility": volatility,
        "adx": round(adx, 2),
        "volatility_ratio": round(volatility_ratio, 3),
        "ready": True,
    }
