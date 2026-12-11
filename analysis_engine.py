
# GOLD AI ELITE
# XAUUSD Multi-Level Analysis Engine
# Version 2.5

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

# ADX Settings
ADX_PERIOD = 14
ADX_MINIMUM = 20.0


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


def calculate_adx(candles, period=14):
    """
    Wilder ADX calculation.
    Returns ADX, +DI and -DI.
    """

    if len(candles) < (period * 2 + 1):
        return None

    true_ranges = []
    plus_dm_values = []
    minus_dm_values = []

    for i in range(1, len(candles)):
        current_high = float(candles[i]["high"])
        current_low = float(candles[i]["low"])

        previous_high = float(candles[i - 1]["high"])
        previous_low = float(candles[i - 1]["low"])
        previous_close = float(candles[i - 1]["close"])

        up_move = current_high - previous_high
        down_move = previous_low - current_low

        plus_dm = (
            up_move
            if up_move > down_move and up_move > 0
            else 0.0
        )

        minus_dm = (
            down_move
            if down_move > up_move and down_move > 0
            else 0.0
        )

        true_range = max(
            current_high - current_low,
            abs(current_high - previous_close),
            abs(current_low - previous_close)
        )

        true_ranges.append(true_range)
        plus_dm_values.append(plus_dm)
        minus_dm_values.append(minus_dm)

    smoothed_tr = sum(true_ranges[:period])
    smoothed_plus_dm = sum(plus_dm_values[:period])
    smoothed_minus_dm = sum(minus_dm_values[:period])

    dx_values = []

    plus_di = 0.0
    minus_di = 0.0

    for i in range(period - 1, len(true_ranges)):

        if i >= period:
            smoothed_tr = (
                smoothed_tr
                - smoothed_tr / period
                + true_ranges[i]
            )

            smoothed_plus_dm = (
                smoothed_plus_dm
                - smoothed_plus_dm / period
                + plus_dm_values[i]
            )

            smoothed_minus_dm = (
                smoothed_minus_dm
                - smoothed_minus_dm / period
                + minus_dm_values[i]
            )

        if smoothed_tr <= 0:
            continue

        plus_di = (
            100 * smoothed_plus_dm / smoothed_tr
        )

        minus_di = (
            100 * smoothed_minus_dm / smoothed_tr
        )

        di_sum = plus_di + minus_di

        if di_sum <= 0:
            dx = 0.0
        else:
            dx = (
                100
                * abs(plus_di - minus_di)
                / di_sum
            )

        dx_values.append(dx)

    if len(dx_values) < period:
        return None

    adx = sum(dx_values[:period]) / period

    for dx in dx_values[period:]:
        adx = (
            adx * (period - 1) + dx
        ) / period

    return {
        "adx": adx,
        "plus_di": plus_di,
        "minus_di": minus_di
    }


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

    closes = [
        float(c["close"])
        for c in candles
    ]

    ema9 = calculate_ema(closes, 9)
    ema21 = calculate_ema(closes, 21)
    ema50 = calculate_ema(closes, 50)
    ema100 = calculate_ema(closes, 100)
    ema200 = calculate_ema(closes, 200)

    rsi = calculate_rsi(closes)
    atr = calculate_atr(candles)
    adx_data = calculate_adx(candles, ADX_PERIOD)

    entry = closes[-1]
    current = candles[-1]

    if (
        None in (
            ema9, ema21, ema50,
            ema100, ema200, rsi, atr
        )
        or atr <= 0
        or adx_data is None
    ):
        return {
            "symbol": SYMBOL,
            "signal": "WAIT",
            "reason": "Invalid market data or indicators"
        }

    adx = adx_data["adx"]
    plus_di = adx_data["plus_di"]
    minus_di = adx_data["minus_di"]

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

    strong_trend = adx >= ADX_MINIMUM

    bullish_di = plus_di > minus_di
    bearish_di = minus_di > plus_di

    common_data = {
        "symbol": SYMBOL,
        "adx": round(adx, 2),
        "plus_di": round(plus_di, 2),
        "minus_di": round(minus_di, 2),
        "rsi": round(rsi, 2),
        "atr": round(atr, 3),
        "ema9": round(ema9, 2),
        "ema21": round(ema21, 2),
        "ema50": round(ema50, 2),
        "ema100": round(ema100, 2),
        "ema200": round(ema200, 2)
    }

    if (
        bullish_trend
        and strong_trend
        and bullish_di
        and 52 < rsi < 68
        and bullish_candle
    ):
        direction = "BUY"

    elif (
        bearish_trend
        and strong_trend
        and bearish_di
        and 32 < rsi < 48
        and bearish_candle
    ):
        direction = "SELL"

    else:
        return {
            **common_data,
            "signal": "WAIT",
            "reason": "Trend, ADX, DI or momentum confirmation missing"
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
        **common_data,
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
        "risk": round(risk, 2)
    }
