import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_mainline_router import (
    collect_mainline_router,
    load_cached_mainline_router,
)


class FakeScreenerProvider:
    def __init__(self) -> None:
        self.payloads = {
            "今日涨停": (18, ["AAA.SZ", "BBB.SZ", "CCC.SZ"]),
            "2连板": (5, ["AAA.SZ", "DDD.SZ"]),
            "3连板": (2, ["AAA.SZ"]),
            "4连板": (1, ["AAA.SZ"]),
            "成交额超过10亿的个股": (109, ["AAA.SZ", "BBB.SZ", "CCC.SZ"]),
            "主力净流入大于5000": (92, ["AAA.SZ", "BBB.SZ"]),
            "昨日涨停 今日红盘": (6, ["AAA.SZ", "BBB.SZ"]),
            "AI算力": (60, ["AAA.SZ", "BBB.SZ", "CCC.SZ"]),
            "固态电池": (55, ["DDD.SZ", "EEE.SZ", "FFF.SZ"]),
        }

    def search_by_query(self, query: str, *, limit: int = 200) -> dict:
        count, symbols = self.payloads[query]
        return {
            "query": query,
            "total": count,
            "candidates": [{"symbol": symbol} for symbol in symbols[:limit]],
        }


class FakeEastmoneyProvider:
    def get_sector_snapshot(self, sector_type: str = "both") -> list[dict]:
        assert sector_type == "both"
        return [
            {
                "code": "BK1001",
                "name": "AI算力",
                "sector_type": "concept",
                "change_pct": 6.0,
                "main_net_inflow": 12.6,
                "rise_count": 32,
                "fall_count": 5,
                "limit_up_count": 6,
                "member_count": 37,
            },
            {
                "code": "BK1002",
                "name": "固态电池",
                "sector_type": "concept",
                "change_pct": 4.2,
                "main_net_inflow": 5.4,
                "rise_count": 24,
                "fall_count": 10,
                "limit_up_count": 3,
                "member_count": 34,
            },
        ]


class AiMainlineRouterTests(unittest.TestCase):
    def test_collect_mainline_router_writes_cache_and_prompt_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            result = collect_mainline_router(
                screener_provider=FakeScreenerProvider(),
                sector_provider=FakeEastmoneyProvider(),
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                persist=True,
            )

            latest_path = runtime_root / "mainline_router" / "latest.json"
            dated_path = runtime_root / "mainline_router" / "2026-04-23.json"
            self.assertTrue(latest_path.exists())
            self.assertTrue(dated_path.exists())
            self.assertEqual(result["interface_version"], "mainline-router/v1")
            self.assertIn("主线结论:", result["prompt_context"])

    def test_load_cached_mainline_router_returns_formatted_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            collect_mainline_router(
                screener_provider=FakeScreenerProvider(),
                sector_provider=FakeEastmoneyProvider(),
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                persist=True,
            )
            cached = load_cached_mainline_router(runtime_root=runtime_root)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["trade_date"], "2026-04-23")
        self.assertIn("核心股:", cached["prompt_context"])


if __name__ == "__main__":
    unittest.main()
