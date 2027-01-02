# Regression coverage for conservative entry fills and single-position replay.
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from analysis_engine import calculate_risk_levels
from smc_ict_backtest import build_replay_trade_record, build_rsi_30_70_reversal_signal, _has_directional_m15_reversal_trigger, calculate_trade_risk_metrics, closed_asof, closed_bar_end_index, decision_in_window, live_confirmed_variant_signal, run_backtest, simulate_outcome, smc_gate_checks_for_setup, smc_gate_drop_passes, smc_required_gates_pass_for_setup, smc_neutral_h1_fallback_passes


class SmcIctBacktestTests(unittest.TestCase):
    def test_threshold_variants_never_turn_wait_into_a_live_signal(self):
        research_wait = {
            "signal": "WAIT",
            "base_setup": "BUY",
            "smc_ict": {"bias": "NEUTRAL"},
        }
        self.assertIsNone(live_confirmed_variant_signal(research_wait))

        live_buy = {"signal": "BUY", "entry": 2000.0}
        self.assertIs(live_confirmed_variant_signal(live_buy), live_buy)

    def test_gate_drop_ablation_omits_exactly_one_failed_gate(self):
        smc = {
            "bias": "BEARISH",
            "m15_trigger_confirmations": ["BREAKER_BLOCK"],
            "location_aligned": True,
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        passes = smc_gate_drop_passes("BUY", smc)
        self.assertTrue(passes["without_h1_bias_aligned"])
        self.assertEqual(
            [name for name, passed in passes.items() if passed],
            ["without_h1_bias_aligned"],
        )

    def test_gate_drop_ablation_returns_all_variants_when_baseline_is_confirmed(self):
        smc = {
            "bias": "BULLISH",
            "m15_trigger_confirmations": ["BREAKER_BLOCK"],
            "location_aligned": True,
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        passes = smc_gate_drop_passes("BUY", smc)
        self.assertEqual(len(passes), 5)
        self.assertTrue(all(passes.values()))

    def test_gate_drop_ablation_ignores_non_setup(self):
        self.assertEqual(smc_gate_drop_passes("NONE", {}), {})

    def test_neutral_h1_fallback_requires_same_side_lower_timeframe_confluence(self):
        smc = {
            "ready": True,
            "bias": "NEUTRAL",
            "confirmed": False,
            "h1_structure": {
                "bias": "NEUTRAL", "prior_bias": "NEUTRAL",
                "high_trend": "HIGHER", "low_trend": "LOWER",
            },
            "bullish_confirmations": ["FVG_RETEST", "DISCOUNT", "M5_STRUCTURE"],
            "bearish_confirmations": [],
            "m15_premium_discount": {"zone": "DISCOUNT"},
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        self.assertTrue(smc_neutral_h1_fallback_passes("BUY", smc))
        self.assertFalse(smc_neutral_h1_fallback_passes("SELL", smc))

    def test_neutral_h1_fallback_rejects_opposing_h1_bias(self):
        smc = {
            "ready": True, "bias": "BEARISH", "confirmed": False,
            "h1_structure": {
                "bias": "BEARISH", "prior_bias": "BEARISH",
                "high_trend": "LOWER", "low_trend": "LOWER",
            },
            "bullish_confirmations": ["FVG_RETEST"],
            "m15_premium_discount": {"zone": "DISCOUNT"},
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        self.assertFalse(smc_neutral_h1_fallback_passes("BUY", smc))

    def test_neutral_h1_fallback_rejects_missing_m15_trigger(self):
        smc = {
            "ready": True, "bias": "NEUTRAL", "confirmed": False,
            "h1_structure": {
                "bias": "NEUTRAL", "prior_bias": "NEUTRAL",
                "high_trend": "HIGHER", "low_trend": "LOWER",
            },
            "bullish_confirmations": ["DISCOUNT", "M5_STRUCTURE"],
            "m15_premium_discount": {"zone": "DISCOUNT"},
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        self.assertFalse(smc_neutral_h1_fallback_passes("BUY", smc))

    def test_neutral_h1_fallback_rejects_unformed_h1_structure(self):
        smc = {
            "ready": True, "bias": "NEUTRAL", "confirmed": False,
            "h1_structure": {
                "bias": "NEUTRAL", "prior_bias": "NEUTRAL",
                "high_trend": "UNKNOWN", "low_trend": "UNKNOWN",
            },
            "bullish_confirmations": ["FVG_RETEST"],
            "m15_premium_discount": {"zone": "DISCOUNT"},
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        self.assertFalse(smc_neutral_h1_fallback_passes("BUY", smc))

    def test_aligned_h1_path_requires_all_baseline_confirmations(self):
        smc = {
            "ready": True, "bias": "BULLISH", "confirmed": True,
            "h1_structure": {
                "bias": "BULLISH", "prior_bias": "BULLISH",
                "high_trend": "HIGHER", "low_trend": "HIGHER",
            },
            "m15_trigger_confirmations": ["FVG_RETEST"],
            "location_aligned": True,
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        self.assertTrue(smc_neutral_h1_fallback_passes("BUY", smc))
        smc["confirmed"] = False
        self.assertFalse(smc_neutral_h1_fallback_passes("BUY", smc))

    def test_smc_gate_diagnostics_identify_each_missing_sell_confirmation(self):
        checks = smc_gate_checks_for_setup("SELL", {
            "bias": "BEARISH",
            "m15_trigger_confirmations": [],
            "location_aligned": False,
            "m5_structure": {"bias": "BULLISH", "bos": None, "choch": None},
        })
        self.assertEqual(checks, {
            "h1_bias_aligned": True,
            "m15_trigger_aligned": False,
            "m5_structure_aligned": False,
            "m5_break_aligned": False,
            "location_aligned": False,
        })

    def test_smc_gate_diagnostics_ignore_non_setup(self):
        self.assertEqual(smc_gate_checks_for_setup("NONE", {}), {})

    def test_location_is_diagnostic_not_a_required_live_entry_gate(self):
        smc = {
            "bias": "BULLISH",
            "m15_trigger_confirmations": ["FVG_RETEST"],
            "location_aligned": False,
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
            "confirmed": True,
        }
        self.assertTrue(smc_required_gates_pass_for_setup("BUY", smc))
        self.assertFalse(smc_gate_checks_for_setup("BUY", smc)["location_aligned"])
        smc["m5_structure"]["bos"] = None
        self.assertFalse(smc_required_gates_pass_for_setup("BUY", smc))

    def test_decision_window_is_start_inclusive_and_end_exclusive(self):
        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        end = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.assertTrue(decision_in_window(start, start, end))
        self.assertFalse(decision_in_window(end, start, end))
        self.assertFalse(decision_in_window(datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc), start, end))

    def test_future_window_includes_only_fully_closed_m5_bars(self):
        end = datetime(2026, 12, 1, 0, 10, tzinfo=timezone.utc)
        closes = [
            datetime(2026, 12, 1, 0, 5, tzinfo=timezone.utc),
            datetime(2026, 12, 1, 0, 10, tzinfo=timezone.utc),
            datetime(2026, 12, 1, 0, 15, tzinfo=timezone.utc),
        ]
        self.assertEqual(closed_bar_end_index(closes, end), 2)

    def test_closed_asof_excludes_forming_higher_timeframe_bar(self):
        bars = [
            {"time": "2026-12-16T10:00:00Z"},
            {"time": "2026-12-16T10:05:00Z"},
        ]
        asof = datetime(2026, 12, 16, 10, 10, tzinfo=timezone.utc)
        result = closed_asof(bars, asof, __import__("datetime").timedelta(minutes=5))
        self.assertEqual(result, bars[:2])

        earlier = datetime(2026, 12, 16, 10, 9, tzinfo=timezone.utc)
        result = closed_asof(bars, earlier, __import__("datetime").timedelta(minutes=5))
        self.assertEqual(result, bars[:1])

    def test_buy_tp1_then_break_even_scores_100(self):
        signal = {
            "signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 90, "take_profit": [110, 115, 120],
        }
        future = [
            {"low": 99, "high": 101},
            {"low": 100, "high": 111},
            {"low": 99.8, "high": 105},
        ]
        self.assertEqual(
            simulate_outcome(signal, future),
            {"outcome": "TP1_PROTECTED", "points": 100, "last_bar_index": 2},
        )

    def test_ambiguous_stop_and_target_resolves_to_stop(self):
        signal = {
            "signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 90, "take_profit": [110, 115, 120],
        }
        future = [
            {"low": 99, "high": 101},
            {"low": 89, "high": 111},
        ]
        self.assertEqual(simulate_outcome(signal, future), {"outcome": "SL", "points": -100, "last_bar_index": 1})

    def test_sell_tp1_then_break_even_scores_100(self):
        signal = {
            "signal": "SELL", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 110, "take_profit": [90, 85, 80],
        }
        future = [
            {"low": 99, "high": 101},
            {"low": 89, "high": 100},
            {"low": 95, "high": 100.2},
        ]
        self.assertEqual(
            simulate_outcome(signal, future),
            {"outcome": "TP1_PROTECTED", "points": 100, "last_bar_index": 2},
        )

    def test_sell_entry_candle_stop_is_counted_conservatively(self):
        signal = {
            "signal": "SELL", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 110, "take_profit": [90, 85, 80],
        }
        fill_bar_hits_entry_and_stop = [{"low": 89, "high": 111}]
        self.assertEqual(
            simulate_outcome(signal, fill_bar_hits_entry_and_stop),
            {"outcome": "SL", "points": -100, "last_bar_index": 0},
        )

    def test_entry_candle_stop_is_counted_conservatively(self):
        signal = {
            "signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 90, "take_profit": [110, 115, 120],
        }
        fill_bar_hits_entry_and_stop = [{"low": 89, "high": 111}]
        self.assertEqual(
            simulate_outcome(signal, fill_bar_hits_entry_and_stop),
            {"outcome": "SL", "points": -100, "last_bar_index": 0},
        )

    def test_entry_candle_target_is_not_credited_without_tick_order(self):
        signal = {
            "signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 90, "take_profit": [110, 115, 120],
        }
        fill_bar_hits_entry_and_target = [{"low": 99, "high": 111}]
        self.assertEqual(
            simulate_outcome(signal, fill_bar_hits_entry_and_target),
            {"outcome": "UNRESOLVED", "points": 0, "last_bar_index": 0},
        )

    def test_unfilled_signal_is_not_counted_as_trade(self):
        signal = {
            "signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 90, "take_profit": [110, 115, 120],
        }
        future = [{"low": 102, "high": 103}]
        self.assertEqual(simulate_outcome(signal, future), {"outcome": "NOT_FILLED", "points": 0, "last_bar_index": None})


    def test_stop_distance_comparison_scores_full_stop_as_100_or_200_points(self):
        signal = {"signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5], "stop_loss": 90, "take_profit": [110, 115, 120]}
        future = [{"low": 99, "high": 101}, {"low": 79, "high": 105}]
        self.assertEqual(simulate_outcome(signal, future, stop_distance=10)["points"], -100)
        self.assertEqual(simulate_outcome(signal, future, stop_distance=20)["points"], -200)

    def test_tp2_protection_scores_150_points(self):
        signal = {"signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5], "stop_loss": 90, "take_profit": [110, 115, 120]}
        future = [{"low": 99, "high": 101}, {"low": 109, "high": 111}, {"low": 114, "high": 116}, {"low": 109.9, "high": 112}]
        self.assertEqual(simulate_outcome(signal, future), {"outcome": "TP2_PROTECTED", "points": 150, "last_bar_index": 3})

    def test_tp3_scores_200_points(self):
        signal = {"signal": "SELL", "entry": 100, "entry_zone": [99.5, 100.5], "stop_loss": 110, "take_profit": [90, 85, 80]}
        future = [{"low": 99, "high": 101}, {"low": 89, "high": 91}, {"low": 84, "high": 86}, {"low": 79, "high": 81}]
        self.assertEqual(simulate_outcome(signal, future), {"outcome": "TP3", "points": 200, "last_bar_index": 3})

    def test_engine_risk_levels_match_approved_fixed_price_distances(self):
        buy = calculate_risk_levels(2000, 7.5, "BUY")
        sell = calculate_risk_levels(2000, 7.5, "SELL")
        self.assertEqual(buy, (1990, [2010, 2015, 2020], 10))
        self.assertEqual(sell, (2010, [1990, 1985, 1980], 10))


    def test_replay_uses_closed_m5_candles_as_primary_decision_timeframe(self):
        base = datetime(2026, 3, 1, tzinfo=timezone.utc)

        def candle(stamp):
            return {
                "time": stamp.isoformat().replace("+00:00", "Z"),
                "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
            }

        m5 = [candle(base + timedelta(minutes=5 * i)) for i in range(293)]
        m15 = [candle(base - timedelta(hours=30) + timedelta(minutes=15 * i)) for i in range(240)]
        h1 = [candle(base - timedelta(hours=190) + timedelta(hours=i)) for i in range(220)]
        smc = {
            "confirmed": False, "bias": None, "confirmations": [],
            "m15_trigger_confirmations": [], "location_aligned": False,
            "h1_structure": {"bias": "NEUTRAL", "prior_bias": "NEUTRAL",
                             "high_trend": "UNKNOWN", "low_trend": "UNKNOWN",
                             "high_pivot_count": 0, "low_pivot_count": 0},
            "m5_structure": {"bias": "NEUTRAL"},
        }
        observed_windows = []
        observed_mtf = []

        def fake_analyze(candles, **kwargs):
            observed_windows.append(candles)
            observed_mtf.append(kwargs["mtf_candles"])
            return {"signal": "WAIT", "reason": "test wait", "base_setup": None,
                    "smc_ict": kwargs["smc_ict_data"]}

        data = {"M1": [], "M5": m5, "M15": m15, "H1": h1}
        with patch("smc_ict_backtest.analyze_smc_ict", return_value=smc), \
             patch("smc_ict_backtest.analyze_gold", side_effect=fake_analyze):
            result = run_backtest(data)

        # Six M5 decisions each run the baseline plus eight research variants.
        self.assertEqual(len(observed_windows), 6 * (1 + 8))
        self.assertTrue(all(len(window) == 288 for window in observed_windows))
        self.assertEqual(observed_windows[0][0]["time"], m5[0]["time"])
        self.assertEqual(observed_windows[0][-1]["time"], m5[287]["time"])
        self.assertTrue(all(len(item["H1"]) == 168 for item in observed_mtf))
        self.assertTrue(all(len(item["M15"]) == 192 for item in observed_mtf))
        self.assertTrue(all(len(item["M5"]) == 288 for item in observed_mtf))
        self.assertEqual(result["performance_diagnostics"]["decision_timeframe"], "M5")
        self.assertEqual(result["performance_diagnostics"]["m5_decisions_considered"], 6)


    def test_trade_risk_metrics_use_chronological_resolved_trades_only(self):
        trades = [
            {"decision_time_utc": "2026-01-01T00:00:00+00:00", "outcome": "TP2_PROTECTED", "points": 150},
            {"decision_time_utc": "2026-01-02T00:00:00+00:00", "outcome": "SL", "points": -100},
            {"decision_time_utc": "2026-01-03T00:00:00+00:00", "outcome": "SL", "points": -100},
            {"decision_time_utc": "2026-01-04T00:00:00+00:00", "outcome": "TP1_PROTECTED", "points": 100},
            {"decision_time_utc": "2026-01-05T00:00:00+00:00", "outcome": "UNRESOLVED", "points": 0},
            {"decision_time_utc": "2026-01-06T00:00:00+00:00", "outcome": "SL", "points": -100},
        ]
        metrics = calculate_trade_risk_metrics(trades)
        self.assertEqual(metrics["resolved_trades"], 5)
        self.assertEqual(metrics["net_points"], -50)
        self.assertEqual(metrics["max_drawdown_points"], 200)
        self.assertEqual(metrics["max_consecutive_losses"], 2)
        self.assertEqual(metrics["max_consecutive_wins"], 1)
        self.assertEqual(metrics["gross_profit_points"], 250)
        self.assertEqual(metrics["gross_loss_points"], 300)

    def test_gate_drop_trade_record_captures_first_touch_and_exit_close(self):
        decision = datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc)
        future = [
            {"time": "2026-03-01T10:00:00Z", "low": 99, "high": 100},
            {"time": "2026-03-01T10:05:00Z", "low": 89, "high": 100},
        ]
        signal = {
            "signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
            "stop_loss": 90, "take_profit": [110, 115, 120],
        }
        result = {"outcome": "SL", "points": -100, "last_bar_index": 1}
        record = build_replay_trade_record(decision, "BUY", signal, future, result)
        self.assertEqual(record["first_entry_zone_touch_candle_open_utc"], future[0]["time"])
        self.assertEqual(record["exit_candle_close_utc"], "2026-03-01T10:10:00+00:00")
        self.assertEqual(record["points"], -100)
        self.assertEqual(record["bars_from_first_zone_touch_to_resolution"], 2)


    def test_rsi_30_70_reversal_buy_requires_recent_oversold_and_close_above_previous_high(self):
        candles = [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}
            for _ in range(200)
        ]
        candles[-2] = {"open": 99.5, "high": 101.0, "low": 99.0, "close": 100.5}
        candles[-1] = {"open": 100.5, "high": 102.5, "low": 100.4, "close": 102.0}
        rsi_values = [None] * 196 + [28.0, 32.0, 35.0, 40.0]
        smc = {
            "confirmed": True, "bias": "BULLISH",
            "m15_trigger_confirmations": ["FVG_RETEST"],
            "location_aligned": True,
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        with patch("smc_ict_backtest.calculate_rsi_series", return_value=rsi_values):
            signal = build_rsi_30_70_reversal_signal(candles, {"atr": 2.0}, smc)
        self.assertIsNotNone(signal)
        self.assertEqual(signal["signal"], "BUY")
        self.assertEqual(signal["rsi_extreme_value"], 28.0)
        self.assertEqual(signal["reversal_confirmation"], "closed_m5_bullish_close_above_previous_high")
        self.assertEqual(signal["stop_loss"], signal["entry"] - 10.0)

    def test_rsi_30_70_reversal_sell_requires_recent_overbought_and_close_below_previous_low(self):
        candles = [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}
            for _ in range(200)
        ]
        candles[-2] = {"open": 100.5, "high": 101.0, "low": 99.0, "close": 99.5}
        candles[-1] = {"open": 99.5, "high": 99.6, "low": 97.5, "close": 98.0}
        rsi_values = [None] * 196 + [72.0, 68.0, 65.0, 60.0]
        smc = {
            "confirmed": True, "bias": "BEARISH",
            "m15_trigger_confirmations": ["BREAKER_BLOCK"],
            "location_aligned": True,
            "m5_structure": {"bias": "BEARISH", "bos": "BEARISH", "choch": None},
        }
        with patch("smc_ict_backtest.calculate_rsi_series", return_value=rsi_values):
            signal = build_rsi_30_70_reversal_signal(candles, {"atr": 2.0}, smc)
        self.assertIsNotNone(signal)
        self.assertEqual(signal["signal"], "SELL")
        self.assertEqual(signal["rsi_extreme_value"], 72.0)
        self.assertEqual(signal["reversal_confirmation"], "closed_m5_bearish_close_below_previous_low")
        self.assertEqual(signal["stop_loss"], signal["entry"] + 10.0)

    def test_local_mtf_reversal_accepts_counter_h1_direction_with_same_side_m15_m5(self):
        candles = [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}
            for _ in range(200)
        ]
        candles[-2] = {"open": 99.5, "high": 101.0, "low": 99.0, "close": 100.5}
        candles[-1] = {"open": 100.5, "high": 102.5, "low": 100.4, "close": 102.0}
        rsi_values = [None] * 196 + [28.0, 32.0, 35.0, 40.0]
        smc = {
            "ready": True,
            "bias": "BEARISH",
            "confirmed": False,
            "m15_liquidity_sweep": {"bullish": True, "bearish": False},
            "m15_fvg_retest": {"bullish": None, "bearish": None},
            "m15_ifvg": {"bullish": None, "bearish": None},
            "m15_order_block_retest": {"bullish": None, "bearish": None},
            "m15_breaker_block": {"bullish": None, "bearish": None},
            "m15_supply_demand": {"demand": None, "supply": None},
            "m5_structure": {"bias": "BULLISH", "bos": None, "choch": "BULLISH"},
        }
        with patch("smc_ict_backtest.calculate_rsi_series", return_value=rsi_values):
            signal = build_rsi_30_70_reversal_signal(
                candles, {"atr": 2.0}, smc, confirmation_policy="LOCAL_MTF"
            )
        self.assertIsNotNone(signal)
        self.assertEqual(signal["signal"], "BUY")
        self.assertEqual(signal["confirmation_policy"], "LOCAL_MTF")

    def test_local_mtf_reversal_rejects_wrong_direction_m15_or_missing_m5_break(self):
        smc = {
            "ready": True,
            "bias": "BEARISH",
            "m15_liquidity_sweep": {"bullish": False, "bearish": True},
            "m15_fvg_retest": {"bullish": None, "bearish": None},
            "m15_ifvg": {"bullish": None, "bearish": None},
            "m15_order_block_retest": {"bullish": None, "bearish": None},
            "m15_breaker_block": {"bullish": None, "bearish": None},
            "m15_supply_demand": {"demand": None, "supply": None},
            "m5_structure": {"bias": "BULLISH", "bos": None, "choch": "BULLISH"},
        }
        self.assertFalse(_has_directional_m15_reversal_trigger(smc, "BUY"))
        smc["m15_liquidity_sweep"]["bullish"] = True
        smc["m5_structure"]["choch"] = None
        self.assertFalse(
            build_rsi_30_70_reversal_signal(
                [{"open": 1, "high": 2, "low": 0, "close": 1}] * 200,
                {"atr": 1.0}, smc, confirmation_policy="LOCAL_MTF"
            ) is not None
        )

    def test_rsi_30_70_reversal_rejects_missing_price_break_or_smc_confirmation(self):
        candles = [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}
            for _ in range(200)
        ]
        candles[-2] = {"open": 99.5, "high": 101.0, "low": 99.0, "close": 100.5}
        candles[-1] = {"open": 100.5, "high": 100.9, "low": 100.2, "close": 100.8}
        rsi_values = [None] * 196 + [28.0, 32.0, 35.0, 40.0]
        smc = {
            "confirmed": True, "bias": "BULLISH",
            "m15_trigger_confirmations": ["FVG_RETEST"],
            "location_aligned": True,
            "m5_structure": {"bias": "BULLISH", "bos": "BULLISH", "choch": None},
        }
        with patch("smc_ict_backtest.calculate_rsi_series", return_value=rsi_values):
            self.assertIsNone(build_rsi_30_70_reversal_signal(candles, {"atr": 2.0}, smc))
            candles[-1]["close"] = 102.0
            smc["confirmed"] = False
            self.assertIsNone(build_rsi_30_70_reversal_signal(candles, {"atr": 2.0}, smc))


if __name__ == "__main__":
    unittest.main()

# Trigger validation for the research-only local-MTF RSI reversal variant.
