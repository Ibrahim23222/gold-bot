# GOLD AI ELITE
# XAUUSD Analysis Engine - Experimental Version

SYMBOL = "XAUUSD"


def calculate_ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    ema = sum(values[:period]) / period

    for price in values[period:]:
        ema = (price * multiplier) + (ema * (1 - multiplier))

    return ema


def calculate_rsi(values, period=14):
    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_atr(candles, period=14):
    if len(candles) <= period:
        return None

    ranges = []

    for i in range(1, len(candles)):
        high = candles[i]["high"]
        low = candles[i]["low"]
        previous_close = candles[i - 1]["close"]

        true_range = max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close)
        )

        ranges.append(true_range)

    return sum(ranges[-period:]) / period


def analyze_gold(candles):
    if len(candles) < 50:
        return {"signal": "WAIT", "reason": "Not enough data"}

    closes = [c["close"] for c in candles]

    ema_fast = calculate_ema(closes, 9)
    ema_slow = calculate_ema(closes, 21)
    rsi = calculate_rsi(closes)
    atr = calculate_atr(candles)

    entry = closes[-1]

    if None in (ema_fast, ema_slow, rsi, atr) or atr <= 0:
        return {"signal": "WAIT", "reason": "Invalid data"}

    if ema_fast > ema_slow and entry > ema_fast and 50 < rsi < 70:
        direction = "BUY"
        stop_loss = entry - (atr * 1.5)

    elif ema_fast < ema_slow and entry < ema_fast and 30 < rsi < 50:
        direction = "SELL"
        stop_loss = entry + (atr * 1.5)

    else:
        return {
            "signal": "WAIT",
            "reason": "No clear trading opportunity"
        }

    risk = abs(entry - stop_loss)

    if direction == "BUY":
        targets = [
            entry + risk,
            entry + (risk * 2),
            entry + (risk * 3)
        ]
    else:
        targets = [
            entry - risk,
            entry - (risk * 2),
            entry - (risk * 3)
        ]

    return {
        "symbol": SYMBOL,
        "signal": direction,
        "entry": round(entry, 2),
        "stop_loss": round(stop_loss, 2),
        "take_profit": [round(tp, 2) for tp in targets],
        "rsi": round(rsi, 2),
        "ema_fast": round(ema_fast, 2),
        "ema_slow": round(ema_slow, 2)
    }
