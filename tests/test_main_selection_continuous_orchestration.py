from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import wyckoff_quant.agents as agents_public
from wyckoff_quant.agents import main_selection_agents as legacy_main_selection_agents
from wyckoff_quant.agents.main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
    ORCHESTRATION_MODE_DRY_RUN_ONLY,
    ORCHESTRATION_MODE_LIVE_EXECUTE,
    ORCHESTRATION_MODE_PAPER_EXECUTE,
    ContinuousExecutionOrchestrator,
    build_continuous_execution_orchestration_result,
)


def _candidate(
    symbol: str,
    *,
    entry_plan: str = "buy_now",
    pct: float = 0.2,
) -> dict[str, object]:
    return {
        "rank": 1,
        "symbol": symbol,
        "code": symbol.split(".", 1)[0] if symbol else "",
        "name": "公开候选",
        "score": 88,
        "confidence": 0.8,
        "entry_plan": entry_plan,
        "suggested_position_pct": pct,
        "risk_level": "medium",
        "public_summary": "公开理由",
        "private_thesis": "hidden thesis",
        "metadata": {
            "public_signal": "visible but not returned",
            "private_note": "hidden metadata",
            "raw_live_snapshot": {"secret": True},
        },
    }


def _phase_payload() -> dict[str, object]:
    return {
        "interface_version": "main-selection-continuous-execution/v1",
        "phase": "continuous_execution",
        "trade_date": "2026-04-30",
        "generated_at": "2026-04-30T10:05:00+08:00",
        "runtime_root": "/tmp/wyckoff-private/private/runtime",
        "event_id": "/tmp/wyckoff-private/private/event.json",
        "results": [
            {
                "agent_id": "agent_a",
                "agent_name": "A 主策",
                "status": "ok",
                "private_notes": ["hidden note"],
                "raw_snapshot": {"secret": True},
                "candidates": [
                    _candidate("600000.SH"),
                    _candidate("000001.SZ", entry_plan="cancel"),
                ],
            }
        ],
    }


