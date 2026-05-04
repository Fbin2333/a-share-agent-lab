import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents import (
    build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
)
from wyckoff_quant.interfaces.ai_execution_bridge import (
    build_agent_phase_result_from_execution_bridge,
    build_execution_bridge_input_cards,
    collect_execution_bridge,
    load_cached_execution_bridge,
)


def _market_context() -> dict[str, object]:
    return {
        "market_permission": {
            "attack_permission": True,
            "attack_level": "focused",
            "cycle_state": "markup",
            "confidence": "high",
        }
    }


def _liquidity_context() -> dict[str, object]:
    return {
        "liquidity_assessment": {
            "capital_permission_hint": "focused",
            "liquidity_score": 88.0,
            "sector_lead_gap": 18.0,
            "core_turnover_concentration_ratio": 0.52,
            "confidence": "high",
        }
    }


def _mainline_context() -> dict[str, object]:
    return {
        "mainline_decision": {
            "mainline": "robotics",
            "clarity": "high",
            "tradability": "tradable",
            "confidence": "high",
        }
    }


def _intraday_context(decision: str = "confirm_attack") -> dict[str, object]:
    return {
        "decision": decision,
        "hard_failure": False,
        "confidence": "medium",
        "risk_flags": [],
    }


def _role_context() -> dict[str, object]:
    return {
        "mainline": "robotics",
        "symbol_roles": [
            {
                "symbol": "600000",
                "assigned_role": "leader",
                "confidence": "high",
                "risk_flags": [],
            }
        ],
    }


def _structure_context() -> dict[str, object]:
    return {
        "trade_date": "2026-04-23",
        "entries": [
            {
                "trade_date": "2026-04-23",
                "symbol": "600000",
                "mainline": "robotics",
                "assigned_role": "leader",
                "decision_4th_layer": "confirm_attack",
                "structure_label": "sos_breakout",
                "execution_mode": "breakout_buy",
                "confidence": "high",
                "invalidation": ["breakout failed"],
                "risk_flags": [],
                "hard_failure": False,
            }
        ],
    }


