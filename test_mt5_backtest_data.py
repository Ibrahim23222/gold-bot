import tempfile
import unittest
from pathlib import Path

from mt5_backtest_data import load_mt5_csv, load_mt5_timeframes


class MT5BacktestDataTests(unittest.TestCase):
    def _write(self, root, name, content):
        path = Path(root) / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_loads_standard_mt5_export_and_converts_server_time_to_utc(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "sample.csv",
                "<DATE>,<TIME>,<OPEN>,<HIGH>,<LOW>,<CLOSE>,<TICKVOL>,<VOL>,<SPREAD>\n"
                "2026.12.15,12:30,4200.0,4202.0,4199.0,4201.0,100,0,10\n",
            )
            rows = load_mt5_csv(path, server_utc_offset_minutes=180)
            self.assertEqual(rows[0]["time"], "2026-12-15T09:30:00Z")
            self.assertEqual(rows[0]["high"], 4202.0)

    def test_accepts_tab_separated_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "sample.tsv",
                "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\n"
                "2026.12.15\t12:30:00\t4200\t4202\t4199\t4201\n",
            )
            rows = load_mt5_csv(path, server_utc_offset_minutes=0)
            self.assertEqual(rows[0]["time"], "2026-12-15T12:30:00Z")

    def test_rejects_duplicate_and_unsorted_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            duplicate = self._write(
                directory, "duplicate.csv",
                "Date,Time,Open,High,Low,Close\n"
                "2026.12.15,12:30,4200,4202,4199,4201\n"
                "2026.12.15,12:30,4200,4202,4199,4201\n",
            )
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_mt5_csv(duplicate, server_utc_offset_minutes=0)

            unsorted = self._write(
                directory, "unsorted.csv",
                "Date,Time,Open,High,Low,Close\n"
                "2026.12.15,12:31,4200,4202,4199,4201\n"
                "2026.12.15,12:30,4200,4202,4199,4201\n",
            )
            with self.assertRaisesRegex(ValueError, "Unsorted"):
                load_mt5_csv(unsorted, server_utc_offset_minutes=0)

    def test_rejects_invalid_ohlc_and_missing_timezone_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "bad.csv",
                "Date,Time,Open,High,Low,Close\n"
                "2026.12.15,12:30,4200,4190,4199,4201\n",
            )
            with self.assertRaisesRegex(ValueError, "Inconsistent"):
                load_mt5_csv(path, server_utc_offset_minutes=0)
            with self.assertRaisesRegex(ValueError, "integer"):
                load_mt5_csv(path, server_utc_offset_minutes=None)

    def test_requires_all_timeframes_and_minimum_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename in ("xauusd-m1.csv", "xauusd-m5.csv", "xauusd-m15.csv", "xauusd-h1.csv"):
                (root / filename).write_text(
                    "Date,Time,Open,High,Low,Close\n"
                    "2026.12.15,12:30,4200,4202,4199,4201\n",
                    encoding="utf-8",
                )
            with self.assertRaisesRegex(ValueError, "Insufficient MT5 M1"):
                load_mt5_timeframes(root, server_utc_offset_minutes=0)


if __name__ == "__main__":
    unittest.main()
