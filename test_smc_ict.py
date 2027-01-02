import unittest

import smc_ict


def candles(rows):
    return [{"open": o, "high": h, "low": l, "close": c} for o, h, l, c in rows]


class SmcIctTests(unittest.TestCase):
    def test_bullish_fvg(self):
        data = candles([(10, 11, 9, 10.5), (10.5, 13, 10, 12.5), (12, 14, 12, 13)])
        self.assertEqual(smc_ict.detect_fvg(data)["bullish"], [11.0, 12.0])

    def test_bearish_fvg(self):
        data = candles([(12, 13, 11, 12), (11, 12, 9, 9.5), (9, 10, 8, 8.5)])
        self.assertEqual(smc_ict.detect_fvg(data)["bearish"], [10.0, 11.0])


    def test_bullish_ifvg_requires_close_through_and_retest(self):
        data = candles([
            (11, 12, 10, 11), (11, 11.5, 10.5, 11),
            (8.5, 9, 7, 8), (10, 11, 9.8, 10.5),
            (10.4, 10.8, 9.9, 10.6),
        ])
        self.assertEqual(smc_ict.detect_ifvg(data)["bullish"], [9.0, 10.0])

    def test_bearish_ifvg_requires_close_through_and_retest(self):
        data = candles([
            (9, 10, 8, 9), (9, 10, 8.5, 9.5),
            (12, 13, 12, 12.5), (10.5, 11, 9, 9.5),
            (10.2, 10.5, 9.5, 9.8),
        ])
        self.assertEqual(smc_ict.detect_ifvg(data)["bearish"], [10.0, 12.0])

    def test_premium_discount(self):
        data = candles([(10, 12, 8, 9)] * 5)
        self.assertEqual(smc_ict.premium_discount(data)["zone"], "DISCOUNT")

    def test_invalid_or_missing_timeframes_fail_closed(self):
        result = smc_ict.analyze_smc_ict([], [], [])
        self.assertFalse(result["ready"])
        self.assertFalse(result.get("confirmed", False))

    def test_liquidity_sweep_rejects_below_swing_low(self):
        data = candles([
            (10, 11, 9, 10), (10, 10.5, 8, 9), (9, 10, 8.5, 9.5),
            (9.5, 10.2, 9, 10), (10, 10.5, 9.5, 10),
            (10, 10.2, 7.5, 9.8),
        ])
        result = smc_ict.detect_liquidity_sweep(data, span=1)
        self.assertTrue(result["bullish"])


