import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_market_liquidity import (
    collect_market_liquidity,
    load_cached_market_liquidity,
)


class FakeScreenerProvider:
    def __init__(self) -> None:
        self.payloads = {
            "成交额超过10亿的个股": (108, ["AAA.SZ", "BBB.SZ", "CCC.SZ"]),
            "连续5日主力净流入": (66, ["AAA.SZ", "BBB.SZ"]),
            "主力净流入大于5000": (89, ["AAA.SZ", "DDD.SZ"]),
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
                "name": "机器人",
                "sector_type": "concept",
                "change_pct": 5.8,
                "main_net_inflow": 11.4,
                "rise_count": 34,
                "fall_count": 7,
                "limit_up_count": 6,
                "member_count": 41,
            },
            {
                "code": "BK1002",
                "name": "半导体",
                "sector_type": "industry",
                "change_pct": 3.3,
                "main_net_inflow": 4.6,
                "rise_count": 20,
                "fall_count": 13,
                "limit_up_count": 2,
                "member_count": 33,
            },
        ]


class AiMarketLiquidityTests(unittest.TestCase):
    def test_collect_market_liquidity_writes_cache_and_prompt_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            result = collect_market_liquidity(
                screener_provider=FakeScreenerProvider(),
                sector_provider=FakeEastmoneyProvider(),
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                persist=True,
            )

            latest_path = runtime_root / "market_liquidity" / "latest.json"
            dated_path = runtime_root / "market_liquidity" / "2026-04-23.json"
            self.assertTrue(latest_path.exists())
            self.assertTrue(dated_path.exists())
            self.assertEqual(result["interface_version"], "market-liquidity/v1")
            self.assertIn("流动性结论:", result["prompt_context"])

    def test_load_cached_market_liquidity_returns_formatted_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            collect_market_liquidity(
                screener_provider=FakeScreenerProvider(),
                sector_provider=FakeEastmoneyProvider(),
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                persist=True,
            )
            cached = load_cached_market_liquidity(runtime_root=runtime_root)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["trade_date"], "2026-04-23")
        self.assertIn("板块层:", cached["prompt_context"])


if __name__ == "__main__":
    unittest.main()
