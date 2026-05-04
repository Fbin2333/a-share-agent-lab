import unittest

from wyckoff_quant.core.market_liquidity_engine import generate_market_liquidity_report


def _entry(count: int, symbols: list[str], query: str) -> dict[str, object]:
    return {"query": query, "count": count, "symbols": symbols}


class MarketLiquidityEngineTests(unittest.TestCase):
    def test_generate_market_liquidity_report_marks_focused_when_sector_and_core_are_concentrated(self) -> None:
        query_results = {
            "active_turnover_pool": _entry(110, ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ", "EEE.SZ"], "成交额超过10亿的个股"),
            "persistent_inflow_pool": _entry(72, ["AAA.SZ", "BBB.SZ", "CCC.SZ"], "连续5日主力净流入"),
            "intraday_inflow_pool": _entry(95, ["AAA.SZ", "BBB.SZ", "DDD.SZ"], "主力净流入大于5000"),
        }
        sector_snapshots = [
            {
                "code": "BK1001",
                "name": "机器人",
                "sector_type": "concept",
                "change_pct": 6.2,
                "main_net_inflow": 12.5,
                "rise_count": 38,
                "fall_count": 6,
                "limit_up_count": 8,
                "member_count": 44,
            },
            {
                "code": "BK1002",
                "name": "半导体",
                "sector_type": "industry",
                "change_pct": 3.8,
                "main_net_inflow": 5.1,
                "rise_count": 22,
                "fall_count": 14,
                "limit_up_count": 3,
                "member_count": 36,
            },
            {
                "code": "BK1003",
                "name": "航运",
                "sector_type": "industry",
                "change_pct": 0.9,
                "main_net_inflow": -1.2,
                "rise_count": 11,
                "fall_count": 19,
                "limit_up_count": 0,
                "member_count": 30,
            },
        ]
        sector_analysis = [
            {"sector_code": "BK1001", "sector_name": "机器人", "heat_score": 92, "current_stage": "LAUNCHING", "entry_window": "good"},
            {"sector_code": "BK1002", "sector_name": "半导体", "heat_score": 71, "current_stage": "FERMENTING", "entry_window": "late"},
            {"sector_code": "BK1003", "sector_name": "航运", "heat_score": 18, "current_stage": "AWAKENING", "entry_window": "best"},
        ]
        symbol_metrics = {
            "AAA.SZ": {"cumulative_turnover": 58.0},
            "BBB.SZ": {"cumulative_turnover": 41.0},
            "CCC.SZ": {"cumulative_turnover": 16.0},
            "DDD.SZ": {"cumulative_turnover": 12.0},
        }

        result = generate_market_liquidity_report(
            query_results,
            sector_snapshots=sector_snapshots,
            sector_analysis=sector_analysis,
            symbol_metrics=symbol_metrics,
            trade_date="2026-04-23",
        )

        self.assertEqual(result["sector_view"]["strongest_sector"]["sector_name"], "机器人")
        self.assertGreater(result["sector_view"]["sector_lead_gap"], 10.0)
        self.assertGreater(result["core_liquidity"]["core_turnover_concentration_ratio"], 0.7)
        self.assertEqual(result["liquidity_assessment"]["capital_permission_hint"], "focused")

    def test_generate_market_liquidity_report_marks_low_confidence_when_sector_snapshot_missing(self) -> None:
        query_results = {
            "active_turnover_pool": _entry(24, ["AAA.SZ", "BBB.SZ"], "成交额超过10亿的个股"),
            "persistent_inflow_pool": _entry(12, ["AAA.SZ"], "连续5日主力净流入"),
            "intraday_inflow_pool": _entry(18, ["BBB.SZ"], "主力净流入大于5000"),
        }

        result = generate_market_liquidity_report(
            query_results,
            sector_snapshots=[],
            trade_date="2026-04-23",
        )

        self.assertEqual(result["liquidity_assessment"]["confidence"], "low")
        self.assertIn("sector_snapshot_missing", result["liquidity_assessment"]["risk_flags"])


if __name__ == "__main__":
    unittest.main()
