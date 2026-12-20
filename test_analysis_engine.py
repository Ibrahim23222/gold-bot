import unittest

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


class SmcIctSignalGateTests(unittest.TestCase):
    def _analyze(self, smc):
        from unittest.mock import patch
        candles = [{"open": 999, "high": 1001, "low": 998, "close": 1000} for _ in range(200)]
        # Five calls serve the original M1 indicators; two more serve the
        # descriptive Market Regime EMA pair.
        with patch.object(engine, "calculate_ema", side_effect=[
            1010, 1005, 995, 990, 985, 1010, 1005
        ]), \\
             patch.object(engine, "calculate_rsi", return_value=60), \\
             patch.object(engine, "calculate_rsi_series", return_value=[50] * 200), \\
             patch.object(engine, "calculate_rsi_divergence", return_value={}), \\
             patch.object(engine, "calculate_atr", return_value=2), \\
             patch.object(engine, "calculate_adx", return_value={
                 "adx": 30, "plus_di": 30, "minus_di": 10,
             }):
            return engine.analyze_gold(candles, smc_ict_data=smc)

    def test_trend_setup_without_smc_ict_confirmation_stays_wait(self):
        result = self._analyze({
            "ready": True, "confirmed": False, "bias": "BULLISH",
            "confirmations": [],
        })
        self.assertEqual(result["base_setup"], "BUY")
        self.assertEqual(result["signal"], "WAIT")

    def test_buy_requires_bullish_smc_ict_confirmation(self):
        result = self._analyze({
            "ready": True, "confirmed": True, "bias": "BULLISH",
            "confirmations": ["LIQUIDITY_SWEEP", "M5_BOS", "DISCOUNT"],
        })
        self.assertEqual(result["signal"], "BUY")
        self.assertEqual(result["stop_loss"], 990.0)
        self.assertEqual(result["take_profit"], [1010.0, 1015.0, 1020.0])

    def test_opposite_smc_ict_bias_blocks_buy(self):
        result = self._analyze({
            "ready": True, "confirmed": True, "bias": "BEARISH",
            "confirmations": ["LIQUIDITY_SWEEP", "M5_BOS", "PREMIUM"],
        })
        self.assertEqual(result["signal"], "WAIT")


if __name__=="__main__":
    unittest.main()
