from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence
from unittest.mock import patch

import wyckoff_quant.agents as agents_public
from wyckoff_quant.agents.main_selection_actor import (
    CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION as ContractContinuousExecutionDispatchInterfaceVersion,
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT as ContractContinuousExecutionProposalEvent,
    CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION as ContractContinuousExecutionProposalInterfaceVersion,
    CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION as ContractContinuousExecutionProposalRequestInterfaceVersion,
    CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION as ContractContinuousExecutionSchedulerInterfaceVersion,
    STRATEGY_ACTOR_INTERFACE_VERSION,
    AnalysisUpdateEvent as ContractAnalysisUpdateEvent,
    ContinuousExecutionProposal as ContractContinuousExecutionProposal,
    ContinuousExecutionProposalDispatcher as ContractContinuousExecutionProposalDispatcher,
    ContinuousExecutionProposalRequest as ContractContinuousExecutionProposalRequest,
    ContinuousExecutionProposalScheduler as ContractContinuousExecutionProposalScheduler,
    MarketSnapshotEvent as ContractMarketSnapshotEvent,
    PassiveStrategyActorAdapter as ContractPassiveStrategyActorAdapter,
    StrategyActorEvent as ContractStrategyActorEvent,
    StrategyActorObservation as ContractStrategyActorObservation,
    TimerTick as ContractTimerTick,
    build_continuous_execution_proposal_requests_from_execution_bridge_phase_result as contract_build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
    build_continuous_execution_phase_payload as contract_build_continuous_execution_phase_payload,
    build_continuous_execution_proposal_requests_from_phase_payload as contract_build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_agents import (
    AgentCandidate,
    AgentPhaseResult,
    AgentRuntimeStore,
    MainSelectionOrchestrator,
)
from wyckoff_quant.agents import main_selection_agents as legacy_main_selection_agents
from wyckoff_quant.agents.main_selection_contracts import (
    AgentCandidate as ContractAgentCandidate,
    AgentPhaseResult as ContractAgentPhaseResult,
    CONTINUOUS_EXECUTION_PHASE as ContractContinuousExecutionPhase,
)
from wyckoff_quant.agents.main_selection_events import (
    MainSelectionRuntimeEventRepository as ContractMainSelectionRuntimeEventRepository,
)
from wyckoff_quant.agents.main_selection_intents import (
    TRADING_INTENT_INTERFACE_VERSION,
    TradingIntent as ContractTradingIntent,
    TradingIntentAuditGate as ContractTradingIntentAuditGate,
    TradingIntentRejection as ContractTradingIntentRejection,
)
from wyckoff_quant.agents.main_selection_public_summary import (
    build_main_selection_prompt_context as contract_build_main_selection_prompt_context,
)
from wyckoff_quant.agents.main_selection_read_model import (
    MainSelectionStrategyActivityReadModel as ContractMainSelectionStrategyActivityReadModel,
)
from wyckoff_quant.agents.main_selection_dashboard import (
    DASHBOARD_SNAPSHOT_INTERFACE_VERSION as ContractDashboardSnapshotInterfaceVersion,
    MainSelectionDashboardSnapshotBuilder as ContractMainSelectionDashboardSnapshotBuilder,
    build_main_selection_dashboard_snapshot as contract_build_main_selection_dashboard_snapshot,
)
from wyckoff_quant.agents.main_selection_dashboard_html import (
    DASHBOARD_HTML_INTERFACE_VERSION as ContractDashboardHtmlInterfaceVersion,
    render_main_selection_dashboard_html as contract_render_main_selection_dashboard_html,
)
from wyckoff_quant.agents.main_selection_dashboard_bundle import (
    DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION as ContractDashboardWebBundleInterfaceVersion,
    export_main_selection_dashboard_web_bundle as contract_export_main_selection_dashboard_web_bundle,
)
from wyckoff_quant.agents.main_selection_dashboard_server import (
    DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION as ContractDashboardLocalServerInterfaceVersion,
    create_main_selection_dashboard_http_server as contract_create_main_selection_dashboard_http_server,
    serve_main_selection_dashboard_console as contract_serve_main_selection_dashboard_console,
)
from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION as ContractContinuousExecutionReadinessInterfaceVersion,
    ContinuousExecutionReadinessEvaluator as ContractContinuousExecutionReadinessEvaluator,
    build_continuous_execution_readiness_snapshot as contract_build_continuous_execution_readiness_snapshot,
)
from wyckoff_quant.agents.main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION as ContractContinuousExecutionHandoffInterfaceVersion,
    CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION as ContractContinuousExecutionOrchestrationInterfaceVersion,
    ContinuousExecutionOrchestrator as ContractContinuousExecutionOrchestrator,
    build_continuous_execution_orchestration_result as contract_build_continuous_execution_orchestration_result,
)
from wyckoff_quant.agents.main_selection_continuous_paper import (
    CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION as ContractContinuousPaperActorManifestInterfaceVersion,
    CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION as ContractContinuousPaperExecutionInterfaceVersion,
    CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION as ContractContinuousPaperHistoryInterfaceVersion,
    CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION as ContractContinuousPaperLiveRecordInterfaceVersion,
    CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION as ContractContinuousPaperMigrationInterfaceVersion,
    CONTINUOUS_PAPER_STATE_VERSION as ContractContinuousPaperStateVersion,
    ContinuousPaperExecutionEntry as ContractContinuousPaperExecutionEntry,
    build_continuous_paper_migration_plan as contract_build_continuous_paper_migration_plan,
    build_continuous_paper_state_from_legacy as contract_build_continuous_paper_state_from_legacy,
    build_deferred_live_execution_record as contract_build_deferred_live_execution_record,
    build_historical_data_manifest as contract_build_historical_data_manifest,
    build_main_strategy_actor_manifest as contract_build_main_strategy_actor_manifest,
    create_legacy_project_archive as contract_create_legacy_project_archive,
)
from wyckoff_quant.agents.main_selection_registry import (
    MainSelectionAgentRegistry as ContractMainSelectionAgentRegistry,
)
from wyckoff_quant.agents.main_selection_runtime import (
    AgentRuntimeStore as ContractAgentRuntimeStore,
)
from wyckoff_quant.interfaces.ai_main_selection import (
    CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
    CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_PROPOSAL_COMMAND_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
    CONTINUOUS_EXECUTION_SCHEDULER_COMMAND_INTERFACE_VERSION,
    run_ai_main_selection_command,
)


class _DummyAgent:
    def __init__(
        self,
        agent_id: str = "dummy",
        agent_name: str = "Dummy 主策",
        *,
        entry_plan: str = "buy_at_open",
        status: str = "ok",
    ) -> None:
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.mechanism = "dummy_contract_v1"
        self.is_shadow = False
        self.entry_plan = entry_plan
        self.status = status

    def describe(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "display_name": self.agent_name,
            "parent_agent_id": None,
            "is_shadow": False,
            "mechanism": self.mechanism,
        }

    def uses_dynamic_schedule(self) -> bool:
        return False

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of=None,
    ) -> AgentPhaseResult:
        del store, as_of
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase="selection",
            trade_date=trade_date,
            generated_at="2026-04-30T03:00:00+08:00",
            status=self.status,
            public_summary=f"{self.agent_name} selection",
            candidates=[
                AgentCandidate(
                    rank=1,
                    symbol=f"60000{self.agent_id[-1] if self.agent_id[-1].isdigit() else 0}.SH",
                    code=f"60000{self.agent_id[-1] if self.agent_id[-1].isdigit() else 0}",
                    name=f"{self.agent_name}候选",
                    score=80,
                    confidence=0.7,
                    entry_plan=self.entry_plan,
                    suggested_position_pct=10,
                    risk_level="medium",
                    public_summary="公开候选",
                    private_thesis="private candidate thesis",
                    metadata={
                        "public_signal": "visible",
                        "raw_live_snapshot": {"private": True},
                        "intel_decisions": [{"private": True}],
                        "chain_analysis": {"private": True},
                    },
                )
            ],
            private_notes=["private phase notes"],
            metrics={"candidate_count": 1},
            evolution={
                "decision": "observe",
                "public_summary": "观察",
                "shadow_agents": [{"agent_id": f"{self.agent_id}_shadow"}],
                "private_note": "hidden",
            },
            metadata={
                "intel_posture": "balanced",
                "base_capability_decisions": [{"private": True}],
                "intel_observations": [{"private": True}],
            },
            current_phase="selection",
            next_phase="review",
            next_run_at="2026-04-30T10:00:00+08:00",
            data_requests=[{"request_id": f"{self.agent_id}-request"}],
            required_inputs=["quote"],
        )

    def _apply_creative_strategy_to_selection(
        self,
        result: AgentPhaseResult,
        *,
        store: AgentRuntimeStore,
    ) -> AgentPhaseResult:
        del store
        return result

    def _error_result(self, *, trade_date: str, phase: str, error: Exception, as_of=None) -> AgentPhaseResult:
        del as_of
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=phase,
            trade_date=trade_date,
            generated_at="2026-04-30T03:00:00+08:00",
            status="error",
            public_summary=str(error),
        )


class _DummyRegistry:
    def __init__(self, agents: Sequence[_DummyAgent]) -> None:
        self._agents = list(agents)

    def list_agents(self) -> list[_DummyAgent]:
        return list(self._agents)

    def resolve(self, agent_ids: Sequence[str] | None = None) -> list[_DummyAgent]:
        if not agent_ids:
            return self.list_agents()
        wanted = {str(item) for item in agent_ids}
        return [item for item in self._agents if item.agent_id in wanted]


class _NoopNotifier:
    def notify_phase_result(self, public_result: dict[str, Any]) -> None:
        del public_result


