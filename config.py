"""Channel routing configuration with a test-safe default.

The development branch defaults to the owner's isolated test destinations.
Production channels are used only when GOLD_AI_CHANNEL_MODE=production is
explicitly set. A test service may override the test destinations, but test
mode refuses missing values and known production destinations.
"""
import os

PRODUCTION_PUBLIC_CHANNEL = "@GoldAIElite"
PRODUCTION_VIP_CHANNEL = "-1005646982802"
DEFAULT_TEST_PUBLIC_CHANNEL = "@tesr2322"
DEFAULT_TEST_VIP_CHANNEL = "-1005671788645"

# Fail safe: an unconfigured development deployment routes only to test channels.
CHANNEL_MODE = os.getenv("GOLD_AI_CHANNEL_MODE", "test").strip().lower()

if CHANNEL_MODE == "production":
    PUBLIC_CHANNEL = PRODUCTION_PUBLIC_CHANNEL
    VIP_CHANNEL = PRODUCTION_VIP_CHANNEL
elif CHANNEL_MODE == "test":
    PUBLIC_CHANNEL = os.getenv(
        "GOLD_AI_TEST_PUBLIC_CHANNEL", DEFAULT_TEST_PUBLIC_CHANNEL
    ).strip()
    VIP_CHANNEL = os.getenv(
        "GOLD_AI_TEST_VIP_CHANNEL", DEFAULT_TEST_VIP_CHANNEL
    ).strip()
    if not PUBLIC_CHANNEL or not VIP_CHANNEL:
        raise RuntimeError(
            "Test channel mode requires both test destinations; "
            "refusing production-channel fallback."
        )
    production_destinations = {PRODUCTION_PUBLIC_CHANNEL, PRODUCTION_VIP_CHANNEL}
    test_destinations = {PUBLIC_CHANNEL, VIP_CHANNEL}
    if test_destinations & production_destinations:
        raise RuntimeError("Test channel mode cannot target any known production channel.")
    if PUBLIC_CHANNEL == VIP_CHANNEL:
        raise RuntimeError("Test public and VIP destinations must be different.")
else:
    raise RuntimeError("GOLD_AI_CHANNEL_MODE must be either 'production' or 'test'.")

SYMBOL = "XAUUSD"
FREE_SIGNALS_PER_DAY = 2
MONTHLY_PRICE_USDT = 50
YEARLY_PRICE_USDT = 350
