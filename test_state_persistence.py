import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import state_persistence
from state_persistence import PersistenceError, atomic_write_json


class AtomicStatePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "gold_ai_state.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_success_replaces_file_with_complete_utf8_json(self):
        self.path.write_text('{"old": true}', encoding="utf-8")
        atomic_write_json(str(self.path), {"status": "جاهز", "count": 2})
        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")),
            {"status": "جاهز", "count": 2},
        )
        self.assertEqual(list(Path(self.tmp.name).glob("*.tmp")), [])

    def test_replace_failure_raises_and_preserves_previous_state(self):
        original = '{"active_trade": {"entry": 2000}}'
        self.path.write_text(original, encoding="utf-8")
        with mock.patch.object(
            state_persistence.os, "replace", side_effect=OSError("disk error")
        ):
            with self.assertRaises(PersistenceError):
                atomic_write_json(str(self.path), {"active_trade": None})
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)
        self.assertEqual(list(Path(self.tmp.name).glob(".*.tmp")), [])

    def test_non_finite_json_values_are_rejected_without_replacing_state(self):
        original = '{"count": 1}'
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaises(PersistenceError):
            atomic_write_json(str(self.path), {"price": float("nan")})
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)


    def test_failure_marker_blocks_startup_until_owner_removes_it(self):
        state_persistence.write_failure_marker(str(self.path), "disk write failed")
        with self.assertRaises(PersistenceError):
            state_persistence.ensure_no_failure_marker(str(self.path))
        marker = state_persistence.failure_marker_path(str(self.path))
        marker.unlink()
        state_persistence.ensure_no_failure_marker(str(self.path))

    def test_failure_marker_write_is_atomic_json_and_redacts_reason(self):
        state_persistence.write_failure_marker(
            str(self.path), "Authorization: Bearer TEST_SECRET / private path"
        )
        marker = state_persistence.failure_marker_path(str(self.path))
        payload = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(payload["status"], "PERSISTENCE_FAILURE")
        self.assertEqual(
            payload["reason"],
            "Trading halted; owner reconciliation is required",
        )
        self.assertNotIn("TEST_SECRET", marker.read_text(encoding="utf-8"))
        self.assertNotIn("Authorization", marker.read_text(encoding="utf-8"))

    def test_guard_latches_after_first_failure_and_never_resets(self):
        guard = state_persistence.TradingPersistenceGuard()
        guard.ensure_ready()
        original_error = OSError("disk unavailable")
        guard.trip(original_error)
        self.assertTrue(guard.failed)
        with self.assertRaises(PersistenceError) as caught:
            guard.ensure_ready()
        self.assertIs(caught.exception.__cause__, original_error)
        guard.trip(RuntimeError("later error"))
        with self.assertRaises(PersistenceError):
            guard.ensure_ready()

    def test_write_failure_is_not_silently_swallowed(self):
        with mock.patch.object(
            state_persistence.os, "fsync", side_effect=OSError("fsync failed")
        ):
            with self.assertRaises(PersistenceError):
                atomic_write_json(str(self.path), {"count": 1})
        self.assertFalse(self.path.exists())
        self.assertEqual(list(Path(self.tmp.name).glob(".*.tmp")), [])




    def test_dangling_failure_marker_symlink_still_blocks_startup(self):
        marker = state_persistence.failure_marker_path(str(self.path))
        marker.symlink_to(Path(self.tmp.name) / "missing-marker-target")
        with self.assertRaises(PersistenceError):
            state_persistence.ensure_no_failure_marker(str(self.path))


if __name__ == "__main__":
    unittest.main()
