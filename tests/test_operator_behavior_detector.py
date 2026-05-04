from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from wyckoff_quant.core.operator_behavior_detector import OperatorBehaviorDetector


def _build_bar(
    date: str,
    close: float,
    volume: float,
    *,
    open_price: float | None = None,
    change_pct: float | None = None,
) -> dict[str, float | str]:
    open_value = close if open_price is None else open_price
    return {
        "date": date,
        "open": open_value,
        "high": round(close * 1.02, 2),
        "low": round(close * 0.98, 2),
        "close": close,
        "volume": volume,
        "change_pct": change_pct,
    }


class OperatorBehaviorDetectorTests(unittest.TestCase):
    def test_detect_identifies_probing_pattern(self) -> None:
        closes = [
            100.0,
            101.0,
            102.0,
            103.0,
            104.0,
            105.0,
            106.0,
            107.0,
            108.0,
            109.0,
            110.0,
            111.0,
            112.0,
            108.0,
            107.0,
            106.0,
            110.0,
            112.0,
            111.0,
            113.0,
        ]
        volumes = [1_000_000.0] * 15 + [320_000.0] * 5
        bars = [
            _build_bar(
                f"2026-04-{index + 1:02d}",
                close,
                volumes[index],
                open_price=round(close * 1.015, 2),
                change_pct=(
                    0.0
                    if index == 0
                    else round((close / closes[index - 1] - 1.0) * 100.0, 4)
                ),
            )
            for index, close in enumerate(closes)
        ]
        fund_flow = [
            {"date": bar["date"], "main_net_inflow": 0.0}
            for bar in bars
        ]

        result = OperatorBehaviorDetector().detect("600519.SH", bars, fund_flow)

        self.assertEqual(result["behavior_type"], "PROBING")
        self.assertEqual(result["entry_advice"], "wait")
        self.assertEqual(
            result["active_signals"],
            ["washout_reclaim", "volume_contraction"],
        )
        self.assertGreaterEqual(result["confidence"], 1.0)

    def test_load_from_cache_backfills_change_pct_for_tdx_bars(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir)
            kline_path = runtime_root / "market_cache" / "tdx" / "kline" / "600519.json"
            kline_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "prefetch_time": datetime.now(timezone.utc).isoformat(),
                "bars": [
                    _build_bar("2026-04-01", 100.0, 1_000_000.0),
                    _build_bar("2026-04-02", 103.0, 1_100_000.0),
                    _build_bar("2026-04-03", 101.97, 900_000.0),
                ],
            }
            kline_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            klines, fund_flows = OperatorBehaviorDetector.load_from_cache(
                "600519.SH",
                runtime_root,
            )

        self.assertEqual(fund_flows, [])
        self.assertEqual(klines[0]["change_pct"], None)
        self.assertAlmostEqual(klines[1]["change_pct"], 3.0, places=4)
        self.assertAlmostEqual(klines[2]["change_pct"], -1.0, places=4)


if __name__ == "__main__":
    unittest.main()
