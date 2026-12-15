import importlib
import os
import unittest

import config


class ChannelConfigTests(unittest.TestCase):
    def _load_with_env(self, values):
        previous = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(values)
            cfg = importlib.reload(config)
            return {
                "CHANNEL_MODE": cfg.CHANNEL_MODE,
                "PUBLIC_CHANNEL": cfg.PUBLIC_CHANNEL,
                "VIP_CHANNEL": cfg.VIP_CHANNEL,
                "PRODUCTION_PUBLIC_CHANNEL": cfg.PRODUCTION_PUBLIC_CHANNEL,
                "PRODUCTION_VIP_CHANNEL": cfg.PRODUCTION_VIP_CHANNEL,
                "DEFAULT_TEST_PUBLIC_CHANNEL": cfg.DEFAULT_TEST_PUBLIC_CHANNEL,
                "DEFAULT_TEST_VIP_CHANNEL": cfg.DEFAULT_TEST_VIP_CHANNEL,
            }
        finally:
            os.environ.clear()
            os.environ.update(previous)
            importlib.reload(config)

    def test_unconfigured_development_branch_defaults_to_test_channels(self):
        cfg = self._load_with_env({})
        self.assertEqual(cfg["CHANNEL_MODE"], "test")
        self.assertEqual(cfg["PUBLIC_CHANNEL"], cfg["DEFAULT_TEST_PUBLIC_CHANNEL"])
        self.assertEqual(cfg["VIP_CHANNEL"], cfg["DEFAULT_TEST_VIP_CHANNEL"])

    def test_production_channels_require_explicit_production_mode(self):
        cfg = self._load_with_env({"GOLD_AI_CHANNEL_MODE": "production"})
        self.assertEqual(cfg["CHANNEL_MODE"], "production")
        self.assertEqual(cfg["PUBLIC_CHANNEL"], cfg["PRODUCTION_PUBLIC_CHANNEL"])
        self.assertEqual(cfg["VIP_CHANNEL"], cfg["PRODUCTION_VIP_CHANNEL"])

    def test_test_mode_uses_explicit_test_destinations(self):
        cfg = self._load_with_env({
            "GOLD_AI_CHANNEL_MODE": "test",
            "GOLD_AI_TEST_PUBLIC_CHANNEL": "@tesr2322",
            "GOLD_AI_TEST_VIP_CHANNEL": "-1005671788645",
        })
        self.assertEqual(cfg["CHANNEL_MODE"], "test")
        self.assertEqual(cfg["PUBLIC_CHANNEL"], "@tesr2322")
        self.assertEqual(cfg["VIP_CHANNEL"], "-1005671788645")

    def test_test_mode_rejects_known_production_destinations(self):
        with self.assertRaises(RuntimeError):
            self._load_with_env({
                "GOLD_AI_CHANNEL_MODE": "test",
                "GOLD_AI_TEST_PUBLIC_CHANNEL": "@GoldAIElite",
                "GOLD_AI_TEST_VIP_CHANNEL": "-1005671788645",
            })
        with self.assertRaises(RuntimeError):
            self._load_with_env({
                "GOLD_AI_CHANNEL_MODE": "test",
                "GOLD_AI_TEST_PUBLIC_CHANNEL": "@tesr2322",
                "GOLD_AI_TEST_VIP_CHANNEL": "-1005646982802",
            })

    def test_crossed_production_destinations_are_rejected(self):
        for public, vip in [("@tesr2322", "@GoldAIElite"), ("-1005646982802", "-1005671788645")]:
            with self.assertRaises(RuntimeError):
                self._load_with_env({"GOLD_AI_CHANNEL_MODE": "test", "GOLD_AI_TEST_PUBLIC_CHANNEL": public, "GOLD_AI_TEST_VIP_CHANNEL": vip})

    def test_same_test_destination_is_rejected(self):
        with self.assertRaises(RuntimeError):
            self._load_with_env({"GOLD_AI_CHANNEL_MODE": "test", "GOLD_AI_TEST_PUBLIC_CHANNEL": "@tesr2322", "GOLD_AI_TEST_VIP_CHANNEL": "@tesr2322"})

    def test_invalid_channel_mode_fails_closed(self):
        with self.assertRaises(RuntimeError):
            self._load_with_env({"GOLD_AI_CHANNEL_MODE": "staging"})


if __name__ == "__main__":
    unittest.main()
