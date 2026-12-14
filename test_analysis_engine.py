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


if __name__=="__main__":
    unittest.main()