class ContinuousExecutionOrchestrationTest(unittest.TestCase):
    def test_dry_run_orchestration_builds_public_handoff_without_side_effects(self) -> None:
        result = build_continuous_execution_orchestration_result(
            phase_payloads=_phase_payload(),
            account_context={
                "agent_a": {
                    "cash": 100000,
                    "positions": [
                        {
                            "symbol": "000001.SZ",
                            "quantity": 100,
                            "sellable_quantity": 100,
                        }
                    ],
                    "state_path": "/tmp/wyckoff-private/private/state.json",
                }
            },
            now="2026-04-30T10:10:00+08:00",
            request_source="manual_orchestration",
        )

        self.assertEqual(
            result["interface_version"],
            CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
        )
        self.assertEqual(result["mode"], ORCHESTRATION_MODE_DRY_RUN_ONLY)
        self.assertEqual(result["phase"], "continuous_execution")
        self.assertEqual(result["trade_date"], "2026-04-30")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["source_summary"]["proposal_request_count"], 1)
        self.assertEqual(result["source_summary"]["proposal_candidate_count"], 2)
        self.assertEqual(result["source_summary"]["actor_event_count"], 0)
        self.assertEqual(result["status_counts"]["executable"], 2)

        side_effect_policy = result["side_effect_policy"]
        self.assertFalse(any(value for key, value in side_effect_policy.items() if key != "mode"))

        handoff = result["execution_handoff"]
        self.assertEqual(
            handoff["interface_version"],
            CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
        )
        self.assertFalse(handoff["execution_authorized"])
        self.assertEqual(
            handoff["reason_code"],
            "mode_not_execution_authorized",
        )
        self.assertEqual(handoff["executable_candidate_count"], 2)
        self.assertEqual(
            handoff["pending_order_review"]["decisions"],
            ["keep", "replace", "cancel", "suppress_duplicate"],
        )
        self.assertFalse(handoff["entry_isolation"]["shared_state"])
        self.assertEqual(
            handoff["entry_isolation"]["paper_entry"]["status"],
            "not_configured",
        )
        self.assertEqual(
            handoff["entry_isolation"]["live_entry"]["status"],
            "not_configured",
        )
        self.assertFalse(
            handoff["entry_isolation"]["live_entry"]["shares_paper_ledger_state"]
        )
        self.assertEqual(
            handoff["kill_switch"]["levels"],
            ["global", "mode", "account_agent", "symbol_order"],
        )
        self.assertEqual(len(handoff["candidate_refs"]), 2)
        self.assertIn("idempotency_key_preview", handoff["candidate_refs"][0])
        self.assertEqual(
            handoff["candidate_refs"][0]["idempotency_key_preview_status"],
            "scope_incomplete_not_order_key",
        )
        self.assertFalse(handoff["candidate_refs"][0]["idempotency_scope_complete"])
        self.assertFalse(handoff["idempotency"]["preview_scope_complete"])
        self.assertEqual(
            handoff["idempotency"]["preview_missing_scope_fields"],
            ["account_id", "source_decision_ref", "decision_revision", "time_bucket"],
        )

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("hidden thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)

    def test_actor_events_are_summarized_without_raw_private_context(self) -> None:
        result = build_continuous_execution_orchestration_result(
            phase_payloads=_phase_payload(),
            actor_events=[
                {
                    "event_type": "analysis_update",
                    "source": "manual_review",
                    "symbols": ["600000.SH", "/tmp/wyckoff-private/private/symbol.json"],
                    "event_id": "/tmp/wyckoff-private/private/event.json",
                    "metadata": {"private_note": "hidden"},
                }
            ],
            account_context={"agent_a": {"cash": 100000, "positions": []}},
            now="2026-04-30T10:10:00+08:00",
        )

        source_summary = result["source_summary"]
        self.assertEqual(source_summary["actor_event_count"], 1)
        self.assertEqual(source_summary["actor_event_types"], ["analysis_update"])
        self.assertEqual(source_summary["actor_event_sources"], ["manual_review"])
        self.assertEqual(source_summary["actor_event_symbols"], ["600000.SH"])
        serialized = json.dumps(source_summary, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private", serialized.lower())
        self.assertNotIn("event_id", serialized)

    def test_execution_modes_fail_closed_without_executor(self) -> None:
        for mode, expected_reason in (
            (ORCHESTRATION_MODE_PAPER_EXECUTE, "continuous_execution_disabled"),
            (ORCHESTRATION_MODE_LIVE_EXECUTE, "execution_executor_not_configured"),
        ):
            result = ContinuousExecutionOrchestrator().orchestrate(
                mode=mode,
                phase_payloads=_phase_payload(),
                account_context={"agent_a": {"cash": 100000, "positions": []}},
                now="2026-04-30T10:10:00+08:00",
                enable_continuous_execution=(mode == ORCHESTRATION_MODE_LIVE_EXECUTE),
            )
            self.assertEqual(result["mode"], mode)
            self.assertFalse(result["execution_authorized"])
            self.assertEqual(
                result["execution_handoff"]["reason_code"],
                expected_reason,
            )
            self.assertFalse(
                any(
                    value
                    for key, value in result["side_effect_policy"].items()
                    if key != "mode"
                )
            )

    def test_orchestration_module_has_no_execution_runtime_dependency(self) -> None:
        source = Path(
            "wyckoff_quant/agents/main_selection_continuous_orchestration.py"
        ).read_text()
        self.assertNotIn("AgentTradingBridge", source)
        self.assertNotIn("PaperTradingEngine", source)
        self.assertNotIn("MainSelectionRuntimeEventRepository", source)

        with patch(
            "wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge",
            side_effect=AssertionError("orchestration must not instantiate bridge"),
        ) as bridge_cls, patch(
            "wyckoff_quant.interfaces.agent_trading_bridge.PaperTradingEngine",
            side_effect=AssertionError("orchestration must not instantiate paper engine"),
        ) as paper_cls, patch(
            "wyckoff_quant.agents.main_selection_events.MainSelectionRuntimeEventRepository",
            side_effect=AssertionError("orchestration must not instantiate event repo"),
        ) as event_repo_cls:
            result = build_continuous_execution_orchestration_result(
                phase_payloads=_phase_payload(),
                account_context={"agent_a": {"cash": 100000, "positions": []}},
                now="2026-04-30T10:10:00+08:00",
            )

        self.assertEqual(result["status_counts"]["executable"], 1)
        bridge_cls.assert_not_called()
        paper_cls.assert_not_called()
        event_repo_cls.assert_not_called()

    def test_orchestration_public_exports_are_backward_compatible(self) -> None:
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionOrchestrator,
            ContinuousExecutionOrchestrator,
        )
        self.assertIs(
            agents_public.ContinuousExecutionOrchestrator,
            ContinuousExecutionOrchestrator,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_orchestration_result,
            build_continuous_execution_orchestration_result,
        )
        self.assertIs(
            agents_public.build_continuous_execution_orchestration_result,
            build_continuous_execution_orchestration_result,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
            CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
            CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
        )
        for public_name in (
            "ContinuousExecutionOrchestrator",
            "build_continuous_execution_orchestration_result",
            "CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION",
            "CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION",
        ):
            self.assertIn(public_name, legacy_main_selection_agents.__all__)
            self.assertIn(public_name, agents_public.__all__)


if __name__ == "__main__":
    unittest.main()