class SmcIctHardeningTests(unittest.TestCase):
    def test_boolean_ohlc_is_rejected(self):
        data = [{"open": 1, "high": 2, "low": 0.5, "close": True}] * 5
        self.assertEqual(smc_ict.detect_fvg(data), {"bullish": None, "bearish": None})

    def test_bullish_breaker_uses_failed_bearish_order_block(self):
        data = candles([
            (10, 11, 9, 10.5), (10.5, 11.5, 10, 11),
            (10, 10.5, 8, 8.5), (8.5, 9.5, 8, 9),
            (10.5, 12, 10, 11.5), (11.5, 12, 11, 11.8),
            (11.8, 12, 11.2, 11.5), (11.0, 11.7, 9.8, 11.2),
        ])
        self.assertEqual(smc_ict.detect_breaker_block(data)["bullish"], [8.0, 10.5])

    def test_bearish_breaker_uses_failed_bullish_order_block(self):
        data = candles([
            (10, 11, 9, 10.5), (10.5, 11.5, 10, 11),
            (8.5, 10.5, 8, 10), (9, 10, 8.5, 9.5),
            (7, 8, 6.5, 7.5), (7.5, 8, 7, 7.3),
            (7.2, 7.8, 6.9, 7.1), (7.5, 8.2, 7, 7.2),
        ])
        self.assertEqual(smc_ict.detect_breaker_block(data)["bearish"], [8.0, 10.5])

    def _analyze_with_m5_structure(self, m5_structure, zone="DISCOUNT"):
        from unittest.mock import patch
        with patch.object(smc_ict, "detect_market_structure", side_effect=[
            {"bias": "BULLISH", "bos": None, "choch": None},
            m5_structure,
        ]), patch.object(smc_ict, "detect_liquidity_sweep", return_value={
            "bullish": True, "bearish": False, "level": 100.0,
        }), patch.object(smc_ict, "detect_fvg", return_value={
            "bullish": None, "bearish": None,
        }), patch.object(smc_ict, "detect_ifvg", return_value={
            "bullish": None, "bearish": None,
        }), patch.object(smc_ict, "detect_order_block", return_value={
            "bullish": None, "bearish": None,
        }), patch.object(smc_ict, "detect_breaker_block", return_value={
            "bullish": None, "bearish": None,
        }), patch.object(smc_ict, "premium_discount", return_value={
            "range_high": 110.0, "range_low": 90.0,
            "equilibrium": 100.0, "zone": zone,
        }):
            return smc_ict.analyze_smc_ict(
                candles([(100, 101, 99, 100)] * 20),
                candles([(100, 101, 99, 100)] * 10),
                candles([(100, 101, 99, 100)] * 10),
            )

    def test_m5_bias_without_current_bos_or_choch_does_not_confirm(self):
        result = self._analyze_with_m5_structure({
            "bias": "BULLISH", "bos": None, "choch": None,
        })
        self.assertFalse(result["confirmed"])

    def test_m5_bos_in_h1_direction_confirms_structure_trigger(self):
        result = self._analyze_with_m5_structure({
            "bias": "BULLISH", "bos": "BULLISH", "choch": None,
        })
        self.assertTrue(result["confirmed"])
        self.assertIn("M5_BOS", result["confirmations"])

    def test_bullish_setup_is_not_blocked_by_premium_zone(self):
        result = self._analyze_with_m5_structure({
            "bias": "BULLISH", "bos": "BULLISH", "choch": None,
        }, zone="PREMIUM")
        self.assertTrue(result["confirmed"])
        self.assertFalse(result["location_aligned"])
        self.assertEqual(result["location_role"], "CONFLUENCE_ONLY")
        self.assertEqual(
            result["confirmation_policy"],
            "H1_BIAS+M15_TRIGGER+M5_STRUCTURE+M5_BOS_CHOCH",
        )
        self.assertNotIn("DISCOUNT", result["confirmations"])


class SupplyDemandTests(unittest.TestCase):
    def _base_data(self, direction):
        baseline = [(100, 101, 99, 100.5)] * 10
        base = [(100.2, 101, 99, 100.1)] * 3
        if direction == "demand":
            displacement = (100, 104.5, 99.8, 104)
            continuation = (104, 105, 103.5, 104.3)
            retest = (100.2, 101.5, 99.5, 101.2)
        else:
            displacement = (100, 100.2, 95.5, 96)
            continuation = (96, 96.5, 95, 95.7)
            retest = (99.8, 100.5, 98.5, 98.8)
        return candles(baseline + base + [displacement, continuation, retest])

    def test_demand_requires_displacement_and_bullish_retest(self):
        result = smc_ict.detect_supply_demand(self._base_data("demand"))
        self.assertEqual(result["demand"], [99.0, 101.0])
        self.assertIsNone(result["supply"])

    def test_supply_requires_displacement_and_bearish_retest(self):
        result = smc_ict.detect_supply_demand(self._base_data("supply"))
        self.assertEqual(result["supply"], [99.0, 101.0])
        self.assertIsNone(result["demand"])

    def test_invalidated_demand_zone_is_rejected(self):
        data = self._base_data("demand")
        data[-2] = {"open": 100, "high": 100.5, "low": 97, "close": 98}
        self.assertIsNone(smc_ict.detect_supply_demand(data)["demand"])


