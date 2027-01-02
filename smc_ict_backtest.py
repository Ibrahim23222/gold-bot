"""Short-window, no-lookahead SMC/ICT replay using closed OHLC candles.

Candles may optionally include bid_* and ask_* OHLC fields. When present,
entry fills and exits use the correct quote side; legacy OHLC-only datasets
retain their original behavior.
"""
from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from time import perf_counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis_engine import analyze_gold, calculate_entry_zone, calculate_risk_levels, calculate_rsi_series
from smc_ict import analyze_smc_ict
from biquote_timeframes import fetch_backtest_timeframes
from news_calendar_filter import is_in_news_blackout

DURATIONS = {"M1": timedelta(minutes=1), "M5": timedelta(minutes=5),
             "M15": timedelta(minutes=15), "H1": timedelta(hours=1)}
MINIMUMS = {"H1": 20, "M15": 10, "M5": 10}
PRIMARY_M5_WINDOW = 288
SMC_LOOKBACKS = {"H1": 168, "M15": 192, "M5": 288}


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Candle time must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def closed_asof(candles: list[dict], asof: datetime, duration: timedelta) -> list[dict]:
    """Only return bars whose full interval had ended by the decision timestamp."""
    return [bar for bar in candles if _time(bar["time"]) + duration <= asof]


def smc_gate_checks_for_setup(base_setup: str, smc: dict) -> dict:
    """Explain which independent SMC/ICT confirmations block an indicator setup."""
    expected = {"BUY": "BULLISH", "SELL": "BEARISH"}.get(base_setup)
    if expected is None or not isinstance(smc, dict):
        return {}
    structure = smc.get("m5_structure", {})
    if not isinstance(structure, dict):
        structure = {}
    return {
        "h1_bias_aligned": smc.get("bias") == expected,
        "m15_trigger_aligned": bool(smc.get("m15_trigger_confirmations")),
        "m5_structure_aligned": structure.get("bias") == expected,
        "m5_break_aligned": structure.get("bos") == expected or structure.get("choch") == expected,
        "location_aligned": smc.get("location_aligned") is True,
    }


def smc_required_gates_pass_for_setup(base_setup: str, smc: dict) -> bool:
    """Return the active entry policy; location is reported but is not a veto."""
    checks = smc_gate_checks_for_setup(base_setup, smc)
    required = (name for name in checks if name != "location_aligned")
    return bool(checks) and all(checks[name] for name in required)


def smc_gate_drop_passes(base_setup: str, smc: dict) -> dict:
    """Return independent candidates that omit exactly one SMC/ICT gate."""
    checks = smc_gate_checks_for_setup(base_setup, smc)
    return {
        f"without_{omitted_gate}": all(
            passed for gate_name, passed in checks.items()
            if gate_name != omitted_gate
        )
        for omitted_gate in checks
    }


def smc_neutral_h1_fallback_passes(base_setup: str, smc: dict) -> bool:
    """Allow a neutral H1 only when the setup side has full M15/M5/location confirmation.

    Directionally opposing H1 bias is never bypassed. The aligned-H1 path remains
    identical to the baseline; only structurally valid neutral H1 can use this
    lower-timeframe fallback.
    """
    expected = {"BUY": "BULLISH", "SELL": "BEARISH"}.get(base_setup)
    if expected is None or not isinstance(smc, dict) or smc.get("ready") is not True:
        return False

    checks = smc_gate_checks_for_setup(base_setup, smc)
    if smc.get("bias") == expected:
        return all(checks.values()) and smc.get("confirmed") is True
    if smc.get("bias") != "NEUTRAL":
        return False

    h1_structure = smc.get("h1_structure", {})
    if not isinstance(h1_structure, dict):
        return False
    if (
        h1_structure.get("bias") != "NEUTRAL"
        or h1_structure.get("prior_bias") != "NEUTRAL"
        or h1_structure.get("high_trend") in (None, "UNKNOWN")
        or h1_structure.get("low_trend") in (None, "UNKNOWN")
    ):
        return False

    directional_confirmations = smc.get(
        "bullish_confirmations" if expected == "BULLISH" else "bearish_confirmations",
        [],
    )
    m15_trigger_names = {
        "LIQUIDITY_SWEEP", "FVG_RETEST", "IFVG", "ORDER_BLOCK_RETEST",
        "BREAKER_BLOCK", "DEMAND_RETEST", "SUPPLY_RETEST",
    }
    has_directional_m15_trigger = (
        isinstance(directional_confirmations, list)
        and any(item in m15_trigger_names for item in directional_confirmations)
    )
    m5_structure = smc.get("m5_structure", {})
    if not isinstance(m5_structure, dict):
        return False
    m5_structure_aligned = m5_structure.get("bias") == expected
    m5_break_aligned = (
        m5_structure.get("bos") == expected
        or m5_structure.get("choch") == expected
    )
    premium_discount = smc.get("m15_premium_discount", {})
    if not isinstance(premium_discount, dict):
        return False
    expected_zone = "DISCOUNT" if expected == "BULLISH" else "PREMIUM"
    location_aligned = premium_discount.get("zone") == expected_zone

    return (
        has_directional_m15_trigger
        and m5_structure_aligned
        and m5_break_aligned
        and location_aligned
    )


def _touches(bar: dict, level: float) -> bool:
    return float(bar["low"]) <= level <= float(bar["high"])


def _entry_range(bar: dict, side: str) -> tuple[float, float]:
    """BUY entries use Ask; SELL entries use Bid."""
    prefix = "ask" if side == "BUY" else "bid"
    return (
        float(bar.get(f"{prefix}_low", bar["low"])),
        float(bar.get(f"{prefix}_high", bar["high"])),
    )


def decision_in_window(decision_time: datetime, start: datetime | None = None, end: datetime | None = None) -> bool:
    """Return whether a decision timestamp is inside [start, end)."""
    return (start is None or decision_time >= start) and (end is None or decision_time < end)


def closed_bar_end_index(close_times: list[datetime], end: datetime | None) -> int:
    """Index after the last bar fully closed by end; prevents cross-window exits."""
    return len(close_times) if end is None else bisect_right(close_times, end)


def _exit_range(bar: dict, side: str) -> tuple[float, float]:
    """BUY exits use Bid; SELL exits use Ask."""
    prefix = "bid" if side == "BUY" else "ask"
    return (
        float(bar.get(f"{prefix}_low", bar["low"])),
        float(bar.get(f"{prefix}_high", bar["high"])),
    )


def simulate_outcome(signal: dict, future_m5: list[dict], stop_distance: float | None = None) -> dict:
    """Conservative replay; use side-aware quotes when bid/ask OHLC is available."""
    side = signal["signal"]
    entry = float(signal["entry"])
    zone_low, zone_high = map(float, signal["entry_zone"])
    if stop_distance is None:
        stop = float(signal["stop_loss"])
        effective_stop_distance = abs(entry - stop)
    else:
        effective_stop_distance = float(stop_distance)
        if not (effective_stop_distance > 0 and effective_stop_distance < float("inf")):
            raise ValueError("stop_distance must be positive and finite")
        stop = entry - effective_stop_distance if side == "BUY" else entry + effective_stop_distance
    stop_points = round(effective_stop_distance * 10)
    tp1, tp2, tp3 = map(float, signal["take_profit"])

    fill_index = None
    for i, bar in enumerate(future_m5):
        entry_low, entry_high = _entry_range(bar, side)
        if entry_low <= zone_high and entry_high >= zone_low:
            fill_index = i
            break
    if fill_index is None:
        return {"outcome": "NOT_FILLED", "points": 0, "last_bar_index": None}

    # OHLC cannot reveal whether entry and exit levels were touched in order.
    # Treat a stop on the fill candle as a loss and never credit its targets.
    fill_low, fill_high = _exit_range(future_m5[fill_index], side)
    if side == "BUY" and fill_low <= stop:
        return {"outcome": "SL", "points": -stop_points, "last_bar_index": fill_index}
    if side == "SELL" and fill_high >= stop:
        return {"outcome": "SL", "points": -stop_points, "last_bar_index": fill_index}

    highest_target = 0
    targets = [tp1, tp2, tp3]
    for bar_index, bar in enumerate(future_m5[fill_index + 1:], start=fill_index + 1):
        low, high = _exit_range(bar, side)
        if side == "BUY":
            protective = stop if highest_target == 0 else (entry if highest_target == 1 else tp1)
            stop_hit = low <= protective
            next_target = targets[highest_target] if highest_target < 3 else None
            target_hit = next_target is not None and high >= next_target
        elif side == "SELL":
            protective = stop if highest_target == 0 else (entry if highest_target == 1 else tp1)
            stop_hit = high >= protective
            next_target = targets[highest_target] if highest_target < 3 else None
            target_hit = next_target is not None and low <= next_target
        else:
            raise ValueError("Unknown signal direction")

        if stop_hit:
            if highest_target == 0:
                return {"outcome": "SL", "points": -stop_points, "last_bar_index": bar_index}
            return {"outcome": f"TP{highest_target}_PROTECTED", "points": highest_target * 50 + 50, "last_bar_index": bar_index}
        if target_hit:
            highest_target += 1
            if highest_target == 3:
                return {"outcome": "TP3", "points": 200, "last_bar_index": bar_index}

    if highest_target:
        return {"outcome": f"TP{highest_target}_OPEN", "points": 0, "last_bar_index": len(future_m5) - 1}
    return {"outcome": "UNRESOLVED", "points": 0, "last_bar_index": len(future_m5) - 1}



