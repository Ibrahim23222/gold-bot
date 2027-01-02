"""Research-only SMC/ICT replay using MT5-exported broker XAUUSD candles.

No broker credentials or live trading connections are used. The exported
server-time UTC offset must be supplied explicitly by the operator.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mt5_backtest_data import load_mt5_timeframes
from smc_ict_backtest import run_backtest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default="mt5-history")
    parser.add_argument(
        "--server-utc-offset-minutes", type=int, required=True,
        help="Broker server time minus UTC, in minutes, for the exported period.",
    )
    parser.add_argument("--output", default="smc_ict_mt5_results.json")
    args = parser.parse_args()

    data = load_mt5_timeframes(
        args.directory,
        server_utc_offset_minutes=args.server_utc_offset_minutes,
    )
    result = run_backtest(
        data,
        provider="User-exported MT5 broker candles (research-only; not a live execution simulation)",
    )
    result["data_source_note"] = (
        "Broker-exported MT5 OHLC candles converted from the explicitly supplied "
        "server UTC offset. This is closer to the live broker feed than public "
        "Dukascopy BID history, but still omits tick order, spread, slippage, "
        "commissions, and execution latency."
    )
    output = Path(args.output)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "trades"}, indent=2))
    print(f"Full MT5 broker-feed replay saved to {output}")


if __name__ == "__main__":
    main()
