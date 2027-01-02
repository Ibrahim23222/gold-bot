"""Research-only SMC/ICT replay using Exness XAUUSD Bid/Ask tick archives."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from datetime import datetime, timezone

from exness_tick_backtest_data import load_exness_archive
from news_calendar_filter import load_usd_high_impact_event_times
from smc_ict_backtest import run_backtest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, help="Downloaded multi-month Exness archive ZIP")
    parser.add_argument("--output", default="smc_ict_exness_results.json")
    parser.add_argument("--decision-start", help="Inclusive UTC decision window start, e.g. 2026-03-01T00:00:00+00:00")
    parser.add_argument("--decision-end", help="Exclusive UTC decision window end, e.g. 2026-09-01T00:00:00+00:00")
    parser.add_argument("--news-calendar", default="forexfactory_calendar.csv", help="Historical Forex Factory calendar CSV")
    parser.add_argument("--news-start", default="2026-03-01T00:00:00+00:00")
    args = parser.parse_args()

    data, metadata = load_exness_archive(args.archive)
    news_events = load_usd_high_impact_event_times(
        args.news_calendar,
        start=datetime.fromisoformat(args.news_start.replace("Z", "+00:00")),
        end=datetime.fromisoformat((args.decision_end or "2026-09-01T00:00:00+00:00").replace("Z", "+00:00")),
    )
    result = run_backtest(
        data,
        news_event_times=news_events,
        provider="Exness XAUUSD Standard Bid/Ask tick quotes (research-only)",
        decision_start=args.decision_start,
        decision_end=args.decision_end,
    )
    result["data_source"] = metadata
    result["data_source_note"] = (
        "Exness Standard tick quote archive aggregated directly into UTC candles. "
        "Analysis uses Bid OHLC; BUY entry uses Ask and BUY exit uses Bid; "
        "SELL entry uses Bid and SELL exit uses Ask. Quote history is not individual "
        "trade execution history. Spread is represented by the separate Bid/Ask OHLC "
        "series; slippage, latency, commissions and exact intra-candle tick ordering "
        "are not simulated."
    )
    output = Path(args.output)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "trades"}, indent=2))
    print(f"Full Exness research replay saved to {output}")


if __name__ == "__main__":
    main()
