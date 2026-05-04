from __future__ import annotations

import unittest

from wyckoff_quant.core.orderbook_behavior_analyzer import analyze_orderbook_behavior


def _point(time_label: str, price: float, volume: float) -> dict[str, float | str]:
    return {
        "as_of": f"2026-04-16T{time_label}:00+08:00",
        "price": price,
        "minute_volume": volume,
    }


class OrderbookBehaviorAnalyzerTests(unittest.TestCase):
    def test_analyze_orderbook_behavior_detects_buy_pressure_and_morning_strength(self) -> None:
        bundle = {
            "symbol": "600519.SH",
            "snapshot": {"items": [{"price": 101.3}]},
            "trend": {
                "points": [
                    _point("09:30", 100.0, 100.0),
                    _point("10:00", 100.6, 120.0),
                    _point("10:15", 101.0, 1000.0),
                    _point("11:30", 101.2, 150.0),
                    _point("13:00", 101.2, 90.0),
                    _point("14:00", 101.25, 80.0),
                    _point("15:00", 101.3, 100.0),
                ]
            },
            "buy_queue": {
                "levels": [
                    {"level": 1, "price": 101.2, "queued_volume": 1000.0},
                    {"level": 2, "price": 101.1, "queued_volume": 300.0},
                    {"level": 3, "price": 101.0, "queued_volume": 200.0},
                ]
            },
            "sell_queue": {
                "levels": [
                    {"level": 1, "price": 101.3, "queued_volume": 300.0},
                    {"level": 2, "price": 101.4, "queued_volume": 200.0},
                    {"level": 3, "price": 101.5, "queued_volume": 100.0},
                ]
            },
            "price_queue": {"price": 101.3},
        }

        result = analyze_orderbook_behavior(bundle)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertGreater(result["buy_pressure"], result["sell_pressure"])
        self.assertEqual(result["queue_imbalance"], "buy_heavy")
        self.assertEqual(result["key_level_defense"]["defense_strength"], "strong")
        self.assertTrue(result["active_sweep"]["detected"])
        self.assertEqual(result["active_sweep"]["direction"], "buy")
        self.assertEqual(result["session_phase_strength"], "morning_strong")

    def test_analyze_orderbook_behavior_detects_sell_sweep_and_eod_dump(self) -> None:
        bundle = {
            "symbol": "600519.SH",
            "snapshot": {"items": [{"price": 99.0}]},
            "trend": {
                "points": [
                    _point("09:30", 100.0, 100.0),
                    _point("10:00", 99.8, 120.0),
                    _point("13:00", 99.7, 110.0),
                    _point("14:30", 99.7, 90.0),
                    _point("14:45", 99.4, 1500.0),
                    _point("15:00", 99.0, 100.0),
                ]
            },
            "buy_queue": {
                "levels": [
                    {"level": 1, "price": 98.9, "queued_volume": 100.0},
                    {"level": 2, "price": 98.8, "queued_volume": 80.0},
                ]
            },
            "sell_queue": {
                "levels": [
                    {"level": 1, "price": 99.0, "queued_volume": 600.0},
                    {"level": 2, "price": 99.1, "queued_volume": 400.0},
                    {"level": 3, "price": 99.2, "queued_volume": 300.0},
                ]
            },
            "price_queue": {"price": 99.0},
        }

        result = analyze_orderbook_behavior(bundle)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["queue_imbalance"], "sell_heavy")
        self.assertTrue(result["active_sweep"]["detected"])
        self.assertEqual(result["active_sweep"]["direction"], "sell")
        self.assertEqual(result["session_phase_strength"], "eod_dump")

    def test_analyze_orderbook_behavior_returns_none_for_missing_fields(self) -> None:
        self.assertIsNone(analyze_orderbook_behavior({"snapshot": {}}))


if __name__ == "__main__":
    unittest.main()
