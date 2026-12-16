"""Longer-window, research-only SMC/ICT replay on public Dukascopy BID candles."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from dukascopy_backtest_data import load_dukascopy_timeframes
from smc_ict_backtest import run_backtest

DATA_DIR = Path("historical-data")
OUTPUT = Path("smc_ict_dukascopy_results.json")


def main() -> None:
    data = load_dukascopy_timeframes(DATA_DIR)
    result = run_backtest(
        data,
        provider="Dukascopy public BID candles (research-only; not the live broker feed)",
        decision_start=datetime(2026, 3, 1, tzinfo=timezone.utc),
        decision_end=datetime(2026, 9, 1, tzinfo=timezone.utc),
    )
    result["data_source_note"] = (
        "Independent public Dukascopy BID history. Prices may differ from the live "
        "BiQuote/MT5 broker feed; results are diagnostic and are not production performance."
    )
    OUTPUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "trades"}, indent=2))
    print(f"Full Dukascopy replay saved to {OUTPUT}")


if __name__ == "__main__":
    main()
