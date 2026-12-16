import unittest

import smc_ict


def candles(rows):
    return [{"open": o, "high": h, "low": l, "close": c} for o, h, l, c in rows]


class SmcIctTests(unittest.TestCase):
    def test_bullish_fvg(self):
        data = candles([(10, 11, 9, 10.5), (10.5, 13, 10, 12.5), (12, 14, 12, 13)])
        self.assertEqual(smc_ict.detect_fvg(data)["bullish"], [11.0, 12.0])

    def test_bearish_fvg(self):
        data = candles([(12, 13, 11, 12), (11, 12, 9, 9.5), (9, 10, 8, 8.5)])
        self.assertEqual(smc_ict.detect_fvg(data)["bearish"], [10.0, 11.0])


    def test_bullish_ifvg_requires_close_through_and_retest(self):
        data = candles([
            (11, 12, 10, 11), (11, 11.5, 10.5, 11),
            (8.5, 9, 7, 8), (10, 11, 9.8, 10.5),
            (10.4, 10.8, 9.9, 10.6),
        ])
        self.assertEqual(smc_ict.detect_ifvg(data)["bullish"], [9.0, 10.0])

    def test_bearish_ifvg_requires_close_through_and_retest(self):
        data = candles([
            (9, 10, 8, 9), (9, 10, 8.5, 9.5),
            (12, 13, 12, 12.5), (11, 12, 10.5, 11),
            (11.2, 12.1, 10.8, 11),
        ])
        self.assertEqual(smc_ict.detect_ifvg(data)["bearish"], [10.0, 12.0])

    def test_premium_discount(self):
        data = candles([(10, 12, 8, 9)] * 5)
        self.assertEqual(smc_ict.premium_discount(data)["zone"], "DISCOUNT")

    def test_invalid_or_missing_timeframes_fail_closed(self):
        result = smc_ict.analyze_smc_ict([], [], [])
        self.assertFalse(result["ready"])
        self.assertFalse(result.get("confirmed", False))

    def test_liquidity_sweep_rejects_below_swing_low(self):
        data = candles([
            (10, 11, 9, 10), (10, 10.5, 8, 9), (9, 10, 8.5, 9.5),
            (9.5, 10.2, 9, 10), (10, 10.5, 9.5, 10),
            (10, 10.2, 7.5, 9.8),
        ])
        result = smc_ict.detect_liquidity_sweep(data, span=1)
        self.assertTrue(result["bullish"])


if __name__ == "__main__":
    unittest.main()
