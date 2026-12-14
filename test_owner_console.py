import unittest
from types import SimpleNamespace

import owner_console


class OwnerConsoleTests(unittest.TestCase):
    def update(self,user_id,chat_type="private"):
        return SimpleNamespace(
            effective_user=SimpleNamespace(id=user_id),
            effective_chat=SimpleNamespace(type=chat_type),
        )

    def test_only_owner_in_private_chat_passes_gate(self):
        self.assertTrue(owner_console._is_owner(self.update(9001),9001))
        self.assertFalse(owner_console._is_owner(self.update(7001),9001))
        self.assertFalse(owner_console._is_owner(self.update(9001,"group"),9001))
        self.assertFalse(owner_console._is_owner(self.update(9001,"channel"),9001))

    def test_retry_confirmation_requires_exact_manual_phrase(self):
        self.assertTrue(owner_console._retry_confirmation_matches(
            owner_console.RETRY_CONFIRMATION_TEXT))
        self.assertTrue(owner_console._retry_confirmation_matches(
            "  "+owner_console.RETRY_CONFIRMATION_TEXT+"  "))
        self.assertFalse(owner_console._retry_confirmation_matches("yes"))
        self.assertFalse(owner_console._retry_confirmation_matches(
            "I_CONFIRMED_NOT_SENT"))
        self.assertFalse(owner_console._retry_confirmation_matches(None))

    def test_invalid_owner_id_rejected_before_handler_registration(self):
        with self.assertRaises(ValueError):
            owner_console.register_owner_console(object(),0)


    def test_console_lists_uncertain_trade_notifications_with_owner_actions(self):
        import sys
        import types
        from unittest import mock

        class Button:
            def __init__(self, text, callback_data=None):
                self.text = text
                self.callback_data = callback_data

        class Markup:
            def __init__(self, inline_keyboard):
                self.inline_keyboard = inline_keyboard

        telegram_stub = types.ModuleType("telegram")
        telegram_stub.InlineKeyboardButton = Button
        telegram_stub.InlineKeyboardMarkup = Markup
        uncertain = [{
            "id": 77, "trade_id": 12, "channel_type": "vip",
            "notification_type": "entry", "message_text": "BUY XAUUSD",
            "attempts": 1, "last_error": "response lost",
        }]
        with mock.patch.dict(sys.modules, {"telegram": telegram_stub}), \
             mock.patch.object(owner_console, "_dashboard_text", return_value="dashboard"), \
             mock.patch.object(owner_console.admin_panel, "list_payment_requests", return_value=[]), \
             mock.patch.object(owner_console.vip_membership, "list_uncertain_invite_actions", return_value=[]), \
             mock.patch.object(owner_console.report_scheduler, "list_uncertain_deliveries", return_value=[]), \
             mock.patch.object(owner_console.trade_outbox, "list_uncertain_notifications", return_value=uncertain):
            text, markup = owner_console._console_view(9001)

        self.assertIn("إشعارات الصفقات غير المؤكدة", text)
        self.assertIn("BUY XAUUSD", text)
        self.assertNotIn("response lost", text)
        self.assertIn("تفاصيل الخطأ مخفية", text)
        callbacks = {
            button.callback_data
            for row in markup.inline_keyboard
            for button in row
            if button.callback_data
        }
        self.assertIn("trade:sent:77", callbacks)
        self.assertIn("trade:retry:77", callbacks)


if __name__=="__main__":
    unittest.main(verbosity=2)
