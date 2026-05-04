import unittest

from wyckoff_quant.core.intraday_confirmation_engine import generate_intraday_confirmation_report


class IntradayConfirmationEngineTests(unittest.TestCase):
    def test_generate_intraday_confirmation_report_confirms_attack_when_signals_hold(self) -> None:
        input_card = {
            "attack_permission_preopen": True,
            "attack_level_preopen": "normal",
            "mainline": "AI算力",
            "runner_up": "机器人",
            "core_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
            "runner_up_core_symbols": ["DDD.SZ", "EEE.SZ"],
            "risk_flags_preopen": [],
            "yesterday_high_pool_size": 8,
            "high_pool_open_negative_ratio": 0.18,
            "high_pool_red_ratio_0935": 0.72,
            "high_pool_alive_ratio_1000": 0.75,
            "collective_weakness_flag": False,
            "leader_open_premium_pct": 4.2,
            "leader_premium_hold_pct_0935": 3.3,
            "leader_premium_hold_pct_1000": 3.0,
            "mainline_core_alive_count_0935": 3,
            "mainline_core_alive_count_1000": 3,
            "runner_up_core_alive_count_0935": 1,
            "runner_up_core_alive_count_1000": 1,
            "core_pullback_score_0935": 82.0,
            "core_pullback_score_1000": 78.0,
            "orderbook_support_score_0935": 74.0,
            "orderbook_support_score_1000": 71.0,
            "mainline_lead_gap_preopen": 14.0,
            "mainline_lead_gap_0935": 16.0,
            "mainline_lead_gap_1000": 13.0,
            "mainline_breadth_score_preopen": 0.72,
            "mainline_breadth_score_0935": 0.76,
            "mainline_breadth_score_1000": 0.70,
        }

        result = generate_intraday_confirmation_report(
            input_card,
            trade_date="2026-04-23",
            checkpoint="10:00",
        )

        self.assertEqual(result["decision"], "confirm_attack")
        self.assertFalse(result["hard_failure"])
        self.assertEqual(result["scorecard"]["core_survival"], "green")

    def test_generate_intraday_confirmation_report_cancels_when_mainline_reverses_and_leader_breaks(self) -> None:
        input_card = {
            "attack_permission_preopen": True,
            "attack_level_preopen": "focused",
            "mainline": "AI算力",
            "runner_up": "机器人",
            "core_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
            "runner_up_core_symbols": ["DDD.SZ", "EEE.SZ", "FFF.SZ"],
            "risk_flags_preopen": [],
            "yesterday_high_pool_size": 8,
            "high_pool_open_negative_ratio": 0.58,
            "high_pool_red_ratio_0935": 0.28,
            "high_pool_alive_ratio_1000": 0.22,
            "collective_weakness_flag": True,
            "leader_open_premium_pct": 3.6,
            "leader_premium_hold_pct_0935": -0.8,
            "leader_premium_hold_pct_1000": -2.4,
            "mainline_core_alive_count_0935": 1,
            "mainline_core_alive_count_1000": 1,
            "runner_up_core_alive_count_0935": 2,
            "runner_up_core_alive_count_1000": 3,
            "core_pullback_score_0935": 35.0,
            "core_pullback_score_1000": 18.0,
            "orderbook_support_score_0935": 28.0,
            "orderbook_support_score_1000": 15.0,
            "mainline_lead_gap_preopen": 12.0,
            "mainline_lead_gap_0935": -2.0,
            "mainline_lead_gap_1000": -8.0,
            "mainline_breadth_score_preopen": 0.70,
            "mainline_breadth_score_0935": 0.34,
            "mainline_breadth_score_1000": 0.26,
        }

        result = generate_intraday_confirmation_report(
            input_card,
            trade_date="2026-04-23",
            checkpoint="10:00",
        )

        self.assertEqual(result["decision"], "cancel_attack")
        self.assertTrue(result["hard_failure"])
        self.assertIn("mainline_reversed_by_runner_up", result["hard_failure_reasons"])
        self.assertIn("leader_premium_lost", result["hard_failure_reasons"])

    def test_generate_intraday_confirmation_report_downgrades_when_signals_are_mixed(self) -> None:
        input_card = {
            "attack_permission_preopen": True,
            "attack_level_preopen": "normal",
            "mainline": "AI算力",
            "runner_up": "机器人",
            "core_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
            "runner_up_core_symbols": ["DDD.SZ", "EEE.SZ"],
            "risk_flags_preopen": [],
            "yesterday_high_pool_size": 8,
            "high_pool_open_negative_ratio": 0.34,
            "high_pool_red_ratio_0935": 0.54,
            "collective_weakness_flag": False,
            "leader_open_premium_pct": 2.0,
            "leader_premium_hold_pct_0935": 0.8,
            "mainline_core_alive_count_0935": 2,
            "runner_up_core_alive_count_0935": 1,
            "core_pullback_score_0935": 55.0,
            "orderbook_support_score_0935": 51.0,
            "mainline_lead_gap_preopen": 12.0,
            "mainline_lead_gap_0935": 7.5,
            "mainline_breadth_score_preopen": 0.72,
            "mainline_breadth_score_0935": 0.60,
        }

        result = generate_intraday_confirmation_report(
            input_card,
            trade_date="2026-04-23",
            checkpoint="09:35",
        )

        self.assertEqual(result["decision"], "downgrade_to_light")
        self.assertEqual(result["next_check_time"], "10:00")


if __name__ == "__main__":
    unittest.main()
