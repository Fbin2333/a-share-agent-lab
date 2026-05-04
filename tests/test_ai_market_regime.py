import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_market_regime import (
    collect_market_regime,
    load_cached_market_regime,
)


class FakeScreenerProvider:
    def __init__(self) -> None:
        self.payloads = {
            "昨日涨停": (10, [f"S{i:03d}.SZ" for i in range(10)]),
            "2连板": (4, ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"]),
            "3连板": (3, ["AAA.SZ", "BBB.SZ", "EEE.SZ"]),
            "4连板": (2, ["FFF.SZ", "GGG.SZ"]),
            "触及涨停": (12, [f"T{i:03d}.SZ" for i in range(12)]),
            "炸板": (2, ["B1.SZ", "B2.SZ"]),
            "昨日涨停 今日高开": (4, ["FFF.SZ", "S000.SZ", "S001.SZ", "S002.SZ"]),
            "昨日涨停 今日低开": (2, ["S008.SZ", "S009.SZ"]),
            "昨日涨停 今日红盘": (7, ["FFF.SZ", "S000.SZ", "S001.SZ", "S002.SZ", "S003.SZ", "S004.SZ", "S005.SZ"]),
            "昨日涨停 今日跌幅大于3%": (1, ["S009.SZ"]),
            "今日涨停": (16, [f"U{i:03d}.SZ" for i in range(16)]),
            "今日跌停": (1, ["D001.SZ"]),
        }

    def search_by_query(self, query: str, *, limit: int = 200) -> dict:
        count, symbols = self.payloads[query]
        return {
            "query": query,
            "total": count,
            "candidates": [{"symbol": symbol} for symbol in symbols[:limit]],
        }


class AiMarketRegimeTests(unittest.TestCase):
    def test_collect_market_regime_writes_cache_and_prompt_context(self) -> None:
        previous_snapshot = {
            "query_results": {
                "two_board": {"symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"]},
                "three_board": {"symbols": ["FFF.SZ"]},
                "four_plus_board": {"symbols": ["GGG.SZ"]},
            }
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            result = collect_market_regime(
                provider=FakeScreenerProvider(),
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                previous_snapshot=previous_snapshot,
                leader_symbols=["FFF.SZ", "GGG.SZ"],
            )

            latest_path = runtime_root / "market_regime" / "latest.json"
            dated_path = runtime_root / "market_regime" / "2026-04-23.json"
            self.assertTrue(latest_path.exists())
            self.assertTrue(dated_path.exists())
            self.assertEqual(result["interface_version"], "market-regime/v1")
            self.assertIn("市场许可:", result["prompt_context"])
            self.assertIn("关键指标:", result["prompt_context"])

    def test_load_cached_market_regime_returns_formatted_context(self) -> None:
        previous_snapshot = {
            "query_results": {
                "two_board": {"symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"]},
                "three_board": {"symbols": ["FFF.SZ"]},
                "four_plus_board": {"symbols": ["GGG.SZ"]},
            }
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            collect_market_regime(
                provider=FakeScreenerProvider(),
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                previous_snapshot=previous_snapshot,
                leader_symbols=["FFF.SZ", "GGG.SZ"],
            )
            cached = load_cached_market_regime(runtime_root=runtime_root)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["trade_date"], "2026-04-23")
        self.assertIn("核心证据:", cached["prompt_context"])


if __name__ == "__main__":
    unittest.main()
