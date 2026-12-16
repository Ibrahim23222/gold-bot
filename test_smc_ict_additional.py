import unittest

import smc_ict


def candles(rows):
    return [{"open": o, "high": h, "low": l, "close": c} for o, h, l, c in rows]


class SmcIctAdditionalTests(unittest.TestCase):
    def test_bullish_breaker_requires_bearish_origin_and_retest(self):
        data = candles([
            (10, 10.5, 9.5, 10), (10, 10.6, 9.6, 10.2),
            (10, 11, 9, 9.5), (9.6, 10.2, 9.2, 9.8),
            (10.8, 12, 10.7, 11.8), (11.8, 12.2, 11.5, 12),
            (12, 12.3, 11.7, 12.1), (11.2, 11.9, 10.9, 11.5),
        ])
        self.assertEqual(smc_ict.detect_breaker_block(data)["bullish"], [9.0, 11.0])

    def test_bearish_breaker_requires_bullish_origin_and_retest(self):
        data = candles([
            (10, 10.5, 9.5, 10), (10, 10.6, 9.6, 10.2),
            (9.5, 11, 9.4, 10.8), (10.7, 10.9, 10, 10.5),
            (9.2, 9.3, 8, 8.5), (8.5, 8.8, 7.9, 8.2),
            (8.2, 8.5, 7.8, 8), (9.5, 9.7, 8.4, 8.5),
        ])
        self.assertEqual(smc_ict.detect_breaker_block(data)["bearish"], [9.4, 11.0])


if __name__ == "__main__":
    unittest.main()
