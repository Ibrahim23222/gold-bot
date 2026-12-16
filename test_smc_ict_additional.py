import unittest

import smc_ict


def candles(rows):
    return [{"open": o, "high": h, "low": l, "close": c} for o, h, l, c in rows]


class SmcIctAdditionalTests(unittest.TestCase):
    def test_bullish_breaker_requires_bullish_origin_and_retest(self):
        data = candles([
            (10, 10.5, 9.5, 10), (10, 10.6, 9.6, 10.2),
            (11, 11, 9, 9.5), (9.6, 10.2, 9.2, 9.8),
            (10.8, 12, 10.7, 11.8), (11.8, 12.2, 11.5, 12),
            (12, 12.3, 11.7, 12.1), (11.2, 11.9, 10.9, 11.5),
        ])
        self.assertEqual(smc_ict.detect_breaker_block(data)["bullish"], [9.0, 11.0])

    def test_bearish_breaker_requires_bearish_origin_and_retest(self):
        data = candles([
            (10, 10.5, 9.5, 10), (10, 10.6, 9.6, 10.2),
            (9.4, 11, 9.4, 10.5), (10.7, 10.9, 10, 10.5),
            (9.2, 9.3, 8, 8.5), (8.5, 8.8, 7.9, 8.2),
            (8.2, 8.5, 7.8, 8), (9.5, 9.7, 8.4, 8.5),
        ])
        self.assertEqual(smc_ict.detect_breaker_block(data)["bearish"], [9.4, 11.0])


    def test_bullish_order_block_persists_after_displacement(self):
        data = candles([
            (10, 11, 9.8, 10.5), (10.5, 11.5, 10.3, 11),
            (11, 11.2, 9.8, 10), (10.1, 13.5, 10, 13),
            (13, 13.3, 12.2, 12.8),
        ])
        self.assertEqual(smc_ict.detect_order_block(data)["bullish"], [9.8, 11.2])

    def test_bearish_order_block_persists_after_displacement(self):
        data = candles([
            (10, 11, 9.8, 10.5), (10.5, 11.5, 10.3, 11),
            (10, 11.2, 9.8, 11), (10.9, 11, 8.2, 8.5),
            (8.5, 9, 8.1, 8.3),
        ])
        self.assertEqual(smc_ict.detect_order_block(data)["bearish"], [9.8, 11.2])

    def test_invalidated_bullish_order_block_is_not_returned(self):
        data = candles([
            (10, 11, 9.8, 10.5), (10.5, 11.5, 10.3, 11),
            (11, 11.2, 9.8, 10), (10.1, 13.5, 10, 13),
            (9.7, 10, 9.4, 9.5),
        ])
        self.assertIsNone(smc_ict.detect_order_block(data)["bullish"])

    def test_bullish_market_structure_requires_higher_high_and_higher_low(self):
        data = candles([
            (9, 10, 8, 9.5), (9.5, 12, 9, 11.5),
            (11, 11, 8.5, 9), (10.5, 13, 10, 12.5),
            (12, 12, 9.5, 10), (12, 14, 11, 13.5),
            (13, 15, 12, 14),
        ])
        result = smc_ict.detect_market_structure(data, span=1)
        self.assertEqual(result["prior_bias"], "BULLISH")
        self.assertEqual(result["bias"], "BULLISH")
        self.assertEqual(result["bos"], "BULLISH")

    def test_bearish_market_structure_requires_lower_high_and_lower_low(self):
        data = candles([
            (20.5, 22, 20, 21), (18.5, 21, 18, 20.5),
            (21, 21.5, 19, 19), (17.5, 20, 17, 18),
            (20, 20.5, 18, 18), (16.5, 19, 16, 18),
            (16, 18, 15, 16.5),
        ])
        result = smc_ict.detect_market_structure(data, span=1)
        self.assertEqual(result["prior_bias"], "BEARISH")
        self.assertEqual(result["bias"], "BEARISH")
        self.assertEqual(result["bos"], "BEARISH")

if __name__ == "__main__":
    unittest.main()
