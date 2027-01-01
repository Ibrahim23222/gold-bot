import asyncio
import json
import logging
from datetime import datetime, timezone

from pysignalr.client import SignalRClient
from market_feed_contract import normalize_tick

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

URL = "https://biquote.io/hubs/tick"
SYMBOL = "XAUUSD"


async def run_feed():
    client = SignalRClient(URL)

    def on_tick(tick):
        try:
            if not tick or not isinstance(tick, list):
                return
            data = tick[0]
            received_at = datetime.now(timezone.utc).isoformat()
            output = normalize_tick(data, received_at=received_at)
            print(json.dumps(output), flush=True)
            logging.info(
                "TICK | time=%s | provider_time=%s | bid=%.3f | ask=%.3f | mid=%.3f",
                output["received_at"], output["timestamp"],
                output["bid"], output["ask"], output["mid"]
            )
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            logging.error("Invalid gold tick; error_type=%s", type(exc).__name__)
        except Exception as exc:
            logging.error("Unexpected tick processing error; error_type=%s", type(exc).__name__)

    client.on("ReceiveTick", on_tick)
    client.on_open(lambda: client.send("Subscribe", [[SYMBOL]]))
    logging.info("Connecting to BiQuote...")
    await client.run()


async def main():
    while True:
        try:
            await run_feed()
            logging.warning("Connection closed. Reconnecting...")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.error("Market data connection failed; error_type=%s", type(exc).__name__)
        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
