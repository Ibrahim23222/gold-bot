import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import owner_console
import admin_database

from owner_console_runtime import activate_owner_console, resolve_owner_console_config


TEST_DB = "/data/gold_ai_admin_test.sqlite3"


class OwnerConsoleRuntimeTests(unittest.TestCase):
    def test_owner_console_accepts_only_owner_in_private_chat(self):
        owner = SimpleNamespace(id=123456)
        private = SimpleNamespace(type="private")
        group = SimpleNamespace(type="group")
        self.assertTrue(owner_console._is_owner(
            SimpleNamespace(effective_user=owner,effective_chat=private),123456))
        self.assertFalse(owner_console._is_owner(
            SimpleNamespace(effective_user=owner,effective_chat=group),123456))
        self.assertFalse(owner_console._is_owner(
            SimpleNamespace(effective_user=SimpleNamespace(id=999),effective_chat=private),123456))

    def test_owner_retry_confirmation_requires_exact_phrase(self):
        self.assertTrue(owner_console._retry_confirmation_matches(
            owner_console.RETRY_CONFIRMATION_TEXT))
        self.assertFalse(owner_console._retry_confirmation_matches(
            owner_console.RETRY_CONFIRMATION_TEXT + " نعم"))

    def test_pending_owner_input_expires_and_rejects_future_timestamp(self):
        now=datetime(2026,12,16,20,0,tzinfo=timezone.utc)
        fresh=SimpleNamespace(user_data={
            "action_requested_at":(now-timedelta(seconds=30)).isoformat()})
        expired=SimpleNamespace(user_data={
            "action_requested_at":(now-timedelta(seconds=owner_console.PENDING_INPUT_TTL_SECONDS+1)).isoformat()})
        future=SimpleNamespace(user_data={
            "action_requested_at":(now+timedelta(seconds=1)).isoformat()})
        self.assertTrue(owner_console._pending_input_is_fresh(fresh,"action",now=now))
        self.assertFalse(owner_console._pending_input_is_fresh(expired,"action",now=now))
        self.assertFalse(owner_console._pending_input_is_fresh(future,"action",now=now))

    def test_disabled_by_default(self):
        self.assertIsNone(resolve_owner_console_config({}, "test"))

    def test_activation_disabled_by_default_does_not_initialize_database(self):
        with patch("owner_console_runtime.admin_panel.initialize_database") as initialize:
            self.assertIsNone(activate_owner_console(object(), env={}))
            initialize.assert_not_called()

    def test_activation_rejects_production_before_database_access(self):
        env = {
            "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
            "GOLD_AI_OWNER_TELEGRAM_ID": "123456",
        }
        with patch("owner_console_runtime.CHANNEL_MODE", "production"):
            with patch("owner_console_runtime.admin_panel.initialize_database") as initialize:
                with self.assertRaisesRegex(RuntimeError, "only in"):
                    activate_owner_console(object(), env=env)
                initialize.assert_not_called()

    def test_enabled_requires_test_mode(self):
        with self.assertRaisesRegex(RuntimeError, "only in"):
            resolve_owner_console_config({
                "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
                "GOLD_AI_OWNER_TELEGRAM_ID": "123456",
            }, "production")

    def test_enabled_requires_explicit_absolute_test_database_path(self):
        base = {
            "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
            "GOLD_AI_OWNER_TELEGRAM_ID": "123456",
        }
        for path in ("", "relative/test.sqlite3", "/tmp/unrelated.sqlite3"):
            with self.subTest(path=path):
                env = {**base, "GOLD_AI_ADMIN_DB_PATH": path}
                with self.assertRaisesRegex(RuntimeError, "absolute TEST database path|dedicated TEST database"):
                    resolve_owner_console_config(env, "test")

    def test_enabled_rejects_production_database_path(self):
        env = {
            "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
            "GOLD_AI_OWNER_TELEGRAM_ID": "123456",
            "GOLD_AI_ADMIN_DB_PATH": admin_database.DEFAULT_DB_PATH,
        }
        with self.assertRaisesRegex(RuntimeError, "production admin database"):
            resolve_owner_console_config(env, "test")

    def test_enabled_requires_ascii_numeric_owner_id(self):
        for value in ("", "١٢٣", "-123", "12.3", "0", " 123 "):
            with self.subTest(value=value):
                with self.assertRaises(RuntimeError):
                    resolve_owner_console_config({
                        "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
                        "GOLD_AI_OWNER_TELEGRAM_ID": value,
                        "GOLD_AI_ADMIN_DB_PATH": TEST_DB,
                    }, "test")

    def test_enabled_returns_owner_id_in_test_mode(self):
        self.assertEqual(resolve_owner_console_config({
            "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
            "GOLD_AI_OWNER_TELEGRAM_ID": "123456789",
            "GOLD_AI_ADMIN_DB_PATH": TEST_DB,
        }, "test"), 123456789)


if __name__ == "__main__":
    unittest.main()
