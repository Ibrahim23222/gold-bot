import unittest
from unittest.mock import AsyncMock, patch

from ai_analyst.mode_controller import AIMode, AIModeController
from ai_analyst.runtime import apply_ai_mode


class AIModeRuntimeIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.controller = AIModeController(AIMode.OFF)
        self.deterministic = {"signal": "BUY", "entry": 2600.0}

    async def test_off_returns_deterministic_result_without_ai_or_data_validation(self):
        with patch("ai_analyst.runtime.build_analyst_context") as build, \
             patch("ai_analyst.runtime.run_biquote_shadow_assessment", new_callable=AsyncMock) as run:
            result = await apply_ai_mode(
                self.deterministic, [], None, as_of_utc="2026-12-19T10:00:00Z",
                controller=self.controller,
            )
        self.assertIs(result, self.deterministic)
        build.assert_not_called()
        run.assert_not_awaited()

    async def test_shadow_blocks_without_official_coverage_and_keeps_base_signal(self):
        self.controller.set_mode(AIMode.SHADOW)
        events = []
        result = await apply_ai_mode(
            self.deterministic, [], {"D1": []},
            as_of_utc="2026-12-19T10:00:00Z",
            controller=self.controller, recorder=events.append,
        )
        self.assertIs(result, self.deterministic)
        self.assertEqual(events[0]["status"], "AI_BLOCKED")
        self.assertEqual(events[0]["reason"], "SESSION_COVERAGE_NOT_VERIFIED")
        self.assertFalse(events[0]["published"])

    async def test_primary_blocks_to_wait_without_official_coverage(self):
        self.controller.set_mode(AIMode.PRIMARY)
        result = await apply_ai_mode(
            self.deterministic, [], {"D1": []},
            as_of_utc="2026-12-19T10:00:00Z",
            controller=self.controller,
        )
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["ai_status"], "AI_BLOCKED")

    async def test_primary_never_turns_ai_direction_into_live_signal(self):
        self.controller.set_mode(AIMode.PRIMARY)
        context = {"source_quality": {"complete": True}}
        event = {"status": "ANALYST_PROPOSAL_ONLY", "direction": "BUY",
                 "decision": {"direction": "BUY"}, "published": False,
                 "trade_execution": False}
        with patch("ai_analyst.runtime.build_analyst_context", return_value=context), \
             patch("ai_analyst.runtime.run_biquote_shadow_assessment", new_callable=AsyncMock,
                   return_value=event) as run:
            result = await apply_ai_mode(
                self.deterministic, [], {"D1": []},
                as_of_utc="2026-12-19T10:00:00Z",
                coverage_report={"complete": True},
                controller=self.controller,
            )
        run.assert_awaited_once()
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["ai_proposed_direction"], "BUY")


if __name__ == "__main__":
    unittest.main()
