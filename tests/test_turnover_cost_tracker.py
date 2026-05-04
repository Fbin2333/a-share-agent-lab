from __future__ import annotations

import unittest

from wyckoff_quant.core.turnover_cost_tracker import compute_turnover_cost


def _build_bars(
    closes: list[float],
    volumes: list[float],
    turnover_rates: list[float],
) -> list[dict[str, float | str]]:
    bars: list[dict[str, float | str]] = []
    for index, close in enumerate(closes):
        bars.append(
            {
                "date": f"2026-03-{index + 1:02d}",
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": volumes[index],
                "turnover_rate": turnover_rates[index],
            }
        )
    return bars


class TurnoverCostTrackerTests(unittest.TestCase):
    def test_compute_turnover_cost_detects_upward_migration(self) -> None:
        bars = _build_bars(
            [10.0] * 15 + [10.5] * 5,
            [1000.0] * 15 + [2000.0] * 5,
            [2.0] * 15 + [6.0] * 5,
        )

        result = compute_turnover_cost(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["migration_direction"], "up")
        self.assertGreater(result["elevation_rate"], 0.02)
        self.assertAlmostEqual(result["turnover_short"], 0.30, places=4)
        self.assertTrue(result["high_turnover_with_hold"])

    def test_compute_turnover_cost_detects_downward_migration(self) -> None:
        bars = _build_bars(
            [10.0] * 15 + [9.4] * 5,
            [1000.0] * 20,
            [2.0] * 20,
        )

        result = compute_turnover_cost(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["migration_direction"], "down")
        self.assertLess(result["elevation_rate"], -0.02)

    def test_compute_turnover_cost_detects_flat_migration(self) -> None:
        bars = _build_bars(
            [10.0] * 15 + [10.1] * 5,
            [1000.0] * 20,
            [2.0] * 20,
        )

        result = compute_turnover_cost(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["migration_direction"], "flat")
        self.assertLess(abs(result["elevation_rate"]), 0.02)

    def test_compute_turnover_cost_flags_high_turnover_with_hold(self) -> None:
        bars = _build_bars(
            [10.0] * 15 + [10.0, 10.1, 10.2, 10.2, 10.15],
            [1000.0] * 20,
            [0.02] * 15 + [7.0] * 5,
        )

        result = compute_turnover_cost(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertAlmostEqual(result["turnover_short"], 0.35, places=4)
        self.assertTrue(result["high_turnover_with_hold"])

    def test_compute_turnover_cost_returns_none_when_history_is_short(self) -> None:
        bars = _build_bars([10.0] * 19, [1000.0] * 19, [2.0] * 19)

        self.assertIsNone(compute_turnover_cost(bars))


if __name__ == "__main__":
    unittest.main()