class FvgAndOrderBlockRetestTests(unittest.TestCase):
    def test_bullish_fvg_requires_later_retest(self):
        data = candles([
            (10, 11, 9, 10.5), (10.5, 13, 10, 12.5),
            (12, 14, 12, 13), (12.2, 13, 11.8, 12.5),
            (11.8, 13, 11.5, 12.2),
        ])
        self.assertEqual(smc_ict.detect_fvg_retest(data)["bullish"], [11.0, 12.0])

    def test_bearish_fvg_requires_later_retest(self):
        data = candles([
            (12, 13, 11, 12), (11, 12, 9, 9.5),
            (9, 10, 8, 8.5), (8.8, 9.5, 8, 9),
            (10.2, 10.5, 9, 9.8),
        ])
        self.assertEqual(smc_ict.detect_fvg_retest(data)["bearish"], [10.0, 11.0])

    def test_fvg_invalidated_before_retest_is_rejected(self):
        data = candles([
            (10, 11, 9, 10.5), (10.5, 13, 10, 12.5),
            (12, 14, 12, 13), (11, 11.5, 10, 10.5),
            (11.8, 13, 11.5, 12.2),
        ])
        self.assertIsNone(smc_ict.detect_fvg_retest(data)["bullish"])

    def test_order_block_requires_directional_rejection_at_zone(self):
        candle = {"open": 100, "high": 103, "low": 98, "close": 102}
        self.assertTrue(smc_ict._zone_retested(candle, [99, 101], "BULLISH"))
        self.assertFalse(smc_ict._zone_retested(candle, [99, 101], "BEARISH"))
    def test_order_block_displacement_candle_cannot_count_as_its_own_retest(self):
        data = candles([
            (100, 101, 99, 100.5), (100, 101, 99, 100.5),
            (100, 101, 99, 100.5), (100, 101, 99, 100.5),
            (100, 101, 99, 100.5), (100.5, 101, 99, 99.5),
            (99.5, 104, 99, 103.5),
        ])
        self.assertIsNone(smc_ict.detect_order_block_retest(data)["bullish"])

    def test_order_block_retest_requires_a_later_rejection_candle(self):
        data = candles([
            (100, 101, 99, 100.5), (100, 101, 99, 100.5),
            (100, 101, 99, 100.5), (100, 101, 99, 100.5),
            (100, 101, 99, 100.5), (100.5, 101, 99, 99.5),
            (99.5, 104, 99, 103.5), (103, 104, 101, 103.5),
        ])
        self.assertEqual(smc_ict.detect_order_block_retest(data)["bullish"], [99.0, 101.0])



class InvalidatedRetestTests(unittest.TestCase):
    def test_bullish_ifvg_is_rejected_after_rebreak_below_zone(self):
        data = candles([
            (11, 12, 10, 11), (11, 11.5, 10.5, 11),
            (8.5, 9, 7, 8), (10, 11, 9.8, 10.5),
            (9.8, 10, 9.5, 9.7), (10.4, 10.8, 9.9, 10.6),
        ])
        self.assertIsNone(smc_ict.detect_ifvg(data)["bullish"])

    def test_bearish_ifvg_is_rejected_after_rebreak_above_zone(self):
        data = candles([
            (9, 10, 8, 9), (9, 10, 8.5, 9.5),
            (12, 13, 12, 12.5), (9.5, 10, 9, 9.2),
            (12.1, 12.5, 11.8, 12.3), (10.2, 10.5, 9.5, 9.7),
        ])
        self.assertIsNone(smc_ict.detect_ifvg(data)["bearish"])

    def test_bullish_breaker_is_rejected_after_full_zone_failure(self):
        data = candles([
            (10, 11, 9, 10.5), (10.5, 11.5, 10, 11),
            (10, 10.5, 8, 8.5), (8.5, 9.5, 8, 9),
            (10.5, 12, 10, 11.5), (11.5, 12, 11, 11.8),
            (7.5, 8, 7, 7.5), (11.0, 11.7, 9.8, 11.2),
        ])
        self.assertIsNone(smc_ict.detect_breaker_block(data)["bullish"])



