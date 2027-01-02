import json
import tempfile
import unittest
from pathlib import Path

import sanitize_state_review
from legacy_state_importer import validate_legacy_state


class SanitizeStateReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "gold_ai_state.json"
        self.output = self.root / "gold_ai_state.sanitized-review.json"
        self.state = {
            "active_trade": {
                "direction": "BUY", "entry": 2001, "entry_zone": [2000, 2002],
                "stop_loss": 1991, "current_stop": 1991,
                "targets": [2011, 2016, 2021], "next_target": 0,
                "protection_stage": 0,
                "message_ids": {"-1001234567890": 98765, "-1009988776655": 87654},
                "public_forward_events": {"a" * 64: {"status": "completed", "vip_result_message_id": 55555, "public_forward_message_id": 66666}},
            },
            "last_signal_candle": "2026-12-14T10:00:00Z",
            "public_signals_sent": 1,
            "public_signals_date": "2026-12-14",
        }
        self.source.write_text(json.dumps(self.state), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_copy_redacts_telegram_ids_and_preserves_validated_trade_state(self):
        original = self.source.read_bytes()
        result = sanitize_state_review.create_sanitized_review_copy(
            str(self.source), str(self.output))
        sanitized_text = self.output.read_text(encoding="utf-8")
        sanitized = json.loads(sanitized_text)
        self.assertTrue(result["review_only"])
        self.assertFalse(result["source_modified"])
        self.assertEqual(result["redacted_message_id_entries"], 4)
        self.assertNotIn("-1001234567890", sanitized_text)
        self.assertNotIn("98765", sanitized_text)
        self.assertNotIn("55555", sanitized_text)
        self.assertNotIn("66666", sanitized_text)
        event = next(iter(sanitized["active_trade"]["public_forward_events"].values()))
        self.assertEqual(event, {"status": "completed", "vip_result_message_id": 1, "public_forward_message_id": 1})
        self.assertEqual(sanitized["active_trade"]["message_ids"],
                         {"channel_1": 1, "channel_2": 2})
        self.assertEqual(sanitized["active_trade"]["entry"], 2001.0)
        self.assertEqual(validate_legacy_state(sanitized)["active_trade"]["direction"], "BUY")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

    def test_refuses_to_overwrite_existing_output(self):
        self.output.write_text("keep", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            sanitize_state_review.create_sanitized_review_copy(
                str(self.source), str(self.output))
        self.assertEqual(self.output.read_text(encoding="utf-8"), "keep")

    def test_refuses_source_symlink(self):
        link = self.root / "state-link.json"
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            sanitize_state_review.create_sanitized_review_copy(
                str(link), str(self.output))

    def test_refuses_source_as_output(self):
        with self.assertRaises(ValueError):
            sanitize_state_review.create_sanitized_review_copy(
                str(self.source), str(self.source))


if __name__ == "__main__":
    unittest.main()
