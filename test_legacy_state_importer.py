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

    def test_current_stop_must_match_protection_stage(self):
        state = self.valid_state()
        state["active_trade"]["current_stop"] = 2001
        with self.assertRaises(ValueError):
            validate_legacy_state(state)

    def test_tp1_protection_state_is_valid(self):
        state = self.valid_state()
        state["active_trade"]["current_stop"] = 2001
        state["active_trade"]["next_target"] = 1
        state["active_trade"]["protection_stage"] = 1
        result = validate_legacy_state(state)
        self.assertEqual(result["active_trade"]["protection_stage"], 1)

    def test_tp2_protection_state_is_valid(self):
        state = self.valid_state()
        state["active_trade"]["current_stop"] = 2011
        state["active_trade"]["next_target"] = 2
        state["active_trade"]["protection_stage"] = 2
        result = validate_legacy_state(state)
        self.assertEqual(result["active_trade"]["current_stop"], 2011.0)

    def test_active_trade_requires_last_signal_candle(self):
        state = self.valid_state()
        state["last_signal_candle"] = None
        with self.assertRaises(ValueError):
            validate_legacy_state(state)

    def test_public_count_requires_date(self):
        state = self.valid_state()
        state["public_signals_date"] = None
        with self.assertRaises(ValueError):
            validate_legacy_state(state)


    def test_unknown_active_trade_key_fails_closed(self):
        state = self.valid_state()
        state["active_trade"]["unexpected_runtime_field"] = "unknown"
        with self.assertRaises(ValueError):
            validate_legacy_state(state)




class PublicForwardEventStateTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "active_trade": {
                "direction": "BUY", "entry": 2001.0,
                "entry_zone": [2000.0, 2002.0], "stop_loss": 1991.0,
                "current_stop": 1991.0, "targets": [2011.0, 2016.0, 2021.0],
                "next_target": 0, "protection_stage": 0,
                "message_ids": {"-100vip": 101},
            },
            "last_signal_candle": "2026-12-14T10:00:00+00:00",
            "public_signals_sent": 2,
            "public_signals_date": "2026-12-14",
        }
        self.event_key = "a" * 64

    def test_completed_public_forward_event_is_preserved(self):
        self.state["active_trade"]["public_forward_events"] = {
            self.event_key: {
                "status": "completed",
                "vip_result_message_id": 501,
                "public_forward_message_id": 601,
            }
        }
        result = validate_legacy_state(self.state)
        self.assertEqual(
            result["active_trade"]["public_forward_events"][self.event_key]["public_forward_message_id"],
            601,
        )

    def test_in_flight_event_is_preserved_for_startup_reconciliation_gate(self):
        self.state["active_trade"]["public_forward_events"] = {
            self.event_key: {"status": "in_flight"}
        }
        result = validate_legacy_state(self.state)
        self.assertEqual(
            result["active_trade"]["public_forward_events"][self.event_key]["status"],
            "in_flight",
        )

    def test_entry_delivery_status_is_validated(self):
        self.state["active_trade"]["entry_delivery_status"] = "pending"
        result = validate_legacy_state(self.state)
        self.assertEqual(result["active_trade"]["entry_delivery_status"], "pending")
        self.state["active_trade"]["entry_delivery_status"] = "bad"
        with self.assertRaises(ValueError):
            validate_legacy_state(self.state)

    def test_live_ledger_trade_id_is_preserved_and_validated(self):
        state = LegacyStateImporterTests().valid_state()
        state["active_trade"]["ledger_trade_id"] = 42
        preview = validate_legacy_state(state)
        self.assertEqual(preview["active_trade"]["ledger_trade_id"], 42)

    def test_invalid_live_ledger_trade_id_fails_closed(self):
        state = LegacyStateImporterTests().valid_state()
        state["active_trade"]["ledger_trade_id"] = True
        with self.assertRaises(ValueError):
            validate_legacy_state(state)

    def test_invalid_public_forward_event_is_rejected(self):
        self.state["active_trade"]["public_forward_events"] = {
            self.event_key: {"status": "completed", "vip_result_message_id": 0,
                             "public_forward_message_id": 601}
        }
        with self.assertRaises(ValueError):
            validate_legacy_state(self.state)


if __name__ == "__main__":
    unittest.main()