class MultiTimeframeTimestampTests(unittest.TestCase):
    def _dated(self, start, count, minutes):
        from datetime import datetime, timedelta, timezone
        base = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
        return [{
            "time": (base + timedelta(minutes=i * minutes)).isoformat().replace("+00:00", "Z"),
            "open": 100, "high": 101, "low": 99, "close": 100,
        } for i in range(count)]

    def test_timestamped_timeframes_must_be_chronologically_aligned(self):
        h1 = self._dated("2026-12-15T12:00:00", 20, 60)
        m15 = self._dated("2026-12-16T06:15:00", 10, 15)
        m5 = self._dated("2026-12-16T08:00:00", 10, 5)
        result = smc_ict.analyze_smc_ict(h1, m15, m5)
        self.assertTrue(result["ready"])

    def test_misaligned_timeframes_fail_closed(self):
        h1 = self._dated("2026-12-16T05:00:00", 20, 60)
        m15 = self._dated("2026-12-16T06:15:00", 10, 15)
        m5 = self._dated("2026-12-16T06:00:00", 10, 5)
        result = smc_ict.analyze_smc_ict(h1, m15, m5)
        self.assertFalse(result["ready"])
        self.assertFalse(result.get("confirmed", False))

    def test_unexpected_internal_candle_gap_fails_closed(self):
        h1 = self._dated("2026-12-15T12:00:00", 20, 60)
        m15 = self._dated("2026-12-16T06:15:00", 10, 15)
        m5 = self._dated("2026-12-16T08:00:00", 10, 5)
        for candle in m5[5:]:
            from datetime import datetime, timedelta
            stamp = datetime.fromisoformat(candle["time"].replace("Z", "+00:00")) + timedelta(minutes=10)
            candle["time"] = stamp.isoformat().replace("+00:00", "Z")
        self.assertFalse(smc_ict.analyze_smc_ict(h1, m15, m5)["ready"])

    def test_partial_timestamps_fail_closed(self):
        h1 = self._dated("2026-12-16T05:00:00", 20, 60)
        m15 = self._dated("2026-12-16T06:15:00", 10, 15)
        m5 = self._dated("2026-12-16T07:10:00", 10, 5)
        del m5[-1]["time"]
        self.assertFalse(smc_ict.analyze_smc_ict(h1, m15, m5)["ready"])


    def test_friday_close_and_good_friday_market_gaps_are_accepted(self):
        friday_h1 = self._dated("2026-07-31T01:00:00", 20, 60)
        friday_h1 += self._dated("2026-08-01T00:00:00", 1, 60)
        friday_m15 = self._dated("2026-07-31T22:30:00", 10, 15)
        friday_m5 = self._dated("2026-08-01T00:10:00", 10, 5)
        self.assertTrue(smc_ict._validate_mtf_timestamps(friday_h1, friday_m15, friday_m5))

        holiday_h1 = self._dated("2026-04-02T01:00:00", 20, 60)
        holiday_h1 += self._dated("2026-04-05T00:00:00", 1, 60)
        holiday_m15 = self._dated("2026-04-04T22:30:00", 10, 15)
        holiday_m5 = self._dated("2026-04-05T00:10:00", 10, 5)
        self.assertTrue(smc_ict._validate_mtf_timestamps(holiday_h1, holiday_m15, holiday_m5))

    def test_multi_hour_weekday_data_gap_remains_rejected(self):
        h1 = self._dated("2026-07-29T01:00:00", 20, 60)
        h1 += self._dated("2026-07-30T00:00:00", 1, 60)
        m15 = self._dated("2026-07-29T22:30:00", 10, 15)
        m5 = self._dated("2026-07-30T00:10:00", 10, 5)
        self.assertFalse(smc_ict._validate_mtf_timestamps(h1, m15, m5))


if __name__ == "__main__":
    unittest.main()
