import csv
import io
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from exness_tick_backtest_data import load_exness_archive
from smc_ict_backtest import simulate_outcome


class ExnessTickBacktestDataTests(unittest.TestCase):
    def _archive(self, root: Path, *, nested_month: bool = False) -> Path:
        csv_buffer = io.StringIO()
        writer = csv.writer(csv_buffer)
        writer.writerow(["Exness", "Symbol", "Timestamp", "Bid", "Ask"])
        start = datetime(2026, 9, 1, tzinfo=timezone.utc)
        for minute in range(22 * 60 + 1):
            stamp = start + timedelta(minutes=minute)
            writer.writerow(["Exness", "XAUUSD", stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:23] + "Z", 2000 + minute / 100, 2000.2 + minute / 100])
        # Equal timestamps are legal in tick data and must be retained in file order.
        duplicate_stamp = start + timedelta(minutes=30)
        writer.writerow(["Exness", "XAUUSD", duplicate_stamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:23] + "Z", 2001, 2001.2])

        inner_buffer = io.BytesIO()
        with zipfile.ZipFile(inner_buffer, "w", zipfile.ZIP_DEFLATED) as inner:
            inner.writestr("Exness_XAUUSD_2026_09.csv", csv_buffer.getvalue())
        outer_path = root / "sample.zip"
        with zipfile.ZipFile(outer_path, "w", zipfile.ZIP_DEFLATED) as outer:
            if nested_month:
                outer.writestr("XAUUSD_2026_09.zip", inner_buffer.getvalue())
            else:
                outer.writestr("XAUUSD_2026_09.zip", inner_buffer.getvalue())
        return outer_path

    def test_aggregates_bid_and_ask_ohlc_and_preserves_duplicate_ticks(self):
        with tempfile.TemporaryDirectory() as directory:
            data, metadata = load_exness_archive(self._archive(Path(directory)))
        self.assertGreaterEqual(len(data["M1"]), 200)
        self.assertGreaterEqual(len(data["H1"]), 20)
        self.assertEqual(metadata["duplicate_timestamps"], 1)
        self.assertEqual(metadata["total_ticks"], 1322)
        self.assertIn("bid_high", data["M1"][0])
        self.assertIn("ask_low", data["M1"][0])
        self.assertAlmostEqual(data["M1"][30]["bid_close"], 2001.0)
        self.assertAlmostEqual(data["M1"][30]["ask_close"], 2001.2)
        self.assertEqual(data["M1"][0]["open"], data["M1"][0]["bid_open"])

    def test_buy_entry_uses_ask_and_buy_exit_uses_bid(self):
        signal = {"signal": "BUY", "entry": 100, "entry_zone": [99.5, 100.5],
                  "stop_loss": 90, "take_profit": [110, 115, 120]}
        future = [
            {"low": 99.0, "high": 99.4, "bid_low": 99.0, "bid_high": 99.4,
             "ask_low": 99.7, "ask_high": 100.2},
            {"low": 99.0, "high": 109.9, "bid_low": 99.0, "bid_high": 109.9,
             "ask_low": 99.2, "ask_high": 110.4},
        ]
        result = simulate_outcome(signal, future)
        self.assertEqual(result["outcome"], "UNRESOLVED")

    def test_sell_target_uses_ask_not_bid(self):
        signal = {"signal": "SELL", "entry": 100, "entry_zone": [99.5, 100.5],
                  "stop_loss": 110, "take_profit": [90, 85, 80]}
        future = [
            {"low": 99.6, "high": 100.4, "bid_low": 99.6, "bid_high": 100.4,
             "ask_low": 99.8, "ask_high": 100.6},
            {"low": 89.0, "high": 99.0, "bid_low": 89.0, "bid_high": 99.0,
             "ask_low": 90.2, "ask_high": 99.2},
        ]
        result = simulate_outcome(signal, future)
        self.assertEqual(result["outcome"], "UNRESOLVED")


if __name__ == "__main__":
    unittest.main()
