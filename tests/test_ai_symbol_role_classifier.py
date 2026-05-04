import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_symbol_role_classifier import (
    apply_codex_mini_referee,
    build_symbol_role_input_card,
    collect_symbol_roles,
    load_cached_symbol_roles,
)


def _mainline_router_context() -> dict:
    return {
        "trade_date": "2026-04-23",
        "mainline": {
            "sector_name": "AI算力",
            "sector_code": "BK1001",
            "core_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
            "supporting_symbols": ["DDD.SZ"],
        },
        "secondary_mainline": {
            "sector_name": "机器人",
            "sector_code": "BK1002",
            "core_symbols": ["EEE.SZ", "FFF.SZ"],
        },
        "mainline_decision": {
            "mapping_status": "full",
            "lead_gap": 16.8,
        },
    }


def _intraday_confirmation_context() -> dict:
    return {
        "trade_date": "2026-04-23",
        "decision": "confirm_attack",
        "preopen_contract": {
            "core_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
        },
        "input_card": {
            "orderbook_support_score_0935": 76.0,
        },
    }


class AiSymbolRoleClassifierTests(unittest.TestCase):
    def test_build_symbol_role_input_card_merges_feature_overrides(self) -> None:
        input_card = build_symbol_role_input_card(
            trade_date="2026-04-23",
            mainline_router_context=_mainline_router_context(),
            intraday_confirmation_context=_intraday_confirmation_context(),
            candidate_features={
                "CCC.SZ": {
                    "cumulative_turnover": 95,
                    "main_inflow": 92,
                    "orderbook_support_score": 88,
                    "line_following_strength": 72,
                    "line_drive_strength": 58,
                }
            },
        )

        self.assertEqual(input_card["mainline"], "AI算力")
        self.assertEqual(input_card["mapping_status"], "ok")
        self.assertEqual(input_card["fourth_layer_decision"], "confirm_attack")
        self.assertEqual(input_card["candidate_features"]["CCC.SZ"]["cumulative_turnover"], 95)
        self.assertIn("partial_candidate_features_derived_from_mainline_router", input_card["data_quality"]["assumptions"])

    def test_proxy_features_use_actual_limit_up_query_membership(self) -> None:
        context = _mainline_router_context()
        context["query_results"] = {
            "today_limit_up": {"symbols": ["BBB.SZ"]},
            "two_board": {"symbols": ["BBB.SZ"]},
            "three_board": {"symbols": []},
            "four_board": {"symbols": []},
            "prev_limit_up_red": {"symbols": ["BBB.SZ"]},
        }

        input_card = build_symbol_role_input_card(
            trade_date="2026-04-23",
            mainline_router_context=context,
            intraday_confirmation_context=_intraday_confirmation_context(),
        )

        features = input_card["candidate_features"]
        self.assertFalse(features["AAA.SZ"]["is_limit_up"])
        self.assertEqual(features["AAA.SZ"]["board_height"], 0)
        self.assertTrue(features["BBB.SZ"]["is_limit_up"])
        self.assertEqual(features["BBB.SZ"]["board_height"], 2)
        self.assertTrue(features["BBB.SZ"]["is_continuation_from_yesterday"])

    def test_collect_symbol_roles_writes_cache_and_prompt_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            result = collect_symbol_roles(
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                mainline_router_context=_mainline_router_context(),
                intraday_confirmation_context=_intraday_confirmation_context(),
                candidate_features={
                    "OLD.SZ": {
                        "candidate_line_membership": "AI算力",
                        "leader_rank_within_line": 6,
                        "leader_score": 62,
                        "relative_strength_within_line": 74,
                        "cumulative_turnover": 68,
                        "main_inflow": 66,
                        "line_following_strength": 76,
                        "line_drive_strength": 60,
                        "cross_time_alive_score": 78,
                        "historical_leader_flag": True,
                        "historical_recognition_score": 88,
                        "return_from_old_leader_flag": True,
                    }
                },
                persist=True,
            )

            latest_path = runtime_root / "symbol_role_snapshots" / "latest.json"
            dated_path = runtime_root / "symbol_role_snapshots" / "2026-04-23.json"
            self.assertTrue(latest_path.exists())
            self.assertTrue(dated_path.exists())
            self.assertEqual(result["interface_version"], "symbol-role-classifier/v1")
            self.assertIn("第五层映射状态:", result["prompt_context"])
            self.assertIn("AI裁判策略:", result["prompt_context"])

            cached = load_cached_symbol_roles(runtime_root=runtime_root)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["trade_date"], "2026-04-23")
        self.assertIn("个股角色:", cached["prompt_context"])

    def test_collect_symbol_roles_applies_local_codex_mini_referee(self) -> None:
        def fake_runner(queue, model, timeout_seconds):  # noqa: ANN001
            self.assertEqual(model, "gpt-5.4-mini")
            self.assertGreaterEqual(timeout_seconds, 1)
            self.assertEqual(queue[0]["symbol"], "BBB.SZ")
            return {
                "decisions": [
                    {
                        "symbol": "BBB.SZ",
                        "final_role": "co_leader",
                        "confidence": "high",
                        "reason": "二号身位承接强，优先按准龙头处理",
                        "risk_flags": ["codex_boundary_override"],
                    }
                ]
            }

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
                    "is_continuation_from_yesterday": True,
                }
            },
        }

        result = collect_symbol_roles(
            input_card=input_card,
            use_codex_mini_referee=True,
            codex_referee_runner=fake_runner,
            persist=False,
        )

        role = result["symbol_roles"][0]
        self.assertEqual(role["assigned_role"], "co_leader")
        self.assertEqual(role["ai_referee"]["provider"], "local_codex_cli")
        self.assertIn("ai_referee_applied", role["risk_flags"])
        self.assertEqual(result["ai_referee_result"]["status"], "completed")
        self.assertIn("本机Codex mini裁判: completed", result["prompt_context"])

    def test_apply_codex_mini_referee_falls_back_on_runner_failure(self) -> None:
        def failing_runner(queue, model, timeout_seconds):  # noqa: ANN001, ARG001
            raise RuntimeError("local codex unavailable")

        base = collect_symbol_roles(
            input_card={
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
                        "is_continuation_from_yesterday": True,
                    }
                },
            },
            persist=False,
        )

        result = apply_codex_mini_referee(base, runner=failing_runner)

        self.assertEqual(result["ai_referee_result"]["status"], "failed")
        self.assertIn("ai_referee_failed", result["symbol_roles"][0]["risk_flags"])
        self.assertIn("local codex unavailable", result["symbol_roles"][0]["ai_referee"]["error"])


if __name__ == "__main__":
    unittest.main()
