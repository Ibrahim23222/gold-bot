"""Deterministic, closed-candle SMC/ICT diagnostics for XAUUSD.

All functions are side-effect free. Only completed OHLC candles may be passed.
This module reports confluence; it does not place trades or alter risk levels.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any


def _valid_candles(candles: Any, minimum: int = 5) -> list[dict]:
    if not isinstance(candles, list) or len(candles) < minimum:
        return []
    result = []
    for candle in candles:
        if not isinstance(candle, dict):
            return []
        try:
            raw_values = [candle[k] for k in ("open", "high", "low", "close")]
            if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in raw_values):
                return []
            o, h, l, c = (float(value) for value in raw_values)
        except (KeyError, TypeError, ValueError, OverflowError):
            return []
        if not all(map(_finite, (o, h, l, c))) or l <= 0 or h < max(o, c, l) or l > min(o, c, h):
            return []
        result.append({"open": o, "high": h, "low": l, "close": c})
    return result


def _validate_mtf_timestamps(h1: Any, m15: Any, m5: Any) -> bool:
    """Validate timestamped inputs when supplied; allow legacy OHLC-only callers."""
    datasets = {"H1": h1, "M15": m15, "M5": m5}
    present = [isinstance(data, list) and any(isinstance(c, dict) and "time" in c for c in data)
               for data in datasets.values()]
    if not any(present):
        return True
    if not all(present):
        return False
    durations = {"H1": 60, "M15": 15, "M5": 5}
    latest_close = {}
    try:
        for name, data in datasets.items():
            if not isinstance(data, list) or not data:
                return False
            stamps = []
            for candle in data:
                if not isinstance(candle, dict) or not isinstance(candle.get("time"), str):
                    return False
                stamp = datetime.fromisoformat(candle["time"].replace("Z", "+00:00"))
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    return False
                stamp = stamp.astimezone(timezone.utc)
                if stamp.second or stamp.microsecond or stamp.minute % durations[name]:
                    return False
                stamps.append(stamp)
            if stamps != sorted(stamps) or len(stamps) != len(set(stamps)):
                return False
            expected = timedelta(minutes=durations[name])
            for previous, current in zip(stamps, stamps[1:]):
                delta = current - previous
                if delta < expected:
                    return False
                if delta > expected:
                    # Permit normal Friday market close and holiday-weekend
                    # closures (for example, Good Friday) without accepting
                    # arbitrary multi-hour gaps during active weekdays.
                    weekend_gap = (
                        delta > timedelta(hours=2)
                        and previous.weekday() in (3, 4)
                        and previous.hour >= 18
                        and current.weekday() in (5, 6, 0)
                    )
                    maintenance_gap = False
                    if delta <= timedelta(hours=2):
                        cursor = previous.replace(minute=0, second=0, microsecond=0)
                        while cursor <= current:
                            if cursor.hour in (21, 22):
                                maintenance_gap = True
                                break
                            cursor += timedelta(hours=1)
                    if not (weekend_gap or maintenance_gap):
                        return False
            latest_close[name] = stamps[-1].timestamp() + durations[name] * 60
        return (
            latest_close["H1"] <= latest_close["M15"] <= latest_close["M5"]
            and latest_close["M15"] - latest_close["H1"] <= 60 * 60
            and latest_close["M5"] - latest_close["M15"] <= 15 * 60
        )
    except (TypeError, ValueError, OverflowError):
        return False


def _finite(value: float) -> bool:
    return value == value and abs(value) != float("inf")


def _pivots(candles: list[dict], span: int = 2) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    highs, lows = [], []
    for i in range(span, len(candles) - span):
        window = candles[i-span:i+span+1]
        high, low = candles[i]["high"], candles[i]["low"]
        if high == max(x["high"] for x in window) and sum(x["high"] == high for x in window) == 1:
            highs.append((i, high))
        if low == min(x["low"] for x in window) and sum(x["low"] == low for x in window) == 1:
            lows.append((i, low))
    return highs, lows


def detect_market_structure(raw: Any, span: int = 2) -> dict:
    empty = {"bias": "NEUTRAL", "bos": None, "choch": None, "swing_high": None, "swing_low": None}
    if type(span) is not int or span < 1:
        return empty
    candles = _valid_candles(raw, minimum=2 * span + 4)
    if not candles:
        return empty
    highs, lows = _pivots(candles, span)
    if not highs or not lows:
        return empty
    last = candles[-1]
    prior_high = next((p for p in reversed(highs) if p[0] < len(candles) - 1), None)
    prior_low = next((p for p in reversed(lows) if p[0] < len(candles) - 1), None)
    if not prior_high or not prior_low:
        return empty
    prior_bias = "NEUTRAL"
    high_trend = "UNKNOWN"
    low_trend = "UNKNOWN"
    if len(highs) >= 2 and len(lows) >= 2:
        high_trend = (
            "HIGHER" if highs[-1][1] > highs[-2][1]
            else "LOWER" if highs[-1][1] < highs[-2][1]
            else "EQUAL"
        )
        low_trend = (
            "HIGHER" if lows[-1][1] > lows[-2][1]
            else "LOWER" if lows[-1][1] < lows[-2][1]
            else "EQUAL"
        )
        if high_trend == "HIGHER" and low_trend == "HIGHER":
            prior_bias = "BULLISH"
        elif high_trend == "LOWER" and low_trend == "LOWER":
            prior_bias = "BEARISH"

    bullish_break = last["close"] > prior_high[1]
    bearish_break = last["close"] < prior_low[1]
    bias = "BULLISH" if bullish_break else "BEARISH" if bearish_break else prior_bias
    event = None
    if bullish_break:
        event = "CHoCH" if prior_bias == "BEARISH" else "BOS"
    elif bearish_break:
        event = "CHoCH" if prior_bias == "BULLISH" else "BOS"
    return {
        "bias": bias,
        "prior_bias": prior_bias,
        "high_trend": high_trend,
        "low_trend": low_trend,
        "bullish_break": bullish_break,
        "bearish_break": bearish_break,
        "high_pivot_count": len(highs),
        "low_pivot_count": len(lows),
        "bos": bias if event == "BOS" else None,
        "choch": bias if event == "CHoCH" else None,
        "swing_high": prior_high[1],
        "swing_low": prior_low[1],
    }


def detect_liquidity_sweep(raw: Any, span: int = 2) -> dict:
    result = {"bullish": False, "bearish": False, "level": None}
    if type(span) is not int or span < 1:
        return result
    candles = _valid_candles(raw, minimum=2 * span + 4)
    if not candles:
        return result
    highs, lows = _pivots(candles[:-1], span)
    last = candles[-1]
    if highs:
        level = highs[-1][1]
        if last["high"] > level and last["close"] < level:
            return {"bullish": False, "bearish": True, "level": level}
    if lows:
        level = lows[-1][1]
        if last["low"] < level and last["close"] > level:
            return {"bullish": True, "bearish": False, "level": level}
    return result


def detect_fvg(raw: Any) -> dict:
    candles = _valid_candles(raw, minimum=3)
    result = {"bullish": None, "bearish": None}
    if not candles:
        return result
    a, _, c = candles[-3:]
    if c["low"] > a["high"]:
        result["bullish"] = [a["high"], c["low"]]
    if c["high"] < a["low"]:
        result["bearish"] = [c["high"], a["low"]]
    return result




def detect_fvg_retest(raw: Any, lookback: int = 60) -> dict:
    """Return the latest FVG only when a later closed candle retests and rejects it."""
    candles = _valid_candles(raw, minimum=5)
    result = {"bullish": None, "bearish": None}
    if not candles or type(lookback) is not int or lookback < 5:
        return result
    data = candles[-lookback:]
    for index in range(len(data) - 1, 2, -1):
        a, c = data[index - 3], data[index - 1]
        retest = data[-1]
        if c["low"] > a["high"]:
            lower, upper = a["high"], c["low"]
            later = data[index:]
            invalidated = any(x["close"] < lower for x in later[:-1])
            if (not invalidated and retest["low"] <= upper
                    and retest["close"] > upper
                    and retest["close"] > retest["open"]):
                result["bullish"] = [lower, upper]
                break
        if c["high"] < a["low"]:
            lower, upper = c["high"], a["low"]
            later = data[index:]
            invalidated = any(x["close"] > upper for x in later[:-1])
            if (not invalidated and retest["high"] >= lower
                    and retest["close"] < lower
                    and retest["close"] < retest["open"]):
                result["bearish"] = [lower, upper]
                break
    return result


def _zone_retested(candle: dict, zone: Any, direction: str) -> bool:
    if not isinstance(zone, list) or len(zone) != 2:
        return False
    try:
        lower, upper = sorted((float(zone[0]), float(zone[1])))
    except (TypeError, ValueError, OverflowError):
        return False
    if not _finite(lower) or not _finite(upper):
        return False
    if direction == "BULLISH":
        return (candle["low"] <= upper and candle["close"] > upper
                and candle["close"] > candle["open"])
    if direction == "BEARISH":
        return (candle["high"] >= lower and candle["close"] < lower
                and candle["close"] < candle["open"])
    return False


def detect_ifvg(raw: Any, lookback: int = 50) -> dict:
    """Detect an inverted FVG only after a close-through and a later rejection retest.

    A bullish IFVG is a former bearish gap reclaimed by a close above its upper
    boundary, then retested and held from above. A bearish IFVG is the mirror.
    Only completed candles are accepted; the final candle is the retest candle.
    """
    candles = _valid_candles(raw, minimum=5)
    result = {"bullish": None, "bearish": None}
    if not candles or type(lookback) is not int or lookback < 5:
        return result
    data = candles[-lookback:]
    # Three-candle FVG formation, later close-through, then current retest.
    for i in range(len(data) - 1, 1, -1):
        a, c = data[i - 2], data[i]
        if c["high"] < a["low"]:  # bearish FVG: [upper, lower]
            lower, upper = a["low"], c["high"]
            broken = next((j for j in range(i + 1, len(data) - 1)
                           if data[j]["close"] > lower), None)
            if broken is not None:
                retest = data[-1]
                invalidated = any(x["close"] < lower for x in data[broken + 1:-1])
                if (not invalidated and retest["low"] <= lower
                        and retest["close"] > lower and retest["close"] > retest["open"]):
                    result["bullish"] = [upper, lower]
                    break
        if c["low"] > a["high"]:  # bullish FVG
            lower, upper = a["high"], c["low"]
            broken = next((j for j in range(i + 1, len(data) - 1)
                           if data[j]["close"] < lower), None)
            if broken is not None:
                retest = data[-1]
                invalidated = any(x["close"] > lower for x in data[broken + 1:-1])
                if (not invalidated and retest["high"] >= lower
                        and retest["close"] < lower and retest["close"] < retest["open"]):
                    result["bearish"] = [lower, upper]
                    break
    return result

def detect_order_block(raw: Any, lookback: int = 30) -> dict:
    """Find the latest valid OB preceding displacement; retain it until invalidated."""
    candles = _valid_candles(raw, minimum=5)
    result = {"bullish": None, "bearish": None}
    if not candles or type(lookback) is not int or lookback < 3:
        return result
    window = candles[-lookback:]
    for index in range(len(window) - 1, 0, -1):
        displacement_candle = window[index]
        baseline = window[max(0, index - 14):index]
        ranges = [item["high"] - item["low"] for item in baseline]
        average_range = sum(ranges) / len(ranges) if ranges else 0.0
        if average_range <= 0:
            continue
        body = displacement_candle["close"] - displacement_candle["open"]
        if body >= average_range * 1.5:
            ob_index = next(
                (j for j in range(index - 1, -1, -1)
                 if window[j]["close"] < window[j]["open"]),
                None,
            )
            if ob_index is None:
                continue
            low, high = window[ob_index]["low"], window[ob_index]["high"]
            if any(item["close"] < low for item in window[ob_index + 1:]):
                continue
            result["bullish"] = [low, high]
            break
        if body <= -average_range * 1.5:
            ob_index = next(
                (j for j in range(index - 1, -1, -1)
                 if window[j]["close"] > window[j]["open"]),
                None,
            )
            if ob_index is None:
                continue
            low, high = window[ob_index]["low"], window[ob_index]["high"]
            if any(item["close"] > high for item in window[ob_index + 1:]):
                continue
            result["bearish"] = [low, high]
            break
    return result



def detect_order_block_retest(raw: Any, lookback: int = 30) -> dict:
    """Return an OB only when a later closed candle retests after displacement."""
    candles = _valid_candles(raw, minimum=6)
    result = {"bullish": None, "bearish": None}
    if not candles or type(lookback) is not int or lookback < 6:
        return result
    window = candles[-lookback:]
    # Reserve the final candle exclusively for the retest.
    for index in range(len(window) - 2, 0, -1):
        displacement = window[index]
        baseline = window[max(0, index - 14):index]
        ranges = [item["high"] - item["low"] for item in baseline]
        average_range = sum(ranges) / len(ranges) if ranges else 0.0
        if average_range <= 0:
            continue
        body = displacement["close"] - displacement["open"]
        if body >= average_range * 1.5:
            ob_index = next((j for j in range(index - 1, -1, -1)
                             if window[j]["close"] < window[j]["open"]), None)
            if ob_index is None:
                continue
            low, high = window[ob_index]["low"], window[ob_index]["high"]
            if any(item["close"] < low for item in window[ob_index + 1:-1]):
                continue
            if _zone_retested(window[-1], [low, high], "BULLISH"):
                result["bullish"] = [low, high]
                break
        elif body <= -average_range * 1.5:
            ob_index = next((j for j in range(index - 1, -1, -1)
                             if window[j]["close"] > window[j]["open"]), None)
            if ob_index is None:
                continue
            low, high = window[ob_index]["low"], window[ob_index]["high"]
            if any(item["close"] > high for item in window[ob_index + 1:-1]):
                continue
            if _zone_retested(window[-1], [low, high], "BEARISH"):
                result["bearish"] = [low, high]
                break
    return result

def detect_breaker_block(raw: Any, lookback: int = 50) -> dict:
    """Find a prior opposite OB invalidated by a close, then retested and rejected."""
    candles = _valid_candles(raw, minimum=8)
    result = {"bullish": None, "bearish": None}
    if not candles or type(lookback) is not int or lookback < 5:
        return result
    data = candles[-lookback:]
    # A bullish breaker is a failed bearish OB reclaimed by a close, then retested.
    for i in range(len(data) - 3, 1, -1):
        ob = data[i]
        # A bullish breaker is a failed bearish order block.
        if ob["close"] >= ob["open"]:
            continue
        low, high = ob["low"], ob["high"]
        broken = next((j for j in range(i + 1, len(data) - 1) if data[j]["close"] > high), None)
        if broken is not None:
            retest = data[-1]
            invalidated = any(x["close"] < low for x in data[broken + 1:-1])
            if (not invalidated and retest["low"] <= high
                    and retest["close"] > high and retest["close"] > retest["open"]):
                result["bullish"] = [low, high]
                break
    # A bearish breaker is a failed bullish OB lost by a close, then retested.
    for i in range(len(data) - 3, 1, -1):
        ob = data[i]
        # A bearish breaker is a failed bullish order block.
        if ob["close"] <= ob["open"]:
            continue
        low, high = ob["low"], ob["high"]
        broken = next((j for j in range(i + 1, len(data) - 1) if data[j]["close"] < low), None)
        if broken is not None:
            retest = data[-1]
            invalidated = any(x["close"] > high for x in data[broken + 1:-1])
            if (not invalidated and retest["high"] >= low
                    and retest["close"] < low and retest["close"] < retest["open"]):
                result["bearish"] = [low, high]
                break
    return result



def detect_supply_demand(raw: Any, lookback: int = 60) -> dict:
    """Detect a compact three-candle base, strong displacement, and confirmed retest.

    A demand zone is a base followed by bullish displacement and later bullish
    rejection from above its high. Supply is the mirrored bearish setup.
    Invalidated zones and unretested bases are not returned.
    """
    candles = _valid_candles(raw, minimum=15)
    result = {"demand": None, "supply": None}
    if not candles or type(lookback) is not int or lookback < 15:
        return result
    data = candles[-lookback:]
    # The last candle is reserved for the retest; displacement must precede it.
    for index in range(len(data) - 2, 12, -1):
        base_start = index - 3
        base = data[base_start:index]
        baseline = data[max(0, base_start - 10):base_start]
        if len(base) != 3 or len(baseline) < 5:
            continue
        average_range = sum(x["high"] - x["low"] for x in baseline) / len(baseline)
        if average_range <= 0:
            continue
        base_high = max(x["high"] for x in base)
        base_low = min(x["low"] for x in base)
        base_body = sum(abs(x["close"] - x["open"]) for x in base) / len(base)
        if base_high - base_low > average_range * 2.0 or base_body > average_range * 0.6:
            continue
        displacement = data[index]
        body = displacement["close"] - displacement["open"]
        retest = data[-1]
        later = data[index + 1:-1]
        if body >= average_range * 1.5:
            invalidated = any(x["close"] < base_low for x in later)
            if (not invalidated and retest["low"] <= base_high
                    and retest["close"] > base_high
                    and retest["close"] > retest["open"]):
                result["demand"] = [base_low, base_high]
                break
        elif body <= -average_range * 1.5:
            invalidated = any(x["close"] > base_high for x in later)
            if (not invalidated and retest["high"] >= base_low
                    and retest["close"] < base_low
                    and retest["close"] < retest["open"]):
                result["supply"] = [base_low, base_high]
                break
    return result


def premium_discount(raw: Any, lookback: int = 50) -> dict:
    candles = _valid_candles(raw, minimum=5)
    if not candles or type(lookback) is not int or lookback < 2:
        return {"range_high": None, "range_low": None, "equilibrium": None, "zone": "UNKNOWN"}
    window = candles[-lookback:]
    high = max(x["high"] for x in window)
    low = min(x["low"] for x in window)
    mid = (high + low) / 2
    close = window[-1]["close"]
    return {
        "range_high": high, "range_low": low, "equilibrium": mid,
        "zone": "DISCOUNT" if close < mid else "PREMIUM" if close > mid else "EQUILIBRIUM",
    }


def analyze_smc_ict(h1: Any, m15: Any, m5: Any) -> dict:
    """Return multi-timeframe confluence. Missing/invalid TFs fail closed."""
    if not _validate_mtf_timestamps(h1, m15, m5):
        return {"ready": False, "bias": "NEUTRAL", "confirmations": [], "reason": "Invalid or misaligned H1/M15/M5 timestamps"}
    h1_data = _valid_candles(h1, minimum=20)
    m15_data = _valid_candles(m15, minimum=10)
    m5_data = _valid_candles(m5, minimum=10)
    if not (h1_data and m15_data and m5_data):
        return {"ready": False, "bias": "NEUTRAL", "confirmations": [], "reason": "Insufficient closed H1/M15/M5 candles"}
    h1_structure = detect_market_structure(h1_data)
    m15_sweep = detect_liquidity_sweep(m15_data)
    m15_fvg = detect_fvg(m15_data)
    m15_fvg_retest = detect_fvg_retest(m15_data)
    m15_ifvg = detect_ifvg(m15_data)
    m15_ob = detect_order_block(m15_data)
    m15_ob_retest = detect_order_block_retest(m15_data)
    m15_breaker = detect_breaker_block(m15_data)
    m15_supply_demand = detect_supply_demand(m15_data)
    m15_pd = premium_discount(m15_data)
    m5_structure = detect_market_structure(m5_data)
    bullish = []
    bearish = []
    if m15_sweep["bullish"]: bullish.append("LIQUIDITY_SWEEP")
    if m15_sweep["bearish"]: bearish.append("LIQUIDITY_SWEEP")
    if m15_fvg_retest["bullish"]: bullish.append("FVG_RETEST")
    if m15_fvg_retest["bearish"]: bearish.append("FVG_RETEST")
    if m15_ifvg["bullish"]: bullish.append("IFVG")
    if m15_ifvg["bearish"]: bearish.append("IFVG")
    if m15_ob_retest["bullish"]: bullish.append("ORDER_BLOCK_RETEST")
    if m15_ob_retest["bearish"]: bearish.append("ORDER_BLOCK_RETEST")
    if m15_breaker["bullish"]: bullish.append("BREAKER_BLOCK")
    if m15_breaker["bearish"]: bearish.append("BREAKER_BLOCK")
    if m15_supply_demand["demand"]: bullish.append("DEMAND_RETEST")
    if m15_supply_demand["supply"]: bearish.append("SUPPLY_RETEST")
    if m15_pd["zone"] == "DISCOUNT": bullish.append("DISCOUNT")
    if m15_pd["zone"] == "PREMIUM": bearish.append("PREMIUM")
    if m5_structure["bias"] == "BULLISH": bullish.append("M5_STRUCTURE")
    if m5_structure["bias"] == "BEARISH": bearish.append("M5_STRUCTURE")
    bias = h1_structure["bias"]
    aligned_context = bullish if bias == "BULLISH" else bearish if bias == "BEARISH" else []
    m15_trigger_names = {"LIQUIDITY_SWEEP", "FVG_RETEST", "IFVG", "ORDER_BLOCK_RETEST", "BREAKER_BLOCK", "DEMAND_RETEST", "SUPPLY_RETEST"}
    m15_triggers = [item for item in aligned_context if item in m15_trigger_names]
    location_aligned = (
        (bias == "BULLISH" and m15_pd["zone"] == "DISCOUNT")
        or (bias == "BEARISH" and m15_pd["zone"] == "PREMIUM")
    )
    aligned = list(m15_triggers)
    m5_break_confirmed = (
        bias != "NEUTRAL"
        and (m5_structure.get("bos") == bias or m5_structure.get("choch") == bias)
    )
    if m5_break_confirmed:
        aligned.append("M5_CHOCH" if m5_structure.get("choch") == bias else "M5_BOS")
    if location_aligned:
        aligned.append(m15_pd["zone"])
    return {
        "ready": True, "bias": bias,
        "bullish_confirmations": bullish, "bearish_confirmations": bearish,
        "m15_trigger_confirmations": m15_triggers,
        "location_aligned": location_aligned,
        "confirmations": aligned,
        # Premium/discount remains a quality/confluence label, not a hard
        # veto. H1 direction, a same-side M15 trigger, aligned M5 structure,
        # and a fresh same-side M5 BOS/CHoCH remain mandatory.
        "confirmed": (
            bias != "NEUTRAL"
            and bool(m15_triggers)
            and m5_structure["bias"] == bias
            and m5_break_confirmed
        ),
        "confirmation_policy": "H1_BIAS+M15_TRIGGER+M5_STRUCTURE+M5_BOS_CHOCH",
        "location_role": "CONFLUENCE_ONLY",
        "h1_structure": h1_structure, "m15_liquidity_sweep": m15_sweep,
        "m15_fvg": m15_fvg, "m15_fvg_retest": m15_fvg_retest,
        "m15_ifvg": m15_ifvg, "m15_order_block": m15_ob,
        "m15_order_block_retest": m15_ob_retest,
        "m15_breaker_block": m15_breaker, "m15_supply_demand": m15_supply_demand,
        "m15_premium_discount": m15_pd,
        "m5_structure": m5_structure,
    }
