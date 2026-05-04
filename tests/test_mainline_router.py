import unittest

from wyckoff_quant.core.mainline_router import generate_mainline_router_report


def _entry(count: int, symbols: list[str], query: str) -> dict[str, object]:
    return {"query": query, "count": count, "symbols": symbols}


class MainlineRouterTests(unittest.TestCase):
    def test_generate_mainline_router_report_identifies_mainline_with_sector_mapping(self) -> None:
        query_results = {
            "today_limit_up": _entry(18, ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"], "今日涨停"),
            "two_board": _entry(6, ["AAA.SZ", "EEE.SZ"], "2连板"),
            "three_board": _entry(3, ["AAA.SZ"], "3连板"),
            "four_board": _entry(1, ["AAA.SZ"], "4连板"),
            "active_turnover_pool": _entry(112, ["AAA.SZ", "BBB.SZ", "CCC.SZ", "FFF.SZ"], "成交额超过10亿的个股"),
            "intraday_inflow_pool": _entry(94, ["AAA.SZ", "BBB.SZ", "DDD.SZ"], "主力净流入大于5000"),
            "prev_limit_up_red": _entry(8, ["AAA.SZ", "BBB.SZ"], "昨日涨停 今日红盘"),
        }
        sector_snapshots = [
            {
                "code": "BK1001",
                "name": "AI算力",
                "sector_type": "concept",
                "change_pct": 5.9,
                "main_net_inflow": 13.1,
                "rise_count": 30,
                "fall_count": 6,
                "limit_up_count": 7,
                "member_count": 36,
            },
            {
                "code": "BK1002",
                "name": "固态电池",
                "sector_type": "concept",
                "change_pct": 4.1,
                "main_net_inflow": 5.5,
                "rise_count": 24,
                "fall_count": 10,
                "limit_up_count": 3,
                "member_count": 34,
            },
        ]
        sector_analysis = [
            {"sector_code": "BK1001", "sector_name": "AI算力", "heat_score": 90, "current_stage": "LAUNCHING", "entry_window": "good"},
            {"sector_code": "BK1002", "sector_name": "固态电池", "heat_score": 76, "current_stage": "FERMENTING", "entry_window": "late"},
        ]
        sector_component_map = {
            "BK1001": {"symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"]},
            "BK1002": {"symbols": ["EEE.SZ", "FFF.SZ", "GGG.SZ"]},
        }

        result = generate_mainline_router_report(
            query_results,
            sector_snapshots=sector_snapshots,
            sector_analysis=sector_analysis,
            sector_component_map=sector_component_map,
            trade_date="2026-04-23",
        )

        self.assertEqual(result["mainline"]["sector_name"], "AI算力")
        self.assertEqual(result["mainline_decision"]["clarity"], "high")
        self.assertEqual(result["mainline_decision"]["tradability"], "tradable")
        self.assertEqual(result["mainline_decision"]["mapping_status"], "full")
        self.assertIn("AAA.SZ", result["mainline"]["core_symbols"])

    def test_generate_mainline_router_report_degrades_when_mapping_missing(self) -> None:
        query_results = {
            "today_limit_up": _entry(10, ["AAA.SZ", "BBB.SZ"], "今日涨停"),
            "two_board": _entry(3, ["AAA.SZ"], "2连板"),
            "three_board": _entry(1, ["AAA.SZ"], "3连板"),
            "four_board": _entry(0, [], "4连板"),
            "active_turnover_pool": _entry(48, ["AAA.SZ", "CCC.SZ"], "成交额超过10亿的个股"),
            "intraday_inflow_pool": _entry(40, ["BBB.SZ"], "主力净流入大于5000"),
            "prev_limit_up_red": _entry(2, ["AAA.SZ"], "昨日涨停 今日红盘"),
        }
        sector_snapshots = [
            {
                "code": "BK1001",
                "name": "AI算力",
                "sector_type": "concept",
                "change_pct": 4.0,
                "main_net_inflow": 8.0,
                "rise_count": 25,
                "fall_count": 8,
                "limit_up_count": 4,
                "member_count": 33,
            },
            {
                "code": "BK1002",
                "name": "黄金",
                "sector_type": "industry",
                "change_pct": 3.7,
                "main_net_inflow": 7.2,
                "rise_count": 20,
                "fall_count": 11,
                "limit_up_count": 2,
                "member_count": 31,
            },
        ]
        sector_analysis = [
            {"sector_code": "BK1001", "sector_name": "AI算力", "heat_score": 83, "current_stage": "FERMENTING", "entry_window": "late"},
            {"sector_code": "BK1002", "sector_name": "黄金", "heat_score": 80, "current_stage": "FERMENTING", "entry_window": "late"},
        ]

        result = generate_mainline_router_report(
            query_results,
            sector_snapshots=sector_snapshots,
            sector_analysis=sector_analysis,
            sector_component_map=None,
            trade_date="2026-04-23",
        )

        self.assertEqual(result["mainline_decision"]["mapping_status"], "missing")
        self.assertIn("mapping_missing", result["mainline_decision"]["risk_flags"])


if __name__ == "__main__":
    unittest.main()