class AiExecutionBridgeTests(unittest.TestCase):
    def test_build_execution_bridge_input_cards_merges_layers(self) -> None:
        cards = build_execution_bridge_input_cards(
            trade_date="2026-04-23",
            market_regime_context=_market_context(),
            liquidity_context=_liquidity_context(),
            mainline_context=_mainline_context(),
            intraday_confirmation_context=_intraday_context(),
            symbol_role_context=_role_context(),
            structure_entry_context=_structure_context(),
        )

        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["symbol"], "600000")
        self.assertEqual(card["attack_level"], "focused")
        self.assertEqual(card["capital_permission_hint"], "focused")
        self.assertEqual(card["clarity"], "high")
        self.assertEqual(card["assigned_role"], "leader")
        self.assertEqual(card["structure_label"], "sos_breakout")
        self.assertEqual(card["news_verification"]["status"], "reserved_not_connected")
        self.assertFalse(card["source_layers"]["news_verification"])

    def test_build_execution_bridge_input_cards_accepts_reserved_news_verification(self) -> None:
        cards = build_execution_bridge_input_cards(
            trade_date="2026-04-23",
            market_regime_context=_market_context(),
            liquidity_context=_liquidity_context(),
            mainline_context=_mainline_context(),
            intraday_confirmation_context=_intraday_context(),
            symbol_role_context=_role_context(),
            structure_entry_context=_structure_context(),
            news_verification_context={
                "provider": "future_news_verifier",
                "checked_at": "2026-04-23T10:00:00+08:00",
                "items": [
                    {
                        "symbol": "600000",
                        "status": "verified",
                        "summary": "news catalyst verified",
                    }
                ],
            },
        )

        card = cards[0]
        self.assertTrue(card["source_layers"]["news_verification"])
        self.assertEqual(card["news_verification"]["status"], "verified")
        self.assertEqual(card["news_verification"]["provider"], "future_news_verifier")

    def test_build_execution_bridge_input_cards_prefers_upstream_news_verification(self) -> None:
        structure_context = _structure_context()
        structure_context["entries"][0]["news_verification"] = {
            "enabled": True,
            "status": "upstream_verified",
            "provider": "sixth_layer_news_gate",
        }
        cards = build_execution_bridge_input_cards(
            trade_date="2026-04-23",
            market_regime_context=_market_context(),
            liquidity_context=_liquidity_context(),
            mainline_context=_mainline_context(),
            intraday_confirmation_context=_intraday_context(),
            symbol_role_context=_role_context(),
            structure_entry_context=structure_context,
            news_verification_context={
                "600000": {
                    "status": "late_verified",
                    "provider": "seventh_layer_override",
                }
            },
        )

        self.assertEqual(cards[0]["news_verification"]["status"], "upstream_verified")
        self.assertEqual(cards[0]["news_verification"]["provider"], "sixth_layer_news_gate")

    def test_collect_execution_bridge_writes_cache_and_prompt_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp)
            result = collect_execution_bridge(
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                market_regime_context=_market_context(),
                liquidity_context=_liquidity_context(),
                mainline_context=_mainline_context(),
                intraday_confirmation_context=_intraday_context(),
                symbol_role_context=_role_context(),
                structure_entry_context=_structure_context(),
            )

            self.assertEqual(result["entries"][0]["buy_action"], "buy_now")
            self.assertIn("第七层v0总仓上限", result["prompt_context"])
            self.assertTrue((runtime_root / "execution_bridge_snapshots" / "latest.json").exists())

            cached = load_cached_execution_bridge(runtime_root=runtime_root)
            self.assertIsNotNone(cached)
            self.assertEqual(cached["entries"][0]["symbol"], "600000")

    def test_collect_execution_bridge_merges_news_verification_into_direct_cards(self) -> None:
        card = {
            "trade_date": "2026-04-23",
            "symbol": "600000",
            "attack_permission": True,
            "attack_level": "focused",
            "capital_permission_hint": "focused",
            "liquidity_score": 88.0,
            "clarity": "high",
            "tradability": "tradable",
            "fourth_layer_decision": "confirm_attack",
            "assigned_role": "leader",
            "role_confidence": "high",
            "structure_label": "sos_breakout",
            "execution_mode": "breakout_buy",
            "confidence": "high",
            "hard_failure": False,
        }

        result = collect_execution_bridge(
            trade_date="2026-04-23",
            input_cards=[card],
            news_verification_context={
                "600000": {
                    "status": "verified",
                    "provider": "future_news_verifier",
                }
            },
            persist=False,
        )

        entry = result["entries"][0]
        self.assertEqual(entry["buy_action"], "buy_now")
        self.assertEqual(entry["news_verification"]["status"], "verified")
        self.assertEqual(entry["news_verification"]["decision_impact"], "none")

    def test_build_agent_phase_result_maps_buy_now(self) -> None:
        result = collect_execution_bridge(
            trade_date="2026-04-23",
            market_regime_context=_market_context(),
            liquidity_context=_liquidity_context(),
            mainline_context=_mainline_context(),
            intraday_confirmation_context=_intraday_context(),
            symbol_role_context=_role_context(),
            structure_entry_context=_structure_context(),
            persist=False,
        )

        phase_result = build_agent_phase_result_from_execution_bridge(
            result,
            agent_id="wyckoff",
            phase="review",
        )

        candidate = phase_result["results"][0]["candidates"][0]
        self.assertEqual(phase_result["phase"], "review")
        self.assertEqual(candidate["entry_plan"], "buy_now")
        self.assertAlmostEqual(candidate["suggested_position_pct"], 0.198, places=3)
        self.assertTrue(candidate["metadata"]["execution_bridge_v0"])

    def test_build_agent_phase_result_maps_downgrade_to_reduce(self) -> None:
        result = collect_execution_bridge(
            trade_date="2026-04-23",
            market_regime_context=_market_context(),
            liquidity_context=_liquidity_context(),
            mainline_context=_mainline_context(),
            intraday_confirmation_context=_intraday_context("downgrade_to_light"),
            symbol_role_context=_role_context(),
            structure_entry_context=_structure_context(),
            persist=False,
        )

        phase_result = build_agent_phase_result_from_execution_bridge(result)
        cancel_candidates = [
            item
            for item in phase_result["results"][0]["candidates"]
            if item["entry_plan"] == "cancel"
        ]
        self.assertEqual(len(cancel_candidates), 1)
        self.assertEqual(cancel_candidates[0]["metadata"]["sell_percentage"], 50)

    def test_execution_bridge_phase_result_adapts_to_proposal_requests_only(self) -> None:
        result = collect_execution_bridge(
            trade_date="2026-04-23",
            market_regime_context=_market_context(),
            liquidity_context=_liquidity_context(),
            mainline_context=_mainline_context(),
            intraday_confirmation_context=_intraday_context(),
            symbol_role_context=_role_context(),
            structure_entry_context=_structure_context(),
            persist=False,
        )
        phase_result = build_agent_phase_result_from_execution_bridge(
            result,
            agent_id="wyckoff",
            phase="review",
        )

        requests = build_continuous_execution_proposal_requests_from_execution_bridge_phase_result(
            phase_result
        )

        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].source, "execution_bridge_phase_result")
        self.assertEqual(requests[0].status, "ok")
        payload = requests[0].to_dispatch_payload()
        self.assertEqual(payload["agent_id"], "wyckoff")
        self.assertEqual(payload["candidate_count"], 1)
        candidate = payload["candidates"][0]
        self.assertEqual(candidate["entry_plan"], "buy_now")
        self.assertTrue(candidate["metadata"]["execution_bridge_v0"])
        self.assertEqual(candidate["metadata"]["buy_action"], "buy_now")
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("bridge_actions", serialized)
        self.assertNotIn("paper_trading", serialized)


if __name__ == "__main__":
    unittest.main()
