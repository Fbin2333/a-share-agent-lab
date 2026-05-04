from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_actor import (
    ANALYSIS_UPDATE_EVENT,
    CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION,
    MARKET_SNAPSHOT_EVENT,
    STRATEGY_ACTOR_INTENT_EVENT,
    STRATEGY_ACTOR_OBSERVATION_EVENT,
    TIMER_TICK_EVENT,
    AnalysisUpdateEvent,
    MarketSnapshotEvent,
    PassiveStrategyActorAdapter,
    StrategyActorEvent,
    ContinuousExecutionProposalDispatcher,
    ContinuousExecutionProposalRequest,
    ContinuousExecutionProposalScheduler,
    TimerTick,
    build_continuous_execution_phase_payload,
    build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_contracts import (
    CONTINUOUS_EXECUTION_PHASE,
    AgentCandidate,
    AgentPhaseResult,
)
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository


def _candidate(entry_plan: str = "buy_now") -> AgentCandidate:
    return AgentCandidate(
        rank=1,
        symbol="600000.SH",
        code="600000",
        name="浦发银行",
        score=88.0,
        confidence=0.8,
        entry_plan=entry_plan,
        suggested_position_pct=0.2,
        risk_level="medium",
        public_summary="公开理由",
        private_thesis="private thesis",
        metadata={
            "public_signal": "visible",
            "raw_live_snapshot": {"private": True},
            "chain_analysis": {"private": True},
            "intel_decisions": {"private": True},
        },
    )


def _phase_result(*, entry_plan: str = "buy_now") -> AgentPhaseResult:
    return AgentPhaseResult(
        agent_id="agent_a",
        agent_name="A 主策",
        phase="review",
        trade_date="2026-04-30",
        generated_at="2026-04-30T10:00:00+08:00",
        status="ok",
        public_summary="复看完成",
        candidates=[_candidate(entry_plan)],
        private_notes=["private note"],
        metadata={"intel_decisions": {"private": True}},
    )


class PassiveStrategyActorAdapterTest(unittest.TestCase):
    def test_observation_and_intent_are_public_audit_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            adapter = PassiveStrategyActorAdapter(event_repo)

            adapter.observe_phase_result(_phase_result())

            events = event_repo.load_stream("2026-04-30", "events")
            intents = event_repo.load_stream("2026-04-30", "intents")
            self.assertEqual([item["type"] for item in events], [STRATEGY_ACTOR_OBSERVATION_EVENT])
            self.assertEqual([item["type"] for item in intents], [STRATEGY_ACTOR_INTENT_EVENT])
            self.assertEqual(events[0]["payload"]["metadata"]["actor_mode"], "passive")
            self.assertEqual(intents[0]["payload"]["source"], "passive_strategy_actor")
            self.assertEqual(intents[0]["payload"]["side"], "buy")

            serialized = json.dumps({"events": events, "intents": intents}, ensure_ascii=False)
            self.assertNotIn("private thesis", serialized)
            self.assertNotIn("private note", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("chain_analysis", serialized)
            self.assertNotIn("intel_decisions", serialized)

    def test_watchlist_candidate_does_not_emit_passive_intent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            adapter = PassiveStrategyActorAdapter(event_repo)

            adapter.observe_phase_result(_phase_result(entry_plan="watchlist"))

            self.assertEqual(len(event_repo.load_stream("2026-04-30", "events")), 1)
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])

    def test_cancel_candidate_maps_to_sell_passive_intent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            adapter = PassiveStrategyActorAdapter(event_repo)

            adapter.observe_phase_result(_phase_result(entry_plan="cancel"))

            intents = event_repo.load_stream("2026-04-30", "intents")
            self.assertEqual(len(intents), 1)
            self.assertEqual(intents[0]["payload"]["side"], "sell")

    def test_timer_tick_event_only_records_passive_observation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            adapter = PassiveStrategyActorAdapter(event_repo)

            adapter.observe_event(
                agent_id="agent_a",
                agent_name="A 主策",
                event=TimerTick(
                    trade_date="2026-04-30",
                    generated_at="2026-04-30T09:30:00+08:00",
                    tick_name="market_open",
                    phase_hint="review",
                    summary="开盘触发观察",
                    event_id="<local-wyckoff-quant-path>/runtime/events/timer-private-event.json",
                    source_event_ids=("timer-1",),
                    metadata={
                        "public_note": "visible",
                        "private_thesis": "hidden",
                        "nested": {
                            "label": "kept",
                            "raw_live_snapshot": {"private": True},
                        },
                    },
                ),
            )

            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual(len(events), 1)
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            payload = events[0]["payload"]
            self.assertEqual(payload["observation_type"], TIMER_TICK_EVENT)
            self.assertEqual(payload["metadata"]["actor_mode"], "passive")
            self.assertEqual(payload["metadata"]["source_event_id"], "")
            event_payload = payload["metadata"]["event"]
            self.assertEqual(event_payload["event_type"], TIMER_TICK_EVENT)
            self.assertEqual(event_payload["event_id"], "")
            self.assertEqual(event_payload["tick_name"], "market_open")
            self.assertEqual(event_payload["phase_hint"], "review")
            self.assertEqual(event_payload["source_event_ids"], ["timer-1"])
            self.assertEqual(event_payload["metadata"]["public_note"], "visible")
            self.assertEqual(event_payload["metadata"]["nested"], {"label": "kept"})

            serialized = json.dumps(events, ensure_ascii=False)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("hidden", serialized)
            self.assertNotIn("/tmp/wyckoff-private", serialized)
            self.assertNotIn("timer-private-event", serialized)

    def test_external_event_dtos_preserve_public_refs(self) -> None:
        analysis = AnalysisUpdateEvent(
            trade_date="2026-04-30",
            generated_at="2026-04-30T10:10:00+08:00",
            summary="七层分析更新",
            symbols=("600000.SH", "000001.SZ"),
            analysis_refs=(
                "runtime/read_models/2026-04-30/activity.json",
                "<local-wyckoff-quant-path>/runtime/read_models/latest_strategy_activity.json",
            ),
            analysis_kind="seven_layer",
            phase_hint="review",
            event_id="<local-wyckoff-quant-path>/runtime/read_models/private-event.json",
            source_event_ids=("analysis-1", "/tmp/wyckoff-private/private-event-id.json"),
            metadata={
                "confidence_band": "high",
                "public_ref": "runtime/read_models/2026-04-30/activity.json",
                "absolute_ref": "<local-wyckoff-quant-path>/runtime/read_models/latest_strategy_activity.json",
                "leaky_ref": "runtime/selection_agents/agents/agent_a/2026-04-30/review.json",
                "payload": {"private": True},
                "intel_decisions": [{"private": True}],
            },
        )
        snapshot = MarketSnapshotEvent(
            trade_date="2026-04-30",
            generated_at="2026-04-30T11:00:00+08:00",
            summary="盘中快照",
            symbols=("600000.SH",),
            snapshot_ref="<local-wyckoff-quant-path>/runtime/market/2026-04-30/1100.json",
            breadth_ref="runtime/market/2026-04-30/breadth.json",
            metadata={"market_state": "mixed", "raw_market_snapshot": {"private": True}},
        )
        legacy_factory_event = StrategyActorEvent.analysis_update(
            trade_date="2026-04-30",
            generated_at="2026-04-30T10:20:00+08:00",
            summary="兼容工厂",
            symbols=("600519.SH",),
            analysis_refs=("runtime/ref.json",),
            analysis_kind="market_regime",
            metadata={"public_signal": "visible", "chain_analysis": {"private": True}},
        )

        analysis_payload = analysis.to_event_payload()
        snapshot_payload = snapshot.to_event_payload()
        factory_payload = legacy_factory_event.to_event_payload()

        self.assertEqual(analysis_payload["event_type"], ANALYSIS_UPDATE_EVENT)
        self.assertEqual(analysis_payload["event_id"], "")
        self.assertEqual(analysis_payload["symbols"], ["600000.SH", "000001.SZ"])
        self.assertEqual(analysis_payload["analysis_refs"], ["runtime/read_models/2026-04-30/activity.json"])
        self.assertEqual(analysis_payload["analysis_kind"], "seven_layer")
        self.assertEqual(
            analysis_payload["metadata"],
            {
                "confidence_band": "high",
                "public_ref": "runtime/read_models/2026-04-30/activity.json",
                "absolute_ref": "",
                "leaky_ref": "",
            },
        )
        self.assertEqual(snapshot_payload["event_type"], MARKET_SNAPSHOT_EVENT)
        self.assertEqual(snapshot_payload["snapshot_ref"], "")
        self.assertEqual(snapshot_payload["breadth_ref"], "runtime/market/2026-04-30/breadth.json")
        self.assertEqual(snapshot_payload["metadata"], {"market_state": "mixed"})
        self.assertEqual(factory_payload["event_type"], ANALYSIS_UPDATE_EVENT)
        self.assertEqual(factory_payload["metadata"], {"public_signal": "visible"})

        serialized = json.dumps(
            {"analysis": analysis_payload, "snapshot": snapshot_payload, "factory": factory_payload},
            ensure_ascii=False,
        )
        self.assertNotIn("payload", serialized)
        self.assertNotIn("intel_decisions", serialized)
        self.assertNotIn("raw_market_snapshot", serialized)
        self.assertNotIn("chain_analysis", serialized)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private-event.json", serialized)

    def test_continuous_execution_phase_payload_is_public(self) -> None:
        payload = build_continuous_execution_phase_payload(
            trade_date="2026-04-30",
            generated_at="2026-04-30T10:15:00+08:00",
            agent_id="agent_a",
            agent_name="A 主策",
            public_summary="盘中连续执行候选",
            source_event=AnalysisUpdateEvent(
                trade_date="2026-04-30",
                generated_at="2026-04-30T10:10:00+08:00",
                summary="七层分析更新",
                symbols=("600000.SH",),
                metadata={"public_note": "visible", "private_thesis": "hidden"},
            ),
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
                    private_thesis="private candidate thesis",
                    metadata={
                        "public_signal": "visible",
                        "raw_live_snapshot": {"private": True},
                    },
                )
            ],
        )

        self.assertEqual(payload["interface_version"], CONTINUOUS_EXECUTION_INTERFACE_VERSION)
        self.assertEqual(payload["phase"], CONTINUOUS_EXECUTION_PHASE)
        self.assertEqual(payload["mode"], CONTINUOUS_EXECUTION_PHASE)
        self.assertEqual(payload["results"][0]["agent_id"], "agent_a")
        self.assertEqual(payload["results"][0]["candidates"][0]["entry_plan"], "buy_now")
        self.assertEqual(
            payload["results"][0]["metadata"]["source_event"]["event_type"],
            ANALYSIS_UPDATE_EVENT,
        )
        self.assertIn("continuous_execution 候选: 600000.SH", payload["prompt_context"])

        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("private candidate thesis", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("hidden", serialized)

    def test_continuous_execution_preview_records_proposal_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            adapter = PassiveStrategyActorAdapter(event_repo)
            private_source = "runtime/selection_agents/agents/agent_a/2026-04-30/review.json"

            record = adapter.preview_continuous_execution(
                agent_id="agent_a",
                agent_name="A 主策",
                event=AnalysisUpdateEvent(
                    trade_date="2026-04-30",
                    generated_at="2026-04-30T10:10:00+08:00",
                    summary="盘中更新",
                    symbols=("600000.SH",),
                    source=private_source,
                    metadata={
                        "public_note": "visible",
                        "private_thesis": "hidden event thesis",
                    },
                ),
                candidates=[_candidate()],
                public_summary="盘中连续执行预览",
                request_source=private_source,
            )

            self.assertIsNotNone(record)
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual([item["type"] for item in events], [CONTINUOUS_EXECUTION_PROPOSAL_EVENT])
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            payload = events[0]["payload"]
            self.assertEqual(
                payload["proposal_interface_version"],
                CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION,
            )
            self.assertEqual(payload["phase"], CONTINUOUS_EXECUTION_PHASE)
            self.assertEqual(payload["status"], "preview")
            self.assertEqual(payload["candidate_count"], 1)
            self.assertEqual(payload["actionable_candidate_count"], 1)
            self.assertEqual(payload["source"], "continuous_execution_preview")
            self.assertEqual(payload["request_source"], "explicit")
            phase_payload = payload["phase_payload"]
            self.assertEqual(phase_payload["phase"], CONTINUOUS_EXECUTION_PHASE)
            self.assertEqual(phase_payload["results"][0]["status"], "preview")
            self.assertEqual(phase_payload["results"][0]["candidates"][0]["entry_plan"], "buy_now")
            self.assertEqual(
                phase_payload["results"][0]["metadata"]["source_event"]["event_type"],
                ANALYSIS_UPDATE_EVENT,
            )
            self.assertIn("continuous_execution 候选: 600000.SH", phase_payload["prompt_context"])

            serialized = json.dumps(events, ensure_ascii=False)
            self.assertNotIn("private thesis", serialized)
            self.assertNotIn("hidden event thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("chain_analysis", serialized)
            self.assertNotIn("intel_decisions", serialized)
            self.assertNotIn(private_source, serialized)
            self.assertNotIn("selection_agents/agents", serialized)
            self.assertNotIn("review.json", serialized)

    def test_continuous_execution_dispatcher_records_event_proposals_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            dispatcher = ContinuousExecutionProposalDispatcher(PassiveStrategyActorAdapter(event_repo))

            payload = dispatcher.dispatch_event(
                event=MarketSnapshotEvent(
                    trade_date="2026-04-30",
                    generated_at="2026-04-30T11:00:00+08:00",
                    summary="盘口快照",
                    event_id="<local-wyckoff-quant-path>/runtime/events/private-market-event.json",
                    symbols=("600000.SH",),
                    metadata={
                        "market_state": "mixed",
                        "raw_market_snapshot": {"private": True},
                    },
                ),
                proposals=[
                    ContinuousExecutionProposalRequest.from_phase_result(_phase_result()),
                    {
                        "agent_name": "缺少 ID",
                        "candidates": [_candidate()],
                    },
                    {
                        "agent_id": "agent_b",
                        "agent_name": "B 主策",
                        "candidates": {"bad": True},
                    },
                ],
            )

            self.assertEqual(payload["interface_version"], CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION)
            self.assertEqual(payload["mode"], "observation_only")
            self.assertEqual(payload["proposal_count"], 1)
            self.assertEqual(payload["skipped_count"], 2)
            self.assertNotIn("source_event", payload)
            self.assertEqual(payload["records"][0]["request_source"], "phase_result")
            self.assertEqual(payload["records"][0]["candidate_count"], 1)
            serialized_payload = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn('"phase_payload"', serialized_payload)
            self.assertNotIn("event_id", serialized_payload)
            self.assertEqual(
                [item["reason_code"] for item in payload["skipped"]],
                ["missing_agent_id", "invalid_candidates"],
            )
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual([item["type"] for item in events], [CONTINUOUS_EXECUTION_PROPOSAL_EVENT])
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            event_payload = events[0]["payload"]
            self.assertEqual(event_payload["source"], "continuous_execution_preview")
            self.assertEqual(event_payload["request_source"], "phase_result")
            self.assertEqual(
                event_payload["phase_payload"]["results"][0]["metadata"]["source_event"]["event_type"],
                MARKET_SNAPSHOT_EVENT,
            )

            serialized = json.dumps({"dispatch": payload, "events": events}, ensure_ascii=False)
            self.assertNotIn("raw_market_snapshot", serialized)
            self.assertNotIn("private note", serialized)
            self.assertNotIn("private thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("/tmp/wyckoff-private", serialized)
            self.assertNotIn("private-market-event", serialized)

    def test_builds_proposal_requests_from_public_phase_payload(self) -> None:
        phase_payload = {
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
                                "private_note": "hidden metadata note",
                                "raw_snapshot": {"private": True},
                                "public_bundle": {
                                    "label": "kept",
                                    "private_notes": ["hidden nested"],
                                },
                                "raw_live_snapshot": {"private": True},
                            },
                        }
                    ],
                },
                {
                    "agent_name": "缺少 ID",
                    "candidates": [_candidate().to_public_dict()],
                },
                {
                    "agent_id": "agent_b",
                    "agent_name": "B 主策",
                    "candidates": {"bad": True},
                },
            ],
        }

        requests = build_continuous_execution_proposal_requests_from_phase_payload(
            phase_payload,
            source="public_phase_payload",
        )

        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].source, "public_phase_payload")
        payload = requests[0].to_dispatch_payload()
        self.assertEqual(payload["agent_id"], "agent_a")
        self.assertEqual(payload["candidate_count"], 1)
        self.assertEqual(payload["candidates"][0]["symbol"], "600000.SH")
        self.assertEqual(
            payload["candidates"][0]["metadata"],
            {"public_signal": "visible", "public_bundle": {"label": "kept"}},
        )
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("hidden candidate thesis", serialized)
        self.assertNotIn("hidden metadata note", serialized)
        self.assertNotIn("hidden nested", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("private_note", serialized)
        self.assertNotIn("private_notes", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)

    def test_scheduler_dispatches_phase_and_execution_bridge_payloads_only_to_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            scheduler = ContinuousExecutionProposalScheduler(event_repo=event_repo)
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
                                    "raw_snapshot": {"private": True},
                                },
                            }
                        ],
                    }
                ],
            }
            execution_bridge_phase_result = {
                "interface_version": "execution-bridge-phase-result/v0",
                "phase": "review",
                "trade_date": "2026-04-30",
                "results": [
                    {
                        "agent_id": "agent_b",
                        "agent_name": "B 主策",
                        "status": "ok",
                        "public_summary": "七层候选",
                        "candidates": [
                            {
                                "rank": 1,
                                "symbol": "000001.SZ",
                                "code": "000001",
                                "name": "平安银行",
                                "score": 81,
                                "confidence": 0.7,
                                "entry_plan": "buy_now",
                                "suggested_position_pct": 0.1,
                                "risk_level": "medium",
                                "public_summary": "七层可买",
                                "private_notes": ["hidden bridge note"],
                                "metadata": {
                                    "execution_bridge_v0": True,
                                    "private_payload": {"hidden": True},
                                },
                            }
                        ],
                    }
                ],
            }

            result = scheduler.schedule(
                trade_date="2026-04-30",
                actor_events={
                    "event_type": "analysis_update",
                    "trade_date": "2026-04-30",
                    "generated_at": "2026-04-30T10:11:00+08:00",
                    "event_id": "<local-wyckoff-quant-path>/runtime/events/private-scheduler-event.json",
                    "summary": "七层分析更新",
                    "symbols": ["600000.SH", "000001.SZ"],
                    "analysis_refs": [
                        "runtime/read_models/2026-04-30/activity.json",
                        "runtime/selection_agents/agents/agent_a/2026-04-30/review.json",
                    ],
                    "metadata": {
                        "public_note": "visible",
                        "private_thesis": "hidden event thesis",
                    },
                },
                phase_payloads=phase_payload,
                execution_bridge_phase_results=execution_bridge_phase_result,
            )

            self.assertEqual(
                result["interface_version"],
                CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION,
            )
            self.assertEqual(result["mode"], "observation_only")
            self.assertEqual(result["event_count"], 1)
            self.assertEqual(result["request_count"], 2)
            self.assertEqual(result["dispatch_count"], 1)
            self.assertEqual(result["proposal_count"], 2)
            self.assertEqual(result["skipped_count"], 0)
            self.assertNotIn("dispatches", result)
            serialized_result = json.dumps(result, ensure_ascii=False)
            self.assertNotIn('"phase_payload"', serialized_result)
            self.assertNotIn("event_id", serialized_result)
            self.assertEqual(
                [record["request_source"] for record in result["records"]],
                [
                    "scheduler_phase_payload",
                    "scheduler_execution_bridge_phase_result",
                ],
            )

            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual(
                [item["type"] for item in events],
                [CONTINUOUS_EXECUTION_PROPOSAL_EVENT, CONTINUOUS_EXECUTION_PROPOSAL_EVENT],
            )
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            self.assertFalse((Path(tmp) / "paper_trading").exists())

            serialized = json.dumps({"result": result, "events": events}, ensure_ascii=False)
            self.assertNotIn("hidden candidate thesis", serialized)
            self.assertNotIn("hidden bridge note", serialized)
            self.assertNotIn("hidden event thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("private_payload", serialized)
            self.assertNotIn("raw_snapshot", serialized)
            self.assertNotIn("selection_agents/agents", serialized)
            self.assertNotIn("/tmp/wyckoff-private", serialized)
            self.assertNotIn("private-scheduler-event", serialized)

    def test_scheduler_sanitizes_private_source_labels_for_direct_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            scheduler = ContinuousExecutionProposalScheduler(event_repo=event_repo)
            private_source = "runtime/selection_agents/agents/agent_a/2026-04-30/review.json"
            phase_payload = {
                "trade_date": "2026-04-30",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "agent_name": "A 主策",
                        "status": "ok",
                        "public_summary": "公开候选",
                        "candidates": [_candidate().to_public_dict()],
                    },
                    {
                        "agent_id": "agent_empty",
                        "agent_name": "空候选",
                        "candidates": [],
                    },
                ],
            }

            result = scheduler.schedule(
                trade_date="2026-04-30",
                actor_events={
                    "event_type": "analysis_update",
                    "trade_date": "2026-04-30",
                    "generated_at": "2026-04-30T10:11:00+08:00",
                    "event_id": "<local-wyckoff-quant-path>/runtime/events/private-direct-event.json",
                    "summary": "scheduler direct call",
                    "symbols": ["600000.SH"],
                    "source": private_source,
                },
                phase_payloads=phase_payload,
                phase_payload_source=private_source,
            )

            self.assertEqual(result["proposal_count"], 1)
            self.assertEqual(result["records"][0]["request_source"], "scheduler_phase_payload")
            self.assertEqual(result["skipped"][0]["source"], "scheduler_phase_payload")
            self.assertNotIn("dispatches", result)
            self.assertNotIn("event_id", json.dumps(result, ensure_ascii=False))
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual(events[0]["payload"]["request_source"], "scheduler_phase_payload")
            serialized = json.dumps({"result": result, "events": events}, ensure_ascii=False)
            self.assertNotIn(private_source, serialized)
            self.assertNotIn("selection_agents/agents", serialized)
            self.assertNotIn("review.json", serialized)
            self.assertNotIn("/tmp/wyckoff-private", serialized)
            self.assertNotIn("private-direct-event", serialized)

    def test_scheduler_skips_bad_stale_and_empty_inputs_without_aborting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            event_repo = MainSelectionRuntimeEventRepository(Path(tmp) / "selection_agents")
            scheduler = ContinuousExecutionProposalScheduler(event_repo=event_repo)
            valid_payload = {
                "trade_date": "2026-04-30",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "agent_name": "A 主策",
                        "status": "ok",
                        "public_summary": "公开候选",
                        "candidates": [_candidate().to_public_dict()],
                    }
                ],
            }
            bad_candidate_payload = {
                "trade_date": "2026-04-30",
                "results": [
                    {
                        "agent_id": "agent_bad_item",
                        "agent_name": "坏条目",
                        "candidates": ["not a candidate mapping"],
                    }
                ],
            }

            result = scheduler.schedule(
                trade_date="2026-04-30",
                actor_events=[
                    {
                        "event_type": "market_snapshot",
                        "trade_date": "2026-04-30",
                        "generated_at": "2026-04-30T11:00:00+08:00",
                        "summary": "盘口快照",
                        "symbols": ["600000.SH"],
                        "metadata": {"raw_market_snapshot": {"hidden": True}},
                    },
                    {
                        "event_type": "analysis_update",
                        "trade_date": "2026-04-29",
                        "generated_at": "2026-04-29T10:11:00+08:00",
                    },
                    {"summary": "missing event type"},
                ],
                phase_payloads=[
                    None,
                    {"trade_date": "2026-04-29", "results": valid_payload["results"]},
                    {"trade_date": "2026-04-30", "results": "bad"},
                    {"trade_date": "2026-04-30", "results": []},
                    {
                        "trade_date": "2026-04-30",
                        "results": [{"agent_id": "agent_empty", "candidates": []}],
                    },
                    valid_payload,
                    bad_candidate_payload,
                ],
            )

            self.assertEqual(result["proposal_count"], 1)
            self.assertEqual(result["request_count"], 2)
            reason_codes = [item["reason_code"] for item in result["skipped"]]
            self.assertIn("missing_payload", reason_codes)
            self.assertIn("stale_payload_trade_date", reason_codes)
            self.assertIn("malformed_results", reason_codes)
            self.assertIn("empty_results", reason_codes)
            self.assertIn("empty_candidates", reason_codes)
            self.assertIn("invalid_proposal", reason_codes)
            self.assertIn("stale_event_trade_date", reason_codes)
            self.assertIn("missing_event_type", reason_codes)

            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual([item["type"] for item in events], [CONTINUOUS_EXECUTION_PROPOSAL_EVENT])
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])

            serialized = json.dumps({"result": result, "events": events}, ensure_ascii=False)
            self.assertNotIn("raw_market_snapshot", serialized)
            self.assertNotIn("private thesis", serialized)
            self.assertNotIn("private_thesis", serialized)


if __name__ == "__main__":
    unittest.main()
