
# GOLD AI ELITE
# XAUUSD Multi-Level Analysis Engine
# Version 2.5

from smc_ict import analyze_smc_ict
from market_regime import analyze_market_regime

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
    """
    Fixed risk levels calculated from the reference entry.
    ATR does not change SL or TP distances.
    """

    stop_distance = DEFAULT_SL

    if direction == "BUY":
        stop_loss = entry - stop_distance

        targets = [
            entry + DEFAULT_TP1,
            entry + DEFAULT_TP2,
            entry + DEFAULT_TP3
        ]

    else:
        stop_loss = entry + stop_distance

        targets = [
            entry - DEFAULT_TP1,
            entry - DEFAULT_TP2,
            entry - DEFAULT_TP3
        ]

    return stop_loss, targets, stop_distance


def calculate_rsi_series(values, period=14):
    """Return RSI values aligned to input indices using the same Wilder seed as calculate_rsi."""
    if len(values) <= period:
        return [None] * len(values)
    gains=[]
    losses=[]
    for i in range(1,len(values)):
        change=float(values[i])-float(values[i-1])
        gains.append(max(change,0.0))
        losses.append(max(-change,0.0))
    avg_gain=sum(gains[:period])/period
    avg_loss=sum(losses[:period])/period
    result=[None] * len(values)

    def _value(gain,loss):
        if loss==0:
            return 100.0
        if gain==0:
            return 0.0
        rs=gain/loss
        return 100.0-(100.0/(1.0+rs))

    result[period]=_value(avg_gain,avg_loss)
    for i in range(period,len(gains)):
        avg_gain=(avg_gain*(period-1)+gains[i])/period
        avg_loss=(avg_loss*(period-1)+losses[i])/period
        result[i+1]=_value(avg_gain,avg_loss)
    return result


def calculate_rsi_divergence(candles, rsi_values, lookback=60, pivot_span=3):
    """Detect confirmed regular/hidden RSI divergence from the two latest pivots.

    This is diagnostic metadata only; it does not independently create or
    suppress a trade signal. Entry behavior remains unchanged pending backtests.
    """
    result={
        "regular_bullish":False,
        "hidden_bullish":False,
        "regular_bearish":False,
        "hidden_bearish":False,
    }
    if (not isinstance(candles,list) or not isinstance(rsi_values,list)
            or len(candles)!=len(rsi_values)
            or type(lookback) is not int or lookback<10
            or type(pivot_span) is not int or pivot_span<1
            or len(candles)<(pivot_span*2+3)):
        return result

    start=max(pivot_span,len(candles)-lookback)
    stop=len(candles)-pivot_span
    lows=[]
    highs=[]
    for i in range(start,stop):
        try:
            low=float(candles[i]["low"])
            high=float(candles[i]["high"])
            rsi=None if rsi_values[i] is None else float(rsi_values[i])
            left_lows=[float(candles[j]["low"]) for j in range(i-pivot_span,i)]
            right_lows=[float(candles[j]["low"]) for j in range(i+1,i+pivot_span+1)]
            left_highs=[float(candles[j]["high"]) for j in range(i-pivot_span,i)]
            right_highs=[float(candles[j]["high"]) for j in range(i+1,i+pivot_span+1)]
        except (KeyError,TypeError,ValueError,OverflowError):
            continue
        if rsi is None or not (0<=rsi<=100):
            continue
        if low<=min(left_lows) and low<min(right_lows):
            lows.append((i,low,rsi))
        if high>=max(left_highs) and high>max(right_highs):
            highs.append((i,high,rsi))

    if len(lows)>=2:
        previous,current=lows[-2],lows[-1]
        result["regular_bullish"]=current[1]<previous[1] and current[2]>previous[2]
        result["hidden_bullish"]=current[1]>previous[1] and current[2]<previous[2]
    if len(highs)>=2:
        previous,current=highs[-2],highs[-1]
        result["regular_bearish"]=current[1]>previous[1] and current[2]<previous[2]
        result["hidden_bearish"]=current[1]<previous[1] and current[2]>previous[2]
    return result


