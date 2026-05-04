from __future__ import annotations

import unittest

from wyckoff_quant.core.relative_strength import compute_relative_strength


def _build_bars(
    closes: list[float],
    *,
    dates: list[str] | None = None,
) -> list[dict[str, float | str]]:
    bars: list[dict[str, float | str]] = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index > 0 else close
        change_pct = 0.0 if index == 0 else round((close / previous - 1.0) * 100.0, 4)
        bars.append(
            {
                "date": (dates or [f"2026-01-{day + 1:02d}" for day in range(len(closes))])[index],
                "close": close,
                "change_pct": change_pct,
            }
        )
    return bars


class RelativeStrengthTests(unittest.TestCase):
    def test_compute_relative_strength_on_aligned_bars(self) -> None:
        stock_bars = _build_bars([100.0] * 16 + [102.0, 104.0, 106.0, 108.0, 110.0])
        benchmark_bars = _build_bars([100.0] * 16 + [101.0, 102.0, 103.0, 104.0, 105.0])

        result = compute_relative_strength(stock_bars, benchmark_bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertAlmostEqual(result["rs_5d"], 1.0476, places=4)
        self.assertAlmostEqual(result["rs_20d"], 1.0476, places=4)
        self.assertEqual(result["rs_trend"], "stable")
        self.assertFalse(result["against_market"])
        self.assertEqual(result["against_market_days"], 0)

    def test_compute_relative_strength_returns_none_when_data_is_insufficient(self) -> None:
        stock_bars = _build_bars([100.0] * 20)
        benchmark_bars = _build_bars([100.0] * 20)

        self.assertIsNone(compute_relative_strength(stock_bars, benchmark_bars))

    def test_compute_relative_strength_counts_against_market_days(self) -> None:
        stock_bars = _build_bars([100.0] * 18 + [99.6, 99.3, 99.4])
        benchmark_bars = _build_bars([100.0] * 18 + [99.0, 98.2, 97.8])

        result = compute_relative_strength(stock_bars, benchmark_bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(result["against_market"])
        self.assertEqual(result["against_market_days"], 3)

    def test_compute_relative_strength_aligns_by_date_intersection(self) -> None:
        stock_dates = [f"2026-02-{day + 1:02d}" for day in range(23)]
        benchmark_dates = [f"2026-02-{day + 2:02d}" for day in range(23)]
        stock_bars = _build_bars([100.0 + day for day in range(23)], dates=stock_dates)
        benchmark_bars = _build_bars([100.0 + day * 0.5 for day in range(23)], dates=benchmark_dates)

        result = compute_relative_strength(stock_bars, benchmark_bars)

        self.assertIsNotNone(result)
        assert result is not None
        benchmark_by_date = {bar["date"]: bar for bar in benchmark_bars}
        aligned_pairs = [
            (bar, benchmark_by_date[bar["date"]])
            for bar in stock_bars
            if bar["date"] in benchmark_by_date
        ]
        expected_rs_20d = (
            aligned_pairs[-1][0]["close"] / aligned_pairs[-21][0]["close"]
        ) / (
            aligned_pairs[-1][1]["close"] / aligned_pairs[-21][1]["close"]
        )
        self.assertAlmostEqual(result["rs_20d"], round(expected_rs_20d, 4), places=4)


if __name__ == "__main__":
    unittest.main()
