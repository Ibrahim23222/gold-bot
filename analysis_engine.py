
# GOLD AI ELITE
# XAUUSD Multi-Level Analysis Engine
# Version 2.4

SYMBOL = "XAUUSD"

DEFAULT_SL = 10.0
DEFAULT_TP1 = 10.0
DEFAULT_TP2 = 15.0
DEFAULT_TP3 = 20.0

ATR_MULTIPLIER = 1.5

# Entry Zone Settings
ENTRY_ZONE_ATR_MULTIPLIER = 0.5
MIN_ENTRY_ZONE_WIDTH = 1.0
MAX_ENTRY_ZONE_WIDTH = 3.0


def calculate_ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    ema = sum(values[:period]) / period

    for price in values[period:]:
        ema = price * multiplier + ema * (1 - multiplier)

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

    if avg_gain == 0:
        return 0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_atr(candles, period=14):
    if len(candles) <= period:
        return None

    ranges = []

    for i in range(1, len(candles)):
        high = float(candles[i]["high"])
        low = float(candles[i]["low"])
        previous_close = float(candles[i - 1]["close"])

        true_range = max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close)
        )

        ranges.append(true_range)

    return sum(ranges[-period:]) / period


def calculate_entry_zone(entry, atr):
    width = atr * ENTRY_ZONE_ATR_MULTIPLIER

    width = max(
        MIN_ENTRY_ZONE_WIDTH,
        min(MAX_ENTRY_ZONE_WIDTH, width)
    )

    half_width = width / 2

    zone_low = entry - half_width
    zone_high = entry + half_width

    reference_entry = (zone_low + zone_high) / 2

    return (
        round(zone_low, 2),
        round(zone_high, 2),
        round(reference_entry, 2)
    )


def calculate_risk_levels(entry, atr, direction):
    volatility_distance = atr * ATR_MULTIPLIER

    stop_distance = max(
        DEFAULT_SL,
        volatility_distance
    )

    scale = stop_distance / DEFAULT_SL

    tp1_distance = DEFAULT_TP1 * scale
    tp2_distance = DEFAULT_TP2 * scale
    tp3_distance = DEFAULT_TP3 * scale

    if direction == "BUY":
        stop_loss = entry - stop_distance

        targets = [
            entry + tp1_distance,
            entry + tp2_distance,
            entry + tp3_distance
        ]

    else:
        stop_loss = entry + stop_distance

        targets = [
            entry - tp1_distance,
            entry - tp2_distance,
            entry - tp3_distance
        ]

    return stop_loss, targets, stop_distance


def analyze_gold(candles):

    if len(candles) < 200:
        return {
            "signal": "WAIT",
            "reason": "Need 200 closed candles",
            "candles": len(candles)
        }

    closes = [float(c["close"]) for c in candles]

    ema9 = calculate_ema(closes, 9)
    ema21 = calculate_ema(closes, 21)
    ema50 = calculate_ema(closes, 50)
    ema100 = calculate_ema(closes, 100)
    ema200 = calculate_ema(closes, 200)

    rsi = calculate_rsi(closes)
    atr = calculate_atr(candles)

    entry = closes[-1]
    current = candles[-1]

    if None in (
        ema9, ema21, ema50,
        ema100, ema200, rsi, atr
    ) or atr <= 0:

        return {
            "signal": "WAIT",
            "reason": "Invalid market data"
        }

    bullish_candle = (
        float(current["close"]) > float(current["open"])
    )

    bearish_candle = (
        float(current["close"]) < float(current["open"])
    )

    bullish_trend = (
        ema9 > ema21 > ema50 > ema100 > ema200
        and entry > ema50
    )

    bearish_trend = (
        ema9 < ema21 < ema50 < ema100 < ema200
        and entry < ema50
    )

    if (
        bullish_trend
        and 52 < rsi < 68
        and bullish_candle
    ):
        direction = "BUY"

    elif (
        bearish_trend
        and 32 < rsi < 48
        and bearish_candle
    ):
        direction = "SELL"

    else:
        return {
            "symbol": SYMBOL,
            "signal": "WAIT",
            "reason": "Trend or momentum confirmation missing",
            "rsi": round(rsi, 2),
            "ema50": round(ema50, 2),
            "ema100": round(ema100, 2),
            "ema200": round(ema200, 2),
            "atr": round(atr, 3)
        }

    zone_low, zone_high, reference_entry = calculate_entry_zone(
        entry,
        atr
    )

    stop_loss, targets, risk = calculate_risk_levels(
        reference_entry,
        atr,
        direction
    )

    return {
        "symbol": SYMBOL,
        "signal": direction,
        "entry": reference_entry,
        "entry_zone": [
            zone_low,
            zone_high
        ],
        "stop_loss": round(stop_loss, 2),
        "take_profit": [
            round(tp, 2) for tp in targets
        ],
        "risk": round(risk, 2),
        "rsi": round(rsi, 2),
        "atr": round(atr, 3),
        "ema9": round(ema9, 2),
        "ema21": round(ema21, 2),
        "ema50": round(ema50, 2),
        "ema100": round(ema100, 2),
        "ema200": round(ema200, 2)
    }
