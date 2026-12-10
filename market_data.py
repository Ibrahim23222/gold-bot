import asyncio
import json
import logging
from pysignalr.client import SignalRClient

logging.basicConfig(level=logging.INFO)

URL = "https://biquote.io/hubs/tick"


async def run_feed():
    client = SignalRClient(URL)

    def on_tick(tick):
        try:
            data = tick[0]

            if data.get("symbol") == "XAUUSD":
                output = {
                    "symbol": "XAUUSD",
                    "bid": float(data["bid"]),
                    "ask": float(data["ask"]),
                    "mid": float(data["mid"])
                }

                print(json.dumps(output), flush=True)

        except Exception:
            logging.exception("Error processing gold price")

    client.on("ReceiveTick", on_tick)

    client.on_open(
        lambda: client.send("Subscribe", [["XAUUSD"]])
    )

    logging.info("Connecting to BiQuote...")
    await client.run()


async def main():
    while True:
        try:
            await run_feed()
            logging.warning("Connection closed. Reconnecting...")
        except Exception:
            logging.exception("Market data connection failed")

        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