def calculate_trade_risk_metrics(trades: list[dict]) -> dict:
    """Calculate realized-equity drawdown and loss streaks from chronological fills."""
    unresolved = {"NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN"}
    resolved = sorted(
        (trade for trade in trades if trade.get("outcome") not in unresolved),
        key=lambda trade: trade.get("decision_time_utc", ""),
    )
    equity = 0.0
    peak_equity = 0.0
    max_drawdown = 0.0
    current_loss_streak = 0
    max_loss_streak = 0
    current_win_streak = 0
    max_win_streak = 0
    gross_profit = 0.0
    gross_loss = 0.0
    for trade in resolved:
        points = float(trade.get("points", 0))
        equity += points
        peak_equity = max(peak_equity, equity)
        max_drawdown = max(max_drawdown, peak_equity - equity)
        if points > 0:
            gross_profit += points
            current_win_streak += 1
            current_loss_streak = 0
        elif points < 0:
            gross_loss += abs(points)
            current_loss_streak += 1
            current_win_streak = 0
        else:
            current_loss_streak = 0
            current_win_streak = 0
        max_loss_streak = max(max_loss_streak, current_loss_streak)
        max_win_streak = max(max_win_streak, current_win_streak)

    return {
        "resolved_trades": len(resolved),
        "net_points": round(equity, 2),
        "max_drawdown_points": round(max_drawdown, 2),
        "max_consecutive_losses": max_loss_streak,
        "max_consecutive_wins": max_win_streak,
        "gross_profit_points": round(gross_profit, 2),
        "gross_loss_points": round(gross_loss, 2),
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else (None if not gross_profit else "infinite"),
        "drawdown_method": "realized closed-trade equity; initial equity 0; unresolved/open/not-filled outcomes excluded",
        "trade_order": "decision_time_utc",
    }


def build_replay_trade_record(
    decision_time: datetime,
    side: str,
    signal: dict,
    future_m5: list[dict],
    result: dict,
) -> dict | None:
    """Record a filled candidate trade for downstream risk analysis; no engine behavior changes."""
    fill_index = next(
        (
            index for index, bar in enumerate(future_m5)
            if (
                _entry_range(bar, side)[0] <= float(signal["entry_zone"][1])
                and _entry_range(bar, side)[1] >= float(signal["entry_zone"][0])
            )
        ),
        None,
    )
    if fill_index is None:
        return None
    last_index = result.get("last_bar_index")
    exit_bar = (
        future_m5[last_index]
        if isinstance(last_index, int) and 0 <= last_index < len(future_m5)
        else None
    )
    fill_bar = future_m5[fill_index]
    return {
        "decision_time_utc": decision_time.isoformat(),
        "first_entry_zone_touch_candle_open_utc": fill_bar["time"],
        "exit_candle_close_utc": (
            (_time(exit_bar["time"]) + DURATIONS["M5"]).isoformat()
            if exit_bar is not None else None
        ),
        "direction": side,
        "entry_reference": round(float(signal["entry"]), 4),
        "stop_loss": round(float(signal["stop_loss"]), 4),
        "take_profit": [round(float(value), 4) for value in signal["take_profit"]],
        "outcome": result.get("outcome"),
        "points": result.get("points", 0),
        "bars_from_first_zone_touch_to_resolution": (
            last_index - fill_index + 1
            if isinstance(last_index, int) and last_index >= fill_index else None
        ),
    }

def live_confirmed_variant_signal(analysis: dict) -> dict | None:
    """Return only an actual BUY/SELL decision emitted by the live engine.

    Research threshold variants must not synthesize a trade from a WAIT result.
    The separate neutral-H1 fallback portfolio measures that policy independently.
    """
    if not isinstance(analysis, dict) or analysis.get("signal") not in ("BUY", "SELL"):
        return None
    return analysis


def _has_directional_m15_reversal_trigger(smc: dict, side: str) -> bool:
    """Check raw M15 event direction without inheriting the H1 trend label."""
    if not isinstance(smc, dict) or smc.get("ready") is not True:
        return False
    direction = "bullish" if side == "BUY" else "bearish"
    sweep = smc.get("m15_liquidity_sweep", {})
    if isinstance(sweep, dict) and sweep.get(direction) is True:
        return True
    for key in (
        "m15_fvg_retest",
        "m15_ifvg",
        "m15_order_block_retest",
        "m15_breaker_block",
    ):
        value = smc.get(key, {})
        zone = value.get(direction) if isinstance(value, dict) else None
        if isinstance(zone, list) and len(zone) == 2:
            return True
    supply_demand = smc.get("m15_supply_demand", {})
    zone_key = "demand" if side == "BUY" else "supply"
    zone = supply_demand.get(zone_key) if isinstance(supply_demand, dict) else None
    return isinstance(zone, list) and len(zone) == 2


def build_rsi_30_70_reversal_signal(
    candles: list[dict],
    analysis: dict,
    smc: dict,
    *,
    lookback: int = 3,
    oversold: float = 30.0,
    overbought: float = 70.0,
    confirmation_policy: str = "FULL_SMC",
) -> dict | None:
    """Build a research-only RSI exhaustion + closed-M5 price-reversal candidate.

    An extreme RSI must occur in one of the preceding closed M5 candles.
    The current closed M5 candle must then close beyond the prior candle's
    high/low in the reversal direction. FULL_SMC keeps aligned H1 confirmation;
    LOCAL_MTF instead requires a directional M15 trigger and M5 structure break
    while allowing a reversal against the H1 trend.
    """
    if (
        not isinstance(candles, list)
        or len(candles) < max(lookback + 16, 2)
        or not isinstance(analysis, dict)
        or not isinstance(smc, dict)
        or type(lookback) is not int
        or lookback < 1
    ):
        return None

    try:
        closes = [float(candle["close"]) for candle in candles]
        rsi_values = calculate_rsi_series(closes, period=14)
        recent_rsi = [
            float(value)
            for value in rsi_values[-(lookback + 1):-1]
            if value is not None
        ]
        previous = candles[-2]
        current = candles[-1]
        previous_high = float(previous["high"])
        previous_low = float(previous["low"])
        current_open = float(current["open"])
        current_close = float(current["close"])
        atr = float(analysis["atr"])
        if not (atr > 0 and atr < float("inf")):
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None

    oversold_values = [value for value in recent_rsi if 0.0 <= value <= oversold]
    overbought_values = [value for value in recent_rsi if overbought <= value <= 100.0]
    buy_reversal = (
        bool(oversold_values)
        and current_close > current_open
        and current_close > previous_high
    )
    sell_reversal = (
        bool(overbought_values)
        and current_close < current_open
        and current_close < previous_low
    )
    if buy_reversal == sell_reversal:
        return None

    side = "BUY" if buy_reversal else "SELL"
    expected_bias = "BULLISH" if side == "BUY" else "BEARISH"
    m5_structure = smc.get("m5_structure", {})
    local_m5_break = (
        isinstance(m5_structure, dict)
        and m5_structure.get("bias") == expected_bias
        and (
            m5_structure.get("bos") == expected_bias
            or m5_structure.get("choch") == expected_bias
        )
    )
    if confirmation_policy == "FULL_SMC":
        confirmations_pass = (
            smc.get("confirmed") is True
            and smc.get("bias") == expected_bias
            and smc_required_gates_pass_for_setup(side, smc)
        )
    elif confirmation_policy == "LOCAL_MTF":
        confirmations_pass = (
            smc.get("ready") is True
            and _has_directional_m15_reversal_trigger(smc, side)
            and local_m5_break
        )
    else:
        raise ValueError("confirmation_policy must be FULL_SMC or LOCAL_MTF")
    if not confirmations_pass:
        return None

    zone_low, zone_high, reference_entry = calculate_entry_zone(current_close, atr)
    stop_loss, targets, risk = calculate_risk_levels(reference_entry, atr, side)
    trigger_rsi = min(oversold_values) if side == "BUY" else max(overbought_values)
    return {
        "signal": side,
        "entry": reference_entry,
        "entry_zone": [zone_low, zone_high],
        "stop_loss": round(stop_loss, 2),
        "take_profit": [round(target, 2) for target in targets],
        "risk": round(risk, 2),
        "rsi_extreme_value": round(trigger_rsi, 2),
        "rsi_extreme_threshold": oversold if side == "BUY" else overbought,
        "rsi_extreme_lookback_bars": lookback,
        "reversal_confirmation": (
            "closed_m5_bullish_close_above_previous_high"
            if side == "BUY"
            else "closed_m5_bearish_close_below_previous_low"
        ),
        "confirmation_policy": confirmation_policy,
    }


