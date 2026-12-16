"""Screen research-only entry filters on an already executed Exness trade sample.

This is a cohort screen, NOT a portfolio replay: removing trades does not
recalculate the active-trade lock or later eligible entries. Promising filters
must be validated in a full replay before any strategy decision.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

WIN_OUTCOMES = {"TP1_PROTECTED", "TP2_PROTECTED", "TP3"}

def summarize(trades):
    resolved = [t for t in trades if t.get("outcome") in WIN_OUTCOMES | {"SL"}]
    wins = sum(t["outcome"] in WIN_OUTCOMES for t in resolved)
    losses = len(resolved) - wins
    return {
        "trades": len(resolved),
        "wins": wins,
        "losses": losses,
        "win_rate_percent": round(100 * wins / len(resolved), 2) if resolved else None,
        "net_approved_points": sum(int(t.get("points", 0)) for t in resolved),
    }

def screen(report):
    trades = report["trades"]
    def adx(t):
        value = t.get("market_context", {}).get("adx")
        return float(value) if value is not None else None
    def has_fvg(t):
        return "FVG" in t.get("market_context", {}).get("m15_triggers", [])
    filters = {
        "baseline_all_trades": lambda t: True,
        "ADX_at_least_20": lambda t: adx(t) is not None and adx(t) >= 20,
        "ADX_at_least_25": lambda t: adx(t) is not None and adx(t) >= 25,
        "ADX_at_least_30": lambda t: adx(t) is not None and adx(t) >= 30,
        "FVG_present": has_fvg,
        "ADX_at_least_25_and_FVG": lambda t: adx(t) is not None and adx(t) >= 25 and has_fvg(t),
    }
    cohorts = {}
    for name, predicate in filters.items():
        selected = [t for t in trades if predicate(t)]
        cohorts[name] = summarize(selected)
        cohorts[name]["excluded_from_sample"] = len(trades) - len(selected)
    adx_buckets = {"below_20": [], "20_to_24_99": [], "25_to_29_99": [], "30_plus": [], "missing": []}
    for trade in trades:
        value = adx(trade)
        key = ("missing" if value is None else "below_20" if value < 20
               else "20_to_24_99" if value < 25 else "25_to_29_99" if value < 30 else "30_plus")
        adx_buckets[key].append(trade)
    return {
        "provider": report.get("provider"),
        "source_run_sample": {
            "resolved_trades": report.get("resolved_trades"),
            "wins": report.get("wins"),
            "win_rate_percent": report.get("win_rate_percent"),
            "net_approved_points": report.get("net_approved_points"),
        },
        "cohorts": cohorts,
        "adx_buckets": {key: summarize(value) for key, value in adx_buckets.items()},
        "methodology": [
            "Cohort screening on the 39 already executed SL=$10 trades from the source replay.",
            "Filtered cohorts retain original trade outcomes and points; active-trade locks and subsequent eligible entries are NOT recalculated.",
            "This is exploratory and vulnerable to small-sample selection effects; it does not establish causation or profitability.",
            "Any promising filter must be tested in a full chronological replay with its own active-trade lock before consideration.",
            "No live strategy, production bot, FadeHost, or signal templates are changed.",
        ],
    }

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="exness_filter_screen.json")
    args = parser.parse_args()
    report = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = screen(report)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
