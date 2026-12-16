# Regression coverage for conservative entry fills and single-position replay.
import unittest
from datetime import datetime, timezone

from analysis_engine import calculate_risk_levels
from smc_ict_backtest import closed_asof, closed_bar_end_index, decision_in_window, simulate_outcome


class SmcIctBacktestTests(unittest.TestCase):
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

if __name__ == "__main__":
    unittest.main()