class _FailingActorAdapter:
    def observe_phase_result(self, result: AgentPhaseResult) -> None:
        del result
        raise RuntimeError("actor adapter unavailable")


class MainSelectionPublicContractTest(unittest.TestCase):
    def test_legacy_main_selection_module_reexports_split_contracts(self) -> None:
        self.assertIs(legacy_main_selection_agents.AgentCandidate, ContractAgentCandidate)
        self.assertIs(legacy_main_selection_agents.AgentPhaseResult, ContractAgentPhaseResult)
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_PHASE,
            ContractContinuousExecutionPhase,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_PHASE,
            ContractContinuousExecutionPhase,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
            ContractContinuousExecutionProposalEvent,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION,
            ContractContinuousExecutionProposalInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION,
            ContractContinuousExecutionDispatchInterfaceVersion,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION,
            ContractContinuousExecutionProposalRequestInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION,
            ContractContinuousExecutionSchedulerInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.MainSelectionAgentRegistry,
            ContractMainSelectionAgentRegistry,
        )
        self.assertIs(
            legacy_main_selection_agents.MainSelectionRuntimeEventRepository,
            ContractMainSelectionRuntimeEventRepository,
        )
        self.assertIs(legacy_main_selection_agents.TradingIntent, ContractTradingIntent)
        self.assertIs(legacy_main_selection_agents.TradingIntentAuditGate, ContractTradingIntentAuditGate)
        self.assertIs(legacy_main_selection_agents.TradingIntentRejection, ContractTradingIntentRejection)
        self.assertIs(legacy_main_selection_agents.TradingIntent, agents_public.TradingIntent)
        self.assertIs(
            legacy_main_selection_agents.PassiveStrategyActorAdapter,
            ContractPassiveStrategyActorAdapter,
        )
        self.assertIs(
            legacy_main_selection_agents.StrategyActorObservation,
            ContractStrategyActorObservation,
        )
        self.assertIs(
            legacy_main_selection_agents.StrategyActorEvent,
            ContractStrategyActorEvent,
        )
        self.assertIs(
            legacy_main_selection_agents.TimerTick,
            ContractTimerTick,
        )
        self.assertIs(
            legacy_main_selection_agents.AnalysisUpdateEvent,
            ContractAnalysisUpdateEvent,
        )
        self.assertIs(
            legacy_main_selection_agents.MarketSnapshotEvent,
            ContractMarketSnapshotEvent,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposal,
            ContractContinuousExecutionProposal,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposalDispatcher,
            ContractContinuousExecutionProposalDispatcher,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposalRequest,
            ContractContinuousExecutionProposalRequest,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposalScheduler,
            ContractContinuousExecutionProposalScheduler,
        )
        self.assertIs(
            legacy_main_selection_agents.StrategyActorObservation,
            agents_public.StrategyActorObservation,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposal,
            agents_public.ContinuousExecutionProposal,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposalDispatcher,
            agents_public.ContinuousExecutionProposalDispatcher,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposalRequest,
            agents_public.ContinuousExecutionProposalRequest,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionProposalScheduler,
            agents_public.ContinuousExecutionProposalScheduler,
        )
        self.assertIs(legacy_main_selection_agents.StrategyActorEvent, agents_public.StrategyActorEvent)
        self.assertIs(legacy_main_selection_agents.TimerTick, agents_public.TimerTick)
        self.assertIs(legacy_main_selection_agents.AnalysisUpdateEvent, agents_public.AnalysisUpdateEvent)
        self.assertIs(legacy_main_selection_agents.MarketSnapshotEvent, agents_public.MarketSnapshotEvent)
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_phase_payload,
            contract_build_continuous_execution_phase_payload,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_phase_payload,
            agents_public.build_continuous_execution_phase_payload,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_proposal_requests_from_phase_payload,
            contract_build_continuous_execution_proposal_requests_from_phase_payload,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_proposal_requests_from_phase_payload,
            agents_public.build_continuous_execution_proposal_requests_from_phase_payload,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
            contract_build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
            agents_public.build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
        )
        self.assertIs(
            legacy_main_selection_agents.MainSelectionStrategyActivityReadModel,
            ContractMainSelectionStrategyActivityReadModel,
        )
        self.assertIs(
            legacy_main_selection_agents.MainSelectionStrategyActivityReadModel,
            agents_public.MainSelectionStrategyActivityReadModel,
        )
        self.assertEqual(
            legacy_main_selection_agents.DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
            ContractDashboardSnapshotInterfaceVersion,
        )
        self.assertEqual(
            agents_public.DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
            ContractDashboardSnapshotInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.MainSelectionDashboardSnapshotBuilder,
            ContractMainSelectionDashboardSnapshotBuilder,
        )
        self.assertIs(
            legacy_main_selection_agents.MainSelectionDashboardSnapshotBuilder,
            agents_public.MainSelectionDashboardSnapshotBuilder,
        )
        self.assertIs(
            legacy_main_selection_agents.build_main_selection_dashboard_snapshot,
            contract_build_main_selection_dashboard_snapshot,
        )
        self.assertIs(
            legacy_main_selection_agents.build_main_selection_dashboard_snapshot,
            agents_public.build_main_selection_dashboard_snapshot,
        )
        self.assertEqual(
            legacy_main_selection_agents.DASHBOARD_HTML_INTERFACE_VERSION,
            ContractDashboardHtmlInterfaceVersion,
        )
        self.assertEqual(
            agents_public.DASHBOARD_HTML_INTERFACE_VERSION,
            ContractDashboardHtmlInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.render_main_selection_dashboard_html,
            contract_render_main_selection_dashboard_html,
        )
        self.assertIs(
            legacy_main_selection_agents.render_main_selection_dashboard_html,
            agents_public.render_main_selection_dashboard_html,
        )
        self.assertEqual(
            legacy_main_selection_agents.DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
            ContractDashboardWebBundleInterfaceVersion,
        )
        self.assertEqual(
            agents_public.DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
            ContractDashboardWebBundleInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.export_main_selection_dashboard_web_bundle,
            contract_export_main_selection_dashboard_web_bundle,
        )
        self.assertIs(
            legacy_main_selection_agents.export_main_selection_dashboard_web_bundle,
            agents_public.export_main_selection_dashboard_web_bundle,
        )
        self.assertEqual(
            legacy_main_selection_agents.DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
            ContractDashboardLocalServerInterfaceVersion,
        )
        self.assertEqual(
            agents_public.DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
            ContractDashboardLocalServerInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.create_main_selection_dashboard_http_server,
            contract_create_main_selection_dashboard_http_server,
        )
        self.assertIs(
            legacy_main_selection_agents.create_main_selection_dashboard_http_server,
            agents_public.create_main_selection_dashboard_http_server,
        )
        self.assertIs(
            legacy_main_selection_agents.serve_main_selection_dashboard_console,
            contract_serve_main_selection_dashboard_console,
        )
        self.assertIs(
            legacy_main_selection_agents.serve_main_selection_dashboard_console,
            agents_public.serve_main_selection_dashboard_console,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
            ContractContinuousExecutionReadinessInterfaceVersion,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
            ContractContinuousExecutionReadinessInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionReadinessEvaluator,
            ContractContinuousExecutionReadinessEvaluator,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionReadinessEvaluator,
            agents_public.ContinuousExecutionReadinessEvaluator,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_readiness_snapshot,
            contract_build_continuous_execution_readiness_snapshot,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_readiness_snapshot,
            agents_public.build_continuous_execution_readiness_snapshot,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
            ContractContinuousExecutionOrchestrationInterfaceVersion,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
            ContractContinuousExecutionOrchestrationInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
            ContractContinuousExecutionHandoffInterfaceVersion,
        )
        self.assertEqual(
            agents_public.CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
            ContractContinuousExecutionHandoffInterfaceVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionOrchestrator,
            ContractContinuousExecutionOrchestrator,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionOrchestrator,
            agents_public.ContinuousExecutionOrchestrator,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_orchestration_result,
            contract_build_continuous_execution_orchestration_result,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_orchestration_result,
            agents_public.build_continuous_execution_orchestration_result,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION,
            ContractContinuousPaperActorManifestInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
            ContractContinuousPaperExecutionInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION,
            ContractContinuousPaperHistoryInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION,
            ContractContinuousPaperLiveRecordInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION,
            ContractContinuousPaperMigrationInterfaceVersion,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_PAPER_STATE_VERSION,
            ContractContinuousPaperStateVersion,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousPaperExecutionEntry,
            ContractContinuousPaperExecutionEntry,
        )
        self.assertIs(
            legacy_main_selection_agents.ContinuousPaperExecutionEntry,
            agents_public.ContinuousPaperExecutionEntry,
        )
        self.assertIs(
            legacy_main_selection_agents.build_main_strategy_actor_manifest,
            contract_build_main_strategy_actor_manifest,
        )
        self.assertIs(
            legacy_main_selection_agents.build_main_strategy_actor_manifest,
            agents_public.build_main_strategy_actor_manifest,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_paper_state_from_legacy,
            contract_build_continuous_paper_state_from_legacy,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_paper_state_from_legacy,
            agents_public.build_continuous_paper_state_from_legacy,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_paper_migration_plan,
            contract_build_continuous_paper_migration_plan,
        )
        self.assertIs(
            legacy_main_selection_agents.build_deferred_live_execution_record,
            contract_build_deferred_live_execution_record,
        )
        self.assertIs(
            legacy_main_selection_agents.build_historical_data_manifest,
            contract_build_historical_data_manifest,
        )
        self.assertIs(
            legacy_main_selection_agents.create_legacy_project_archive,
            contract_create_legacy_project_archive,
        )
        self.assertIs(legacy_main_selection_agents.AgentRuntimeStore, ContractAgentRuntimeStore)
        self.assertIs(
            legacy_main_selection_agents.build_main_selection_prompt_context,
            contract_build_main_selection_prompt_context,
        )
        for public_name in (
            "ContinuousExecutionProposal",
            "ContinuousExecutionProposalDispatcher",
            "ContinuousExecutionProposalRequest",
            "ContinuousExecutionProposalScheduler",
            "StrategyActorEvent",
            "TimerTick",
            "AnalysisUpdateEvent",
            "MarketSnapshotEvent",
            "build_continuous_execution_proposal_requests_from_phase_payload",
            "build_continuous_execution_proposal_requests_from_execution_bridge_phase_result",
            "MainSelectionDashboardSnapshotBuilder",
            "build_main_selection_dashboard_snapshot",
            "render_main_selection_dashboard_html",
            "DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION",
            "export_main_selection_dashboard_web_bundle",
            "DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION",
            "create_main_selection_dashboard_http_server",
            "serve_main_selection_dashboard_console",
            "CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION",
            "ContinuousExecutionReadinessEvaluator",
            "build_continuous_execution_readiness_snapshot",
            "CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION",
            "CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION",
            "ContinuousExecutionOrchestrator",
            "build_continuous_execution_orchestration_result",
            "CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION",
            "CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION",
            "CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION",
            "CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION",
            "CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION",
            "CONTINUOUS_PAPER_STATE_VERSION",
            "ContinuousPaperExecutionEntry",
            "build_main_strategy_actor_manifest",
            "build_continuous_paper_state_from_legacy",
            "build_continuous_paper_migration_plan",
            "build_deferred_live_execution_record",
            "build_historical_data_manifest",
            "create_legacy_project_archive",
        ):
            self.assertIn(public_name, legacy_main_selection_agents.__all__)
            self.assertIn(public_name, agents_public.__all__)

    def test_continuous_actor_architecture_documents_readiness_contract(self) -> None:
        doc_path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "continuous-strategy-actor-architecture.md"
        )
        doc = doc_path.read_text(encoding="utf-8")

        self.assertIn("## Continuous Execution Readiness Dry-Run Contract", doc)
        for term in (
            "ContinuousExecutionReadinessEvaluator",
            "build_continuous_execution_readiness_snapshot()",
            "run_ai_main_selection_command(action=build_continuous_execution_readiness)",
            "`request_index`",
            "`request_source`",
            "`source_status`",
            "`score`",
            "`confidence`",
            "`risk_level`",
            "`public_summary`",
            "`experimental`",
            "`review_required`",
            "`minimum_budget`",
            "`activity_cache_mode=build_and_save`",
            "Path-like or private-looking timing values",
            "readiness.status_counts",
            "readiness.reason_counts",
            "readiness.recent_reasons",
            "AgentTradingBridge(enable_continuous_execution=True)",
        ):
            self.assertIn(term, doc)
        for reason_code in (
            "ready",
            "non_trade_day",
            "non_trading_session",
            "unsupported_entry_plan",
            "missing_symbol",
            "existing_position_without_scale_in",
            "no_position_to_sell",
            "no_sellable_position",
            "missing_account_context",
            "invalid_status",
            "budget_below_minimum",
            "invalid_candidate",
        ):
            self.assertIn(reason_code, doc)
        for forbidden_side_effect in (
            "instantiate `AgentTradingBridge`",
            "instantiate `PaperTradingEngine`",
            "read or write `events / intents / rejections`",
        ):
            self.assertIn(forbidden_side_effect, doc)

    def test_continuous_actor_architecture_documents_web_operations_console_contract(self) -> None:
        doc_path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "continuous-strategy-actor-architecture.md"
        )
        doc = doc_path.read_text(encoding="utf-8")

        self.assertIn("## Dashboard Snapshot And Static HTML Contract", doc)
        for term in (
            "Phase 7 web operations console contract",
            "`dashboard.json`, `index.html`, and",
            "`agents/<agent>.html`",
            "`manifest.json`",
            "`/dashboard.json`",
            "`/manifest.json`",
            "`/agents/<agent>.html`",
            "`/login`",
            "`/logout`",
            "`/health`",
            "`/status`",
            "`activity_timeline`",
            "`scheduler`",
            "`proposals`",
            "`readiness`",
            "`rehearsal`",
            "`positions`",
            "`pnl_totals`",
            "`rehearsal_snapshot` /",
            "`rehearsal.recent_reasons`",
            "existing public positions context",
            "must not instantiate `AgentTradingBridge`",
            "must not run phase workflows",
            "must not write append-only streams",
            "read-model cache files",
            "rejected or",
            "forced non-writing",
            "never serves arbitrary runtime files",
            "DashboardAuthConfig",
            "WYCKOFF_DASHBOARD_USERS",
            "valid session cookie",
            "Login credentials",
            "Chinese productized operations console",
            "`市场许可`",
            "`流动性评分`",
            "`活跃提案`",
            "`总持仓`",
            "Mac remains the data holder",
            "event-driven static publishing",
            "buy/sell order signature changes",
            "/var/www/wyckoff-quant-console/current",
            "authenticated static server",
            "SSH reverse tunnel",
            "readiness_*",
            "must not run rehearsal",
            "separate PRD explicitly adds",
            "AgentTradingBridge",
            "`event_refs` and `scheduler_event_refs` are compact public descriptors",
            "source event IDs",
        ):
            self.assertIn(term, doc)
        for forbidden_surface in (
            "`event_id` and path-like event refs",
            "`runtime_root`, `state_path`, or local file paths",
            "`private_thesis`, `private_notes`",
            "candidate `metadata`",
            "raw snapshots, raw market payloads",
        ):
            self.assertIn(forbidden_surface, doc)

    def test_formal_main_strategy_integration_rules_are_documented(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        agent_guide = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
        project_memory = (repo_root / ".ai" / "project-memory.md").read_text(encoding="utf-8")
        command_cheatsheet = (repo_root / ".ai" / "command-cheatsheet.md").read_text(encoding="utf-8")
        decision_log = (repo_root / ".ai" / "decision-log.md").read_text(encoding="utf-8")

        for doc in (agent_guide, project_memory, command_cheatsheet, decision_log):
            self.assertIn("正式主策", doc)

        for term in (
            "一个正式主策对应一个明确任务分支或独立提交组",
            "先落共享基座，再接主策 adapter",
            "walk-forward",
            "public/private",
            "`AGENT_REGISTRY`",
            "`build_default_selection_agents()`",
            "continuous paper",
            "creative strategy",
            "focused tests",
            "不能重跑迁移覆盖既有订单",
        ):
            self.assertIn(term, agent_guide)

    def test_continuous_actor_architecture_documents_rehearsal_contract(self) -> None:
        doc_path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "continuous-strategy-actor-architecture.md"
        )
        doc = doc_path.read_text(encoding="utf-8")

        self.assertIn("## Continuous Execution Rehearsal Report Contract", doc)
        for term in (
            "Phase 8 adds an agents-layer rehearsal report",
            "`ContinuousExecutionRehearsalReporter`",
            "`build_continuous_execution_rehearsal_report()`",
            "`run_ai_main_selection_rehearsal_command(action=build_continuous_execution_rehearsal)`",
            "`run_ai_main_selection_command(action=build_continuous_execution_rehearsal)`",
            "`readiness_snapshot` is mutually exclusive",
            "`interface_version=main-selection-continuous-execution-rehearsal/v1`",
            "`mode=dry_run_rehearsal`",
            "`execution_authorized=false`",
            "`candidate_counts`",
            "`action_counts`",
            "`status_counts`",
            "`reason_counts`",
            "`item_summaries`",
            "`main-selection-continuous-execution-rehearsal-command/v1`",
            "must not echo local input file paths",
            "Forbidden side effects for rehearsal service paths",
            "instantiate `AgentTradingBridge`",
            "instantiate `PaperTradingEngine`",
            "instantiate `MainSelectionRuntimeEventRepository`",
            "read or write `events / intents / rejections`",
            "`overall_status=would_execute_if_authorized`",
            "mean buy, sell, permission to trade",
            "`rehearsal_snapshot` / `rehearsal_snapshot_file`",
            "must not call `build_continuous_execution_rehearsal_report()` by default",
            "`activity_cache_mode=build_and_save`",
            "Phase 8 handoff rules for later continuous execution work",
            "Do not reuse",
            "as trade permission",
            "PRD, guarded by an explicit feature flag",
            "explicit feature flag",
            "AgentTradingBridge(enable_continuous_execution=True)",
            "focused contract assertions",
        ):
            self.assertIn(term, doc)
        for forbidden_surface in (
            "candidate metadata",
            "event ids",
            "private notes",
            "private thesis",
            "raw snapshots",
            "runtime/state paths",
            "LLM/private decision internals",
        ):
            self.assertIn(forbidden_surface, doc)

    def test_continuous_actor_architecture_documents_orchestration_contract(self) -> None:
        doc_path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "continuous-strategy-actor-architecture.md"
        )
        doc = doc_path.read_text(encoding="utf-8")

        self.assertIn("## Continuous Execution Orchestration Contract", doc)
        for term in (
            "Phase 9 adds a continuous execution orchestration layer",
            "Continuous Execution Orchestration Layer",
            "pending-order review, idempotency, mode isolation",
            "`ContinuousExecutionOrchestrator`",
            "`build_continuous_execution_orchestration_result()`",
            "`run_ai_main_selection_continuous_orchestration_command(action=orchestrate_continuous_execution)`",
            "`run_ai_main_selection_command(action=orchestrate_continuous_execution)`",
            "`interface_version=main-selection-continuous-execution-orchestration/v1`",
            "`main-selection-continuous-execution-handoff/v1`",
            "`mode=dry_run_only`",
            "`paper_execute`",
            "`live_execute`",
            "`execution_authorized=false`",
            "`side_effect_policy`",
            "sanitized actor event counts/types/sources",
            "`readiness_snapshot`",
            "`rehearsal_report`",
            "`execution_handoff`",
            "`pending_order_review`",
            "`entry_isolation`",
            "`entry_isolation.paper_entry`",
            "`entry_isolation.live_entry`",
            "`keep`, `replace`, `cancel`, and `suppress_duplicate`",
            "`idempotency`",
            "`preview_scope_complete=false`",
            "`idempotency_key_preview_status=scope_incomplete_not_order_key`",
            "`global`, `mode`, `account_agent`, and `symbol_order`",
            "Paper and live entries are isolated",
            "`shared_state=false`",
            "Web/dashboard work is out of scope for Phase 9",
            "route orchestration actions before `AgentRuntimeStore` construction",
            "must not instantiate `AgentTradingBridge`",
            "must not instantiate `PaperTradingEngine`",
            "must not instantiate `MainSelectionRuntimeEventRepository`",
            "must not write `events / intents / rejections`",
        ):
            self.assertIn(term, doc)

    def test_continuous_actor_architecture_documents_continuous_paper_contract(self) -> None:
        doc_path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "continuous-strategy-actor-architecture.md"
        )
        doc = doc_path.read_text(encoding="utf-8")

        self.assertIn("## Continuous Paper Migration And Execution Contract", doc)
        for term in (
            "Phase 10 starts the main-strategy migration",
            "`build_main_strategy_actor_manifest()`",
            "`build_continuous_paper_state_from_legacy()`",
            "`build_continuous_paper_migration_plan()`",
            "`build_historical_data_manifest()`",
            "`build_deferred_live_execution_record()`",
            "`create_legacy_project_archive()`",
            "`ContinuousPaperExecutionEntry`",
            "`run_ai_main_selection_command(action=migrate_continuous_paper_state)`",
            "`run_ai_main_selection_command(action=execute_continuous_paper_order)`",
            "`run_ai_main_selection_command(action=create_legacy_project_archive)`",
            "route continuous-paper actions before",
            "includes every formal main strategy from `AGENT_REGISTRY`",
            "old paper accounts migrate into canonical ids",
            "`continuous_actor_status=legacy_logic_adapter`",
            "`legacy_phase_fallback_enabled=true`",
            "`preserves_legacy_trading_logic=true`",
            "`live_execution_status=record_only`",
            "`store_version=continuous-paper-trading-store/v1`",
            "`runtime/continuous_paper_trading/state.json`",
            "It skips shadow/experimental legacy accounts",
            "`source_type=tdx_kline_cache`",
            "`schema=tdx-kline-bars/v1`",
            "`storage_mode=referenced_cache_manifest`",
            "`bars_copied_into_ledger=false`",
            "`status=disabled`",
            "does not instantiate `AgentTradingBridge`",
            "old `events / intents / rejections`",
            "`idempotency_scope_incomplete`",
            "`idempotency_duplicate`",
            "digest of the normalized scope",
            "file lock",
            "`cancel_not_supported_in_paper_entry`",
            "`unsupported_entry_plan`",
            "reject legacy",
            "`live_execution_enabled=false`",
            "`broker_adapter=none`",
            "`paper_live_shared_state=false`",
            "Legacy project archive is non-destructive",
            "Archive command results must be path-free summaries",
            "sensitive files",
            "Web/dashboard remains out of scope for this phase",
        ):
            self.assertIn(term, doc)

    def test_completed_phase9_ralph_archive_is_available(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        archive_dir = (
            repo_root
            / "scripts"
            / "ralph"
            / "archive"
            / "2026-05-02-phase9-continuous-execution-orchestration"
        )
        prd_path = archive_dir / "prd.json"
        progress_path = archive_dir / "progress.txt"

        self.assertTrue(prd_path.exists())
        self.assertTrue(progress_path.exists())
        prd = json.loads(prd_path.read_text(encoding="utf-8"))
        self.assertTrue(
            all(story.get("passes") is True for story in prd.get("userStories", []))
        )
        progress = progress_path.read_text(encoding="utf-8")
        self.assertIn("## Codebase Patterns", progress)
        self.assertIn("Phase 9 adds a continuous execution orchestration layer", progress)
        self.assertIn("US-032", progress)
        self.assertIn("Final verification after review fixes", progress)

    def test_completed_phase6_ralph_archive_is_available(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        archive_dir = (
            repo_root
            / "scripts"
            / "ralph"
            / "archive"
            / "2026-05-01-phase6-readiness-dry-run"
        )
        prd_path = archive_dir / "prd.json"
        progress_path = archive_dir / "progress.txt"

        self.assertTrue(prd_path.exists())
        self.assertTrue(progress_path.exists())
        prd = json.loads(prd_path.read_text(encoding="utf-8"))
        self.assertTrue(
            all(story.get("passes") is True for story in prd.get("userStories", []))
        )
        progress = progress_path.read_text(encoding="utf-8")
        self.assertIn("## Codebase Patterns", progress)
        self.assertIn("Phase 6 readiness contract source of truth", progress)
        self.assertIn("US-019", progress)
        self.assertIn("Post-review fix", progress)

    def test_completed_phase7_ralph_archive_is_available(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        archive_dir = (
            repo_root
            / "scripts"
            / "ralph"
            / "archive"
            / "2026-05-01-phase7-web-operations-console"
        )
        prd_path = archive_dir / "prd.json"
        progress_path = archive_dir / "progress.txt"

        self.assertTrue(prd_path.exists())
        self.assertTrue(progress_path.exists())
        prd = json.loads(prd_path.read_text(encoding="utf-8"))
        self.assertTrue(
            all(story.get("passes") is True for story in prd.get("userStories", []))
        )
        progress = progress_path.read_text(encoding="utf-8")
        self.assertIn("## Codebase Patterns", progress)
        self.assertIn("Phase 7 web operations console contract source of truth", progress)
        self.assertIn("US-023", progress)
        self.assertIn("Post-review fix", progress)

    def test_completed_phase8_ralph_archive_is_available(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        archive_dir = (
            repo_root
            / "scripts"
            / "ralph"
            / "archive"
            / "2026-05-02-phase8-continuous-execution-rehearsal"
        )
        prd_path = archive_dir / "prd.json"
        progress_path = archive_dir / "progress.txt"

        self.assertTrue(prd_path.exists())
        self.assertTrue(progress_path.exists())
        prd = json.loads(prd_path.read_text(encoding="utf-8"))
        self.assertTrue(
            all(story.get("passes") is True for story in prd.get("userStories", []))
        )
        progress = progress_path.read_text(encoding="utf-8")
        self.assertIn("## Codebase Patterns", progress)
        self.assertIn("Phase 8 rehearsal is a public dry-run/preflight surface", progress)
        self.assertIn("US-027", progress)
        self.assertIn("Post-review final hardening", progress)

    def test_trading_intent_payload_preserves_public_candidate_shape(self) -> None:
        intent = ContractTradingIntent.from_candidate(
            trade_date="2026-04-30",
            phase="review",
            agent_id="agent_a",
            agent_name="A 主策",
            candidate={
                "symbol": "600000.SH",
                "entry_plan": "buy_now",
                "suggested_position_pct": 0.2,
                "metadata": {"signal": "visible", "unknown": {"kept": True}},
            },
            side="buy",
            budget=20_000.0,
            generated_at="2026-04-30T10:00:00+08:00",
        )

        payload = intent.to_event_payload()

        self.assertEqual(payload["intent_interface_version"], TRADING_INTENT_INTERFACE_VERSION)
        self.assertEqual(payload["trade_date"], "2026-04-30")
        self.assertEqual(payload["phase"], "review")
        self.assertEqual(payload["agent_id"], "agent_a")
        self.assertEqual(payload["symbol"], "600000.SH")
        self.assertEqual(payload["side"], "buy")
        self.assertEqual(payload["entry_plan"], "buy_now")
        self.assertAlmostEqual(payload["budget"], 20_000.0, places=1)
        self.assertEqual(payload["metadata"]["unknown"], {"kept": True})
        self.assertEqual(payload["candidate"]["symbol"], "600000.SH")

    def test_strategy_actor_observation_payload_is_passive_phase_projection(self) -> None:
        phase_result = AgentPhaseResult(
            agent_id="agent_a",
            agent_name="A 主策",
            phase="review",
            trade_date="2026-04-30",
            generated_at="2026-04-30T10:00:00+08:00",
            status="ok",
            public_summary="复看完成",
            candidates=[
                AgentCandidate(
                    rank=1,
                    symbol="600000.SH",
                    code="600000",
                    name="浦发银行",
                    score=88.0,
                    confidence=0.8,
                    entry_plan="buy_now",
                    suggested_position_pct=0.2,
                    risk_level="medium",
                    public_summary="可买",
                    private_thesis="private",
                )
            ],
            data_requests=[{"kind": "quote"}],
            required_inputs=["selection"],
        )

        payload = ContractStrategyActorObservation.from_phase_result(phase_result).to_event_payload()

        self.assertEqual(payload["actor_interface_version"], STRATEGY_ACTOR_INTERFACE_VERSION)
        self.assertEqual(payload["metadata"]["actor_mode"], "passive")
        self.assertEqual(payload["agent_id"], "agent_a")
        self.assertEqual(payload["phase"], "review")
        self.assertEqual(payload["candidate_count"], 1)
        self.assertEqual(payload["actionable_candidate_count"], 1)
        self.assertEqual(payload["data_request_count"], 1)

    def test_candidate_public_dict_filters_private_fields(self) -> None:
        candidate = AgentCandidate(
            rank=1,
            symbol="600000.SH",
            code="600000",
            name="浦发银行",
            score=91.123456,
            confidence=0.876543,
            entry_plan="buy_now",
            suggested_position_pct=12.34567,
            risk_level="medium",
            public_summary="公开摘要",
            private_thesis="私有推理不能外泄",
            review_required=True,
            metadata={
                "experimental": True,
                "public_signal": "ok",
                "public_bundle": {
                    "label": "kept",
                    "raw_snapshot": {"hidden": True},
                    "private_notes": ["hidden"],
                },
                "private_note": "hidden",
                "raw_snapshot": {"hidden": True},
                "intel_decisions": [{"decision": "private"}],
                "raw_live_snapshot": {"bid": "private"},
                "chain_analysis": {"path": "private"},
            },
        )

        public_payload = candidate.to_public_dict()

        self.assertNotIn("private_thesis", public_payload)
        self.assertTrue(public_payload["experimental"])
        self.assertEqual(public_payload["score"], 91.1235)
        self.assertEqual(public_payload["confidence"], 0.8765)
        self.assertEqual(public_payload["suggested_position_pct"], 12.3457)
        self.assertEqual(
            public_payload["metadata"],
            {
                "experimental": True,
                "public_signal": "ok",
                "public_bundle": {"label": "kept"},
            },
        )

    def test_phase_result_public_dict_filters_private_notes_and_metadata(self) -> None:
        result = AgentPhaseResult(
            agent_id="dummy",
            agent_name="Dummy 主策",
            phase="review",
            trade_date="2026-04-30",
            generated_at="2026-04-30T10:00:00+08:00",
            status="ok",
            public_summary="公共结果",
            private_notes=["私有复盘不能外泄"],
            metadata={
                "intel_posture": "balanced",
                "base_capability_decisions": [{"decision": "private"}],
                "intel_observations": [{"source": "private"}],
                "macro_snapshot_raw": {"private": True},
            },
            evolution={
                "decision": "observe",
                "public_summary": "观察影子实验",
                "private_note": "hidden",
                "shadow_agents": [{"agent_id": "dummy_shadow_a"}, {"agent_id": "dummy_shadow_b"}],
            },
            candidates=[
                AgentCandidate(
                    rank=1,
                    symbol="600000.SH",
                    code="600000",
                    name="浦发银行",
                    score=80,
                    confidence=0.7,
                    entry_plan="watchlist",
                    suggested_position_pct=0,
                    risk_level="low",
                    public_summary="观察",
                    private_thesis="hidden",
                )
            ],
        )

        public_payload = result.to_public_dict()

        self.assertNotIn("private_notes", public_payload)
        self.assertEqual(public_payload["metadata"], {"intel_posture": "balanced"})
        self.assertEqual(
            public_payload["evolution"],
            {
                "decision": "observe",
                "public_summary": "观察影子实验",
                "shadow_count": 2,
            },
        )
        self.assertNotIn("private_thesis", public_payload["candidates"][0])

    def test_get_summary_empty_runtime_uses_stable_prompt_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"

            result = run_ai_main_selection_command(
                {"action": "get_summary", "trade_date": "2026-04-30"},
                runtime_root=runtime_root,
            )

            self.assertEqual(result["interface_version"], "selection-agents/v1")
            self.assertEqual(result["action"], "get_summary")
            self.assertEqual(result["trade_date"], "2026-04-30")
            self.assertIsNone(result["latest_selection"])
            self.assertIn("还没有任何主选股公共结果", result["prompt_context"])

            phase_result = run_ai_main_selection_command(
                {"action": "get_summary", "phase": "ten_am_review", "trade_date": "2026-04-30"},
                runtime_root=runtime_root,
            )

            self.assertEqual(phase_result["phase"], "review")
            self.assertEqual(phase_result["trade_date"], "2026-04-30")
            self.assertEqual(phase_result["results"], [])
            self.assertIn("还没有该阶段", phase_result["prompt_context"])

    def test_dispatch_continuous_execution_proposals_is_observation_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            phase_payload = {
                "interface_version": "selection-agents/v1",
                "phase": "review",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:00:00+08:00",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "agent_name": "A 主策",
                        "status": "ok",
                        "public_summary": "公开候选",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "600000.SH",
                                "code": "600000",
                                "name": "浦发银行",
                                "score": 88,
                                "confidence": 0.8,
                                "entry_plan": "buy_now",
                                "suggested_position_pct": 0.2,
                                "risk_level": "medium",
                                "public_summary": "可买",
                                "private_thesis": "hidden candidate thesis",
                                "metadata": {
                                    "public_signal": "visible",
                                    "public_bundle": {
                                        "label": "kept",
                                        "raw_snapshot": {"private": True},
                                    },
                                    "private_notes": ["hidden candidate metadata"],
                                    "raw_snapshot": {"private": True},
                                    "raw_live_snapshot": {"private": True},
                                },
                            }
                        ],
                    },
                    {
                        "agent_name": "缺少 ID",
                        "candidates": [],
                    },
                    {
                        "agent_id": "agent_bad_candidates",
                        "agent_name": "坏候选",
                        "candidates": {"bad": True},
                    },
                    {
                        "agent_id": "agent_bad_item",
                        "agent_name": "坏条目",
                        "candidates": ["not a candidate mapping"],
                    },
                ],
            }
            private_source = "runtime/selection_agents/agents/agent_a/2026-04-30/review.json"
            event_payload = {
                "event_type": "analysis_update",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:11:00+08:00",
                "summary": "七层分析更新",
                "symbols": ["600000.SH"],
                "analysis_refs": [
                    "runtime/read_models/2026-04-30/activity.json",
                    "runtime/selection_agents/agents/agent_a/2026-04-30/review.json",
                ],
                "snapshot_ref": "runtime/selection_agents/agents/agent_a/2026-04-30/snapshot.json",
                "source": private_source,
                "metadata": {
                    "public_note": "visible",
                    "private_thesis": "hidden event thesis",
                    "raw_market_snapshot": {"private": True},
                },
            }

            result = run_ai_main_selection_command(
                {
                    "action": "dispatch_continuous_execution_proposals",
                    "request_source": private_source,
                    "phase_payload": phase_payload,
                    "event_payload": event_payload,
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(
                result["command_interface_version"],
                CONTINUOUS_EXECUTION_PROPOSAL_COMMAND_INTERFACE_VERSION,
            )
            self.assertEqual(result["interface_version"], ContractContinuousExecutionDispatchInterfaceVersion)
            self.assertEqual(result["action"], "dispatch_continuous_execution_proposals")
            self.assertEqual(result["mode"], "observation_only")
            self.assertEqual(result["request_count"], 2)
            self.assertEqual(result["proposal_count"], 1)
            self.assertEqual(result["skipped_count"], 3)
            self.assertIn("记录: 1 | 跳过: 3", result["prompt_context"])

            event_repo = ContractMainSelectionRuntimeEventRepository(runtime_root)
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual([item["type"] for item in events], [ContractContinuousExecutionProposalEvent])
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            self.assertFalse((Path(tmp) / "paper_trading").exists())

            event_payload = events[0]["payload"]
            self.assertEqual(event_payload["request_source"], "public_phase_payload")
            self.assertEqual(event_payload["candidate_count"], 1)
            self.assertEqual(result["records"][0]["request_source"], "public_phase_payload")
            self.assertEqual(result["records"][0]["candidate_count"], 1)
            self.assertNotIn("source_event", result)
            self.assertNotIn('"phase_payload"', json.dumps(result, ensure_ascii=False))
            self.assertEqual(
                events[0]["payload"]["phase_payload"]["results"][0]["candidates"][0]["metadata"],
                {"public_signal": "visible", "public_bundle": {"label": "kept"}},
            )
            serialized = json.dumps({"result": result, "events": events}, ensure_ascii=False)
            self.assertNotIn("hidden candidate thesis", serialized)
            self.assertNotIn("hidden candidate metadata", serialized)
            self.assertNotIn("hidden event thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("private_notes", serialized)
            self.assertNotIn("raw_snapshot", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("raw_market_snapshot", serialized)
            self.assertNotIn(private_source, serialized)
            self.assertNotIn("selection_agents/agents", serialized)

    def test_dispatch_continuous_execution_proposals_accepts_phase_payload_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runtime_root = tmp_path / "selection_agents"
            phase_payload_path = tmp_path / "phase_payload.json"
            event_payload_path = tmp_path / "event_payload.json"
            phase_payload_path.write_text(
                json.dumps(
                    {
                        "phase": "review",
                        "trade_date": "2026-04-30",
                        "generated_at": "2026-04-30T10:00:00+08:00",
                        "results": [
                            {
                                "agent_id": "agent_a",
                                "agent_name": "A 主策",
                                "status": "ok",
                                "public_summary": "公开候选",
                                "candidates": [
                                    {
                                        "rank": 1,
                                        "symbol": "600000.SH",
                                        "code": "600000",
                                        "name": "浦发银行",
                                        "score": 88,
                                        "confidence": 0.8,
                                        "entry_plan": "buy_now",
                                        "suggested_position_pct": 0.2,
                                        "risk_level": "medium",
                                        "public_summary": "可买",
                                    }
                                ],
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            event_payload_path.write_text(
                json.dumps(
                    {
                        "event_type": "market_snapshot",
                        "trade_date": "2026-04-30",
                        "generated_at": "2026-04-30T10:11:00+08:00",
                        "summary": "盘口快照",
                        "symbols": ["600000.SH"],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            result = run_ai_main_selection_command(
                {
                    "action": "dispatch_continuous_execution_proposals",
                    "phase_payload_file": str(phase_payload_path),
                    "event_payload_file": str(event_payload_path),
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(result["proposal_count"], 1)
            self.assertEqual(result["skipped_count"], 0)
            event_repo = ContractMainSelectionRuntimeEventRepository(runtime_root)
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["payload"]["phase_payload"]["phase"], "continuous_execution")

    def test_dispatch_continuous_execution_proposals_redacts_private_timing_and_file_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            private_date = "/tmp/wyckoff-private/private/date.json"

            with self.assertRaisesRegex(ValueError, "event_payload 需要 trade_date") as ctx:
                run_ai_main_selection_command(
                    {
                        "action": "dispatch_continuous_execution_proposals",
                        "phase_payload": {
                            "trade_date": private_date,
                            "results": [
                                {
                                    "agent_id": "agent_a",
                                    "agent_name": "A 主策",
                                    "candidates": [
                                        {
                                            "rank": 1,
                                            "symbol": "600000.SH",
                                            "code": "600000",
                                            "name": "浦发银行",
                                            "score": 88,
                                            "confidence": 0.8,
                                            "entry_plan": "buy_now",
                                            "suggested_position_pct": 0.2,
                                            "risk_level": "medium",
                                            "public_summary": "可买",
                                        }
                                    ],
                                }
                            ],
                        },
                        "event_payload": {
                            "event_type": "market_snapshot",
                            "trade_date": private_date,
                            "summary": "路径日期不应透出",
                        },
                    },
                    runtime_root=runtime_root,
                )
            self.assertNotIn(private_date, str(ctx.exception))

            missing_path = Path(tmp) / "private" / "phase_payload.json"
            with self.assertRaisesRegex(ValueError, "输入文件不存在或不可读取") as file_ctx:
                run_ai_main_selection_command(
                    {
                        "action": "dispatch_continuous_execution_proposals",
                        "phase_payload_file": str(missing_path),
                        "event_payload": {
                            "event_type": "market_snapshot",
                            "trade_date": "2026-04-30",
                            "summary": "盘口快照",
                        },
                    },
                    runtime_root=runtime_root,
                )
            self.assertNotIn(str(missing_path), str(file_ctx.exception))

    def test_schedule_continuous_execution_proposals_uses_scheduler_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            phase_payload = {
                "interface_version": "selection-agents/v1",
                "phase": "review",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:00:00+08:00",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "agent_name": "A 主策",
                        "status": "ok",
                        "public_summary": "公开候选",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "600000.SH",
                                "code": "600000",
                                "name": "浦发银行",
                                "score": 88,
                                "confidence": 0.8,
                                "entry_plan": "buy_now",
                                "suggested_position_pct": 0.2,
                                "risk_level": "medium",
                                "public_summary": "可买",
                                "private_thesis": "hidden phase candidate thesis",
                                "metadata": {
                                    "public_signal": "visible",
                                    "raw_snapshot": {"private": True},
                                },
                            }
                        ],
                    }
                ],
            }
            phase_result = {
                "interface_version": "execution-bridge-phase-result/v0",
                "phase": "review",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:01:00+08:00",
                "results": [
                    {
                        "agent_id": "agent_b",
                        "agent_name": "B 主策",
                        "status": "observe",
                        "public_summary": "桥接候选",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "000001.SZ",
                                "code": "000001",
                                "name": "平安银行",
                                "score": 76,
                                "confidence": 0.7,
                                "entry_plan": "watchlist",
                                "suggested_position_pct": 0,
                                "risk_level": "low",
                                "public_summary": "观察",
                                "metadata": {
                                    "public_signal": "kept",
                                    "private_payload": {"hidden": True},
                                },
                            }
                        ],
                    }
                ],
            }
            event_payload = {
                "event_type": "analysis_update",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:11:00+08:00",
                "summary": "scheduler preview",
                "symbols": ["600000.SH", "000001.SZ"],
                "analysis_refs": [
                    "runtime/read_models/2026-04-30/activity.json",
                    "runtime/selection_agents/agents/agent_a/2026-04-30/review.json",
                ],
                "metadata": {
                    "public_note": "visible",
                    "private_thesis": "hidden event thesis",
                    "raw_market_snapshot": {"hidden": True},
                },
            }

            result = run_ai_main_selection_command(
                {
                    "action": "schedule_continuous_execution_proposals",
                    "trade_date": "2026-04-30",
                    "request_source": "manual_scheduler_preview",
                    "phase_payload": phase_payload,
                    "phase_result": phase_result,
                    "event_payload": event_payload,
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(
                result["command_interface_version"],
                CONTINUOUS_EXECUTION_SCHEDULER_COMMAND_INTERFACE_VERSION,
            )
            self.assertEqual(
                result["interface_version"],
                ContractContinuousExecutionSchedulerInterfaceVersion,
            )
            self.assertEqual(result["action"], "schedule_continuous_execution_proposals")
            self.assertEqual(result["mode"], "observation_only")
            self.assertEqual(result["scheduled_count"], 2)
            self.assertEqual(result["request_count"], 2)
            self.assertEqual(result["event_count"], 1)
            self.assertEqual(result["dispatch_count"], 1)
            self.assertEqual(result["proposal_count"], 2)
            self.assertEqual(result["skipped_count"], 0)
            self.assertEqual(len(result["event_refs"]), 2)
            self.assertTrue(result["activity_recorded"])
            self.assertNotIn("event_ids", result)
            self.assertNotIn("activity_event_id", result)
            self.assertNotIn("event_id", json.dumps(result["event_refs"], ensure_ascii=False))
            self.assertNotIn("event_id", json.dumps(result["activity_event_ref"], ensure_ascii=False))
            self.assertNotIn("records", result)
            self.assertNotIn("dispatches", result)
            self.assertIn("请求: 2 | dispatch: 1 | 事件: 2 | 跳过: 0", result["prompt_context"])

            event_repo = ContractMainSelectionRuntimeEventRepository(runtime_root)
            events = event_repo.load_stream("2026-04-30", "events")
            proposal_events = [
                item for item in events if item["type"] == ContractContinuousExecutionProposalEvent
            ]
            scheduler_events = [
                item for item in events if item["type"] == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
            ]
            self.assertEqual(len(proposal_events), 2)
            self.assertEqual(len(scheduler_events), 1)
            self.assertEqual(scheduler_events[0]["payload"]["source"], "continuous_execution_scheduler")
            self.assertEqual(scheduler_events[0]["payload"]["proposal_count"], 2)
            self.assertEqual(scheduler_events[0]["payload"]["event_refs"], result["event_refs"])
            self.assertNotIn("event_ids", scheduler_events[0]["payload"])
            self.assertNotIn(
                "event_id",
                json.dumps(scheduler_events[0]["payload"]["event_refs"], ensure_ascii=False),
            )
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            self.assertFalse((Path(tmp) / "paper_trading").exists())
            self.assertEqual(
                [item["payload"]["request_source"] for item in proposal_events],
                ["manual_scheduler_preview", "manual_scheduler_preview"],
            )
            self.assertEqual([item["payload"]["status"] for item in proposal_events], ["ok", "observe"])
            self.assertEqual(
                [item["status"] for item in result["event_refs"]],
                ["ok", "observe"],
            )

            serialized_result = json.dumps(result, ensure_ascii=False)
            serialized_events = json.dumps(events, ensure_ascii=False)
            for serialized in (serialized_result, serialized_events):
                self.assertNotIn("hidden phase candidate thesis", serialized)
                self.assertNotIn("hidden event thesis", serialized)
                self.assertNotIn("private_thesis", serialized)
                self.assertNotIn("private_payload", serialized)
                self.assertNotIn("raw_snapshot", serialized)
                self.assertNotIn("raw_market_snapshot", serialized)
                self.assertNotIn("selection_agents/agents", serialized)

    def test_schedule_continuous_execution_proposals_accepts_file_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runtime_root = tmp_path / "selection_agents"
            phase_result_path = tmp_path / "phase_result.json"
            event_payload_path = tmp_path / "event_payload.json"
            phase_result_path.write_text(
                json.dumps(
                    {
                        "interface_version": "execution-bridge-phase-result/v0",
                        "phase": "review",
                        "trade_date": "2026-04-30",
                        "generated_at": "2026-04-30T10:01:00+08:00",
                        "results": [
                            {
                                "agent_id": "agent_file",
                                "agent_name": "文件主策",
                                "status": "ok",
                                "public_summary": "文件候选",
                                "candidates": [
                                    {
                                        "rank": 1,
                                        "symbol": "600000.SH",
                                        "code": "600000",
                                        "name": "浦发银行",
                                        "score": 80,
                                        "confidence": 0.7,
                                        "entry_plan": "buy_now",
                                        "suggested_position_pct": 0.1,
                                        "risk_level": "medium",
                                        "public_summary": "文件可买",
                                    }
                                ],
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            event_payload_path.write_text(
                json.dumps(
                    {
                        "event_type": "market_snapshot",
                        "trade_date": "2026-04-30",
                        "generated_at": "2026-04-30T10:11:00+08:00",
                        "summary": "文件盘口快照",
                        "symbols": ["600000.SH"],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            result = run_ai_main_selection_command(
                {
                    "action": "schedule_continuous_execution_proposals",
                    "trade_date": "2026-04-30",
                    "request_source": "file_scheduler_preview",
                    "phase_result_file": str(phase_result_path),
                    "event_payload_file": str(event_payload_path),
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(result["scheduled_count"], 1)
            self.assertEqual(result["dispatch_count"], 1)
            self.assertEqual(result["proposal_count"], 1)
            self.assertEqual(result["skipped_count"], 0)
            self.assertEqual(len(result["event_refs"]), 1)
            self.assertNotIn("event_ids", result)
            self.assertNotIn("event_id", json.dumps(result["event_refs"], ensure_ascii=False))
            event_repo = ContractMainSelectionRuntimeEventRepository(runtime_root)
            events = event_repo.load_stream("2026-04-30", "events")
            proposal_events = [
                item for item in events if item["type"] == ContractContinuousExecutionProposalEvent
            ]
            scheduler_events = [
                item for item in events if item["type"] == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
            ]
            self.assertEqual(len(proposal_events), 1)
            self.assertEqual(len(scheduler_events), 1)
            self.assertEqual(proposal_events[0]["payload"]["request_source"], "file_scheduler_preview")
            self.assertEqual(proposal_events[0]["payload"]["phase_payload"]["phase"], "continuous_execution")
            self.assertEqual(scheduler_events[0]["payload"]["agent_ids"], ["agent_file"])
            self.assertEqual(scheduler_events[0]["payload"]["symbols"], ["600000.SH"])

    def test_schedule_continuous_execution_proposals_never_uses_bridge_or_paper_trading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            phase_payload = {
                "interface_version": "selection-agents/v1",
                "phase": "review",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:00:00+08:00",
                "results": [
                    {
                        "agent_id": "agent_actionable",
                        "agent_name": "行动主策",
                        "status": "ok",
                        "public_summary": "actionable but observation-only",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "600000.SH",
                                "code": "600000",
                                "name": "浦发银行",
                                "score": 95,
                                "confidence": 0.9,
                                "entry_plan": "buy_now",
                                "suggested_position_pct": 0.5,
                                "risk_level": "medium",
                                "public_summary": "看起来可以买，但这里只能 proposal",
                            }
                        ],
                    }
                ],
            }
            event_payload = {
                "event_type": "market_snapshot",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:11:00+08:00",
                "summary": "盘口快照",
                "symbols": ["600000.SH"],
            }

            with patch(
                "wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge",
                side_effect=AssertionError("scheduler must not instantiate bridge"),
            ) as bridge_cls, patch(
                "wyckoff_quant.interfaces.agent_trading_bridge.PaperTradingEngine",
                side_effect=AssertionError("scheduler must not instantiate paper engine"),
            ) as paper_cls:
                result = run_ai_main_selection_command(
                    {
                        "action": "schedule_continuous_execution_proposals",
                        "trade_date": "2026-04-30",
                        "request_source": "guardrail_scheduler_preview",
                        "phase_payload": phase_payload,
                        "event_payload": event_payload,
                        "enable_bridge": True,
                        "enable_continuous_execution": True,
                    },
                    runtime_root=runtime_root,
                )

            self.assertEqual(result["proposal_count"], 1)
            self.assertNotIn("bridge", result)
            bridge_cls.assert_not_called()
            paper_cls.assert_not_called()
            event_repo = ContractMainSelectionRuntimeEventRepository(runtime_root)
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual(
                [item["type"] for item in events],
                [
                    ContractContinuousExecutionProposalEvent,
                    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
                ],
            )
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            self.assertFalse((Path(tmp) / "paper_trading").exists())
            self.assertFalse((runtime_root / "paper_trading").exists())

    def test_schedule_continuous_execution_proposals_sanitizes_private_source_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            private_source = "runtime/selection_agents/agents/agent_a/2026-04-30/review.json"
            phase_payload = {
                "interface_version": "selection-agents/v1",
                "phase": "review",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:00:00+08:00",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "agent_name": "A 主策",
                        "status": "ok",
                        "public_summary": "公开候选",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "600000.SH",
                                "code": "600000",
                                "name": "浦发银行",
                                "score": 88,
                                "confidence": 0.8,
                                "entry_plan": "buy_now",
                                "suggested_position_pct": 0.2,
                                "risk_level": "medium",
                                "public_summary": "可买",
                            }
                        ],
                    },
                    {
                        "agent_id": "agent_empty",
                        "agent_name": "空候选",
                        "status": "skip",
                        "candidates": [],
                    },
                ],
            }
            event_payload = {
                "event_type": "analysis_update",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:11:00+08:00",
                "summary": "scheduler preview",
                "symbols": ["600000.SH"],
            }

            result = run_ai_main_selection_command(
                {
                    "action": "schedule_continuous_execution_proposals",
                    "trade_date": "2026-04-30",
                    "request_source": private_source,
                    "phase_payload": phase_payload,
                    "event_payload": event_payload,
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(result["request_source"], "scheduler_phase_payload")
            self.assertEqual(result["phase_payload_source"], "scheduler_phase_payload")
            self.assertEqual(result["event_refs"][0]["request_source"], "scheduler_phase_payload")
            self.assertEqual(result["skipped"][0]["source"], "scheduler_phase_payload")

            event_repo = ContractMainSelectionRuntimeEventRepository(runtime_root)
            events = event_repo.load_stream("2026-04-30", "events")
            proposal_events = [
                item for item in events if item["type"] == ContractContinuousExecutionProposalEvent
            ]
            scheduler_events = [
                item for item in events if item["type"] == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
            ]
            self.assertEqual(proposal_events[0]["payload"]["request_source"], "scheduler_phase_payload")
            self.assertEqual(scheduler_events[0]["payload"]["request_source"], "scheduler_phase_payload")
            self.assertEqual(scheduler_events[0]["payload"]["phase_payload_source"], "scheduler_phase_payload")
            self.assertEqual(scheduler_events[0]["payload"]["skip_summary"][0]["source"], "scheduler_phase_payload")

            serialized = json.dumps({"result": result, "events": events}, ensure_ascii=False)
            self.assertNotIn(private_source, serialized)
            self.assertNotIn("selection_agents/agents", serialized)
            self.assertNotIn("review.json", serialized)

    def test_schedule_continuous_execution_proposals_redacts_private_timing_and_file_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            private_date = "/tmp/wyckoff-private/private/date.json"
            phase_payload = {
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:00:00+08:00",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "agent_name": "A 主策",
                        "status": "ok",
                        "public_summary": "公开候选",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "600000.SH",
                                "code": "600000",
                                "name": "浦发银行",
                                "score": 88,
                                "confidence": 0.8,
                                "entry_plan": "buy_now",
                                "suggested_position_pct": 0.2,
                                "risk_level": "medium",
                                "public_summary": "可买",
                            }
                        ],
                    }
                ],
            }
            event_payload = {
                "event_type": "market_snapshot",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:11:00+08:00",
                "summary": "盘口快照",
                "symbols": ["600000.SH"],
            }

            result = run_ai_main_selection_command(
                {
                    "action": "schedule_continuous_execution_proposals",
                    "trade_date": private_date,
                    "generated_at": private_date,
                    "phase_payload": phase_payload,
                    "event_payload": event_payload,
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(result["trade_date"], "2026-04-30")
            self.assertEqual(result["generated_at"], "2026-04-30T10:11:00+08:00")
            serialized = json.dumps(result, ensure_ascii=False)
            self.assertNotIn(private_date, serialized)
            self.assertNotIn("/tmp/wyckoff-private", serialized)

            missing_path = Path(tmp) / "private" / "phase_payload.json"
            with self.assertRaisesRegex(ValueError, "输入文件不存在或不可读取") as file_ctx:
                run_ai_main_selection_command(
                    {
                        "action": "schedule_continuous_execution_proposals",
                        "phase_payload_file": str(missing_path),
                        "event_payload": event_payload,
                    },
                    runtime_root=runtime_root,
                )
            self.assertNotIn(str(missing_path), str(file_ctx.exception))

    def test_list_agents_can_use_injected_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            registry = _DummyRegistry([_DummyAgent()])

            result = run_ai_main_selection_command(
                {"action": "list_agents", "include_shadow": False},
                runtime_root=runtime_root,
                registry=registry,
            )

            self.assertEqual(result["interface_version"], "selection-agents-registry/v1")
            self.assertEqual(result["action"], "list_agents")
            self.assertEqual(result["agents"], [registry.list_agents()[0].describe()])
            self.assertIn("Dummy 主策 (dummy)", result["prompt_context"])

    def test_get_trade_plan_prefers_requested_phase_and_filters_watchlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            store = AgentRuntimeStore(runtime_root)
            agent = _DummyAgent()
            orchestrator = SimpleNamespace(registry=_DummyRegistry([agent]), store=store)
            store.save_public_summary(
                "2026-04-30",
                "review",
                {
                    "interface_version": "selection-agents/v1",
                    "phase": "review",
                    "trade_date": "2026-04-30",
                    "results": [
                        {
                            "agent_id": "dummy",
                            "agent_name": "Dummy 主策",
                            "status": "ok",
                            "public_summary": "复看可以买",
                            "metadata": {"intel_posture": "aggressive"},
                            "candidates": [
                                {
                                    "symbol": "600000.SH",
                                    "name": "浦发银行",
                                    "entry_plan": "watchlist",
                                },
                                {
                                    "symbol": "600001.SH",
                                    "name": "邯郸钢铁",
                                    "entry_plan": "buy_now",
                                },
                                {
                                    "symbol": "600002.SH",
                                    "name": "齐鲁石化",
                                    "entry_plan": "buy_at_open",
                                },
                            ],
                        }
                    ],
                },
            )

            result = run_ai_main_selection_command(
                {
                    "action": "get_trade_plan",
                    "trade_date": "2026-04-30",
                    "phase_priority": ["ten_am_review", "selection"],
                },
                runtime_root=runtime_root,
                orchestrator=orchestrator,
            )

            self.assertEqual(result["interface_version"], "selection-agents/v1")
            self.assertEqual(result["phase_priority"], ["review", "selection"])
            self.assertEqual(len(result["results"]), 1)
            plan = result["results"][0]
            self.assertEqual(plan["active_phase"], "review")
            self.assertEqual(plan["buy_direction"], "buy_now")
            self.assertEqual(plan["intel_posture"], "aggressive")
            self.assertEqual(
                [item["symbol"] for item in plan["actionable_candidates"]],
                ["600001.SH", "600002.SH"],
            )
            self.assertIn("Dummy 主策 | review | buy_now", result["prompt_context"])

    def test_get_trade_plan_reports_missing_agent_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            store = AgentRuntimeStore(runtime_root)
            agent = _DummyAgent()
            orchestrator = SimpleNamespace(registry=_DummyRegistry([agent]), store=store)

            result = run_ai_main_selection_command(
                {"action": "get_trade_plan", "trade_date": "2026-04-30"},
                runtime_root=runtime_root,
                orchestrator=orchestrator,
            )

            self.assertEqual(result["results"][0]["agent_id"], "dummy")
            self.assertEqual(result["results"][0]["status"], "missing")
            self.assertEqual(result["results"][0]["buy_direction"], "error")
            self.assertEqual(result["results"][0]["actionable_candidates"], [])

    def test_public_summary_save_load_writes_dated_and_latest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")
            payload = {
                "interface_version": "selection-agents/v1",
                "phase": "selection",
                "trade_date": "2026-04-30",
                "results": [{"agent_id": "dummy", "public_summary": "中文摘要"}],
                "bridge": {"unknown_top_level_key": True},
            }

            store.save_public_summary("2026-04-30", "selection", payload)

            dated_path = store.root / "public" / "2026-04-30" / "selection.json"
            latest_path = store.root / "public" / "latest_selection.json"
            self.assertEqual(
                json.loads(dated_path.read_text(encoding="utf-8")),
                json.loads(latest_path.read_text(encoding="utf-8")),
            )
            self.assertEqual(store.load_public_summary("selection", trade_date="2026-04-30"), payload)
            self.assertEqual(store.load_public_summary("selection"), payload)

    def test_public_summary_missing_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")

            self.assertIsNone(store.load_public_summary("selection", trade_date="2026-04-30"))
            self.assertIsNone(store.load_public_summary("selection"))

    def test_run_phase_partial_agent_merges_public_summary_but_returns_only_current_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")
            registry = _DummyRegistry(
                [
                    _DummyAgent("agent_a", "A 主策", entry_plan="watchlist"),
                    _DummyAgent("agent_b", "B 主策", entry_plan="buy_now"),
                ]
            )
            store.save_public_summary(
                "2026-04-30",
                "selection",
                {
                    "interface_version": "selection-agents/v1",
                    "mode": "phase",
                    "phase": "selection",
                    "trade_date": "2026-04-30",
                    "generated_at": "2026-04-30T02:59:00+08:00",
                    "agent_count": 2,
                    "results": [
                        {"agent_id": "agent_a", "agent_name": "A 主策", "public_summary": "old a"},
                        {"agent_id": "agent_b", "agent_name": "B 主策", "public_summary": "old b"},
                    ],
                    "prompt_context": "old",
                    "unknown_top_level_key": {"keep": True},
                },
            )
            orchestrator = MainSelectionOrchestrator(registry=registry, store=store)

            result = orchestrator.run_phase(
                "selection",
                trade_date="2026-04-30",
                agent_ids=["agent_b"],
            )

            self.assertEqual([item["agent_id"] for item in result["results"]], ["agent_b"])

            persisted = store.load_public_summary("selection", trade_date="2026-04-30")
            self.assertIsNotNone(persisted)
            assert persisted is not None
            self.assertEqual([item["agent_id"] for item in persisted["results"]], ["agent_a", "agent_b"])
            self.assertEqual(persisted["agent_count"], 2)
            self.assertEqual(persisted["updated_agent_ids"], ["agent_b"])
            self.assertEqual(persisted["unknown_top_level_key"], {"keep": True})
            self.assertEqual(persisted["results"][0]["public_summary"], "old a")
            self.assertEqual(persisted["results"][1]["public_summary"], "B 主策 selection")

    def test_run_phase_full_agent_run_does_not_add_updated_agent_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")
            registry = _DummyRegistry(
                [
                    _DummyAgent("agent_a", "A 主策", entry_plan="watchlist"),
                    _DummyAgent("agent_b", "B 主策", entry_plan="buy_now"),
                ]
            )
            orchestrator = MainSelectionOrchestrator(registry=registry, store=store)

            orchestrator.run_phase("selection", trade_date="2026-04-30")

            persisted = store.load_public_summary("selection", trade_date="2026-04-30")
            self.assertIsNotNone(persisted)
            assert persisted is not None
            self.assertEqual(persisted["agent_count"], 2)
            self.assertNotIn("updated_agent_ids", persisted)

    def test_run_phase_public_schema_golden_and_filters_private_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")
            registry = _DummyRegistry([_DummyAgent("agent_a", "A 主策")])
            orchestrator = MainSelectionOrchestrator(registry=registry, store=store)

            orchestrator.run_phase("selection", trade_date="2026-04-30")

            persisted = store.load_public_summary("selection", trade_date="2026-04-30")
            self.assertIsNotNone(persisted)
            assert persisted is not None
            self.assertEqual(
                set(persisted),
                {
                    "interface_version",
                    "mode",
                    "phase",
                    "trade_date",
                    "generated_at",
                    "agent_count",
                    "results",
                    "prompt_context",
                },
            )
            result = persisted["results"][0]
            self.assertEqual(
                set(result),
                {
                    "agent_id",
                    "agent_name",
                    "phase",
                    "trade_date",
                    "generated_at",
                    "status",
                    "public_summary",
                    "candidates",
                    "metrics",
                    "evolution",
                    "metadata",
                    "current_phase",
                    "next_phase",
                    "next_run_at",
                    "blocking_reason",
                    "data_requests",
                    "required_inputs",
                },
            )
            candidate = result["candidates"][0]
            self.assertEqual(
                set(candidate),
                {
                    "rank",
                    "symbol",
                    "code",
                    "name",
                    "score",
                    "confidence",
                    "entry_plan",
                    "suggested_position_pct",
                    "risk_level",
                    "public_summary",
                    "experimental",
                    "review_required",
                    "metadata",
                },
            )
            serialized = json.dumps(persisted, ensure_ascii=False)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("private phase notes", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("chain_analysis", serialized)
            self.assertNotIn("intel_decisions", serialized)
            self.assertNotIn("base_capability_decisions", serialized)
            self.assertEqual(result["evolution"], {"decision": "observe", "public_summary": "观察", "shadow_count": 1})
            self.assertEqual(candidate["metadata"], {"public_signal": "visible"})

    def test_run_phase_appends_runtime_events_without_changing_public_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")
            event_repo = ContractMainSelectionRuntimeEventRepository(store.root)
            registry = _DummyRegistry([_DummyAgent("agent_a", "A 主策")])
            orchestrator = MainSelectionOrchestrator(
                registry=registry,
                store=store,
                event_repo=event_repo,
                notifier=_NoopNotifier(),
            )

            result = orchestrator.run_phase("selection", trade_date="2026-04-30")

            self.assertNotIn("events", result)
            self.assertNotIn("intents", result)
            self.assertNotIn("actor", result)
            events = event_repo.load_stream("2026-04-30")
            self.assertEqual(
                [item["type"] for item in events],
                [
                    "agent_phase_result_saved",
                    "strategy_actor_observation_recorded",
                    "public_summary_saved",
                ],
            )
            self.assertEqual(events[0]["payload"]["agent_id"], "agent_a")
            self.assertEqual(events[0]["payload"]["candidate_count"], 1)
            self.assertEqual(events[1]["payload"]["agent_id"], "agent_a")
            self.assertEqual(events[1]["payload"]["metadata"]["actor_mode"], "passive")
            self.assertEqual(events[2]["payload"]["phase"], "selection")
            self.assertEqual(events[2]["payload"]["result_agent_ids"], ["agent_a"])
            intents = event_repo.load_stream("2026-04-30", "intents")
            self.assertEqual([item["type"] for item in intents], ["strategy_actor_intent_observed"])
            self.assertEqual(intents[0]["payload"]["source"], "passive_strategy_actor")
            self.assertEqual(intents[0]["payload"]["agent_id"], "agent_a")

    def test_actor_adapter_failure_does_not_change_run_phase_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(Path(tmp) / "selection_agents")
            event_repo = ContractMainSelectionRuntimeEventRepository(store.root)
            registry = _DummyRegistry([_DummyAgent("agent_a", "A 主策")])
            orchestrator = MainSelectionOrchestrator(
                registry=registry,
                store=store,
                event_repo=event_repo,
                actor_adapter=_FailingActorAdapter(),
                notifier=_NoopNotifier(),
            )

            result = orchestrator.run_phase("selection", trade_date="2026-04-30")

            self.assertEqual(result["phase"], "selection")
            self.assertEqual(result["results"][0]["agent_id"], "agent_a")
            self.assertNotIn("actor", result)
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])

    def test_runtime_event_repo_keeps_intents_and_rejections_separate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = ContractMainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")

            intent = event_repo.append_intent(
                trade_date="2026-04-30",
                intent_type="trading_intent_proposed",
                generated_at="2026-04-30T10:00:00+08:00",
                payload={"agent_id": "agent_a", "symbol": "600000.SH"},
            )
            rejection = event_repo.append_rejection(
                trade_date="2026-04-30",
                rejection_type="execution_gate_rejected",
                generated_at="2026-04-30T10:01:00+08:00",
                payload={"agent_id": "agent_a", "reason": "outside_market_hours"},
            )

            self.assertNotEqual(intent["event_id"], rejection["event_id"])
            self.assertEqual(event_repo.load_stream("2026-04-30", "events"), [])
            self.assertEqual(sorted(event_repo.load_all_streams("2026-04-30")), ["events", "intents", "rejections"])
            self.assertEqual(event_repo.list_trade_dates(), ["2026-04-30"])
            self.assertEqual(
                event_repo.load_stream("2026-04-30", "intents")[0]["payload"]["symbol"],
                "600000.SH",
            )
            self.assertEqual(
                event_repo.load_stream("2026-04-30", "rejections")[0]["payload"]["reason"],
                "outside_market_hours",
            )


if __name__ == "__main__":
    unittest.main()
