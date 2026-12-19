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


def verified_context():
    snapshot = context()
    names = ("D1", "H1", "M15", "M5", "M1")
    snapshot["source_quality"] = {
        "complete": True,
        "gaps_detected": False,
        "verification": "session-calendar coverage verified",
        "calendar_version": "fixture-calendar-v1",
        "timeframes": {
            name: {
                "timeframe": name,
                "complete": True,
                "gaps_detected": False,
                "calendar_version": "fixture-calendar-v1",
                "expected_count": 10,
                "observed_count": 10,
            }
            for name in names
        },
    }
    return snapshot


def eligible_status(**overrides):
    status = {
        "analysis_eligible": True,
        "calendar_verified": True,
        "spread": 0.5,
        "reason": "LIVE_QUOTE",
    }
    status.update(overrides)
    return status


def decision():
    return AnalystDecision(
        direction="BUY", confidence=72.0, market_bias="BULLISH",
        setup_name="SMC confirmation", timeframe_alignment="ALIGNED",
        evidence=("H1 bullish structure",), risks=("Volatility",),
        missing_data=(), rationale="Test-only advisory proposal",
    )


class ShadowModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_shadow_records_decision_without_publish_or_execution(self):
        analyzer = AsyncMock(return_value=decision())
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

    async def test_unverified_market_calendar_blocks_biquote_shadow(self):
        analyzer = AsyncMock(return_value=decision())
        result = await run_biquote_shadow_assessment(
            verified_context(), analyzer=analyzer,
            status_fetcher=lambda: eligible_status(calendar_verified=False),
            max_spread_usd=0.8,
        )
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertEqual(result["reason"], "SESSION_CALENDAR_NOT_VERIFIED")
        self.assertEqual(result["direction"], "WAIT")
        self.assertFalse(result["published"])
        self.assertFalse(result["trade_execution"])
        analyzer.assert_not_awaited()

    async def test_missing_session_coverage_blocks_biquote_shadow(self):
        analyzer = AsyncMock(return_value=decision())
        result = await run_biquote_shadow_assessment(
            context(), analyzer=analyzer,
            status_fetcher=lambda: eligible_status(),
            max_spread_usd=0.8,
        )
        self.assertEqual(result["status"], "SHADOW_BLOCKED")
        self.assertEqual(result["reason"], "SESSION_COVERAGE_REPORT_MISSING_OR_INCOMPLETE")
        analyzer.assert_not_awaited()

    async def test_spread_limit_must_be_explicit(self):
        analyzer = AsyncMock(return_value=decision())
        result = await run_biquote_shadow_assessment(
            verified_context(), analyzer=analyzer,
            status_fetcher=lambda: eligible_status(),
        )
        self.assertEqual(result["reason"], "SPREAD_LIMIT_NOT_CONFIGURED")
        analyzer.assert_not_awaited()

    async def test_spread_above_limit_blocks_biquote_shadow(self):
        analyzer = AsyncMock(return_value=decision())
        result = await run_biquote_shadow_assessment(
            verified_context(), analyzer=analyzer,
            status_fetcher=lambda: eligible_status(spread=0.81),
            max_spread_usd=0.8,
        )
        self.assertEqual(result["reason"], "SPREAD_TOO_WIDE")
        analyzer.assert_not_awaited()

    async def test_validated_gates_allow_advisory_shadow_only(self):
        analyzer = AsyncMock(return_value=decision())
        result = await run_biquote_shadow_assessment(
            verified_context(), analyzer=analyzer,
            status_fetcher=lambda: eligible_status(),
            max_spread_usd=0.8,
        )
        self.assertEqual(result["direction"], "BUY")
        self.assertEqual(result["spread_limit_usd"], 0.8)
        self.assertFalse(result["published"])
        self.assertFalse(result["trade_execution"])
        analyzer.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
