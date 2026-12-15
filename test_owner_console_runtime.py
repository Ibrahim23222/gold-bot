import unittest

from owner_console_runtime import resolve_owner_console_config


class OwnerConsoleRuntimeTests(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertIsNone(resolve_owner_console_config({}, "test"))

    def test_enabled_requires_test_mode(self):
        with self.assertRaisesRegex(RuntimeError, "only in"):
            resolve_owner_console_config({
                "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
                "GOLD_AI_OWNER_TELEGRAM_ID": "123456",
            }, "production")

    def test_enabled_requires_ascii_numeric_owner_id(self):
        for value in ("", "١٢٣", "-123", "12.3", "0", " 123 "):
            with self.subTest(value=value):
                with self.assertRaises(RuntimeError):
                    resolve_owner_console_config({
                        "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
                        "GOLD_AI_OWNER_TELEGRAM_ID": value,
                    }, "test")

    def test_enabled_returns_owner_id_in_test_mode(self):
        self.assertEqual(resolve_owner_console_config({
            "GOLD_AI_ENABLE_OWNER_CONSOLE": "1",
            "GOLD_AI_OWNER_TELEGRAM_ID": "121206099",
        }, "test"), 121206099)


if __name__ == "__main__":
    unittest.main()
