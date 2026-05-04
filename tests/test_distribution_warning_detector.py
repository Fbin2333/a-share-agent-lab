from __future__ import annotations

import unittest

from wyckoff_quant.core.distribution_warning_detector import detect_distribution_warning


def _build_bars(
    closes: list[float],
    volumes: list[float],
    turnover_rates: list[float],
) -> list[dict[str, float | str]]:
    bars: list[dict[str, float | str]] = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index > 0 else close
        change_pct = 0.0 if index == 0 else round((close / previous - 1.0) * 100.0, 4)
        bars.append(
            {
                "date": f"2026-05-{index + 1:02d}",
                "open": previous,
                "high": max(close, previous) * 1.01,
                "low": min(close, previous) * 0.99,
                "close": close,
                "volume": volumes[index],
                "change_pct": change_pct,
                "turnover_rate": turnover_rates[index],
            }
        )
    return bars


class DistributionWarningDetectorTests(unittest.TestCase):
    def test_detect_distribution_warning_returns_none_when_history_is_short(self) -> None:
        bars = _build_bars([100.0] * 59, [1000.0] * 59, [2.0] * 59)

        self.assertIsNone(detect_distribution_warning(bars))

    def test_detect_distribution_warning_stays_safe_when_not_at_high(self) -> None:
        closes = [100.0 + index for index in range(30)] + [129.0 - index for index in range(30)]
        bars = _build_bars(closes, [1000.0] * 60, [2.0] * 60)

        result = detect_distribution_warning(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["risk_level"], "safe")
        self.assertEqual(result["evidence"], [])
        self.assertEqual(result["days_at_high"], 0)

    def test_detect_distribution_warning_marks_warning_with_two_evidences(self) -> None:
        closes = [100.0 + index for index in range(55)] + [155.0, 155.2, 155.4, 155.5, 155.6]
        bars = _build_bars(closes, [1000.0] * 55 + [1150.0] * 5, [2.0] * 55 + [7.0] * 5)

        result = detect_distribution_warning(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["risk_level"], "warning")
        self.assertEqual(
            result["evidence"],
            ["high_turnover_at_peak", "price_stalling_on_volume"],
        )
        self.assertAlmostEqual(result["distribution_score"], 0.5, places=4)
        self.assertGreaterEqual(result["days_at_high"], 5)

    def test_detect_distribution_warning_marks_danger_with_all_evidences(self) -> None:
        closes = [100.0 + index for index in range(55)] + [155.0, 155.2, 155.3, 155.35, 155.4]
        bars = _build_bars(closes, [1000.0] * 55 + [1500.0] * 5, [2.0] * 55 + [8.0] * 5)
        flows = [
            {"date": bars[-3]["date"], "main_net_inflow": -1.0},
            {"date": bars[-2]["date"], "main_net_inflow": -3.0},
            {"date": bars[-1]["date"], "main_net_inflow": -6.0},
        ]

        result = detect_distribution_warning(bars, flows)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["risk_level"], "danger")
        self.assertEqual(
            result["evidence"],
            [
                "volume_price_divergence_at_high",
                "high_turnover_at_peak",
                "main_outflow_accelerating",
                "price_stalling_on_volume",
            ],
        )
        self.assertAlmostEqual(result["distribution_score"], 1.0, places=4)


if __name__ == "__main__":
    unittest.main()
