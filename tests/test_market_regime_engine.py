import unittest

from wyckoff_quant.core.market_regime_engine import generate_market_regime_report


def _entry(count: int, symbols: list[str], query: str) -> dict[str, object]:
    return {
        "query": query,
        "count": count,
        "symbols": symbols,
    }


def _query_results(
    *,
    yesterday_limit_up: tuple[int, list[str]],
    two_board: tuple[int, list[str]],
    three_board: tuple[int, list[str]],
    four_plus_board: tuple[int, list[str]],
    touch_limit_up: tuple[int, list[str]],
    broken_limit_up: tuple[int, list[str]],
    prev_limit_up_high_open: tuple[int, list[str]],
    prev_limit_up_low_open: tuple[int, list[str]],
    prev_limit_up_red: tuple[int, list[str]],
    prev_limit_up_drop_gt_3: tuple[int, list[str]],
    today_limit_up: tuple[int, list[str]] = (0, []),
    today_limit_down: tuple[int, list[str]] = (0, []),
) -> dict[str, dict[str, object]]:
    return {
        "yesterday_limit_up": _entry(*yesterday_limit_up, query="昨日涨停"),
        "two_board": _entry(*two_board, query="2连板"),
        "three_board": _entry(*three_board, query="3连板"),
        "four_plus_board": _entry(*four_plus_board, query="4连板"),
        "touch_limit_up": _entry(*touch_limit_up, query="触及涨停"),
        "broken_limit_up": _entry(*broken_limit_up, query="炸板"),
        "prev_limit_up_high_open": _entry(*prev_limit_up_high_open, query="昨日涨停 今日高开"),
        "prev_limit_up_low_open": _entry(*prev_limit_up_low_open, query="昨日涨停 今日低开"),
        "prev_limit_up_red": _entry(*prev_limit_up_red, query="昨日涨停 今日红盘"),
        "prev_limit_up_drop_gt_3": _entry(*prev_limit_up_drop_gt_3, query="昨日涨停 今日跌幅大于3%"),
        "today_limit_up": _entry(*today_limit_up, query="今日涨停"),
        "today_limit_down": _entry(*today_limit_down, query="今日跌停"),
    }


