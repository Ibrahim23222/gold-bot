import asyncio
from datetime import datetime, timedelta, timezone
import sys
import types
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

    def test_pending_message_and_rejection_prompts_expire_after_five_minutes(self):
        now=datetime.now(timezone.utc)
        context=SimpleNamespace(user_data={
            "owner_console_trade_sent_requested_at":(now-timedelta(minutes=6)).isoformat(),
            "owner_console_report_sent_requested_at":(now-timedelta(minutes=2)).isoformat(),
            "owner_console_reject_payment_requested_at":(now-timedelta(minutes=7)).isoformat(),
            "owner_console_retry_requested_at":(now-timedelta(minutes=1)).isoformat(),
        })
        self.assertFalse(owner_console._pending_input_is_fresh(context,"owner_console_trade_sent",now=now))
        self.assertTrue(owner_console._pending_input_is_fresh(context,"owner_console_report_sent",now=now))
        self.assertFalse(owner_console._pending_input_is_fresh(context,"owner_console_reject_payment",now=now))
        self.assertFalse(owner_console._pending_input_is_fresh(context,"missing",now=now))
        context.user_data["owner_console_report_sent_requested_at"]="2026-12-14T08:00:00"
        self.assertFalse(owner_console._pending_input_is_fresh(context,"owner_console_report_sent",now=now))

    def test_invalid_owner_id_rejected_before_handler_registration(self):
        with self.assertRaises(ValueError):
            owner_console.register_owner_console(object(),0)


    def test_retry_actions_require_manual_phrase_before_backend_call(self):
        from unittest import mock

        class Filter:
            def __and__(self, other): return self
            def __invert__(self): return self

        telegram_stub=types.ModuleType("telegram")
        telegram_stub.Update=object
        ext_stub=types.ModuleType("telegram.ext")
        ext_stub.CommandHandler=lambda command,callback: SimpleNamespace(callback=callback)
        ext_stub.CallbackQueryHandler=lambda callback,**kwargs: SimpleNamespace(callback=callback)
        ext_stub.MessageHandler=lambda filters,callback: SimpleNamespace(callback=callback)
        ext_stub.ContextTypes=SimpleNamespace(DEFAULT_TYPE=object)
        ext_stub.filters=SimpleNamespace(TEXT=Filter(),COMMAND=Filter())
        telegram_stub.ext=ext_stub

        class Application:
            def __init__(self): self.handlers=[]
            def add_handler(self,handler): self.handlers.append(handler)

        application=Application()
        with mock.patch.dict(sys.modules,{"telegram":telegram_stub,"telegram.ext":ext_stub}):
            owner_console.register_owner_console(application,9001)
        callback=next(h.callback for h in application.handlers
                      if h.callback.__name__=="callbacks")
        message_handler=next(h.callback for h in application.handlers
                             if h.callback.__name__=="rejection_reason")

        async def no_op(*args,**kwargs): return None
        context=SimpleNamespace(user_data={})
        for kind,backend in (
            ("trade",owner_console.trade_outbox.authorize_uncertain_retry),
            ("report",owner_console.report_scheduler.reconcile_uncertain_delivery),
            ("vip",owner_console.vip_membership.reconcile_uncertain_invite),
        ):
            context.user_data.clear()
            query=SimpleNamespace(data=f"{kind}:retry:77",answer=no_op,
                                  edit_message_text=no_op)
            update=SimpleNamespace(callback_query=query,
                effective_user=SimpleNamespace(id=9001),
                effective_chat=SimpleNamespace(type="private"))
            with mock.patch.object(
                owner_console.trade_outbox if kind=="trade" else
                owner_console.report_scheduler if kind=="report" else
                owner_console.vip_membership,
                "authorize_uncertain_retry" if kind=="trade" else
                "reconcile_uncertain_delivery" if kind=="report" else
                "reconcile_uncertain_invite",
                return_value={"status":"retryable"}) as action:
                asyncio.run(callback(update,context))
                self.assertIn(f"owner_console_{kind}_retry_id",context.user_data)
                wrong=SimpleNamespace(effective_user=SimpleNamespace(id=9001),
                    effective_chat=SimpleNamespace(type="private"),
                    effective_message=SimpleNamespace(text="yes",reply_text=no_op))
                asyncio.run(message_handler(wrong,context))
                action.assert_not_called()
                context.user_data["owner_console_retry_requested_at"]=(
                    datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat()
                stale=SimpleNamespace(effective_user=SimpleNamespace(id=9001),
                    effective_chat=SimpleNamespace(type="private"),
                    effective_message=SimpleNamespace(
                        text=owner_console.RETRY_CONFIRMATION_TEXT,reply_text=no_op))
                asyncio.run(message_handler(stale,context))
                action.assert_not_called()
                self.assertNotIn(f"owner_console_{kind}_retry_id",context.user_data)
                query.data=f"{kind}:retry:77"
                asyncio.run(callback(update,context))
                correct=SimpleNamespace(effective_user=SimpleNamespace(id=9001),
                    effective_chat=SimpleNamespace(type="private"),
                    effective_message=SimpleNamespace(
                        text=owner_console.RETRY_CONFIRMATION_TEXT,reply_text=no_op))
                asyncio.run(message_handler(correct,context))
                action.assert_called_once()
                self.assertNotIn(f"owner_console_{kind}_retry_id",context.user_data)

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
