from __future__ import annotations

import unittest

from wyckoff_quant.core.volume_price_confirmation import analyze_volume_price


def _build_bars(
    closes: list[float],
    volumes: list[float],
) -> list[dict[str, float | str]]:
    bars: list[dict[str, float | str]] = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index > 0 else close
        change_pct = 0.0 if index == 0 else round((close / previous - 1.0) * 100.0, 4)
        bars.append(
            {
                "date": f"2026-04-{index + 1:02d}",
                "open": previous,
                "high": max(close, previous) * 1.01,
                "low": min(close, previous) * 0.99,
                "close": close,
                "volume": volumes[index],
                "change_pct": change_pct,
            }
        )
    return bars


class VolumePriceConfirmationTests(unittest.TestCase):
    def test_analyze_volume_price_detects_confirmed_move(self) -> None:
        bars = _build_bars(
            [100.0] * 15 + [101.0, 102.0, 103.0, 104.0, 106.0],
            [1000.0] * 15 + [1400.0] * 5,
        )

        result = analyze_volume_price(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["daily_confirmation"], "confirmed")
        self.assertIsNone(result["divergence_type"])
        self.assertEqual(result["divergence_days"], 0)

    def test_analyze_volume_price_detects_divergent_and_neutral_moves(self) -> None:
        divergent_bars = _build_bars(
            [100.0] * 15 + [101.0, 102.0, 103.0, 104.0, 106.0],
            [1000.0] * 15 + [600.0] * 5,
        )
        neutral_bars = _build_bars(
            [100.0] * 15 + [100.0, 100.2, 100.3, 100.4, 100.45],
            [1000.0] * 20,
        )

        divergent = analyze_volume_price(divergent_bars)
        neutral = analyze_volume_price(neutral_bars)

        self.assertIsNotNone(divergent)
        self.assertIsNotNone(neutral)
        assert divergent is not None
        assert neutral is not None
        self.assertEqual(divergent["daily_confirmation"], "divergent")
        self.assertEqual(divergent["divergence_type"], "price_up_volume_down")
        self.assertGreaterEqual(divergent["divergence_days"], 1)
        self.assertEqual(neutral["daily_confirmation"], "neutral")
        self.assertIsNone(neutral["divergence_type"])

    def test_analyze_volume_price_detects_stopping_volume(self) -> None:
        bars = _build_bars(
            [100.0] * 14 + [99.0, 96.0, 96.5, 96.7, 96.9, 97.1],
            [1000.0] * 15 + [3000.0, 1200.0, 1200.0, 1200.0, 1200.0],
        )

        result = analyze_volume_price(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(result["stopping_volume"])

    def test_analyze_volume_price_detects_climax_volume(self) -> None:
        bars = _build_bars(
            [100.0] * 15 + [100.5, 100.8, 101.0, 101.2, 101.5],
            [1000.0] * 19 + [3000.0],
        )

        result = analyze_volume_price(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(result["climax_volume"])

    def test_analyze_volume_price_detects_low_volume_test(self) -> None:
        bars = _build_bars(
            [100.0] * 15 + [99.0, 97.0, 97.5, 98.0, 98.5],
            [1000.0] * 15 + [500.0, 500.0, 800.0, 900.0, 1000.0],
        )

        result = analyze_volume_price(bars)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(result["low_volume_test"])

    def test_analyze_volume_price_marks_volume_position_semantics(self) -> None:
        resistance_bars = _build_bars(
            [float(index + 1) for index in range(60)],
            [1000.0] * 55 + [1500.0] * 5,
        )
        support_bars = _build_bars(
            [float(60 - index) for index in range(60)],
            [1000.0] * 55 + [1500.0] * 5,
        )

        resistance = analyze_volume_price(resistance_bars)
        support = analyze_volume_price(support_bars)

        self.assertIsNotNone(resistance)
        self.assertIsNotNone(support)
        assert resistance is not None
        assert support is not None
        self.assertEqual(resistance["volume_at_position"], "high_volume_at_resistance")
        self.assertEqual(support["volume_at_position"], "high_volume_at_support")


if __name__ == "__main__":
    unittest.main()
