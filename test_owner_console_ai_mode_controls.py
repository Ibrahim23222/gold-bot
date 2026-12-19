import unittest
from types import SimpleNamespace

from ai_analyst.mode_controller import AIMode, ai_mode_controller
from owner_console import _apply_ai_mode_request


class OwnerConsoleAIModeControlTests(unittest.TestCase):
    def setUp(self):
        ai_mode_controller.set_mode(AIMode.OFF)

    def tearDown(self):
        ai_mode_controller.set_mode(AIMode.OFF)

    @staticmethod
    def owner_update(user_id=123456, chat_type="private"):
        return SimpleNamespace(
            effective_user=SimpleNamespace(id=user_id),
            effective_chat=SimpleNamespace(type=chat_type),
        )

    def test_private_owner_can_switch_all_modes(self):
        update = self.owner_update()
        for mode in ("OFF", "SHADOW", "PRIMARY"):
            with self.subTest(mode=mode):
                snapshot = _apply_ai_mode_request(update, 123456, mode)
                self.assertEqual(snapshot.mode.value, mode)

    def test_non_owner_cannot_change_mode(self):
        with self.assertRaises(PermissionError):
            _apply_ai_mode_request(self.owner_update(user_id=999), 123456, "SHADOW")
        self.assertEqual(ai_mode_controller.get_mode(), AIMode.OFF)

    def test_group_chat_cannot_change_mode(self):
        with self.assertRaises(PermissionError):
            _apply_ai_mode_request(self.owner_update(chat_type="group"), 123456, "PRIMARY")
        self.assertEqual(ai_mode_controller.get_mode(), AIMode.OFF)

    def test_invalid_mode_is_rejected_without_state_change(self):
        with self.assertRaises(ValueError):
            _apply_ai_mode_request(self.owner_update(), 123456, "ENABLE_TRADING")
        self.assertEqual(ai_mode_controller.get_mode(), AIMode.OFF)


if __name__ == "__main__":
    unittest.main()
