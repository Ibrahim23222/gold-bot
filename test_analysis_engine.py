import unittest
from datetime import datetime, timedelta, timezone

import analysis_engine as engine


class RsiDivergenceTests(unittest.TestCase):
    def make_candles(self, lows, highs):
        return [{"low":low,"high":high} for low,high in zip(lows,highs)]

    def test_regular_bullish_divergence(self):
        candles=self.make_candles(
            [10,9,10,8,9,10,11],
            [11,10,11,10,11,12,13],
        )
        rsi=[50,30,50,35,50,50,50]
        result=engine.calculate_rsi_divergence(candles,rsi,lookback=20,pivot_span=1)
        self.assertTrue(result["regular_bullish"])
        self.assertFalse(result["hidden_bullish"])

    def test_hidden_bullish_divergence(self):
        candles=self.make_candles(
            [10,8,10,9,10,11,12],
            [11,10,11,10,11,12,13],
        )
        rsi=[50,35,50,30,50,50,50]
        result=engine.calculate_rsi_divergence(candles,rsi,lookback=20,pivot_span=1)
        self.assertTrue(result["hidden_bullish"])
        self.assertFalse(result["regular_bullish"])

    def test_regular_bearish_divergence(self):
        candles=self.make_candles(
            [9,10,9,11,10,9,8],
            [10,11,10,12,11,10,9],
        )
        rsi=[50,60,50,55,50,50,50]
        result=engine.calculate_rsi_divergence(candles,rsi,lookback=20,pivot_span=1)
        self.assertTrue(result["regular_bearish"])
        self.assertFalse(result["hidden_bearish"])

    def test_hidden_bearish_divergence(self):
        candles=self.make_candles(
            [9,10,9,11,10,9,8],
            [10,12,10,11,10,9,8],
        )
        rsi=[50,65,50,70,50,50,50]
        result=engine.calculate_rsi_divergence(candles,rsi,lookback=20,pivot_span=1)
        self.assertTrue(result["hidden_bearish"])
        self.assertFalse(result["regular_bearish"])

    def test_rsi_series_last_value_matches_existing_rsi(self):
        closes=[100,101,100,102,101,103,102,104,103,105,104,106,105,107,106,108,107,109,108,110,109]
        series=engine.calculate_rsi_series(closes,period=14)
        self.assertEqual(series[-1],engine.calculate_rsi(closes,period=14))

    def test_insufficient_or_misaligned_data_returns_false_flags(self):
        result=engine.calculate_rsi_divergence([],[],lookback=20,pivot_span=1)
        self.assertEqual(result,{
            "regular_bullish":False,
            "hidden_bullish":False,
            "regular_bearish":False,
            "hidden_bearish":False,
        })


class M5EntryAnalysisTests(unittest.TestCase):
    def test_primary_indicators_use_m5_and_regime_uses_m15(self):
        from unittest.mock import patch

        m5_start = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
        m15_start = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
        m5 = [
            {"time": (m5_start + timedelta(minutes=5 * i)).isoformat(),
             "open": 1000.0 + i, "high": 1002.0 + i,
             "low": 999.0 + i, "close": 1001.0 + i}
            for i in range(200)
        ]
        m15 = [
            {"time": (m15_start + timedelta(minutes=15 * i)).isoformat(),
             "open": 900.0 + i, "high": 902.0 + i,
             "low": 899.0 + i, "close": 901.0 + i}
            for i in range(200)
        ]
        mtf = {"H1": [], "M15": m15, "M5": m5}
        with (
            patch.object(engine, "calculate_ema", side_effect=[1010, 1005, 995, 990, 985, 1010, 1005]) as ema,
            patch.object(engine, "calculate_rsi", return_value=60) as rsi,
            patch.object(engine, "calculate_rsi_series", return_value=[50] * 200) as rsi_series,
            patch.object(engine, "calculate_rsi_divergence", return_value={}) as divergence,
            patch.object(engine, "calculate_atr", return_value=2) as atr,
            patch.object(engine, "calculate_adx", return_value={"adx": 30, "plus_di": 30, "minus_di": 10}) as adx,
        ):
            engine.analyze_gold(
                m5,
                mtf_candles=mtf,
                smc_ict_data={"ready": True, "confirmed": False, "bias": "NEUTRAL", "confirmations": []},
            )

        m5_closes = [candle["close"] for candle in m5]
        m15_closes = [candle["close"] for candle in m15]
        self.assertEqual(ema.call_args_list[0].args[0], m5_closes)
        self.assertEqual(ema.call_args_list[4].args[0], m5_closes)
        self.assertEqual(ema.call_args_list[5].args[0], m15_closes)
        self.assertEqual(rsi.call_args.args[0], m5_closes)
        self.assertEqual(rsi_series.call_args.args[0], m5_closes)
        self.assertEqual(divergence.call_args.args[0], m5)
        self.assertEqual(atr.call_args.args[0], m5)
        self.assertEqual(adx.call_args_list[0].args[0], m5)
        self.assertEqual(adx.call_args_list[1].args[0], m15)


