"""Concurrency tests for trade_ledger.close_trade using independent SQLite connections."""
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import admin_database
import trade_ledger


class TradeLedgerConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "trades.sqlite3")
        admin_database.init_db(self.db)
        self.trade = trade_ledger.create_trade(
            signal_key="concurrent-close-001",
            direction="BUY",
            entry_low=2000,
            entry_high=2002,
            reference_entry=2001,
            stop_loss=1991,
            tp1=2011,
            tp2=2016,
            tp3=2021,
            opened_at_utc="2026-12-16T10:00:00+00:00",
            db_path=self.db,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _race(self, calls):
        barrier = threading.Barrier(len(calls))

        def invoke(call):
            barrier.wait(timeout=10)
            try:
                return ("ok", call())
            except Exception as exc:
                return ("error", exc)

        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            futures = [pool.submit(invoke, call) for call in calls]
            return [future.result(timeout=40) for future in futures]

    def _close(self, outcome, points, price, reason):
        return lambda: trade_ledger.close_trade(
            trade_id=self.trade["id"],
            outcome=outcome,
            points=points,
            close_price=price,
            close_reason=reason,
            closed_at_utc="2026-12-16T10:10:00+00:00",
            db_path=self.db,
        )

    def _assert_one_final_event(self):
        with admin_database.connect(self.db) as conn:
            trade = conn.execute(
                "SELECT status, final_outcome FROM trades WHERE id=?",
                (self.trade["id"],),
            ).fetchone()
            events = conn.execute(
                "SELECT COUNT(*) FROM trade_events WHERE trade_id=? "
                "AND event_key LIKE 'trade:%:final:%'",
                (self.trade["id"],),
            ).fetchone()[0]
        self.assertEqual(events, 1)
        return trade

    def test_two_concurrent_identical_closes_are_idempotent(self):
        calls = [
            self._close("TP1_BE", 10, 2011, "TP1_BE_PROTECTED"),
            self._close("TP1_BE", 10, 2011, "TP1_BE_PROTECTED"),
        ]
        results = self._race(calls)

        self.assertEqual([status for status, _ in results], ["ok", "ok"])
        self.assertTrue(all(result[1]["status"] == "closed" for result in results))
        row = self._assert_one_final_event()
        self.assertEqual(row["status"], "closed")
        self.assertEqual(row["final_outcome"], "TP1_BE")

    def test_two_concurrent_conflicting_closes_allow_only_one_final_result(self):
        calls = [
            self._close("TP1_BE", 10, 2011, "TP1_BE_PROTECTED"),
            self._close("SL", -10, 1991, "STOP_LOSS"),
        ]
        results = self._race(calls)

        self.assertEqual(sum(status == "ok" for status, _ in results), 1)
        self.assertEqual(sum(status == "error" for status, _ in results), 1)
        error = next(result for status, result in results if status == "error")
        self.assertIsInstance(error, ValueError)
        self.assertIn("already finalized", str(error))
        row = self._assert_one_final_event()
        self.assertEqual(row["status"], "closed")
        self.assertIn(row["final_outcome"], {"TP1_BE", "SL"})


if __name__ == "__main__":
    unittest.main()
