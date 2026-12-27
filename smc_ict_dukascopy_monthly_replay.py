"""Monthly, warm-up-aware Dukascopy SMC/ICT holdout replay."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from dukascopy_backtest_data import load_dukascopy_timeframes
from news_calendar_filter import load_usd_high_impact_event_times
from smc_ict_backtest import run_backtest


def month_bounds(month: str) -> tuple[datetime, datetime]:
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start, end


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", default=None, help="Holdout month in YYYY-MM format")
    parser.add_argument("--decision-start", default=None, help="Continuous portfolio start, ISO-8601 UTC")
    parser.add_argument("--decision-end", default=None, help="Continuous portfolio end, ISO-8601 UTC")
    parser.add_argument("--data-dir", default="historical-data")
    parser.add_argument("--output", default=None)
    parser.add_argument("--minimum-decision-start", default="2026-03-01T00:00:00+00:00")
    parser.add_argument("--outcome-end", default="2026-09-01T00:00:00+00:00")
    parser.add_argument("--news-start", default=None)
    args = parser.parse_args()

    if args.month and (args.decision_start or args.decision_end):
        raise SystemExit("Use --month or --decision-start/--decision-end, not both")
    if args.month:
        decision_start, decision_end = month_bounds(args.month)
        portfolio_label = args.month
    elif args.decision_start and args.decision_end:
        decision_start = datetime.fromisoformat(args.decision_start.replace("Z", "+00:00"))
        decision_end = datetime.fromisoformat(args.decision_end.replace("Z", "+00:00"))
        portfolio_label = f"{decision_start.date()}_to_{decision_end.date()}"
    else:
        raise SystemExit("Provide --month or both --decision-start and --decision-end")
    if decision_start.tzinfo is None or decision_end.tzinfo is None or decision_start >= decision_end:
        raise SystemExit("Decision window must be ordered timezone-aware timestamps")
    minimum_decision_start = datetime.fromisoformat(args.minimum_decision_start.replace("Z", "+00:00"))
    outcome_end = datetime.fromisoformat(args.outcome_end.replace("Z", "+00:00"))
    if decision_start < minimum_decision_start or decision_end > outcome_end:
        raise SystemExit("Monthly holdout is outside the configured decision/outcome window")

    data = load_dukascopy_timeframes(Path(args.data_dir))
    news_events = load_usd_high_impact_event_times(
        Path("forexfactory_calendar.csv"),
        start=datetime.fromisoformat((args.news_start or decision_start.isoformat()).replace("Z", "+00:00")),
        end=outcome_end,
    )
    result = run_backtest(
        data,
        news_event_times=news_events,
        provider="Dukascopy public BID candles (research-only; not the live broker feed)",
        decision_start=decision_start,
        decision_end=decision_end,
        outcome_end=outcome_end,
    )
    result["portfolio_scope"] = (
        ("Continuous chronological portfolio across the full requested decision window; " if not args.month else "Independent monthly portfolio; January-February history is retained as warm-up. ")
        + f"Trades may resolve using candles through {outcome_end.isoformat()}. "
        + ("The active-trade lock is continuous across the entire requested window." if not args.month else "The monthly portfolio lock resets at each month boundary; do not sum monthly results as one continuous portfolio.")
    )
    if args.month:
        result["holdout_month_utc"] = args.month
    else:
        result["continuous_decision_window_utc"] = result["decision_window_utc"]
    result["data_source_note"] = (
        "Independent public Dukascopy BID history. Prices may differ from the live "
        "BiQuote/MT5 broker feed; results are diagnostic and are not production performance."
    )
    output = Path(args.output or f"smc_ict_dukascopy_{portfolio_label}_results.json")
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    summary = {key: value for key, value in result.items() if key != "trades"}
    print(json.dumps(summary, indent=2))
    print(f"Monthly Dukascopy replay saved to {output}")


if __name__ == "__main__":
    main()
