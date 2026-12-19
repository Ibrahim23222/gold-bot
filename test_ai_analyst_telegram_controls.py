import unittest
from types import SimpleNamespace
from ai_analyst.telegram_controls import _is_authorized


class AIModeTelegramAuthorizationTests(unittest.TestCase):
    def test_only_configured_owner_in_private_chat_is_authorized(self):
        allowed = SimpleNamespace(
            effective_user=SimpleNamespace(id=123),
            effective_chat=SimpleNamespace(type="private"),
        )
        self.assertTrue(_is_authorized(allowed, 123))

    def test_other_user_is_rejected(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=456),
            effective_chat=SimpleNamespace(type="private"),
        )
        self.assertFalse(_is_authorized(update, 123))

    def test_group_chat_is_rejected_even_for_owner(self):
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=123),
            effective_chat=SimpleNamespace(type="group"),
        )
        self.assertFalse(_is_authorized(update, 123))


if __name__ == "__main__":
    unittest.main()
