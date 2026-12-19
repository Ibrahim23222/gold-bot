import tempfile
import unittest
from pathlib import Path

from dukascopy_backtest_data import load_dukascopy_csv, load_dukascopy_timeframes


class DukascopyBacktestDataTests(unittest.TestCase):
    def _write(self, root, name, content):
        path = Path(root) / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_loads_epoch_millisecond_utc_candles(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "sample.csv",
                "timestamp,open,high,low,close,volume\n"
                "1798761600000,2000,2002,1999,2001,10\n",
            )
            rows = load_dukascopy_csv(path)
            self.assertEqual(rows[0]["time"], "2027-01-01T00:00:00Z")
            self.assertEqual(rows[0]["high"], 2002.0)

    def test_loads_jforex_utc_export_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "jforex.csv",
                "Time (UTC),Open,High,Low,Close,Volume\n"
                "2015.06.18 00:00:00,123.573,123.585,122.478,123.001,131348.4\n",
            )
            rows = load_dukascopy_csv(path)
            self.assertEqual(rows[0]["time"], "2015-06-18T00:00:00Z")
            self.assertEqual(rows[0]["open"], 123.573)

    def test_rejects_timezone_ambiguous_timestamp_header(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "ambiguous.csv",
                "Time,Open,High,Low,Close\n"
                "2015.06.18 00:00:00,123.573,123.585,122.478,123.001\n",
            )
            with self.assertRaisesRegex(ValueError, "requires UTC timestamp"):
                load_dukascopy_csv(path)

    def test_rejects_duplicate_and_unsorted_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            duplicate = self._write(
                directory, "duplicate.csv",
                "timestamp,open,high,low,close\n"
                "1798761600000,2000,2002,1999,2001\n"
                "1798761600000,2000,2002,1999,2001\n",
            )
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_dukascopy_csv(duplicate)
            unsorted = self._write(
                directory, "unsorted.csv",
                "timestamp,open,high,low,close\n"
                "1798761660000,2000,2002,1999,2001\n"
                "1798761600000,2000,2002,1999,2001\n",
            )
            with self.assertRaisesRegex(ValueError, "Unsorted"):
                load_dukascopy_csv(unsorted)

    def test_rejects_invalid_ohlc(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory, "bad.csv",
                "timestamp,open,high,low,close\n"
                "1798761600000,2000,1990,1999,2001\n",
            )
            with self.assertRaisesRegex(ValueError, "Inconsistent"):
                load_dukascopy_csv(path)

    def test_requires_all_timeframes_and_minimum_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename in ("xauusd-m1.csv", "xauusd-m5.csv", "xauusd-m15.csv", "xauusd-h1.csv"):
                (root / filename).write_text(
                    "timestamp,open,high,low,close\n1798761600000,2000,2002,1999,2001\n",
                    encoding="utf-8",
                )
            with self.assertRaisesRegex(ValueError, "Insufficient M1"):
                load_dukascopy_timeframes(root)


if __name__ == "__main__":
    unittest.main()
