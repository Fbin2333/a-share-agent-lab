import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_structure_entry import (
    apply_codex_54_structure_referee,
    build_structure_entry_input_cards,
    collect_structure_entries,
    load_cached_structure_entries,
)


def _symbol_role_context() -> dict:
    return {
        "trade_date": "2026-04-23",
        "mainline": "AI算力",
        "fourth_layer_decision": "confirm_attack",
        "symbol_roles": [
            {
                "symbol": "AAA.SZ",
                "assigned_role": "leader",
                "confidence": "high",
            }
        ],
    }


def _intraday_confirmation_context() -> dict:
    return {
        "trade_date": "2026-04-23",
        "decision": "confirm_attack",
    }


def _stock_context() -> dict:
    return {
        "operator_behavior": {
            "behavior_type": "LIFTING",
            "active_signals": ["main_inflow_trend"],
        },
        "turnover_cost": {
            "migration_direction": "up",
            "elevation_rate": 0.03,
            "high_turnover_with_hold": True,
        },
        "volume_price": {
            "daily_confirmation": "confirmed",
            "stopping_volume": False,
            "climax_volume": False,
            "low_volume_test": False,
        },
        "distribution_warning": {
            "risk_level": "safe",
            "distribution_score": 0.0,
        },
        "relative_strength": {
            "rs_5d": 1.07,
            "rs_20d": 1.04,
            "rs_trend": "improving",
            "against_market": True,
        },
    }


def _structure_override() -> dict:
    return {
        "orderbook_behavior": {
            "pressure_ratio": 1.7,
            "key_level_defense": {"detected": True, "defense_strength": "moderate"},
            "active_sweep": {"detected": True, "direction": "buy"},
            "session_phase_strength": "morning_strong",
        },
        "intraday_reclaim_score": 72,
        "intraday_pullback_quality": 58,
        "intraday_breakout_hold": 78,
        "wyckoff_triggers": ["SOS"],
        "pattern_id": "sos",
        "direction": "up",
        "close_strength": 78,
        "breakout_pct": 3.8,
    }


