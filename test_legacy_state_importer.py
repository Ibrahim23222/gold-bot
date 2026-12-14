import unittest
from legacy_state_importer import validate_legacy_state


class LegacyStateImporterTests(unittest.TestCase):
    def valid_state(self):
        return {
            "active_trade": {
                "direction": "BUY", "entry": 2001, "entry_zone": [2000, 2002],
                "stop_loss": 1991, "current_stop": 1991,
                "targets": [2011, 2016, 2021], "next_target": 0,
                "protection_stage": 0, "message_ids": {"-100123": 1001},
            },
            "last_signal_candle": "2026-12-14T10:00:00+00:00",
            "public_signals_sent": 2, "public_signals_date": "2026-12-14",
        }

    def test_valid_active_trade_is_read_only_preview(self):
        result = validate_legacy_state(self.valid_state())
        self.assertEqual(result["migration_mode"], "READ_ONLY_PREVIEW")
        self.assertEqual(result["active_trade"]["message_ids"]["-100123"], 1001)
        self.assertEqual(result["public_signals_sent"], 2)

    def test_missing_trade_field_fails_closed(self):
        state = self.valid_state()
        del state["active_trade"]["message_ids"]
        with self.assertRaises(ValueError):
            validate_legacy_state(state)

    def test_malformed_or_naive_candle_time_fails_closed(self):
        for stamp in ("2026-12-14T10:00:00", "not-a-date"):
            state = self.valid_state()
            state["last_signal_candle"] = stamp
            with self.assertRaises(ValueError):
                validate_legacy_state(state)

    def test_inconsistent_trade_levels_fail_closed(self):
        state = self.valid_state()
        state["active_trade"]["targets"] = [2016, 2011, 2021]
        with self.assertRaises(ValueError):
            validate_legacy_state(state)

    def test_invalid_message_id_fails_closed(self):
        state = self.valid_state()
        state["active_trade"]["message_ids"]["-100123"] = "1001"
        with self.assertRaises(ValueError):
            validate_legacy_state(state)

    def test_unknown_top_level_key_fails_closed(self):
        state = self.valid_state()
        state["unexpected"] = True
        with self.assertRaises(ValueError):
            validate_legacy_state(state)


if __name__ == "__main__":
    unittest.main()
