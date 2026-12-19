import unittest

from smart_early_exit import evaluate_smart_early_exit


def candles(rows):
    return [
        {"open": o, "high": h, "low": l, "close": c}
        for o, h, l, c in rows
    ]


class SmartEarlyExitTests(unittest.TestCase):
    def trade(self, **updates):
        value = {
            "direction": "BUY", "entry": 2000.0,
            "targets": [2010.0, 2015.0, 2020.0],
            "next_target": 0, "protection_stage": 0,
            "early_exit_best_price": 2006.0,
        }
        value.update(updates)
        return value

    def test_buy_exits_with_profit_pullback_and_two_confirmations(self):
        bars = candles([
            (2005.0, 2006.0, 2004.0, 2005.5),
            (2005.5, 2005.7, 2003.8, 2004.2),
            (2004.2, 2004.4, 2002.8, 2003.0),
        ])
        result = evaluate_smart_early_exit(self.trade(), bars, 2004.0)
        self.assertTrue(result["should_exit"])
        self.assertGreaterEqual(len(result["confirmations"]), 2)

    def test_single_confirmation_does_not_exit(self):
        bars = candles([
            (2005.0, 2006.0, 2004.0, 2005.5),
            (2005.5, 2006.0, 2004.5, 2005.8),
            (2005.8, 2006.0, 2004.8, 2005.0),
        ])
        result = evaluate_smart_early_exit(self.trade(), bars, 2004.0)
        self.assertFalse(result["should_exit"])

    def test_no_exit_without_minimum_profit_or_pullback(self):
        bars = candles([
            (2005, 2006, 2004, 2005.5),
            (2005.5, 2005.7, 2003.8, 2004.2),
            (2004.2, 2004.4, 2002.8, 2003.0),
        ])
        self.assertFalse(evaluate_smart_early_exit(self.trade(), bars, 2001.0)["should_exit"])
        self.assertFalse(evaluate_smart_early_exit(self.trade(), bars, 2005.0)["should_exit"])

    def test_tp1_or_protection_disables_early_exit(self):
        bars = candles([
            (2005, 2006, 2004, 2005.5),
            (2005.5, 2005.7, 2003.8, 2004.2),
            (2004.2, 2004.4, 2002.8, 2003.0),
        ])
        self.assertFalse(evaluate_smart_early_exit(
            self.trade(next_target=1), bars, 2004.0
        )["should_exit"])
        self.assertFalse(evaluate_smart_early_exit(
            self.trade(protection_stage=1), bars, 2004.0
        )["should_exit"])

    def test_sell_direction(self):
        trade = self.trade(
            direction="SELL", entry=2000.0,
            targets=[1990.0, 1985.0, 1980.0],
            early_exit_best_price=1994.0,
        )
        bars = candles([
            (1995.0, 1996.0, 1994.0, 1994.5),
            (1994.5, 1996.2, 1994.3, 1995.8),
            (1995.8, 1997.2, 1995.5, 1997.0),
        ])
        result = evaluate_smart_early_exit(trade, bars, 1996.0)
        self.assertTrue(result["should_exit"])


if __name__ == "__main__":
    unittest.main()