class AiStructureEntryTests(unittest.TestCase):
    def test_build_structure_entry_input_cards_merges_sources(self) -> None:
        cards = build_structure_entry_input_cards(
            trade_date="2026-04-23",
            symbol_role_context=_symbol_role_context(),
            intraday_confirmation_context=_intraday_confirmation_context(),
            stock_contexts={"AAA.SZ": _stock_context()},
            structure_inputs={"AAA.SZ": _structure_override()},
        )

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["symbol"], "AAA.SZ")
        self.assertEqual(cards[0]["assigned_role"], "leader")
        self.assertEqual(cards[0]["decision_4th_layer"], "confirm_attack")
        self.assertEqual(cards[0]["operator_behavior"]["behavior_type"], "LIFTING")
        self.assertEqual(cards[0]["pattern_id"], "sos")
        self.assertEqual(cards[0]["news_verification"]["status"], "reserved_not_connected")

    def test_build_structure_entry_input_cards_accepts_news_verification_hook(self) -> None:
        cards = build_structure_entry_input_cards(
            trade_date="2026-04-23",
            symbol_role_context=_symbol_role_context(),
            intraday_confirmation_context=_intraday_confirmation_context(),
            stock_contexts={"AAA.SZ": _stock_context()},
            structure_inputs={"AAA.SZ": _structure_override()},
            news_verification_context={
                "provider": "future_news_verifier",
                "items": [
                    {
                        "symbol": "AAA.SZ",
                        "status": "verified",
                        "summary": "news catalyst verified",
                    }
                ],
            },
        )

        news_verification = cards[0]["news_verification"]
        self.assertTrue(news_verification["enabled"])
        self.assertEqual(news_verification["status"], "verified")
        self.assertEqual(news_verification["provider"], "future_news_verifier")

    def test_collect_structure_entries_writes_cache_and_prompt_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            result = collect_structure_entries(
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                symbol_role_context=_symbol_role_context(),
                intraday_confirmation_context=_intraday_confirmation_context(),
                stock_contexts={"AAA.SZ": _stock_context()},
                structure_inputs={"AAA.SZ": _structure_override()},
                persist=True,
            )

            latest_path = runtime_root / "structure_entry_snapshots" / "latest.json"
            dated_path = runtime_root / "structure_entry_snapshots" / "2026-04-23.json"
            self.assertTrue(latest_path.exists())
            self.assertTrue(dated_path.exists())
            self.assertEqual(result["interface_version"], "structure-entry/v1")
            self.assertIn("第六层结论摘要:", result["prompt_context"])

            cached = load_cached_structure_entries(runtime_root=runtime_root)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["trade_date"], "2026-04-23")
        self.assertIn("结构明细:", cached["prompt_context"])

    def test_collect_structure_entries_applies_codex_54_referee(self) -> None:
        def fake_runner(queue, model, timeout_seconds):  # noqa: ANN001
            self.assertEqual(model, "gpt-5.4")
            self.assertGreaterEqual(timeout_seconds, 1)
            self.assertEqual(queue[0]["symbol"], "AAA.SZ")
            return {
                "decisions": [
                    {
                        "symbol": "AAA.SZ",
                        "structure_label": "sos_breakout",
                        "execution_mode": "breakout_buy",
                        "confidence": "high",
                        "hard_failure": False,
                        "reason": "日线突破和盘口承接同向，保留突破买。",
                        "evidence": ["codex_keeps_sos"],
                        "invalidation": ["跌回突破位且 5 分钟内不能收回"],
                        "risk_flags": ["codex_structure_checked"],
                    }
                ],
                "notes": [],
            }

        result = collect_structure_entries(
            trade_date="2026-04-23",
            input_cards=[
                {
                    **_stock_context(),
                    **_structure_override(),
                    "trade_date": "2026-04-23",
                    "mainline": "AI算力",
                    "symbol": "AAA.SZ",
                    "assigned_role": "leader",
                    "decision_4th_layer": "confirm_attack",
                }
            ],
            use_codex_54_referee=True,
            codex_referee_runner=fake_runner,
            persist=False,
        )

        entry = result["entries"][0]
        self.assertEqual(entry["structure_label"], "sos_breakout")
        self.assertIn("ai_referee_applied", entry["risk_flags"])
        self.assertEqual(result["ai_referee_result"]["status"], "completed")
        self.assertIn("本机Codex 5.4结构裁判: completed", result["prompt_context"])

    def test_collect_structure_entries_carries_news_verification_without_structure_impact(self) -> None:
        result = collect_structure_entries(
            trade_date="2026-04-23",
            input_cards=[
                {
                    **_stock_context(),
                    **_structure_override(),
                    "trade_date": "2026-04-23",
                    "mainline": "AI算力",
                    "symbol": "AAA.SZ",
                    "assigned_role": "leader",
                    "decision_4th_layer": "confirm_attack",
                }
            ],
            news_verification_context={
                "AAA.SZ": {
                    "status": "verified",
                    "provider": "future_news_verifier",
                    "summary": "news catalyst verified",
                }
            },
            persist=False,
        )

        entry = result["entries"][0]
        self.assertEqual(entry["structure_label"], "sos_breakout")
        self.assertEqual(entry["news_verification"]["status"], "verified")
        self.assertEqual(entry["news_verification"]["decision_impact"], "none")
        self.assertIn("新闻认证预留: verified | impact=none", result["prompt_context"])

    def test_apply_codex_54_structure_referee_falls_back_on_failure(self) -> None:
        def failing_runner(queue, model, timeout_seconds):  # noqa: ANN001, ARG001
            raise RuntimeError("codex structure unavailable")

        base = collect_structure_entries(
            trade_date="2026-04-23",
            input_cards=[
                {
                    **_stock_context(),
                    **_structure_override(),
                    "trade_date": "2026-04-23",
                    "mainline": "AI算力",
                    "symbol": "AAA.SZ",
                    "assigned_role": "leader",
                    "decision_4th_layer": "confirm_attack",
                }
            ],
            persist=False,
        )

        result = apply_codex_54_structure_referee(base, runner=failing_runner)

        self.assertEqual(result["ai_referee_result"]["status"], "failed")
        self.assertIn("ai_referee_failed", result["entries"][0]["risk_flags"])
        self.assertIn("codex structure unavailable", result["entries"][0]["ai_referee"]["error"])


if __name__ == "__main__":
    unittest.main()
