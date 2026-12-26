"""Research-only loader for Exness XAUUSD tick archives.

The archive is a ZIP containing monthly ZIPs, each with a CSV of
Exness,Symbol,Timestamp,Bid,Ask rows. Duplicate timestamps are preserved
in source order; only backwards timestamps are rejected.
"""
from __future__ import annotations

import csv
import io
import math
import zipfile
from datetime import datetime, timezone
from pathlib import Path

EXPECTED_HEADER = ["Exness", "Symbol", "Timestamp", "Bid", "Ask"]
TIMEFRAME_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600}
MINIMUMS = {"M1": 200, "M5": 10, "M15": 10, "H1": 20}


def _new_candle(bucket: int, seconds: int, bid: float, ask: float) -> dict:
    stamp = datetime.fromtimestamp(bucket * seconds, tz=timezone.utc)
    candle = {"time": stamp.isoformat().replace("+00:00", "Z")}
    for side, price in (("bid", bid), ("ask", ask)):
        candle.update({
            f"{side}_open": price, f"{side}_high": price,
            f"{side}_low": price, f"{side}_close": price,
        })
    # The strategy's analytical OHLC is Bid, matching the conventional
    # chart-side price; execution simulation uses the explicit quote sides.
    candle.update({"open": bid, "high": bid, "low": bid, "close": bid})
    return candle


def _update_candle(candle: dict, bid: float, ask: float) -> None:
    for side, price in (("bid", bid), ("ask", ask)):
        candle[f"{side}_high"] = max(candle[f"{side}_high"], price)
        candle[f"{side}_low"] = min(candle[f"{side}_low"], price)
        candle[f"{side}_close"] = price
    candle["high"] = candle["bid_high"]
    candle["low"] = candle["bid_low"]
    candle["close"] = bid


def load_exness_archive(path: str | Path) -> tuple[dict, dict]:
    """Load monthly ZIPs and aggregate ticks directly into M1/M5/M15/H1 candles.

    Returns (timeframe_data, metadata). No synthetic bars are inserted across
    market closures. The input ZIP can contain direct-CSV monthly archives or
    nested ZIP monthly archives.
    """
    archive_path = Path(path)
    if not archive_path.is_file():
        raise FileNotFoundError(f"Missing Exness tick archive: {archive_path}")

    data = {name: [] for name in TIMEFRAME_SECONDS}
    active = {name: None for name in TIMEFRAME_SECONDS}
    metadata = {"provider": "Exness XAUUSD Standard tick archive", "months": {},
                "total_ticks": 0, "duplicate_timestamps": 0}
    previous: datetime | None = None

    with zipfile.ZipFile(archive_path) as outer:
        monthly_archives = sorted(
            name for name in outer.namelist()
            if name.lower().endswith(".zip") and Path(name).name.startswith("XAUUSD_")
        )
        if not monthly_archives:
            raise ValueError("Archive contains no monthly XAUUSD ZIP files")

        for monthly_name in monthly_archives:
            month_name = Path(monthly_name).stem.replace("XAUUSD_", "")
            monthly_bytes = outer.read(monthly_name)
            with zipfile.ZipFile(io.BytesIO(monthly_bytes)) as monthly:
                bad = monthly.testzip()
                if bad:
                    raise ValueError(f"Corrupt monthly ZIP member {bad} in {monthly_name}")
                csv_names = [name for name in monthly.namelist() if name.lower().endswith(".csv")]
                if len(csv_names) != 1:
                    raise ValueError(f"Expected exactly one CSV in {monthly_name}")
                month_meta = {"rows": 0, "first": None, "last": None}
                with monthly.open(csv_names[0]) as raw:
                    reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                    header = next(reader, None)
                    if header != EXPECTED_HEADER:
                        raise ValueError(f"Unexpected Exness CSV header in {monthly_name}: {header}")
                    for line_number, row in enumerate(reader, start=2):
                        if len(row) != 5 or row[1] != "XAUUSD":
                            raise ValueError(f"Invalid symbol/column count in {monthly_name}, row {line_number}")
                        try:
                            stamp = datetime.fromisoformat(row[2].replace("Z", "+00:00"))
                            if stamp.tzinfo is None or stamp.utcoffset() is None:
                                raise ValueError("Timestamp must be timezone-aware")
                            stamp = stamp.astimezone(timezone.utc)
                            bid, ask = float(row[3]), float(row[4])
                        except (ValueError, TypeError, OverflowError) as exc:
                            raise ValueError(f"Invalid tick in {monthly_name}, row {line_number}") from exc
                        if not (math.isfinite(bid) and math.isfinite(ask) and bid > 0 and ask >= bid):
                            raise ValueError(f"Invalid Bid/Ask in {monthly_name}, row {line_number}")
                        if previous is not None:
                            if stamp < previous:
                                raise ValueError(f"Out-of-order tick in {monthly_name}, row {line_number}")
                            if stamp == previous:
                                metadata["duplicate_timestamps"] += 1
                        previous = stamp
                        if month_meta["first"] is None:
                            month_meta["first"] = row[2]
                        month_meta["last"] = row[2]
                        month_meta["rows"] += 1
                        metadata["total_ticks"] += 1

                        epoch_second = int(stamp.timestamp())
                        for timeframe, seconds in TIMEFRAME_SECONDS.items():
                            bucket = epoch_second // seconds
                            candle = active[timeframe]
                            if candle is None or candle["_bucket"] != bucket:
                                if candle is not None:
                                    candle.pop("_bucket")
                                    data[timeframe].append(candle)
                                candle = _new_candle(bucket, seconds, bid, ask)
                                candle["_bucket"] = bucket
                                active[timeframe] = candle
                            else:
                                _update_candle(candle, bid, ask)
                metadata["months"][month_name] = month_meta

    for timeframe, candle in active.items():
        if candle is not None:
            candle.pop("_bucket")
            data[timeframe].append(candle)

    for timeframe, candles in data.items():
        if len(candles) < MINIMUMS[timeframe]:
            raise ValueError(f"Insufficient {timeframe} history: {len(candles)} < {MINIMUMS[timeframe]}")
    metadata["candle_counts"] = {name: len(candles) for name, candles in data.items()}
    metadata["first_candle"] = {name: candles[0]["time"] for name, candles in data.items()}
    metadata["last_candle"] = {name: candles[-1]["time"] for name, candles in data.items()}
    return data, metadata
