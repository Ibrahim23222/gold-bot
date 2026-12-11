
import asyncio
import json
import logging
from datetime import datetime, timezone

from pysignalr.client import SignalRClient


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

            if not isinstance(data, dict):
                return

            if data.get("symbol") != SYMBOL:
                return

            bid = float(data["bid"])
            ask = float(data["ask"])
            mid = float(data["mid"])

            received_at = datetime.now(
                timezone.utc
            ).isoformat()

            output = {
                "symbol": SYMBOL,
                "bid": bid,
                "ask": ask,
                "mid": mid
            }

            # This JSON line is consumed by bot.py.
            print(
                json.dumps(output),
                flush=True
            )

            # Diagnostic log goes to stderr.
            logging.info(
                "TICK | time=%s | bid=%.3f | ask=%.3f | mid=%.3f",
                received_at,
                bid,
                ask,
                mid
            )

        except (KeyError, TypeError, ValueError, IndexError):
            logging.exception("Invalid gold tick")

        except Exception:
            logging.exception("Unexpected tick processing error")

    client.on("ReceiveTick", on_tick)

    client.on_open(
        lambda: client.send("Subscribe", [[SYMBOL]])
    )

    logging.info("Connecting to BiQuote...")
    await client.run()


async def main():

    while True:

        try:
            await run_feed()

            logging.warning(
                "Connection closed. Reconnecting..."
            )

        except asyncio.CancelledError:
            raise

        except Exception:
            logging.exception(
                "Market data connection failed"
            )

        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
