"""Channel routing configuration with an explicit isolated test mode.

The production defaults preserve the current production configuration. A separate
test service MUST set GOLD_AI_CHANNEL_MODE=test and supply both test destinations;
test mode rejects the known production destinations and never falls back to them.
"""
import os

PRODUCTION_PUBLIC_CHANNEL = "@GoldAIElite"
PRODUCTION_VIP_CHANNEL = "-1005646982802"

CHANNEL_MODE = os.getenv("GOLD_AI_CHANNEL_MODE", "production").strip().lower()

if CHANNEL_MODE == "production":
    PUBLIC_CHANNEL = PRODUCTION_PUBLIC_CHANNEL
    VIP_CHANNEL = PRODUCTION_VIP_CHANNEL
elif CHANNEL_MODE == "test":
    PUBLIC_CHANNEL = os.getenv("GOLD_AI_TEST_PUBLIC_CHANNEL", "").strip()
    VIP_CHANNEL = os.getenv("GOLD_AI_TEST_VIP_CHANNEL", "").strip()
    if not PUBLIC_CHANNEL or not VIP_CHANNEL:
        raise RuntimeError(
            "Test channel mode requires GOLD_AI_TEST_PUBLIC_CHANNEL and "
            "GOLD_AI_TEST_VIP_CHANNEL; refusing production-channel fallback."
        )
    if PUBLIC_CHANNEL == PRODUCTION_PUBLIC_CHANNEL or VIP_CHANNEL == PRODUCTION_VIP_CHANNEL:
        raise RuntimeError("Test channel mode cannot target a known production channel.")
else:
    raise RuntimeError("GOLD_AI_CHANNEL_MODE must be either 'production' or 'test'.")

SYMBOL = "XAUUSD"
FREE_SIGNALS_PER_DAY = 2
MONTHLY_PRICE_USDT = 50
YEARLY_PRICE_USDT = 350
