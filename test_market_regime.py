import unittest

from market_regime import analyze_market_regime


def make_candles(count=80, step=0.2):
    rows = []
    price = 2000.0
    for index in range(count):
        opening = price
        close = price + step
        rows.append({
            "open": opening,
            "high": max(opening, close) + 0.1,
            "low": min(opening, close) - 0.1,
            "close": close,
        })
        price = close
    return rows


class MarketRegimeTests(unittest.TestCase):
    def test_strong_bullish_trend(self):
        result = analyze_market_regime(
            make_candles(), {"adx": 31, "plus_di": 28, "minus_di": 9}, 201, 200
        )
        self.assertEqual(result["regime"], "TRENDING")
        self.assertEqual(result["direction"], "BULLISH")
        self.assertTrue(result["ready"])

    def test_strong_bearish_trend(self):
        result = analyze_market_regime(
            make_candles(step=-0.2),
            {"adx": 29, "plus_di": 8, "minus_di": 27}, 199, 200
        )
        self.assertEqual(result["regime"], "TRENDING")
        self.assertEqual(result["direction"], "BEARISH")

    def test_low_adx_is_ranging(self):
        result = analyze_market_regime(
            make_candles(), {"adx": 14, "plus_di": 15, "minus_di": 14}, 200, 200
        )
        self.assertEqual(result["regime"], "RANGING")

    def test_intermediate_adx_is_choppy(self):
        result = analyze_market_regime(
            make_candles(), {"adx": 21, "plus_di": 18, "minus_di": 17}, 200, 200
        )
        self.assertEqual(result["regime"], "CHOPPY")

    def test_missing_or_invalid_data_fails_closed(self):
        self.assertEqual(analyze_market_regime([], {} )["regime"], "UNKNOWN")
        bad = make_candles()
        bad[-1]["close"] = float("nan")
        self.assertFalse(analyze_market_regime(
            bad, {"adx": 30, "plus_di": 20, "minus_di": 10}, 201, 200
        )["ready"])

    def test_high_volatility_is_reported_separately(self):
        data = make_candles()
        for candle in data[-20:]:
            candle["high"] += 1.5
            candle["low"] -= 1.5
        result = analyze_market_regime(
            data, {"adx": 30, "plus_di": 20, "minus_di": 10}, 201, 200
        )
        self.assertEqual(result["volatility"], "HIGH")


if __name__ == "__main__":
    unittest.main()
