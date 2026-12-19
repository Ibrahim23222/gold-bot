import unittest
from unittest.mock import AsyncMock

from ai_analyst.shadow_mode import run_shadow_assessment, run_biquote_shadow_assessment
from ai_analyst.schemas import AnalystDecision


def context():
    stamp = "2026-12-18T10:00:00Z"
    candle = {
        "timestamp_utc": stamp, "is_closed": True,
        "open": 2600.0, "high": 2605.0, "low": 2595.0, "close": 2601.0,
    }
    return {
        "symbol": "XAUUSD", "as_of_utc": stamp,
        "timeframes": {name: [dict(candle) for _ in range(5)] for name in ("D1", "H1", "M15", "M5")},
        "technical_indicators": {}, "smc_ict": {},
        "source_quality": {"complete": True, "gaps_detected": False},
    }


class ShadowModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_shadow_records_decision_without_publish_or_execution(self):
        decision = AnalystDecision(
            direction="BUY", confidence=72.0, market_bias="BULLISH",
            setup_name="SMC confirmation", timeframe_alignment="ALIGNED",
            evidence=("H1 bullish structure",), risks=("Volatility",),
            missing_data=(), rationale="Test-only advisory proposal",
        )
        analyzer = AsyncMock(return_value=decision)
        records = []
        result = await run_shadow_assessment(context(), analyzer=analyzer, recorder=records.append)
        self.assertEqual(result["mode"], "SHADOW")
        self.assertEqual(result["direction"], "BUY")
        self.assertFalse(result["published"])
        self.assertFalse(result["trade_execution"])
        self.assertEqual(records, [result])
        analyzer.assert_awaited_once()

    async def test_analyst_failure_fails_closed_to_wait(self):
        analyzer = AsyncMock(side_effect=RuntimeError("provider detail"))
        result = await run_shadow_assessment(context(), analyzer=analyzer)
        self.assertEqual(result["direction"], "WAIT")
        self.assertEqual(result["status"], "SHADOW_ERROR")
        self.assertFalse(result["published"])
        self.assertNotIn("provider detail", result["reason"])


if __name__ == "__main__":
    unittest.main()
