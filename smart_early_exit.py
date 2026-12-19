"""Conservative pre-TP1 smart exit evaluation for live XAUUSD trades."""
from __future__ import annotations

MIN_PROFIT_USD = 2.0
MIN_PULLBACK_USD = 1.5
MIN_ADVERSE_BODY_USD = 0.8
MIN_MOMENTUM_REVERSAL_USD = 1.0
CANDLE_CONFIRMATION_COUNT = 3


def evaluate_smart_early_exit(trade: dict, candles: list, current_price: float) -> dict:
    """Return a fail-closed decision; never exits on a single indicator."""
    direction = trade.get("direction")
    entry = float(trade.get("entry", 0.0))
    targets = trade.get("targets") or []
    best = float(trade.get("early_exit_best_price", entry))
    result = {
        "should_exit": False,
        "best_favorable_price": best,
        "pullback": 0.0,
        "confirmations": [],
        "reason": "insufficient_evidence",
    }
    if direction not in {"BUY", "SELL"} or entry <= 0 or len(targets) < 1:
        result["reason"] = "invalid_trade"
        return result
    try:
        price = float(current_price)
        target1 = float(targets[0])
    except (TypeError, ValueError, OverflowError):
        result["reason"] = "invalid_price"
        return result
    if not (price > 0 and target1 > 0):
        result["reason"] = "invalid_price"
        return result

    best = max(best, price) if direction == "BUY" else min(best, price)
    result["best_favorable_price"] = best

    if trade.get("next_target", 0) != 0 or trade.get("protection_stage", 0) != 0:
        result["reason"] = "not_pre_tp1"
        return result
    tp1_reached = price >= target1 if direction == "BUY" else price <= target1
    if tp1_reached:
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
    if not isinstance(candles, list) or len(candles) < CANDLE_CONFIRMATION_COUNT:
        result["reason"] = "insufficient_candles"
        return result

    recent = candles[-CANDLE_CONFIRMATION_COUNT:]
    try:
        bars = [
            (float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"]))
            for c in recent
        ]
    except (KeyError, TypeError, ValueError, OverflowError):
        result["reason"] = "invalid_candles"
        return result
    if any(high < low for _, high, low, _ in bars):
        result["reason"] = "invalid_candles"
        return result

    opens, highs, lows, closes = zip(*bars)
    if direction == "BUY":
        adverse_sequence = closes[0] > closes[1] > closes[2]
        body = opens[-1] - closes[-1]
        candle_range = max(highs[-1] - lows[-1], 0.0)
        rejection = (
            body >= MIN_ADVERSE_BODY_USD
            and candle_range > 0
            and closes[-1] <= lows[-1] + candle_range * 0.35
        )
        momentum = closes[0] - closes[-1] >= MIN_MOMENTUM_REVERSAL_USD
    else:
        adverse_sequence = closes[0] < closes[1] < closes[2]
        body = closes[-1] - opens[-1]
        candle_range = max(highs[-1] - lows[-1], 0.0)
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
