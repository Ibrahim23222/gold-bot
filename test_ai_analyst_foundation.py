import unittest

from biquote_timeframes import parse_closed_timeframe
from ai_analyst.decision_engine import assess_for_review
from ai_analyst.market_context import InvalidMarketContext, validate_market_context
from ai_analyst.schemas import InvalidAnalystOutput, validate_decision
from ai_analyst.cost_tracker import make_usage_record


def valid_context():
    candle = {
        "timestamp_utc": "2026-12-18T12:00:00Z",
        "is_closed": True,
        "open": 2600.0,
        "high": 2605.0,
        "low": 2598.0,
        "close": 2602.0,
    }
    return {
        "symbol": "XAUUSD",
        "as_of_utc": "2026-12-18T12:01:00Z",
        "timeframes": {name: [dict(candle) for _ in range(5)] for name in ("D1", "H1", "M15", "M5")},
        "technical_indicators": {"rsi": 52.0},
        "smc_ict": {"bias": "NEUTRAL"},
        "source_quality": {"complete": True, "gaps_detected": False},
    }


def valid_decision(**updates):
    value = {
        "direction": "BUY",
        "confidence": 72,
        "market_bias": "BULLISH",
        "setup_name": "pullback continuation",
        "timeframe_alignment": "ALIGNED",
        "evidence": ["H1 structure is bullish"],
        "risks": ["M5 momentum is slowing"],
        "missing_data": [],
        "rationale": "The supplied evidence supports a bullish proposal.",
    }
    value.update(updates)
    return value


class TestAIAnalystFoundation(unittest.TestCase):
    def test_valid_context_passes(self):
        self.assertEqual(validate_market_context(valid_context())["symbol"], "XAUUSD")

    def test_wrong_symbol_fails_closed(self):
        context = valid_context()
        context["symbol"] = "BTCUSD"
        with self.assertRaises(InvalidMarketContext):
            validate_market_context(context)

    def test_unclosed_candle_fails_closed(self):
        context = valid_context()
        context["timeframes"]["M5"][0]["is_closed"] = False
        with self.assertRaises(InvalidMarketContext):
            validate_market_context(context)

    def test_source_gap_fails_closed(self):
        context = valid_context()
        context["source_quality"]["gaps_detected"] = True
        with self.assertRaises(InvalidMarketContext):
            validate_market_context(context)

    def test_valid_decision(self):
        decision = validate_decision(valid_decision())
        self.assertEqual(decision.direction, "BUY")

    def test_unknown_output_field_rejected(self):
        payload = valid_decision()
        payload["entry_price"] = 2600
        with self.assertRaises(InvalidAnalystOutput):
            validate_decision(payload)

    def test_missing_data_forces_wait(self):
        payload = valid_decision(direction="WAIT", missing_data=["M15 feed unavailable"])
        self.assertEqual(validate_decision(payload).direction, "WAIT")
        with self.assertRaises(InvalidAnalystOutput):
            validate_decision(valid_decision(missing_data=["M15 feed unavailable"]))

    def test_conflicting_timeframes_do_not_authorize(self):
        decision = validate_decision(valid_decision(timeframe_alignment="CONFLICTING"))
        result = assess_for_review(decision)
        self.assertEqual(result.status, "REVIEW_REQUIRED")
        self.assertEqual(result.direction, "WAIT")

    def test_proposal_is_not_trade_authorization(self):
        result = assess_for_review(validate_decision(valid_decision()))
        self.assertEqual(result.status, "ANALYST_PROPOSAL_ONLY")

    def test_usage_does_not_assume_pricing(self):
        usage = make_usage_record("configured-model", 100, 25)
        self.assertEqual(usage.total_tokens, 125)

    def test_daily_candles_are_supported_and_closed(self):
        payload = {
            "symbol": "XAUUSD",
            "interval": "1d",
            "bars": [
                {"openTime": f"2026-12-{day:02d}T00:00:00Z",
                 "open": 2600, "high": 2610, "low": 2590, "close": 2605,
                 "isOpen": False}
                for day in range(1, 22)
            ],
        }
        candles = parse_closed_timeframe(payload, interval="1d", minimum=20)
        self.assertEqual(len(candles), 21)
        self.assertTrue(candles[0]["time"].endswith("Z"))

    def test_daily_candle_must_start_at_utc_midnight(self):
        payload = {
            "symbol": "XAUUSD", "interval": "1d",
            "bars": [
                {"openTime": "2026-12-18T01:00:00Z",
                 "open": 2600, "high": 2610, "low": 2590, "close": 2605,
                 "isOpen": False}
            ] * 20,
        }
        with self.assertRaises(ValueError):
            parse_closed_timeframe(payload, interval="1d", minimum=1)

    def test_five_minute_candle_alignment_allows_non_hour_boundary(self):
        payload = {
            "symbol": "XAUUSD", "interval": "5m",
            "bars": [
                {"openTime": f"2026-12-18T12:{minute:02d}:00Z",
                 "open": 2600, "high": 2610, "low": 2590, "close": 2605,
                 "isOpen": False}
                for minute in (5, 10, 15, 20, 25, 30, 35, 40, 45, 50)
            ],
        }
        candles = parse_closed_timeframe(payload, interval="5m", minimum=10)
        self.assertEqual(len(candles), 10)


if __name__ == "__main__":
    unittest.main()
