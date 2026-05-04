import unittest

from wyckoff_quant.core.symbol_role_classifier import classify_symbol_roles


class SymbolRoleClassifierTests(unittest.TestCase):
    def test_classify_symbol_roles_assigns_fixed_taxonomy(self) -> None:
        input_card = {
            "trade_date": "2026-04-23",
            "mainline": "AI算力",
            "runner_up": "机器人",
            "candidate_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ", "DDD.SZ", "EEE.SZ", "ZZZ.SZ"],
            "candidate_line_membership": {
                "AAA.SZ": "AI算力",
                "BBB.SZ": "AI算力",
                "CCC.SZ": "AI算力",
                "DDD.SZ": "AI算力",
                "EEE.SZ": "AI算力",
                "ZZZ.SZ": "机器人",
            },
            "candidate_features": {
                "AAA.SZ": {
                    "board_height": 4,
                    "is_limit_up": True,
                    "recent_consecutive_boards": 4,
                    "period_return": 9.5,
                    "relative_strength_within_line": 96,
                    "leader_score": 94,
                    "leader_rank_within_line": 1,
                    "cumulative_turnover": 82,
                    "turnover_rate": 66,
                    "main_inflow": 86,
                    "volume_ratio": 2.4,
                    "orderbook_support_score": 82,
                    "line_following_strength": 88,
                    "line_drive_strength": 92,
                    "cross_time_alive_score": 86,
                    "is_first_mover_today": True,
                    "is_continuation_from_yesterday": True,
                },
                "BBB.SZ": {
                    "board_height": 3,
                    "is_limit_up": True,
                    "recent_consecutive_boards": 2,
                    "period_return": 7.0,
                    "relative_strength_within_line": 88,
                    "leader_score": 86,
                    "leader_rank_within_line": 2,
                    "cumulative_turnover": 78,
                    "turnover_rate": 62,
                    "main_inflow": 80,
                    "volume_ratio": 2.0,
                    "orderbook_support_score": 78,
                    "line_following_strength": 84,
                    "line_drive_strength": 82,
                    "cross_time_alive_score": 80,
                    "is_first_mover_today": False,
                    "is_continuation_from_yesterday": True,
                },
                "CCC.SZ": {
                    "board_height": 1,
                    "is_limit_up": False,
                    "recent_consecutive_boards": 0,
                    "period_return": 3.0,
                    "relative_strength_within_line": 68,
                    "leader_score": 60,
                    "leader_rank_within_line": 4,
                    "cumulative_turnover": 96,
                    "turnover_rate": 76,
                    "main_inflow": 92,
                    "volume_ratio": 1.8,
                    "orderbook_support_score": 88,
                    "line_following_strength": 70,
                    "line_drive_strength": 58,
                    "cross_time_alive_score": 86,
                    "is_first_mover_today": False,
                    "is_continuation_from_yesterday": True,
                },
                "DDD.SZ": {
                    "board_height": 2,
                    "is_limit_up": True,
                    "recent_consecutive_boards": 1,
                    "period_return": 8.2,
                    "relative_strength_within_line": 80,
                    "leader_score": 64,
                    "leader_rank_within_line": 5,
                    "cumulative_turnover": 56,
                    "turnover_rate": 50,
                    "main_inflow": 58,
                    "volume_ratio": 2.2,
                    "orderbook_support_score": 76,
                    "line_following_strength": 84,
                    "line_drive_strength": 62,
                    "cross_time_alive_score": 74,
                    "is_first_mover_today": False,
                    "is_continuation_from_yesterday": True,
                },
                "EEE.SZ": {
                    "board_height": 1,
                    "is_limit_up": False,
                    "recent_consecutive_boards": 0,
                    "period_return": 4.5,
                    "relative_strength_within_line": 72,
                    "leader_score": 58,
                    "leader_rank_within_line": 6,
                    "cumulative_turnover": 68,
                    "turnover_rate": 54,
                    "main_inflow": 62,
                    "volume_ratio": 1.6,
                    "orderbook_support_score": 72,
                    "line_following_strength": 74,
                    "line_drive_strength": 56,
                    "cross_time_alive_score": 78,
                    "historical_leader_flag": True,
                    "historical_mainline_tags": ["AI算力"],
                    "historical_recognition_score": 90,
                    "return_from_old_leader_flag": True,
                },
                "ZZZ.SZ": {
                    "board_height": 3,
                    "is_limit_up": True,
                    "recent_consecutive_boards": 2,
                    "period_return": 8.5,
                    "relative_strength_within_line": 90,
                    "leader_score": 88,
                    "leader_rank_within_line": 1,
                    "cumulative_turnover": 84,
                    "turnover_rate": 68,
                    "main_inflow": 82,
                    "volume_ratio": 2.3,
                    "orderbook_support_score": 80,
                    "line_following_strength": 86,
                    "line_drive_strength": 88,
                    "cross_time_alive_score": 84,
                },
            },
            "mapping_status": "ok",
        }

        result = classify_symbol_roles(input_card)
        roles = {item["symbol"]: item["assigned_role"] for item in result["symbol_roles"]}

        self.assertEqual(roles["AAA.SZ"], "leader")
        self.assertEqual(roles["BBB.SZ"], "co_leader")
        self.assertEqual(roles["CCC.SZ"], "core_midcap")
        self.assertEqual(roles["DDD.SZ"], "best_follower")
        self.assertEqual(roles["EEE.SZ"], "old_leader_return")
        self.assertEqual(roles["ZZZ.SZ"], "noise")
        self.assertEqual(result["mapping_status"], "ok")

    def test_classify_symbol_roles_queues_boundary_ai_referee(self) -> None:
        input_card = {
            "trade_date": "2026-04-23",
            "mainline": "AI算力",
            "runner_up": "机器人",
            "candidate_symbols": ["BBB.SZ"],
            "candidate_line_membership": {"BBB.SZ": "AI算力"},
            "candidate_features": {
                "BBB.SZ": {
                    "board_height": 2,
                    "is_limit_up": True,
                    "recent_consecutive_boards": 1,
                    "period_return": 7.5,
                    "relative_strength_within_line": 84,
                    "leader_score": 82,
                    "leader_rank_within_line": 2,
                    "cumulative_turnover": 70,
                    "turnover_rate": 56,
                    "main_inflow": 72,
                    "volume_ratio": 2.0,
                    "orderbook_support_score": 74,
                    "line_following_strength": 82,
                    "line_drive_strength": 74,
                    "cross_time_alive_score": 78,
                    "is_first_mover_today": False,
                    "is_continuation_from_yesterday": True,
                }
            },
        }

        result = classify_symbol_roles(input_card)

        self.assertIn(result["symbol_roles"][0]["assigned_role"], {"co_leader", "best_follower"})
        self.assertTrue(result["symbol_roles"][0]["ai_referee"]["required"])
        self.assertEqual(
            set(result["symbol_roles"][0]["ai_referee"]["candidate_roles"]),
            {"co_leader", "best_follower"},
        )
        self.assertEqual(result["ai_referee_policy"]["recommended_ai_profile"], "small_structured_json_judge")
        self.assertEqual(result["ai_referee_queue"][0]["symbol"], "BBB.SZ")


if __name__ == "__main__":
    unittest.main()
