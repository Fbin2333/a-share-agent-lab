from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import wyckoff_quant.agents as agents_public
from wyckoff_quant.agents import main_selection_agents as legacy_main_selection_agents
from wyckoff_quant.agents.main_selection_actor import ContinuousExecutionProposalRequest
from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
    READINESS_REASON_BUDGET_BELOW_MINIMUM,
    READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN,
    READINESS_REASON_READY,
    READINESS_STATUS_BLOCKED,
    READINESS_STATUS_EXECUTABLE,
    READINESS_STATUS_QUEUED,
    READINESS_STATUS_SKIPPED,
)
from wyckoff_quant.agents.main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
    ContinuousExecutionRehearsalReporter,
    build_continuous_execution_rehearsal_report,
)


def _candidate(
    symbol: str,
    *,
    entry_plan: str = "buy_now",
    pct: float = 0.2,
    metadata: dict[str, object] | None = None,
) -> dict[str, object]:
    code = symbol.split(".", 1)[0] if symbol else ""
    return {
        "rank": 1,
        "symbol": symbol,
        "code": code,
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
            **dict(metadata or {}),
        },
    }


class ContinuousExecutionRehearsalReporterTest(unittest.TestCase):
    def test_builds_public_report_from_phase_payload(self) -> None:
        phase_payload = {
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
                        _candidate("000001.SZ"),
                        _candidate("000002.SZ", pct=0.01),
                    ],
                }
            ],
        }
        account_context = {
            "agents": {
                "agent_a": {
                    "cash": 100000,
                    "positions": [{"symbol": "000001.SZ", "quantity": 100}],
                    "state_path": "/tmp/wyckoff-private/private/state.json",
                }
            }
        }

        report = ContinuousExecutionRehearsalReporter().build_report(
            phase_payload=phase_payload,
            account_context=account_context,
            now="2026-04-30T10:10:00+08:00",
        )

        self.assertEqual(
            report["interface_version"],
            CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
        )
        self.assertEqual(report["mode"], "dry_run_rehearsal")
        self.assertEqual(report["phase"], "continuous_execution")
        self.assertEqual(report["trade_date"], "2026-04-30")
        self.assertEqual(report["market"]["session_state"], "continuous_trading_session")
        self.assertEqual(report["overall_status"], "would_execute_if_authorized")
        self.assertEqual(
            report["contract"]["readiness_interface_version"],
            CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
        )
        self.assertTrue(report["contract"]["public_only"])
        self.assertTrue(report["contract"]["dry_run_only"])
        self.assertFalse(report["contract"]["execution_authorized"])
        self.assertEqual(report["candidate_counts"]["total"], 3)
        self.assertEqual(report["candidate_counts"]["buy_now"], 3)
        self.assertEqual(report["action_counts"], {"buy_now": 3})
        self.assertEqual(report["status_counts"][READINESS_STATUS_EXECUTABLE], 1)
        self.assertEqual(report["status_counts"][READINESS_STATUS_BLOCKED], 2)
        self.assertEqual(report["reason_counts"][READINESS_REASON_READY], 1)
        self.assertEqual(
            report["reason_counts"][READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN],
            1,
        )
        self.assertEqual(report["reason_counts"][READINESS_REASON_BUDGET_BELOW_MINIMUM], 1)

        by_symbol = {item["symbol"]: item for item in report["item_summaries"]}
        self.assertEqual(by_symbol["600000.SH"]["estimated_budget"], 20000)
        self.assertEqual(by_symbol["600000.SH"]["status"], READINESS_STATUS_EXECUTABLE)
        self.assertEqual(by_symbol["000001.SZ"]["status"], READINESS_STATUS_BLOCKED)
        self.assertEqual(by_symbol["000002.SZ"]["status"], READINESS_STATUS_BLOCKED)

        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private", serialized.lower())
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("public_signal", serialized)

    def test_proposal_requests_can_queue_without_account_context(self) -> None:
        request = ContinuousExecutionProposalRequest(
            agent_id="agent_a",
            agent_name="A 主策",
            candidates=(
                _candidate("600000.SH"),
                _candidate("000001.SZ", entry_plan="cancel"),
            ),
            status="scheduled",
            source="manual_preview",
        )

        report = build_continuous_execution_rehearsal_report(
            proposal_requests=[request],
            trade_date="2026-04-30",
            now="2026-04-30T10:10:00+08:00",
        )

        self.assertEqual(report["candidate_counts"]["total"], 2)
        self.assertEqual(report["candidate_counts"]["actionable"], 2)
        self.assertEqual(report["action_counts"], {"buy_now": 1, "cancel": 1})
        self.assertEqual(report["status_counts"][READINESS_STATUS_QUEUED], 2)
        self.assertFalse(report["account_context_evaluated"])
        self.assertEqual(report["overall_status"], "would_queue")

    def test_rehearsal_public_exports_are_backward_compatible(self) -> None:
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionRehearsalReporter,
            ContinuousExecutionRehearsalReporter,
        )
        self.assertIs(
            agents_public.ContinuousExecutionRehearsalReporter,
            ContinuousExecutionRehearsalReporter,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_rehearsal_report,
            build_continuous_execution_rehearsal_report,
        )
        self.assertIs(
            agents_public.build_continuous_execution_rehearsal_report,
            build_continuous_execution_rehearsal_report,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
            CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
        )
        for public_name in (
            "ContinuousExecutionRehearsalReporter",
            "build_continuous_execution_rehearsal_report",
            "CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION",
        ):
            self.assertIn(public_name, legacy_main_selection_agents.__all__)
            self.assertIn(public_name, agents_public.__all__)

    def test_rehearsal_module_has_no_execution_runtime_dependency(self) -> None:
        source = Path("wyckoff_quant/agents/main_selection_rehearsal.py").read_text()
        self.assertNotIn("AgentTradingBridge", source)
        self.assertNotIn("PaperTradingEngine", source)
        self.assertNotIn("MainSelectionRuntimeEventRepository", source)

        request = ContinuousExecutionProposalRequest(
            agent_id="agent_a",
            agent_name="A 主策",
            candidates=(_candidate("600000.SH"),),
        )
        with patch(
            "wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge",
            side_effect=AssertionError("rehearsal must not instantiate bridge"),
        ) as bridge_cls, patch(
            "wyckoff_quant.interfaces.agent_trading_bridge.PaperTradingEngine",
            side_effect=AssertionError("rehearsal must not instantiate paper engine"),
        ) as paper_cls, patch(
            "wyckoff_quant.agents.main_selection_events.MainSelectionRuntimeEventRepository",
            side_effect=AssertionError("rehearsal must not instantiate event repository"),
        ) as event_repo_cls:
            report = build_continuous_execution_rehearsal_report(
                proposal_requests=[request],
                account_context={"agent_a": {"cash": 100000, "positions": []}},
                now="2026-04-30T10:00:00+08:00",
            )

        self.assertEqual(
            report["status_counts"][READINESS_STATUS_EXECUTABLE],
            1,
        )
        self.assertEqual(report["status_counts"][READINESS_STATUS_SKIPPED], 0)
        bridge_cls.assert_not_called()
        paper_cls.assert_not_called()
        event_repo_cls.assert_not_called()

    def test_architecture_doc_records_rehearsal_contract(self) -> None:
        source = Path("docs/continuous-strategy-actor-architecture.md").read_text()
        self.assertIn("Continuous Execution Rehearsal Report Contract", source)
        self.assertIn("ContinuousExecutionRehearsalReporter", source)
        self.assertIn("main-selection-continuous-execution-rehearsal/v1", source)
        self.assertIn(
            "run_ai_main_selection_command(action=build_continuous_execution_rehearsal)",
            source,
        )
        self.assertIn("readiness_snapshot", source)
        self.assertIn("AgentRuntimeStore", source)
        self.assertIn("execution_authorized=false", source)
        self.assertIn("would_execute_if_authorized", source)


if __name__ == "__main__":
    unittest.main()