class SmcIctSignalGateTests(unittest.TestCase):
    def _analyze(self, smc, **threshold_overrides):
        from unittest.mock import patch
        candles = [{"open": 999, "high": 1001, "low": 998, "close": 1000} for _ in range(200)]
        # Five calls serve the primary entry-timeframe indicators; two more serve
        # the descriptive M15 Market Regime EMA pair.
        with patch.object(engine, "calculate_ema", side_effect=[
            1010, 1005, 995, 990, 985, 1010, 1005
        ]), \
             patch.object(engine, "calculate_rsi", return_value=60), \
             patch.object(engine, "calculate_rsi_series", return_value=[50] * 200), \
             patch.object(engine, "calculate_rsi_divergence", return_value={}), \
             patch.object(engine, "calculate_atr", return_value=2), \
             patch.object(engine, "calculate_adx", return_value={
                 "adx": 30, "plus_di": 30, "minus_di": 10,
             }):
            return engine.analyze_gold(
                candles, smc_ict_data=smc, **threshold_overrides
            )

    def test_relaxed_adx_and_rsi_thresholds_are_opt_in_only(self):
        from unittest.mock import patch
        smc = {
            "ready": True, "confirmed": True, "bias": "BULLISH",
            "confirmations": ["LIQUIDITY_SWEEP", "M5_BOS", "DISCOUNT"],
        }
        with patch.object(engine, "calculate_ema", side_effect=[
            1010, 1005, 995, 990, 985, 1010, 1005
        ] * 2), \
             patch.object(engine, "calculate_rsi", return_value=51), \
             patch.object(engine, "calculate_rsi_series", return_value=[50] * 200), \
             patch.object(engine, "calculate_rsi_divergence", return_value={}), \
             patch.object(engine, "calculate_atr", return_value=2), \
             patch.object(engine, "calculate_adx", return_value={
                 "adx": 19, "plus_di": 30, "minus_di": 10,
             }):
            baseline = engine.analyze_gold(
                [{"open": 999, "high": 1001, "low": 998, "close": 1000} for _ in range(200)],
                smc_ict_data=smc,
            )
            relaxed = engine.analyze_gold(
                [{"open": 999, "high": 1001, "low": 998, "close": 1000} for _ in range(200)],
                smc_ict_data=smc,
                adx_minimum=18,
                rsi_buy_range=(50, 70),
            )
        self.assertEqual(baseline["signal"], "WAIT")
        self.assertEqual(relaxed["signal"], "BUY")

    def test_market_regime_fallback_labels_primary_m5_correctly(self):
        result = self._analyze({
            "ready": True, "confirmed": False, "bias": "NEUTRAL",
            "confirmations": [],
        })
        self.assertEqual(result["market_regime"]["timeframe"], "M5")

    def test_trend_setup_without_smc_ict_confirmation_stays_wait(self):
        result = self._analyze({
            "ready": True, "confirmed": False, "bias": "BULLISH",
            "confirmations": [],
        })
        self.assertEqual(result["base_setup"], "BUY")
        self.assertEqual(result["signal"], "WAIT")
        gates = result["diagnostics"]["entry_gates"]["BUY"]
        self.assertTrue(gates["ema_alignment"])
        self.assertTrue(gates["price_above_ema50"])
        self.assertTrue(gates["adx_at_least_minimum"])
        self.assertTrue(gates["plus_di_above_minus_di"])
        self.assertTrue(gates["rsi_in_range"])
        self.assertTrue(gates["m5_candle_bullish"])
        self.assertFalse(result["diagnostics"]["smc_ict_gate"]["confirmed"])

    def test_buy_requires_bullish_smc_ict_confirmation(self):
        result = self._analyze({
            "ready": True, "confirmed": True, "bias": "BULLISH",
            "confirmations": ["LIQUIDITY_SWEEP", "M5_BOS", "DISCOUNT"],
        })
        self.assertEqual(result["signal"], "BUY")
        self.assertEqual(result["stop_loss"], 990.0)
        self.assertEqual(result["take_profit"], [1010.0, 1015.0, 1020.0])
        self.assertTrue(result["diagnostics"]["entry_gates"]["BUY"]["base_setup"])
        self.assertTrue(result["diagnostics"]["smc_ict_gate"]["bias_aligned_buy"])

    def test_opposite_smc_ict_bias_blocks_buy(self):
        result = self._analyze({
            "ready": True, "confirmed": True, "bias": "BEARISH",
            "confirmations": ["LIQUIDITY_SWEEP", "M5_BOS", "PREMIUM"],
        })
        self.assertEqual(result["signal"], "WAIT")


    def test_sell_adx_diagnostic_uses_overridden_minimum(self):
        from unittest.mock import patch
        candles = [
            {"open": 981, "high": 982, "low": 979, "close": 980}
            for _ in range(200)
        ]
        with (
            patch.object(engine, "calculate_ema", side_effect=[
                990, 995, 1000, 1005, 1010, 1010, 1005
            ]),
            patch.object(engine, "calculate_rsi", return_value=40),
            patch.object(engine, "calculate_rsi_series", return_value=[50] * 200),
            patch.object(engine, "calculate_rsi_divergence", return_value={}),
            patch.object(engine, "calculate_atr", return_value=2),
            patch.object(engine, "calculate_adx", return_value={
                "adx": 19, "plus_di": 10, "minus_di": 30,
            }),
        ):
            result = engine.analyze_gold(
                candles,
                smc_ict_data={"ready": True, "confirmed": False, "bias": "NEUTRAL"},
                adx_minimum=18,
                rsi_sell_range=(30, 50),
            )
        self.assertEqual(result["base_setup"], "SELL")
        self.assertTrue(
            result["diagnostics"]["entry_gates"]["SELL"]["adx_at_least_minimum"]
        )

    def test_fast_ema_alignment_is_opt_in_and_keeps_ema200_side_filter(self):
        from unittest.mock import patch
        candles = [
            {"open": 999, "high": 1001, "low": 998, "close": 1000}
            for _ in range(200)
        ]
        smc = {
            "ready": True, "confirmed": True, "bias": "BULLISH",
            "confirmations": ["LIQUIDITY_SWEEP", "M5_BOS"],
        }
        with (
            patch.object(engine, "calculate_ema", side_effect=[
                1010, 1005, 995, 1000, 990, 1010, 1005,
                1010, 1005, 995, 1000, 990, 1010, 1005,
            ]),
            patch.object(engine, "calculate_rsi", return_value=60),
            patch.object(engine, "calculate_rsi_series", return_value=[50] * 200),
            patch.object(engine, "calculate_rsi_divergence", return_value={}),
            patch.object(engine, "calculate_atr", return_value=2),
            patch.object(engine, "calculate_adx", return_value={
                "adx": 30, "plus_di": 30, "minus_di": 10,
            }),
        ):
            strict = engine.analyze_gold(candles, smc_ict_data=smc)
            fast = engine.analyze_gold(
                candles, smc_ict_data=smc,
                ema_alignment_mode="FAST_WITH_200",
            )
        self.assertEqual(strict["signal"], "WAIT")
        self.assertEqual(fast["signal"], "BUY")
        self.assertTrue(fast["diagnostics"]["entry_gates"]["BUY"]["ema_alignment"])
        self.assertEqual(fast["diagnostics"]["ema_alignment_mode"], "FAST_WITH_200")

    def test_fast_ema_alignment_still_requires_price_above_ema200(self):
        from unittest.mock import patch
        candles = [
            {"open": 999, "high": 1001, "low": 998, "close": 980}
            for _ in range(200)
        ]
        with (
            patch.object(engine, "calculate_ema", side_effect=[
                1010, 1005, 995, 1000, 990, 1010, 1005,
            ]),
            patch.object(engine, "calculate_rsi", return_value=60),
            patch.object(engine, "calculate_rsi_series", return_value=[50] * 200),
            patch.object(engine, "calculate_rsi_divergence", return_value={}),
            patch.object(engine, "calculate_atr", return_value=2),
            patch.object(engine, "calculate_adx", return_value={
                "adx": 30, "plus_di": 30, "minus_di": 10,
            }),
        ):
            result = engine.analyze_gold(
                candles,
                smc_ict_data={"ready": True, "confirmed": True, "bias": "BULLISH"},
                ema_alignment_mode="FAST_WITH_200",
            )
        self.assertEqual(result["base_setup"], "NONE")
        self.assertEqual(result["signal"], "WAIT")


class EntryDiagnosticsWarmupTests(unittest.TestCase):
    def test_insufficient_m5_history_reports_warmup_without_indicators(self):
        candles = [{"open": 1, "high": 2, "low": 0.5, "close": 1.5} for _ in range(199)]
        result = engine.analyze_gold(candles)
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["diagnostics"]["blocked_at"], "M5_HISTORY_WARMUP")
        self.assertEqual(result["diagnostics"]["received_closed_candles"], 199)
        self.assertFalse(result["diagnostics"]["indicators_calculated"])


if __name__=="__main__":
    unittest.main()