class MarketRegimeEngineTests(unittest.TestCase):
    def test_generate_market_regime_report_marks_markup_when_evidence_is_strong(self) -> None:
        previous_snapshot = {
            "query_results": {
                "two_board": {"symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"]},
                "three_board": {"symbols": ["EEE.SZ", "FFF.SZ"]},
                "four_plus_board": {"symbols": ["GGG.SZ"]},
            },
            "carry_forward_snapshot": {
                "current_leader_symbols": ["GGG.SZ", "EEE.SZ"],
            },
        }
        query_results = _query_results(
            yesterday_limit_up=(10, [f"S{i:03d}.SZ" for i in range(10)]),
            two_board=(5, ["HHH.SZ", "III.SZ", "JJJ.SZ", "KKK.SZ", "LLL.SZ"]),
            three_board=(4, ["AAA.SZ", "BBB.SZ", "CCC.SZ", "EEE.SZ"]),
            four_plus_board=(2, ["FFF.SZ", "GGG.SZ"]),
            touch_limit_up=(14, [f"T{i:03d}.SZ" for i in range(14)]),
            broken_limit_up=(2, ["BROKEN1.SZ", "BROKEN2.SZ"]),
            prev_limit_up_high_open=(5, ["GGG.SZ", "EEE.SZ", "S000.SZ", "S001.SZ", "S002.SZ"]),
            prev_limit_up_low_open=(1, ["S009.SZ"]),
            prev_limit_up_red=(8, ["GGG.SZ", "EEE.SZ", "S000.SZ", "S001.SZ", "S002.SZ", "S003.SZ", "S004.SZ", "S005.SZ"]),
            prev_limit_up_drop_gt_3=(1, ["S009.SZ"]),
            today_limit_up=(18, [f"U{i:03d}.SZ" for i in range(18)]),
            today_limit_down=(2, ["D001.SZ", "D002.SZ"]),
        )

        result = generate_market_regime_report(
            query_results,
            trade_date="2026-04-23",
            previous_snapshot=previous_snapshot,
        )

        metrics = result["evidence_metrics"]
        permission = result["market_permission"]
        self.assertAlmostEqual(metrics["two_to_three_promotion_ratio"], 0.75, places=4)
        self.assertAlmostEqual(metrics["three_to_four_promotion_ratio"], 0.5, places=4)
        self.assertAlmostEqual(metrics["leader_open_premium_ratio"], 1.0, places=4)
        self.assertTrue(permission["attack_permission"])
        self.assertEqual(permission["attack_level"], "focused")
        self.assertEqual(permission["cycle_state"], "markup")
        self.assertEqual(result["evidence_scorecard"]["promotion"], "green")

    def test_generate_market_regime_report_blocks_attack_on_collective_weakness(self) -> None:
        previous_snapshot = {
            "query_results": {
                "two_board": {"symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ"]},
                "three_board": {"symbols": ["EEE.SZ", "FFF.SZ"]},
                "four_plus_board": {"symbols": ["GGG.SZ"]},
            }
        }
        query_results = _query_results(
            yesterday_limit_up=(10, [f"S{i:03d}.SZ" for i in range(10)]),
            two_board=(4, ["HHH.SZ", "III.SZ", "JJJ.SZ", "KKK.SZ"]),
            three_board=(1, ["AAA.SZ"]),
            four_plus_board=(0, []),
            touch_limit_up=(10, [f"T{i:03d}.SZ" for i in range(10)]),
            broken_limit_up=(5, ["B1.SZ", "B2.SZ", "B3.SZ", "B4.SZ", "B5.SZ"]),
            prev_limit_up_high_open=(0, []),
            prev_limit_up_low_open=(6, ["S000.SZ", "S001.SZ", "S002.SZ", "S003.SZ", "S004.SZ", "S005.SZ"]),
            prev_limit_up_red=(2, ["S008.SZ", "S009.SZ"]),
            prev_limit_up_drop_gt_3=(4, ["S000.SZ", "S001.SZ", "S002.SZ", "S003.SZ"]),
            today_limit_up=(5, [f"U{i:03d}.SZ" for i in range(5)]),
            today_limit_down=(7, [f"D{i:03d}.SZ" for i in range(7)]),
        )

        result = generate_market_regime_report(
            query_results,
            trade_date="2026-04-23",
            previous_snapshot=previous_snapshot,
        )

        permission = result["market_permission"]
        self.assertTrue(result["evidence_metrics"]["collective_weakness_flag"])
        self.assertFalse(permission["attack_permission"])
        self.assertEqual(permission["attack_level"], "forbid")
        self.assertEqual(permission["cycle_state"], "cooldown")
        self.assertIn("collective_weakness", permission["risk_flags"])

    def test_generate_market_regime_report_marks_data_quality_when_previous_snapshot_missing(self) -> None:
        query_results = _query_results(
            yesterday_limit_up=(8, [f"S{i:03d}.SZ" for i in range(8)]),
            two_board=(3, ["AAA.SZ", "BBB.SZ", "CCC.SZ"]),
            three_board=(1, ["AAA.SZ"]),
            four_plus_board=(0, []),
            touch_limit_up=(6, [f"T{i:03d}.SZ" for i in range(6)]),
            broken_limit_up=(2, ["B1.SZ", "B2.SZ"]),
            prev_limit_up_high_open=(2, ["S000.SZ", "S001.SZ"]),
            prev_limit_up_low_open=(2, ["S006.SZ", "S007.SZ"]),
            prev_limit_up_red=(4, ["S000.SZ", "S001.SZ", "S002.SZ", "S003.SZ"]),
            prev_limit_up_drop_gt_3=(1, ["S007.SZ"]),
        )

        result = generate_market_regime_report(query_results, trade_date="2026-04-23")

        self.assertIn("previous_snapshot", result["data_quality"]["missing_fields"])
        self.assertEqual(result["market_permission"]["confidence"], "low")
        self.assertIn("previous_snapshot_missing", result["market_permission"]["risk_flags"])

    def test_broken_limit_ratio_does_not_exceed_one_when_touch_query_underreports(self) -> None:
        query_results = _query_results(
            yesterday_limit_up=(8, [f"S{i:03d}.SZ" for i in range(8)]),
            two_board=(3, ["AAA.SZ", "BBB.SZ", "CCC.SZ"]),
            three_board=(1, ["AAA.SZ"]),
            four_plus_board=(0, []),
            touch_limit_up=(2, ["T001.SZ", "T002.SZ"]),
            broken_limit_up=(5, [f"B{i:03d}.SZ" for i in range(5)]),
            prev_limit_up_high_open=(2, ["S000.SZ", "S001.SZ"]),
            prev_limit_up_low_open=(2, ["S006.SZ", "S007.SZ"]),
            prev_limit_up_red=(4, ["S000.SZ", "S001.SZ", "S002.SZ", "S003.SZ"]),
            prev_limit_up_drop_gt_3=(1, ["S007.SZ"]),
        )

        result = generate_market_regime_report(query_results, trade_date="2026-04-23")

        metrics = result["evidence_metrics"]
        self.assertEqual(metrics["broken_limit_up_ratio"], 1.0)
        self.assertEqual(metrics["broken_limit_up_ratio_denominator"], 5)
        self.assertTrue(metrics["broken_limit_up_ratio_adjusted"])


if __name__ == "__main__":
    unittest.main()
