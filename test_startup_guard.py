import json
import tempfile
import unittest
from pathlib import Path

from startup_guard import StartupStateBlocked, require_valid_startup_state, start_hold_enabled


class StartupGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "gold_ai_state.json"

    def tearDown(self):
        self.tmp.cleanup()

    def valid_state(self):
        return {
            "active_trade": {
                "direction": "BUY", "entry": 2001, "entry_zone": [2000, 2002],
                "stop_loss": 1991, "current_stop": 1991,
                "targets": [2011, 2016, 2021], "next_target": 0,
                "protection_stage": 0, "message_ids": {"-100123": 1001},
            },
            "last_signal_candle": "2026-12-14T10:00:00Z",
            "public_signals_sent": 1,
            "public_signals_date": "2026-12-14",
        }

    def test_start_hold_is_fail_closed_and_requires_explicit_release(self):
        self.assertTrue(start_hold_enabled("1"))
        self.assertTrue(start_hold_enabled("true"))
        self.assertTrue(start_hold_enabled("unexpected"))
        self.assertFalse(start_hold_enabled("0"))
        self.assertFalse(start_hold_enabled("false"))
        self.assertFalse(start_hold_enabled(""))

    def test_missing_state_blocks_by_default(self):
        with self.assertRaises(StartupStateBlocked):
            require_valid_startup_state(self.path)

    def test_missing_state_allowed_only_with_explicit_fresh_install_flag(self):
        result = require_valid_startup_state(self.path, allow_missing=True)
        self.assertEqual(result["startup_mode"], "EXPLICIT_EMPTY_INSTALL")
        self.assertTrue(result["trading_start_allowed"])
        self.assertFalse(self.path.exists())

    def test_valid_active_trade_state_passes_without_modifying_source(self):
        original = json.dumps(self.valid_state())
        self.path.write_text(original, encoding="utf-8")
        result = require_valid_startup_state(self.path)
        self.assertEqual(result["startup_mode"], "VALIDATED_EXISTING_STATE")
        self.assertEqual(result["active_trade"]["entry"], 2001.0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_incomplete_active_trade_blocks_startup(self):
        state = self.valid_state()
        del state["active_trade"]["current_stop"]
        self.path.write_text(json.dumps(state), encoding="utf-8")
        with self.assertRaises(StartupStateBlocked):
            require_valid_startup_state(self.path)

    def test_malformed_json_blocks_startup(self):
        self.path.write_text('{"active_trade":', encoding="utf-8")
        with self.assertRaises(StartupStateBlocked):
            require_valid_startup_state(self.path)

    def test_unknown_path_type_blocks_startup(self):
        self.path.mkdir()
        with self.assertRaises(StartupStateBlocked):
            require_valid_startup_state(self.path)

    def test_allow_missing_requires_boolean(self):
        with self.assertRaises(ValueError):
            require_valid_startup_state(self.path, allow_missing=1)




    def test_symlinked_state_file_blocks_even_when_target_is_valid(self):
        target = Path(self.tmp.name) / "real-state.json"
        target.write_text(json.dumps(self.valid_state()), encoding="utf-8")
        self.path.symlink_to(target)
        with self.assertRaises(StartupStateBlocked):
            require_valid_startup_state(self.path)

    def test_dangling_state_symlink_is_not_treated_as_fresh_install(self):
        self.path.symlink_to(Path(self.tmp.name) / "missing-target.json")
        with self.assertRaises(StartupStateBlocked):
            require_valid_startup_state(self.path, allow_missing=True)


if __name__ == "__main__":
    unittest.main()
