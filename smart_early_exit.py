"""Conservative pre-TP1 smart exit evaluation for live XAUUSD trades."""
from __future__ import annotations

import math

MIN_PROFIT_USD = 2.0
MIN_PULLBACK_USD = 1.5
MIN_ADVERSE_BODY_USD = 0.8
MIN_MOMENTUM_REVERSAL_USD = 1.0
CANDLE_CONFIRMATION_COUNT = 3

SMART_EARLY_EXIT_MODE = "SHADOW"


def should_execute_smart_early_exit(decision: dict, mode: str = SMART_EARLY_EXIT_MODE) -> bool:
    """Only ACTIVE mode may turn a shadow recommendation into a real close."""
    return (
        mode == "ACTIVE"
        and isinstance(decision, dict)
        and decision.get("should_exit") is True
    )


def _finite_positive(value, field):
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite positive number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be a finite positive number")
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be a finite positive number")
    return number


def _validated_recent_bars(candles):
    if not isinstance(candles, list) or len(candles) < CANDLE_CONFIRMATION_COUNT:
        raise ValueError("insufficient candles")
    bars = []
    for candle in candles[-CANDLE_CONFIRMATION_COUNT:]:
        if not isinstance(candle, dict):
            raise ValueError("invalid candle")
        values = []
        for field in ("open", "high", "low", "close"):
            values.append(_finite_positive(candle.get(field), f"candle {field}"))
        opened, high, low, close = values
        if high < max(opened, close, low) or low > min(opened, close, high):
            raise ValueError("inconsistent OHLC candle")
        bars.append((opened, high, low, close))
    return bars


def evaluate_smart_early_exit(trade: dict, candles: list, current_price: float) -> dict:
    """Return a fail-closed decision; never exits on malformed or incomplete data."""
    result = {
        "should_exit": False,
        "best_favorable_price": 0.0,
        "pullback": 0.0,
        "confirmations": [],
        "reason": "insufficient_evidence",
    }
    if not isinstance(trade, dict):
        result["reason"] = "invalid_trade"
        return result

    direction = trade.get("direction")
    if direction not in {"BUY", "SELL"}:
        result["reason"] = "invalid_trade"
        return result

    try:
        entry = _finite_positive(trade.get("entry"), "entry")
        price = _finite_positive(current_price, "current_price")
        targets = trade.get("targets")
        if not isinstance(targets, (list, tuple)) or not targets:
            raise ValueError("missing target")
        target1 = _finite_positive(targets[0], "tp1")
        best = _finite_positive(trade.get("early_exit_best_price", entry), "best price")
    except ValueError:
        result["reason"] = "invalid_price_or_trade"
        return result

    if direction == "BUY":
        if target1 <= entry or best < entry:
            result["reason"] = "invalid_trade_levels"
            return result
        best = max(best, price)
    else:
        if target1 >= entry or best > entry:
            result["reason"] = "invalid_trade_levels"
            return result
        best = min(best, price)
    result["best_favorable_price"] = best

    if trade.get("next_target", 0) != 0 or trade.get("protection_stage", 0) != 0:
        result["reason"] = "not_pre_tp1"
        return result
    if (direction == "BUY" and price >= target1) or (direction == "SELL" and price <= target1):
        result["reason"] = "tp1_reached"
        return result

    profit = price - entry if direction == "BUY" else entry - price
    pullback = best - price if direction == "BUY" else price - best
    result["pullback"] = max(0.0, pullback)
    if profit < MIN_PROFIT_USD:
        result["reason"] = "profit_below_minimum"
        return result
    if pullback < MIN_PULLBACK_USD:
        result["reason"] = "pullback_below_minimum"
        return result

    try:
        bars = _validated_recent_bars(candles)
    except ValueError:
        result["reason"] = "invalid_or_insufficient_candles"
        return result

    opens, highs, lows, closes = zip(*bars)
    if direction == "BUY":
        adverse_sequence = closes[0] > closes[1] > closes[2]
        body = opens[-1] - closes[-1]
        candle_range = highs[-1] - lows[-1]
        rejection = (
            body >= MIN_ADVERSE_BODY_USD
            and candle_range > 0
            and closes[-1] <= lows[-1] + candle_range * 0.35
        )
        momentum = closes[0] - closes[-1] >= MIN_MOMENTUM_REVERSAL_USD
    else:
        adverse_sequence = closes[0] < closes[1] < closes[2]
        body = closes[-1] - opens[-1]
        candle_range = highs[-1] - lows[-1]
        rejection = (
            body >= MIN_ADVERSE_BODY_USD
            and candle_range > 0
            and closes[-1] >= highs[-1] - candle_range * 0.35
        )
        momentum = closes[-1] - closes[0] >= MIN_MOMENTUM_REVERSAL_USD

    confirmations = []
    if adverse_sequence:
        confirmations.append("adverse_close_sequence")
    if rejection:
        confirmations.append("reversal_candle")
    if momentum:
        confirmations.append("momentum_reversal")
    result["confirmations"] = confirmations
    if len(confirmations) >= 2:
        result["should_exit"] = True
        result["reason"] = "profit_pullback_with_multiple_weakness_signals"
    else:
        result["reason"] = "weakness_confirmation_insufficient"
    return result
