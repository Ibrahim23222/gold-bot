"""Tests for the isolated AI mode controller."""
import os
import unittest
from unittest.mock import patch

from ai_analyst.mode_controller import AIMode, AIModeController


class AIModeControllerTests(unittest.TestCase):
    def test_default_mode_is_off(self):
        controller = AIModeController()
        self.assertEqual(controller.get_mode(), AIMode.OFF)
        self.assertFalse(controller.should_run_analysis())
        self.assertFalse(controller.may_use_ai_proposal())

    def test_shadow_runs_analysis_but_never_authorizes_proposal(self):
        controller = AIModeController("SHADOW")
        self.assertTrue(controller.should_run_analysis())
        self.assertFalse(controller.may_use_ai_proposal())

    def test_primary_allows_proposal_for_separate_safety_gate_only(self):
        controller = AIModeController(AIMode.PRIMARY)
        self.assertTrue(controller.should_run_analysis())
        self.assertTrue(controller.may_use_ai_proposal())

    def test_modes_can_be_switched_without_recreating_controller(self):
        controller = AIModeController("OFF")
        controller.set_mode("SHADOW")
        self.assertEqual(controller.get_mode(), AIMode.SHADOW)
        controller.set_mode("PRIMARY")
        self.assertTrue(controller.may_use_ai_proposal())
        controller.set_mode("OFF")
        self.assertFalse(controller.should_run_analysis())

    def test_invalid_runtime_mode_is_rejected_without_changing_current_mode(self):
        controller = AIModeController("SHADOW")
        with self.assertRaises(ValueError):
            controller.set_mode("LIVE_TRADING")
        self.assertEqual(controller.get_mode(), AIMode.SHADOW)

    def test_invalid_environment_mode_fails_closed_to_off(self):
        with patch.dict(os.environ, {"GOLD_AI_MODE": "UNKNOWN"}):
            controller = AIModeController.from_environment()
        self.assertEqual(controller.get_mode(), AIMode.OFF)

    def test_environment_mode_is_loaded(self):
        with patch.dict(os.environ, {"GOLD_AI_MODE": "shadow"}):
            controller = AIModeController.from_environment()
        self.assertEqual(controller.get_mode(), AIMode.SHADOW)


if __name__ == "__main__":
    unittest.main()