def run_backtest(data: dict, *, provider: str = "BiQuote", decision_start: datetime | str | None = None, decision_end: datetime | str | None = None, outcome_end: datetime | str | None = None, news_event_times: list[datetime] | None = None) -> dict:
    m1 = data["M1"]
    m5 = data["M5"]
    start_bound = _time(decision_start) if isinstance(decision_start, str) else decision_start
    end_bound = _time(decision_end) if isinstance(decision_end, str) else decision_end
    outcome_bound = _time(outcome_end) if isinstance(outcome_end, str) else outcome_end
    if outcome_bound is None:
        outcome_bound = end_bound
    if start_bound is not None and end_bound is not None and start_bound >= end_bound:
        raise ValueError("decision_start must be earlier than decision_end")
    if end_bound is not None and outcome_bound is not None and outcome_bound < end_bound:
        raise ValueError("outcome_end must not be earlier than decision_end")
    if len(m5) < PRIMARY_M5_WINDOW:
        raise ValueError(f"Need at least {PRIMARY_M5_WINDOW} closed M5 candles; received {len(m5)}")

    counts = {"BUY": 0, "SELL": 0}
    outcomes = {"TP1_PROTECTED": 0, "TP1_OPEN": 0, "TP2_PROTECTED": 0,
                "TP2_OPEN": 0, "TP3": 0, "SL": 0, "NOT_FILLED": 0, "UNRESOLVED": 0}
    points = 0
    evaluated = 0
    skipped_mtf = 0
    engine_reasons = {}
    base_setup_counts = {"BUY": 0, "SELL": 0, "NONE": 0}
    indicator_gate_names = {
        "BUY": (
            "ema_alignment", "price_above_ema50", "adx_at_least_minimum",
            "plus_di_above_minus_di", "rsi_in_range", "m5_candle_bullish",
            "base_setup",
        ),
        "SELL": (
            "ema_alignment", "price_below_ema50", "adx_at_least_minimum",
            "minus_di_above_plus_di", "rsi_in_range", "m5_candle_bearish",
            "base_setup",
        ),
    }
    indicator_gate_counts = {
        side: {name: 0 for name in names}
        for side, names in indicator_gate_names.items()
    }
    indicator_gate_evaluations = {"BUY": 0, "SELL": 0}
    h1_bias_counts = {}
    h1_prior_bias_counts = {}
    h1_swing_progression_counts = {}
    h1_pivot_counts = {}
    m5_bias_counts = {}
    smc_confirmed_count = 0
    smc_gate_evaluations = 0
    smc_gate_passed = 0
    smc_gate_failures = {name: 0 for name in ("h1_bias_aligned", "m15_trigger_aligned", "m5_structure_aligned", "m5_break_aligned", "location_aligned")}
    smc_confirmation_counts = {}
    m15_trigger_distribution = {}
    location_aligned_count = 0
    raw_m15_events = {
        "liquidity_bullish": set(), "liquidity_bearish": set(),
        "fvg_bullish": set(), "fvg_bearish": set(),
        "order_block_bullish": set(), "order_block_bearish": set(),
        "breaker_bullish": set(), "breaker_bearish": set(),
        "ifvg_bullish": set(), "ifvg_bearish": set(),
    }
    trade_log = []
    stop_comparison_results = {"10": [], "20": []}
    active_until_by_stop = {"10": None, "20": None}
    skipped_active_by_stop = {"10": 0, "20": 0}
    filter_names = ("ADX>=25", "ADX>=30", "ADX>=40", "FVG", "IFVG", "BREAKER_BLOCK", "FVG+IFVG", "FVG+BREAKER_BLOCK", "IFVG+BREAKER_BLOCK", "ADX>=25+FVG", "ADX>=25+IFVG", "ADX>=25+BREAKER_BLOCK", "ADX>=25+FVG+BREAKER_BLOCK", "ADX>=25+IFVG+BREAKER_BLOCK", "ADX>=25+FVG+IFVG", "ADX>=25+FVG+IFVG+BREAKER_BLOCK")
    active_until_by_filter = {name: None for name in filter_names}
    filter_replays = {
        name: {"signals_considered": 0, "skipped_while_trade_active": 0,
               "outcomes": {}, "net_approved_points": 0}
        for name in filter_names
    }
    gate_drop_names = tuple(
        f"without_{name}" for name in (
            "h1_bias_aligned", "m15_trigger_aligned",
            "m5_structure_aligned", "m5_break_aligned",
            "location_aligned",
        )
    )
    active_until_by_gate_drop = {name: None for name in gate_drop_names}
    gate_drop_replays = {
        name: {"signals_considered": 0, "skipped_while_trade_active": 0,
               "outcomes": {}, "net_approved_points": 0, "trades": []}
        for name in gate_drop_names
    }
    neutral_h1_active_until = None
    neutral_h1_replay = {
        "signals_considered": 0, "skipped_while_trade_active": 0,
        "outcomes": {}, "net_approved_points": 0,
    }
    threshold_variant_specs = {
        "ADX>=18": {"adx_minimum": 18, "rsi_buy_range": (52, 68), "rsi_sell_range": (32, 48)},
        "ADX>=16": {"adx_minimum": 16, "rsi_buy_range": (52, 68), "rsi_sell_range": (32, 48)},
        "RSI_wide": {"adx_minimum": 20, "rsi_buy_range": (50, 70), "rsi_sell_range": (30, 50)},
        "RSI_wider_48_72": {"adx_minimum": 20, "rsi_buy_range": (48, 72), "rsi_sell_range": (28, 52)},
        "ADX>=18+RSI_wide": {"adx_minimum": 18, "rsi_buy_range": (50, 70), "rsi_sell_range": (30, 50)},
        "EMA_FAST_WITH_200": {"ema_alignment_mode": "FAST_WITH_200"},
        "EMA_FAST_WITH_200+ADX18+RSI_wide": {
            "ema_alignment_mode": "FAST_WITH_200",
            "adx_minimum": 18,
            "rsi_buy_range": (50, 70),
            "rsi_sell_range": (30, 50),
        },
        # Boundary-inclusive RSI exhaustion test, preserving every other gate.
        "RSI_EXTREME_30_70": {
            "adx_minimum": 20,
            "rsi_buy_range": (-0.001, 30.001),
            "rsi_sell_range": (69.999, 100.001),
        },
    }
    threshold_variant_active_until = {name: None for name in threshold_variant_specs}
    threshold_variant_replays = {
        name: {"signals_considered": 0, "skipped_while_trade_active": 0,
               "outcomes": {}, "net_approved_points": 0, "trades": []}
        for name in threshold_variant_specs
    }
    rsi_reversal_active_until = None
    rsi_reversal_replay = {
        "signals_considered": 0,
        "skipped_while_trade_active": 0,
        "outcomes": {},
        "net_approved_points": 0,
        "trades": [],
    }
    rsi_local_mtf_active_until = None
    rsi_local_mtf_replay = {
        "signals_considered": 0,
        "skipped_while_trade_active": 0,
        "outcomes": {},
        "net_approved_points": 0,
        "trades": [],
    }
    news_event_times = sorted(news_event_times or [])
    news_minutes = (10, 30, 60)
    news_active_until = {minutes: None for minutes in news_minutes}
    news_filter_portfolios = {
        minutes: {"signals_considered": 0, "skipped_for_news": 0,
                  "skipped_while_trade_active": 0, "outcomes": {},
                  "net_approved_points": 0}
        for minutes in news_minutes
    }

    m5_times = [_time(bar["time"]) for bar in m5]
    m5_close_times = [stamp + DURATIONS["M5"] for stamp in m5_times]
    mtf_close_times = {
        name: [_time(bar["time"]) + DURATIONS[name] for bar in data[name]]
        for name in ("H1", "M15", "M5")
    }
    last_mtf_key = None
    cached_smc = None
    cached_mtf_candles = None
    phase_seconds = {"mtf_indexing": 0.0, "smc_recompute": 0.0,
                     "indicator_engine": 0.0, "outcome_simulation": 0.0}
    smc_recomputations = 0
    outcome_simulation_calls = 0
    outcome_cache_hits = 0

    for index in range(PRIMARY_M5_WINDOW - 1, len(m5)):
        window = m5[max(0, index - PRIMARY_M5_WINDOW + 1):index + 1]
        decision_time = m5_times[index] + DURATIONS["M5"]
        if start_bound is not None and decision_time < start_bound:
            continue
        if end_bound is not None and decision_time >= end_bound:
            break
        phase_started = perf_counter()
        ends = {
            name: bisect_right(mtf_close_times[name], decision_time)
            for name in ("H1", "M15", "M5")
        }
        phase_seconds["mtf_indexing"] += perf_counter() - phase_started
        if any(ends[name] < MINIMUMS[name] for name in ("H1", "M15", "M5")):
            skipped_mtf += 1
            continue

        mtf_key = (ends["H1"], ends["M15"], ends["M5"])
        if mtf_key != last_mtf_key:
            phase_started = perf_counter()
            # Match the live BiQuote fetch limits exactly for both the SMC
            # structures and the market-regime context passed into analyze_gold.
            h1 = data["H1"][:ends["H1"]][-SMC_LOOKBACKS["H1"]:]
            m15 = data["M15"][:ends["M15"]][-SMC_LOOKBACKS["M15"]:]
            m5_closed = data["M5"][:ends["M5"]][-SMC_LOOKBACKS["M5"]:]
            cached_mtf_candles = {"H1": h1, "M15": m15, "M5": m5_closed}
            cached_smc = analyze_smc_ict(h1, m15, m5_closed)
            phase_seconds["smc_recompute"] += perf_counter() - phase_started
            smc_recomputations += 1
            last_mtf_key = mtf_key

        evaluated += 1
        phase_started = perf_counter()
        analysis = analyze_gold(
            window, mtf_candles=cached_mtf_candles,
            smc_ict_data=cached_smc,
        )
        threshold_variant_analyses = {
            name: analyze_gold(
                window, mtf_candles=cached_mtf_candles,
                smc_ict_data=cached_smc, **parameters,
            )
            for name, parameters in threshold_variant_specs.items()
        }
        phase_seconds["indicator_engine"] += perf_counter() - phase_started
        side = analysis.get("signal")
        reason = analysis.get("reason", "SIGNAL")
        engine_reasons[reason] = engine_reasons.get(reason, 0) + 1
        base_setup = analysis.get("base_setup") or "NONE"
        base_setup_counts[base_setup] = base_setup_counts.get(base_setup, 0) + 1

        # Count every individual indicator gate, including rejected BUY/SELL
        # candidates, so the report identifies the true scarcity bottleneck.
        entry_gates = (analysis.get("diagnostics") or {}).get("entry_gates", {})
        if isinstance(entry_gates, dict):
            for side_name, gate_values in entry_gates.items():
                if side_name not in indicator_gate_counts or not isinstance(gate_values, dict):
                    continue
                indicator_gate_evaluations[side_name] += 1
                for gate_name, passed in gate_values.items():
                    if gate_name in indicator_gate_counts[side_name] and passed is True:
                        indicator_gate_counts[side_name][gate_name] += 1

        smc = analysis.get("smc_ict", {})
        if base_setup in ("BUY", "SELL"):
            checks = smc_gate_checks_for_setup(base_setup, smc)
            smc_gate_evaluations += 1
            if (
                smc_required_gates_pass_for_setup(base_setup, smc)
                and smc.get("confirmed") is True
                and smc.get("bias") == ("BULLISH" if base_setup == "BUY" else "BEARISH")
            ):
                smc_gate_passed += 1
            for check_name, passed in checks.items():
                if not passed:
                    smc_gate_failures[check_name] += 1
        if m15:
            event_key = m15[-1]["time"]
            sweep = smc.get("m15_liquidity_sweep", {})
            fvg = smc.get("m15_fvg", {})
            order_block = smc.get("m15_order_block", {})
            breaker = smc.get("m15_breaker_block", {})
            ifvg = smc.get("m15_ifvg", {})
            raw_conditions = {
                "liquidity_bullish": sweep.get("bullish"),
                "liquidity_bearish": sweep.get("bearish"),
                "fvg_bullish": fvg.get("bullish") is not None,
                "fvg_bearish": fvg.get("bearish") is not None,
                "order_block_bullish": order_block.get("bullish") is not None,
                "order_block_bearish": order_block.get("bearish") is not None,
                "breaker_bullish": breaker.get("bullish") is not None,
                "breaker_bearish": breaker.get("bearish") is not None,
                "ifvg_bullish": ifvg.get("bullish") is not None,
                "ifvg_bearish": ifvg.get("bearish") is not None,
            }
            for event_name, detected in raw_conditions.items():
                if detected:
                    raw_m15_events[event_name].add(event_key)
        h1_bias = smc.get("h1_structure", {}).get("bias", "UNAVAILABLE")
        m5_bias = smc.get("m5_structure", {}).get("bias", "UNAVAILABLE")
        h1_bias_counts[h1_bias] = h1_bias_counts.get(h1_bias, 0) + 1
        h1_structure = smc.get("h1_structure", {})
        prior_bias = h1_structure.get("prior_bias", "UNAVAILABLE")
        h1_prior_bias_counts[prior_bias] = h1_prior_bias_counts.get(prior_bias, 0) + 1
        progression = h1_structure.get("high_trend", "UNKNOWN") + "/" + h1_structure.get("low_trend", "UNKNOWN")
        h1_swing_progression_counts[progression] = h1_swing_progression_counts.get(progression, 0) + 1
        pivot_count = f'{h1_structure.get("high_pivot_count", 0)}/{h1_structure.get("low_pivot_count", 0)}'
        h1_pivot_counts[pivot_count] = h1_pivot_counts.get(pivot_count, 0) + 1
        m5_bias_counts[m5_bias] = m5_bias_counts.get(m5_bias, 0) + 1
        if smc.get("confirmed") is True:
            smc_confirmed_count += 1
        confirmation_count = len(smc.get("confirmations", []))
        trigger_count = len(smc.get("m15_trigger_confirmations", []))
        m15_trigger_distribution[str(trigger_count)] = m15_trigger_distribution.get(str(trigger_count), 0) + 1
        if smc.get("location_aligned") is True:
            location_aligned_count += 1
        smc_confirmation_counts[str(confirmation_count)] = smc_confirmation_counts.get(str(confirmation_count), 0) + 1
        # Counterfactual gate ablation: retain the indicator setup and require
        # the other four SMC/ICT checks, omitting exactly one check per portfolio.
        if base_setup in ("BUY", "SELL"):
            candidate_passes = smc_gate_drop_passes(base_setup, smc)
            neutral_h1_pass = smc_neutral_h1_fallback_passes(base_setup, smc)
            if any(candidate_passes.values()) or neutral_h1_pass:
                future_start = bisect_left(m5_times, decision_time)
                future_end = closed_bar_end_index(m5_close_times, outcome_bound)
                gate_future = m5[future_start:future_end]
                entry_close = float(window[-1]["close"])
                atr_value = float(analysis["atr"])
                zone_low, zone_high, reference_entry = calculate_entry_zone(
                    entry_close, atr_value
                )
                stop_loss, targets, _ = calculate_risk_levels(
                    reference_entry, atr_value, base_setup
                )
                candidate_signal = {
                    "signal": base_setup,
                    "entry": reference_entry,
                    "entry_zone": [zone_low, zone_high],
                    "stop_loss": round(stop_loss, 2),
                    "take_profit": [round(target, 2) for target in targets],
                }
                for gate_name, passed in candidate_passes.items():
                    if not passed:
                        continue
                    portfolio = gate_drop_replays[gate_name]
                    active_until = active_until_by_gate_drop[gate_name]
                    if active_until is not None and decision_time < active_until:
                        portfolio["skipped_while_trade_active"] += 1
                        continue
                    gate_result = simulate_outcome(
                        candidate_signal, gate_future, stop_distance=10.0
                    )
                    portfolio["signals_considered"] += 1
                    gate_outcome = gate_result["outcome"]
                    portfolio["outcomes"][gate_outcome] = (
                        portfolio["outcomes"].get(gate_outcome, 0) + 1
                    )
                    portfolio["net_approved_points"] += gate_result["points"]
                    gate_trade = build_replay_trade_record(
                        decision_time, base_setup, candidate_signal, gate_future, gate_result
                    )
                    if gate_trade is not None:
                        portfolio["trades"].append(gate_trade)
                    gate_last_bar = gate_result.get("last_bar_index")
                    if gate_last_bar is not None and 0 <= gate_last_bar < len(gate_future):
                        active_until_by_gate_drop[gate_name] = (
                            _time(gate_future[gate_last_bar]["time"]) + DURATIONS["M5"]
                        )

                if neutral_h1_pass:
                    if neutral_h1_active_until is not None and decision_time < neutral_h1_active_until:
                        neutral_h1_replay["skipped_while_trade_active"] += 1
                    else:
                        neutral_result = simulate_outcome(
                            candidate_signal, gate_future, stop_distance=10.0
                        )
                        neutral_h1_replay["signals_considered"] += 1
                        neutral_outcome = neutral_result["outcome"]
                        neutral_h1_replay["outcomes"][neutral_outcome] = (
                            neutral_h1_replay["outcomes"].get(neutral_outcome, 0) + 1
                        )
                        neutral_h1_replay["net_approved_points"] += neutral_result["points"]
                        neutral_last_bar = neutral_result.get("last_bar_index")
                        if neutral_last_bar is not None and 0 <= neutral_last_bar < len(gate_future):
                            neutral_h1_active_until = (
                                _time(gate_future[neutral_last_bar]["time"]) + DURATIONS["M5"]
                            )

        # Independent chronological portfolios for ADX/RSI threshold experiments.
        # The production thresholds and signal path above remain unchanged.
        threshold_future_start = bisect_left(m5_times, decision_time)
        threshold_future_end = closed_bar_end_index(m5_close_times, outcome_bound)
        threshold_future = m5[threshold_future_start:threshold_future_end]

        # Independent price-confirmed RSI exhaustion portfolio. Unlike the
        # threshold-only variant, this may create a candidate from baseline
        # WAIT, but only from closed M5 candles and confirmed same-side SMC/ICT.
        reversal_signal = build_rsi_30_70_reversal_signal(
            window, analysis, cached_smc, lookback=3, oversold=30.0, overbought=70.0
        )

        local_mtf_signal = build_rsi_30_70_reversal_signal(
            window, analysis, cached_smc, lookback=3, oversold=30.0,
            overbought=70.0, confirmation_policy="LOCAL_MTF"
        )
        if local_mtf_signal is not None:
            if (
                rsi_local_mtf_active_until is not None
                and decision_time < rsi_local_mtf_active_until
            ):
                rsi_local_mtf_replay["skipped_while_trade_active"] += 1
            else:
                local_mtf_result = simulate_outcome(
                    local_mtf_signal, threshold_future, stop_distance=10.0
                )
                rsi_local_mtf_replay["signals_considered"] += 1
                local_mtf_trade = build_replay_trade_record(
                    decision_time, local_mtf_signal["signal"], local_mtf_signal,
                    threshold_future, local_mtf_result,
                )
                if local_mtf_trade is not None:
                    local_mtf_trade.update({
                        "rsi_extreme_value": local_mtf_signal["rsi_extreme_value"],
                        "rsi_extreme_threshold": local_mtf_signal["rsi_extreme_threshold"],
                        "rsi_extreme_lookback_bars": local_mtf_signal["rsi_extreme_lookback_bars"],
                        "reversal_confirmation": local_mtf_signal["reversal_confirmation"],
                        "confirmation_policy": "LOCAL_MTF",
                    })
                    rsi_local_mtf_replay["trades"].append(local_mtf_trade)
                local_outcome = local_mtf_result["outcome"]
                rsi_local_mtf_replay["outcomes"][local_outcome] = (
                    rsi_local_mtf_replay["outcomes"].get(local_outcome, 0) + 1
                )
                rsi_local_mtf_replay["net_approved_points"] += local_mtf_result["points"]
                local_last_bar = local_mtf_result.get("last_bar_index")
                if local_last_bar is not None and 0 <= local_last_bar < len(threshold_future):
                    rsi_local_mtf_active_until = (
                        _time(threshold_future[local_last_bar]["time"]) + DURATIONS["M5"]
                    )
        if reversal_signal is not None:
            if (
                rsi_reversal_active_until is not None
                and decision_time < rsi_reversal_active_until
            ):
                rsi_reversal_replay["skipped_while_trade_active"] += 1
            else:
                reversal_result = simulate_outcome(
                    reversal_signal, threshold_future, stop_distance=10.0
                )
                rsi_reversal_replay["signals_considered"] += 1
                reversal_trade = build_replay_trade_record(
                    decision_time, reversal_signal["signal"], reversal_signal,
                    threshold_future, reversal_result,
                )
                if reversal_trade is not None:
                    reversal_trade.update({
                        "rsi_extreme_value": reversal_signal["rsi_extreme_value"],
                        "rsi_extreme_threshold": reversal_signal["rsi_extreme_threshold"],
                        "rsi_extreme_lookback_bars": reversal_signal["rsi_extreme_lookback_bars"],
                        "reversal_confirmation": reversal_signal["reversal_confirmation"],
                    })
                    rsi_reversal_replay["trades"].append(reversal_trade)
                reversal_outcome = reversal_result["outcome"]
                rsi_reversal_replay["outcomes"][reversal_outcome] = (
                    rsi_reversal_replay["outcomes"].get(reversal_outcome, 0) + 1
                )
                rsi_reversal_replay["net_approved_points"] += reversal_result["points"]
                reversal_last_bar = reversal_result.get("last_bar_index")
                if reversal_last_bar is not None and 0 <= reversal_last_bar < len(threshold_future):
                    rsi_reversal_active_until = (
                        _time(threshold_future[reversal_last_bar]["time"]) + DURATIONS["M5"]
                    )

        for variant_name, variant_analysis in threshold_variant_analyses.items():
            # Keep threshold comparisons equivalent to the live engine: only an
            # emitted BUY/SELL is eligible. H1-neutral fallback is reported in
            # its own independent portfolio and must not be silently mixed here.
            variant_signal = live_confirmed_variant_signal(variant_analysis)
            if variant_signal is None:
                continue
            variant_side = variant_signal["signal"]

            portfolio = threshold_variant_replays[variant_name]
            active_until = threshold_variant_active_until[variant_name]
            if active_until is not None and decision_time < active_until:
                portfolio["skipped_while_trade_active"] += 1
                continue
            variant_result = simulate_outcome(
                variant_signal, threshold_future, stop_distance=10.0
            )
            portfolio["signals_considered"] += 1
            variant_trade = build_replay_trade_record(
                decision_time, variant_side, variant_signal,
                threshold_future, variant_result,
            )
            if variant_trade is not None:
                portfolio["trades"].append(variant_trade)
            variant_outcome = variant_result["outcome"]
            portfolio["outcomes"][variant_outcome] = (
                portfolio["outcomes"].get(variant_outcome, 0) + 1
            )
            portfolio["net_approved_points"] += variant_result["points"]
            variant_last_bar = variant_result.get("last_bar_index")
            if variant_last_bar is not None and 0 <= variant_last_bar < len(threshold_future):
                threshold_variant_active_until[variant_name] = (
                    _time(threshold_future[variant_last_bar]["time"]) + DURATIONS["M5"]
                )

        if side not in ("BUY", "SELL"):
            continue

        future_start = bisect_left(m5_times, decision_time)
        future_end = closed_bar_end_index(m5_close_times, outcome_bound)
        future = m5[future_start:future_end]
        # Outcomes for the same signal/stop are identical across independent
        # portfolios. Simulate each stop variant once, then reuse the immutable
        # result while keeping each portfolio's own chronological lock/counters.
        outcome_cache = {}

        def outcome_for(distance: float) -> dict:
            nonlocal outcome_simulation_calls, outcome_cache_hits
            key = float(distance)
            if key in outcome_cache:
                outcome_cache_hits += 1
                return outcome_cache[key]
            started = perf_counter()
            result = simulate_outcome(analysis, future, stop_distance=key)
            phase_seconds["outcome_simulation"] += perf_counter() - started
            outcome_simulation_calls += 1
            outcome_cache[key] = result
            return result

        # Each news window has its own chronological portfolio and active-trade lock.
        for minutes in news_minutes:
            portfolio = news_filter_portfolios[minutes]
            if is_in_news_blackout(decision_time, news_event_times, minutes):
                portfolio["skipped_for_news"] += 1
                continue
            active_until = news_active_until[minutes]
            if active_until is not None and decision_time < active_until:
                portfolio["skipped_while_trade_active"] += 1
                continue
            news_result = outcome_for(10.0)
            portfolio["signals_considered"] += 1
            news_outcome = news_result["outcome"]
            portfolio["outcomes"][news_outcome] = portfolio["outcomes"].get(news_outcome, 0) + 1
            portfolio["net_approved_points"] += news_result["points"]
            news_last_bar = news_result.get("last_bar_index")
            if news_last_bar is not None and 0 <= news_last_bar < len(future):
                news_active_until[minutes] = _time(future[news_last_bar]["time"]) + DURATIONS["M5"]

        # Independent chronological portfolios: each candidate filter has its
        # own active-trade lock, so excluded entries do not inherit baseline locks.
        adx_value = analysis.get("adx")
        adx_value = float(adx_value) if adx_value is not None else None
        triggers = analysis.get("smc_ict", {}).get("m15_trigger_confirmations", [])
        # The confirmed trigger is named FVG_RETEST in smc_ict.py.
        has_fvg = "FVG_RETEST" in triggers
        has_ifvg = "IFVG" in triggers
        has_breaker = "BREAKER_BLOCK" in triggers
        strong_adx = adx_value is not None and adx_value >= 25
        filter_passes = {
            "ADX>=25": strong_adx,
            "ADX>=30": adx_value is not None and adx_value >= 30,
            "ADX>=40": adx_value is not None and adx_value >= 40,
            "FVG": has_fvg,
            "IFVG": has_ifvg,
            "BREAKER_BLOCK": has_breaker,
            "FVG+IFVG": has_fvg and has_ifvg,
            "FVG+BREAKER_BLOCK": has_fvg and has_breaker,
            "IFVG+BREAKER_BLOCK": has_ifvg and has_breaker,
            "ADX>=25+BREAKER_BLOCK": strong_adx and has_breaker,
            "ADX>=25+FVG+BREAKER_BLOCK": strong_adx and has_fvg and has_breaker,
            "ADX>=25+IFVG+BREAKER_BLOCK": strong_adx and has_ifvg and has_breaker,
            "ADX>=25+FVG": strong_adx and has_fvg,
            "ADX>=25+IFVG": strong_adx and has_ifvg,
            "ADX>=25+FVG+IFVG": strong_adx and has_fvg and has_ifvg,
            "ADX>=25+FVG+IFVG+BREAKER_BLOCK": strong_adx and has_fvg and has_ifvg and has_breaker,
        }
        for filter_name, passed in filter_passes.items():
            if not passed:
                continue
            portfolio = filter_replays[filter_name]
            active_until = active_until_by_filter[filter_name]
            if active_until is not None and decision_time < active_until:
                portfolio["skipped_while_trade_active"] += 1
                continue
            result = outcome_for(10.0)
            portfolio["signals_considered"] += 1
            outcome = result["outcome"]
            portfolio["outcomes"][outcome] = portfolio["outcomes"].get(outcome, 0) + 1
            portfolio["net_approved_points"] += result["points"]
            last_bar_index = result.get("last_bar_index")
            if last_bar_index is not None and 0 <= last_bar_index < len(future):
                active_until_by_filter[filter_name] = _time(future[last_bar_index]["time"]) + DURATIONS["M5"]

        for distance in ("10", "20"):
            active_until = active_until_by_stop[distance]
            if active_until is not None and decision_time < active_until:
                skipped_active_by_stop[distance] += 1
                continue
            result = outcome_for(float(distance))
            stop_comparison_results[distance].append(result)
            last_bar_index = result.get("last_bar_index")
            if last_bar_index is not None and 0 <= last_bar_index < len(future):
                active_until_by_stop[distance] = _time(future[last_bar_index]["time"]) + DURATIONS["M5"]

            if distance == "10":
                counts[side] += 1
                outcomes[result["outcome"]] = outcomes.get(result["outcome"], 0) + 1
                points += result["points"]
                trade_log.append({
                    "decision_time": decision_time.isoformat(),
                    "direction": side,
                    "entry": analysis["entry"],
                    "entry_zone": analysis["entry_zone"],
                    "smc_ict_confirmations": analysis["smc_ict"].get("confirmations", []),
                    "market_context": {
                        "base_setup": analysis.get("base_setup"),
                        "h1_bias": analysis["smc_ict"].get("h1_structure", {}).get("bias"),
                        "h1_prior_bias": analysis["smc_ict"].get("h1_structure", {}).get("prior_bias"),
                        "h1_high_trend": analysis["smc_ict"].get("h1_structure", {}).get("high_trend"),
                        "h1_low_trend": analysis["smc_ict"].get("h1_structure", {}).get("low_trend"),
                        "h1_bos": analysis["smc_ict"].get("h1_structure", {}).get("bos"),
                        "h1_choch": analysis["smc_ict"].get("h1_structure", {}).get("choch"),
                        "m5_bias": analysis["smc_ict"].get("m5_structure", {}).get("bias"),
                        "m5_bos": analysis["smc_ict"].get("m5_structure", {}).get("bos"),
                        "m5_choch": analysis["smc_ict"].get("m5_structure", {}).get("choch"),
                        "m15_triggers": analysis["smc_ict"].get("m15_trigger_confirmations", []),
                        "location_aligned": analysis["smc_ict"].get("location_aligned"),
                        "premium_discount": analysis["smc_ict"].get("m15_premium_discount", {}).get("zone"),
                        "adx": analysis.get("adx"),
                        "plus_di": analysis.get("plus_di"),
                        "minus_di": analysis.get("minus_di"),
                        "rsi": analysis.get("rsi"),
                        "rsi_divergence": analysis.get("rsi_divergence"),
                        "atr": analysis.get("atr"),
                        "ema9": analysis.get("ema9"),
                        "ema21": analysis.get("ema21"),
                        "ema50": analysis.get("ema50"),
                        "ema100": analysis.get("ema100"),
                        "ema200": analysis.get("ema200"),
                    },
                    **result,
                })

    resolved = sum(v for k, v in outcomes.items() if k not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN"))
    wins = sum(v for k, v in outcomes.items() if k.endswith("_PROTECTED") or k == "TP3")
    filter_replay_summary = {}
    for filter_name, portfolio in filter_replays.items():
        filter_outcomes = portfolio["outcomes"]
        filter_resolved = sum(v for k, v in filter_outcomes.items()
                              if k not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN"))
        filter_wins = sum(v for k, v in filter_outcomes.items()
                          if k.endswith("_PROTECTED") or k == "TP3")
        filter_replay_summary[filter_name] = {
            "signals_considered": portfolio["signals_considered"],
            "skipped_while_trade_active": portfolio["skipped_while_trade_active"],
            "outcomes": filter_outcomes,
            "resolved_trades": filter_resolved,
            "wins": filter_wins,
            "losses": filter_resolved - filter_wins,
            "win_rate_percent": round(100 * filter_wins / filter_resolved, 2) if filter_resolved else None,
            "net_approved_points": portfolio["net_approved_points"],
            "stop_distance_usd": 10,
            "portfolio_lock": "independent chronological lock per filter",
        }
    gate_drop_summary = {}
    for gate_name, portfolio in gate_drop_replays.items():
        gate_outcomes = portfolio["outcomes"]
        gate_resolved = sum(
            count for outcome, count in gate_outcomes.items()
            if outcome not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN")
        )
        gate_wins = sum(
            count for outcome, count in gate_outcomes.items()
            if outcome.endswith("_PROTECTED") or outcome == "TP3"
        )
        gate_drop_summary[gate_name] = {
            "signals_considered": portfolio["signals_considered"],
            "skipped_while_trade_active": portfolio["skipped_while_trade_active"],
            "outcomes": gate_outcomes,
            "resolved_trades": gate_resolved,
            "wins": gate_wins,
            "losses": gate_resolved - gate_wins,
            "win_rate_percent": round(100 * gate_wins / gate_resolved, 2) if gate_resolved else None,
            "net_approved_points": portfolio["net_approved_points"],
            "risk_metrics": calculate_trade_risk_metrics(portfolio["trades"]),
            "trades": portfolio["trades"],
            "stop_distance_usd": 10,
            "portfolio_lock": "independent chronological lock per omitted gate",
            "variant": f"baseline indicator setup with only {gate_name.removeprefix('without_')} omitted; all other SMC/ICT gates remain required",
        }
    neutral_outcomes = neutral_h1_replay["outcomes"]
    neutral_resolved = sum(
        count for outcome, count in neutral_outcomes.items()
        if outcome not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN")
    )
    neutral_wins = sum(
        count for outcome, count in neutral_outcomes.items()
        if outcome.endswith("_PROTECTED") or outcome == "TP3"
    )
    neutral_h1_summary = {
        "signals_considered": neutral_h1_replay["signals_considered"],
        "skipped_while_trade_active": neutral_h1_replay["skipped_while_trade_active"],
        "outcomes": neutral_outcomes,
        "resolved_trades": neutral_resolved,
        "wins": neutral_wins,
        "losses": neutral_resolved - neutral_wins,
        "win_rate_percent": round(100 * neutral_wins / neutral_resolved, 2) if neutral_resolved else None,
        "net_approved_points": neutral_h1_replay["net_approved_points"],
        "stop_distance_usd": 10,
        "portfolio_lock": "independent chronological lock; baseline aligned-H1 entries plus neutral-H1 fallback entries",
        "variant": "baseline confirmations remain unchanged; H1-neutral entries are allowed only with same-side M15 trigger, M5 structure, M5 BOS/CHoCH, and premium/discount alignment; opposing or unavailable H1 is never bypassed",
    }
    threshold_variant_summary = {}
    for variant_name, portfolio in threshold_variant_replays.items():
        variant_outcomes = portfolio["outcomes"]
        variant_resolved = sum(
            count for outcome, count in variant_outcomes.items()
            if outcome not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN")
        )
        variant_wins = sum(
            count for outcome, count in variant_outcomes.items()
            if outcome.endswith("_PROTECTED") or outcome == "TP3"
        )
        threshold_variant_summary[variant_name] = {
            "signals_considered": portfolio["signals_considered"],
            "skipped_while_trade_active": portfolio["skipped_while_trade_active"],
            "outcomes": variant_outcomes,
            "resolved_trades": variant_resolved,
            "wins": variant_wins,
            "losses": variant_resolved - variant_wins,
            "win_rate_percent": round(100 * variant_wins / variant_resolved, 2) if variant_resolved else None,
            "net_approved_points": portfolio["net_approved_points"],
            "stop_distance_usd": 10,
            "portfolio_lock": "independent chronological lock per threshold variant",
            "variant": variant_name,
            "parameters": threshold_variant_specs[variant_name],
            "risk_metrics": calculate_trade_risk_metrics(portfolio["trades"]),
            "filled_trade_count": len(portfolio["trades"]),
            "trades": portfolio["trades"],
            "h1_neutral_fallback": "excluded from threshold comparison; measured separately in smc_neutral_h1_fallback_independent_chronological_replay",
        }
    reversal_outcomes = rsi_reversal_replay["outcomes"]
    reversal_resolved = sum(
        count for outcome, count in reversal_outcomes.items()
        if outcome not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN")
    )
    reversal_wins = sum(
        count for outcome, count in reversal_outcomes.items()
        if outcome.endswith("_PROTECTED") or outcome == "TP3"
    )
    rsi_reversal_summary = {
        "signals_considered": rsi_reversal_replay["signals_considered"],
        "skipped_while_trade_active": rsi_reversal_replay["skipped_while_trade_active"],
        "outcomes": reversal_outcomes,
        "resolved_trades": reversal_resolved,
        "wins": reversal_wins,
        "losses": reversal_resolved - reversal_wins,
        "win_rate_percent": round(100 * reversal_wins / reversal_resolved, 2) if reversal_resolved else None,
        "net_approved_points": rsi_reversal_replay["net_approved_points"],
        "stop_distance_usd": 10,
        "portfolio_lock": "independent chronological lock for RSI price-reversal portfolio",
        "strategy": (
            "RSI <= 30 or >= 70 in one of the preceding 3 closed M5 candles; "
            "then a closed bullish candle must close above the prior high, or a "
            "closed bearish candle must close below the prior low. EMA/ADX/DI and "
            "baseline RSI-band gates are replaced; same-side confirmed SMC/ICT is required."
        ),
        "risk_metrics": calculate_trade_risk_metrics(rsi_reversal_replay["trades"]),
        "filled_trade_count": len(rsi_reversal_replay["trades"]),
        "trades": rsi_reversal_replay["trades"],
    }
    local_outcomes = rsi_local_mtf_replay["outcomes"]
    local_resolved = sum(
        count for outcome, count in local_outcomes.items()
        if outcome not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN")
    )
    local_wins = sum(
        count for outcome, count in local_outcomes.items()
        if outcome.endswith("_PROTECTED") or outcome == "TP3"
    )
    rsi_local_mtf_summary = {
        "signals_considered": rsi_local_mtf_replay["signals_considered"],
        "skipped_while_trade_active": rsi_local_mtf_replay["skipped_while_trade_active"],
        "outcomes": local_outcomes,
        "resolved_trades": local_resolved,
        "wins": local_wins,
        "losses": local_resolved - local_wins,
        "win_rate_percent": round(100 * local_wins / local_resolved, 2) if local_resolved else None,
        "net_approved_points": rsi_local_mtf_replay["net_approved_points"],
        "stop_distance_usd": 10,
        "portfolio_lock": "independent chronological lock for RSI local-MTF reversal portfolio",
        "strategy": (
            "RSI <= 30 or >= 70 in one of the preceding 3 closed M5 bars, "
            "followed by a closed M5 reversal candle breaking the prior candle high/low. "
            "Requires a same-direction raw M15 liquidity sweep/FVG retest/IFVG/OB retest/"
            "breaker/supply-demand retest and a same-direction M5 structure BOS/CHoCH; "
            "H1 bias is context only and does not veto a valid local reversal."
        ),
        "risk_metrics": calculate_trade_risk_metrics(rsi_local_mtf_replay["trades"]),
        "filled_trade_count": len(rsi_local_mtf_replay["trades"]),
        "trades": rsi_local_mtf_replay["trades"],
    }
    news_filter_summary = {}
    for minutes, portfolio in news_filter_portfolios.items():
        news_outcomes = portfolio["outcomes"]
        news_resolved = sum(v for k, v in news_outcomes.items()
                            if k not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN"))
        news_wins = sum(v for k, v in news_outcomes.items()
                        if k.endswith("_PROTECTED") or k == "TP3")
        news_filter_summary[str(minutes)] = {
            "minutes_before_high_impact_usd_release": minutes,
            "signals_considered": portfolio["signals_considered"],
            "skipped_for_news": portfolio["skipped_for_news"],
            "skipped_while_trade_active": portfolio["skipped_while_trade_active"],
            "outcomes": news_outcomes,
            "resolved_trades": news_resolved,
            "wins": news_wins,
            "losses": news_resolved - news_wins,
            "win_rate_percent": round(100 * news_wins / news_resolved, 2) if news_resolved else None,
            "net_approved_points": portfolio["net_approved_points"],
            "stop_distance_usd": 10,
            "portfolio_lock": "independent chronological lock per news window",
        }
    stop_comparison = {}
    for distance, results in stop_comparison_results.items():
        counts_by_outcome = {}
        for item in results:
            counts_by_outcome[item["outcome"]] = counts_by_outcome.get(item["outcome"], 0) + 1
        resolved_count = sum(v for k, v in counts_by_outcome.items() if k not in ("NOT_FILLED", "UNRESOLVED", "TP1_OPEN", "TP2_OPEN"))
        wins_count = sum(v for k, v in counts_by_outcome.items() if k.endswith("_PROTECTED") or k == "TP3")
        stop_comparison[distance] = {
            "stop_distance_usd": int(distance),
            "signals_tested": len(results),
            "outcomes": counts_by_outcome,
            "resolved_trades": resolved_count,
            "wins": wins_count,
            "win_rate_percent": round(100 * wins_count / resolved_count, 2) if resolved_count else None,
            "net_approved_points": sum(item["points"] for item in results),
            "loss_points_per_full_stop": -int(distance) * 10,
            "skipped_while_own_trade_active": skipped_active_by_stop[distance],
        }
    return {
        "symbol": "XAUUSD",
        "method": "closed M5-candle primary replay using live-provider window sizes; no lookahead; conservative M5 exits; side-aware Bid/Ask when supplied",
        "provider": provider,
        "decision_window_utc": {"start_inclusive": start_bound.isoformat() if start_bound else None,
                                "end_exclusive": end_bound.isoformat() if end_bound else None},
        "outcome_window_end_exclusive_utc": outcome_bound.isoformat() if outcome_bound else None,
        "performance_diagnostics": {
            "phase_seconds": {key: round(value, 3) for key, value in phase_seconds.items()},
            "smc_recomputations": smc_recomputations,
            "outcome_simulation_calls": outcome_simulation_calls,
            "outcome_cache_hits": outcome_cache_hits,
            "smc_rolling_lookbacks": dict(SMC_LOOKBACKS),
            "decision_timeframe": "M5",
            "m5_decisions_considered": max(0, len(m5) - PRIMARY_M5_WINDOW + 1),
            "optimization": "preparsed timestamps, binary-search timeframe cutoffs, cached MTF candle slices and SMC/ICT per unchanged H1/M15/M5 candle set, shared outcome simulation per signal/stop across independent portfolios, and provider-aligned H1/M15/M5 windows",
        },
        "window_counts": {key: len(value) for key, value in data.items()},
        "evaluated_decisions": evaluated,
        "skipped_for_insufficient_timeframes": skipped_mtf,
        "skipped_while_trade_active": skipped_active_by_stop["10"],
        "skipped_while_trade_active_by_stop": skipped_active_by_stop,
        "signals": counts,
        "engine_wait_reasons": engine_reasons,
        "baseline_indicator_setups": base_setup_counts,
        "indicator_gate_diagnostics": {
            "evaluations_by_side": indicator_gate_evaluations,
            "passed_counts_by_side": indicator_gate_counts,
            "pass_rates_percent_by_side": {
                side: {
                    name: round(100 * count / indicator_gate_evaluations[side], 2)
                    if indicator_gate_evaluations[side] else None
                    for name, count in indicator_gate_counts[side].items()
                }
                for side in ("BUY", "SELL")
            },
            "note": "Counts include every decision window, not only completed setups. Gate pass rates are diagnostic and do not alter entry rules.",
        },
        "h1_structure_bias_counts": h1_bias_counts,
        "h1_prior_structure_bias_counts": h1_prior_bias_counts,
        "h1_pivot_count_distribution": h1_pivot_counts,
        "h1_swing_progression_distribution": h1_swing_progression_counts,
        "m5_structure_bias_counts": m5_bias_counts,
        "smc_ict_confirmed_decisions": smc_confirmed_count,
        "smc_gate_diagnostics_for_indicator_setups": {
            "evaluated_setups": smc_gate_evaluations,
            "fully_confirmed_setups": smc_gate_passed,
            "failed_checks": smc_gate_failures,
            "note": "Failure counts overlap; each is counted independently for every BUY/SELL indicator setup. Diagnostic only; entry rules are unchanged.",
        },
        "aligned_confirmation_count_distribution": smc_confirmation_counts,
        "m15_trigger_count_distribution": m15_trigger_distribution,
        "location_aligned_decisions": location_aligned_count,
        "unique_m15_event_candles": {key: len(value) for key, value in raw_m15_events.items()},
        "outcomes": outcomes,
        "resolved_trades": resolved,
        "wins": wins,
        "win_rate_percent": round(100 * wins / resolved, 2) if resolved else None,
        "net_approved_points": points,
        "stop_distance_comparison_independent_replays": stop_comparison,
        "entry_filter_independent_chronological_replays": filter_replay_summary,
        "smc_gate_drop_independent_chronological_replays": gate_drop_summary,
        "smc_neutral_h1_fallback_independent_chronological_replay": neutral_h1_summary,
        "adx_rsi_threshold_independent_chronological_replays": threshold_variant_summary,
        "rsi_30_70_price_reversal_independent_chronological_replay": rsi_reversal_summary,
        "rsi_30_70_local_mtf_reversal_independent_chronological_replay": rsi_local_mtf_summary,
        "news_calendar_events_used": len(news_event_times),
        "news_calendar_unique_release_times": len(set(news_event_times)),
        "news_calendar_timezone": "UTC (source calendar labels times GMT)",
        "news_filter_independent_chronological_replays": news_filter_summary,
        "limitations": [
            "Each stop-distance variant, entry filter, and single-gate omission uses its own independent active-trade lock and eligible trade sequence.",
            "SMC/ICT gate-drop replays keep the indicator setup and all four non-omitted SMC/ICT confirmations; only the named gate is omitted.",
            "When decision_end is supplied, M5 outcome candles are truncated to bars fully closed by that boundary; no post-window price data is used to resolve trades.",
            "When decision_start is supplied, earlier candles are retained only as indicator/structure warm-up; no decisions before the start boundary are counted.",
            "Entry fills use Ask for BUY and Bid for SELL; exits use Bid for BUY and Ask for SELL when quote-side OHLC is available.",
            "Entry fills are approximated from M5 OHLC overlap with the entry zone.",
            "Ambiguous same-candle stop/target events resolve conservatively to the stop.",
            "Slippage, commissions and intra-candle tick ordering are not fully modelled.",
            "A small recent sample is diagnostic only and cannot establish profitability.",
            "The RSI 30/70 price-reversal replay uses the preceding three closed M5 bars for the extreme and requires the current closed M5 close to break the prior candle high/low; same-side confirmed SMC/ICT is retained while EMA/ADX/DI gates are replaced for this isolated research strategy.",
        ],
        "trades": trade_log,
    }


def main() -> None:
    data = fetch_backtest_timeframes()
    result = run_backtest(data)
    output = Path("smc_ict_backtest_results.json")
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "trades"}, indent=2))
    print(f"Full replay saved to {output}")


if __name__ == "__main__":
    main()
