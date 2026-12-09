
import asyncio
from pysignalr.client import SignalRClient

async def main():
    client = SignalRClient("https://biquote.io/hubs/tick")

    def on_tick(tick):
        data = tick[0]
        if data["symbol"] == "XAUUSD":
            print(
                f'XAUUSD | Bid: {data["bid"]} | '
                f'Ask: {data["ask"]} | Mid: {data["mid"]}',
                flush=True
            )

    client.on("ReceiveTick", on_tick)

    client.on_open(
        lambda: client.send("Subscribe", [["XAUUSD"]])
    )

    print("GOLD AI ELITE: Waiting for live gold prices...", flush=True)
    await client.run()

if __name__ == "__main__":
    asyncio.run(main())