def analyze_gold(
    candles, mtf_candles=None, smc_ict_data=None, *,
    adx_minimum=ADX_MINIMUM,
    rsi_buy_range=(52, 68),
    rsi_sell_range=(32, 48),
    ema_alignment_mode="STRICT",
):

    if len(candles) < 200:
        return {
            "signal": "WAIT",
            "reason": "Need 200 closed candles",
            "candles": len(candles),
            "diagnostics": {
                "entry_timeframe": "M5",
                "required_closed_candles": 200,
                "received_closed_candles": len(candles),
                "indicators_calculated": False,
                "blocked_at": "M5_HISTORY_WARMUP",
            },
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
    rsi_series = calculate_rsi_series(closes)
    rsi_divergence = calculate_rsi_divergence(candles,rsi_series)
    atr = calculate_atr(candles)
    adx_data = calculate_adx(candles, ADX_PERIOD)

    # Prefer the independent, provider-built closed M15 candles for regime
    # context; fall back to the primary M5 candles when M15 is unavailable.
    regime_candles = (
        mtf_candles.get("M15")
        if isinstance(mtf_candles, dict) and isinstance(mtf_candles.get("M15"), list)
        else candles
    )
    regime_closes = [float(candle["close"]) for candle in regime_candles]
    regime_adx = calculate_adx(regime_candles, ADX_PERIOD)
    market_regime = analyze_market_regime(
        regime_candles,
        regime_adx,
        calculate_ema(regime_closes, 9),
        calculate_ema(regime_closes, 21),
    )
    market_regime["timeframe"] = "M15" if regime_candles is not candles else "M5"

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
            "reason": "Invalid market data or indicators",
            "diagnostics": {
                "entry_timeframe": "M5",
                "m5_closed_candles": len(candles),
                "indicators_available": {
                    "ema9": ema9 is not None,
                    "ema21": ema21 is not None,
                    "ema50": ema50 is not None,
                    "ema100": ema100 is not None,
                    "ema200": ema200 is not None,
                    "rsi": rsi is not None,
                    "atr": atr is not None and atr > 0,
                    "adx": adx_data is not None,
                },
                "blocked_at": "INDICATOR_VALIDATION",
            },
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

    if ema_alignment_mode == "STRICT":
        bullish_trend = (
            ema9 > ema21 > ema50 > ema100 > ema200
            and entry > ema50
        )
        bearish_trend = (
            ema9 < ema21 < ema50 < ema100 < ema200
            and entry < ema50
        )
    elif ema_alignment_mode == "FAST_WITH_200":
        # Research-only alternative: fast EMAs must agree while price stays
        # on the correct side of both EMA50 and EMA200. Default stays STRICT.
        bullish_trend = (
            ema9 > ema21 > ema50
            and entry > ema50
            and entry > ema200
        )
        bearish_trend = (
            ema9 < ema21 < ema50
            and entry < ema50
            and entry < ema200
        )
    else:
        raise ValueError("ema_alignment_mode must be STRICT or FAST_WITH_200")

    strong_trend = adx >= float(adx_minimum)
    buy_rsi_low, buy_rsi_high = map(float, rsi_buy_range)
    sell_rsi_low, sell_rsi_high = map(float, rsi_sell_range)

    bullish_di = plus_di > minus_di
    bearish_di = minus_di > plus_di

    if smc_ict_data is None:
        smc_ict_data = analyze_smc_ict(
            mtf_candles.get("H1") if isinstance(mtf_candles, dict) else None,
            mtf_candles.get("M15") if isinstance(mtf_candles, dict) else None,
            mtf_candles.get("M5") if isinstance(mtf_candles, dict) else None,
        )

    bullish_setup = (
        bullish_trend and strong_trend and bullish_di
        and buy_rsi_low < rsi < buy_rsi_high and bullish_candle
    )
    bearish_setup = (
        bearish_trend and strong_trend and bearish_di
        and sell_rsi_low < rsi < sell_rsi_high and bearish_candle
    )
    base_setup = "BUY" if bullish_setup else "SELL" if bearish_setup else None

    entry_diagnostics = {
        "entry_timeframe": "M5",
        "ema_alignment_mode": ema_alignment_mode,
        "m5_closed_candles": len(candles),
        "mtf_closed_candles": {
            name: len(mtf_candles.get(name, []))
            for name in ("H1", "M15", "M5")
        } if isinstance(mtf_candles, dict) else {"H1": 0, "M15": 0, "M5": 0},
        "indicators_available": {
            "ema9": ema9 is not None,
            "ema21": ema21 is not None,
            "ema50": ema50 is not None,
            "ema100": ema100 is not None,
            "ema200": ema200 is not None,
            "rsi": rsi is not None,
            "atr": atr is not None and atr > 0,
            "adx": adx_data is not None,
        },
        "indicator_values": {
            "adx": round(adx, 2),
            "plus_di": round(plus_di, 2),
            "minus_di": round(minus_di, 2),
            "rsi": round(rsi, 2),
        },
        "entry_gates": {
            "BUY": {
                "ema_alignment": (
                    ema9 > ema21 > ema50 > ema100 > ema200
                    if ema_alignment_mode == "STRICT"
                    else ema9 > ema21 > ema50 and entry > ema50 and entry > ema200
                ),
                "price_above_ema50": entry > ema50,
                "adx_at_least_minimum": adx >= float(adx_minimum),
                "plus_di_above_minus_di": plus_di > minus_di,
                "rsi_in_range": buy_rsi_low < rsi < buy_rsi_high,
                "m5_candle_bullish": bullish_candle,
                "base_setup": bullish_setup,
            },
            "SELL": {
                "ema_alignment": (
                    ema9 < ema21 < ema50 < ema100 < ema200
                    if ema_alignment_mode == "STRICT"
                    else ema9 < ema21 < ema50 and entry < ema50 and entry < ema200
                ),
                "price_below_ema50": entry < ema50,
                "adx_at_least_minimum": adx >= float(adx_minimum),
                "minus_di_above_plus_di": minus_di > plus_di,
                "rsi_in_range": sell_rsi_low < rsi < sell_rsi_high,
                "m5_candle_bearish": bearish_candle,
                "base_setup": bearish_setup,
            },
        },
        "smc_ict_gate": {
            "ready": smc_ict_data.get("ready"),
            "reason": smc_ict_data.get("reason"),
            "bias": smc_ict_data.get("bias"),
            "confirmed": smc_ict_data.get("confirmed") is True,
            "bias_aligned_buy": smc_ict_data.get("bias") == "BULLISH",
            "bias_aligned_sell": smc_ict_data.get("bias") == "BEARISH",
            "m15_trigger_count": len(smc_ict_data.get("m15_trigger_confirmations", []))
                if isinstance(smc_ict_data.get("m15_trigger_confirmations"), list) else 0,
            "location_aligned": smc_ict_data.get("location_aligned"),
            "m5_structure_bias": (smc_ict_data.get("m5_structure") or {}).get("bias")
                if isinstance(smc_ict_data.get("m5_structure"), dict) else None,
            "m5_bos": (smc_ict_data.get("m5_structure") or {}).get("bos")
                if isinstance(smc_ict_data.get("m5_structure"), dict) else None,
            "m5_choch": (smc_ict_data.get("m5_structure") or {}).get("choch")
                if isinstance(smc_ict_data.get("m5_structure"), dict) else None,
        },
    }

    smc_gate = entry_diagnostics["smc_ict_gate"]
    smc_bias = smc_gate.get("bias")
    smc_gate["confirmation_checks"] = {
        "ready": smc_gate.get("ready") is True,
        "h1_bias_bullish": smc_bias == "BULLISH",
        "h1_bias_bearish": smc_bias == "BEARISH",
        "m15_trigger_present": smc_gate.get("m15_trigger_count", 0) > 0,
        "m5_structure_bullish": smc_gate.get("m5_structure_bias") == "BULLISH",
        "m5_structure_bearish": smc_gate.get("m5_structure_bias") == "BEARISH",
        "m5_break_bullish": (
            smc_gate.get("m5_bos") == "BULLISH"
            or smc_gate.get("m5_choch") == "BULLISH"
        ),
        "m5_break_bearish": (
            smc_gate.get("m5_bos") == "BEARISH"
            or smc_gate.get("m5_choch") == "BEARISH"
        ),
    }
    entry_diagnostics["gate_failures"] = {}
    for side, h1_bias in (("BUY", "BULLISH"), ("SELL", "BEARISH")):
        failed = [
            name for name, passed in entry_diagnostics["entry_gates"][side].items()
            if name != "base_setup" and passed is False
        ]
        checks = smc_gate["confirmation_checks"]
        required_smc = (
            ("ready", "ready"),
            ("h1_bias_" + side.lower(), "h1_bias_" + side.lower()),
            ("m15_trigger_present", "m15_trigger_present"),
            ("m5_structure_" + side.lower(), "m5_structure_" + side.lower()),
            ("m5_break_" + side.lower(), "m5_break_" + side.lower()),
        )
        failed.extend(
            "smc_" + label for check, label in required_smc
            if checks.get(check) is not True
        )
        entry_diagnostics["gate_failures"][side] = failed

    common_data = {
        "diagnostics": entry_diagnostics,
        "base_setup": base_setup,
        "smc_ict": smc_ict_data,
        "market_regime": market_regime,
        "symbol": SYMBOL,
        "adx": round(adx, 2),
        "plus_di": round(plus_di, 2),
        "minus_di": round(minus_di, 2),
        "rsi": round(rsi, 2),
        "rsi_divergence": rsi_divergence,
        "atr": round(atr, 3),
        "ema9": round(ema9, 2),
        "ema21": round(ema21, 2),
        "ema50": round(ema50, 2),
        "ema100": round(ema100, 2),
        "ema200": round(ema200, 2)
    }

    if (
        bullish_setup
        and smc_ict_data.get("confirmed") is True
        and smc_ict_data.get("bias") == "BULLISH"
    ):
        direction = "BUY"

    elif (
        bearish_setup
        and smc_ict_data.get("confirmed") is True
        and smc_ict_data.get("bias") == "BEARISH"
    ):
        direction = "SELL"

    else:
        return {
            **common_data,
            "signal": "WAIT",
            "reason": (
                "SMC/ICT multi-timeframe confirmation missing"
                if base_setup is not None
                else "Trend, ADX, DI or momentum confirmation missing"
            )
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
