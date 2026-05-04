from __future__ import annotations

import json
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.agents.main_selection_actor import (
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    AnalysisUpdateEvent,
    ContinuousExecutionProposalDispatcher,
    PassiveStrategyActorAdapter,
    build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_read_model import (
    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
    LATEST_STRATEGY_ACTIVITY_FILE,
    READ_MODEL_INTERFACE_VERSION,
    STRATEGY_ACTIVITY_FILE,
    MainSelectionStrategyActivityReadModel,
)
from wyckoff_quant.interfaces.ai_main_selection import run_ai_main_selection_command
from wyckoff_quant.interfaces.ai_main_selection_activity import (
    ACTIVITY_COMMAND_INTERFACE_VERSION,
    build_latest_strategy_activity,
    format_latest_strategy_activity_prompt,
    get_latest_strategy_activity,
    run_ai_main_selection_activity_command,
)


class MainSelectionStrategyActivityReadModelTest(unittest.TestCase):
    def test_builds_activity_from_public_streams_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            private_path = root / "agents" / "agent_a" / "2026-04-30" / "selection.json"
            private_path.parent.mkdir(parents=True, exist_ok=True)
            private_path.write_text(
                json.dumps({"private_notes": ["SHOULD_NOT_APPEAR"]}),
                encoding="utf-8",
            )
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type="strategy_actor_observation_recorded",
                generated_at="2026-04-30T09:30:00+08:00",
                payload={
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "phase": "selection",
                    "status": "ok",
                    "summary": "公开观察",
                    "candidate_count": 1,
                },
            )
            event_repo.append_intent(
                trade_date="2026-04-30",
                intent_type="strategy_actor_intent_observed",
                generated_at="2026-04-30T09:31:00+08:00",
                payload={
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "phase": "selection",
                    "symbol": "600000.SH",
                    "side": "buy",
                    "entry_plan": "buy_at_open",
                    "source": "passive_strategy_actor",
                },
            )
            event_repo.append_rejection(
                trade_date="2026-04-30",
                rejection_type="trading_intent_rejected",
                generated_at="2026-04-30T09:32:00+08:00",
                payload={
                    "agent_id": "agent_a",
                    "phase": "review",
                    "reason_code": "phase_window_skip",
                    "reason": "outside window",
                    "intent": {
                        "agent_id": "agent_a",
                        "symbol": "600000.SH",
                        "side": "buy",
                    },
                },
            )
            read_model = MainSelectionStrategyActivityReadModel(event_repo)

            payload = read_model.build_latest_activity("2026-04-30")

            self.assertEqual(payload["interface_version"], READ_MODEL_INTERFACE_VERSION)
            self.assertEqual(payload["trade_date"], "2026-04-30")
            self.assertEqual(payload["stream_counts"], {"events": 1, "intents": 1, "rejections": 1})
            self.assertEqual(payload["activity_count"], 3)
            self.assertEqual(payload["agents"][0]["agent_id"], "agent_a")
            self.assertEqual(payload["by_agent"]["agent_a"]["agent_id"], "agent_a")
            self.assertEqual(payload["agents"][0]["intent_count"], 1)
            self.assertEqual(payload["agents"][0]["rejection_count"], 1)
            self.assertEqual(payload["activity"][-1]["reason_code"], "phase_window_skip")
            self.assertEqual(payload["activity"][-1]["symbol"], "600000.SH")
            self.assertIs(payload["items"], payload["activity"])
            self.assertIn("主策活动流 2026-04-30", payload["prompt_context"])
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("SHOULD_NOT_APPEAR", serialized)
            self.assertNotIn("private_notes", serialized)
            self.assertNotIn('"candidate":', serialized)

    def test_save_latest_activity_writes_dated_and_latest_read_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type="public_summary_saved",
                generated_at="2026-04-30T20:00:00+08:00",
                payload={"phase": "reflection", "result_agent_ids": ["agent_a"]},
            )
            read_model = MainSelectionStrategyActivityReadModel(event_repo)

            saved = read_model.save_latest_activity("2026-04-30")

            self.assertEqual(saved["activity_count"], 1)
            dated_path = root / "read_models" / "2026-04-30" / STRATEGY_ACTIVITY_FILE
            latest_path = root / "read_models" / LATEST_STRATEGY_ACTIVITY_FILE
            self.assertTrue(dated_path.exists())
            self.assertTrue(latest_path.exists())
            self.assertEqual(read_model.load_latest_activity(), saved)

    def test_latest_trade_date_uses_event_directories_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-29",
                event_type="public_summary_saved",
                generated_at="2026-04-29T20:00:00+08:00",
                payload={"phase": "reflection"},
            )
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type="public_summary_saved",
                generated_at="2026-04-30T20:00:00+08:00",
                payload={"phase": "reflection"},
            )
            private_path = root / "agents" / "2099-01-01" / "selection.json"
            private_path.parent.mkdir(parents=True, exist_ok=True)
            private_path.write_text("{}", encoding="utf-8")

            payload = MainSelectionStrategyActivityReadModel(event_repo).build_latest_activity()

            self.assertEqual(event_repo.list_trade_dates(), ["2026-04-29", "2026-04-30"])
            self.assertEqual(payload["trade_date"], "2026-04-30")
            self.assertEqual(payload["activity_count"], 1)

    def test_interface_build_save_and_format_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type="public_summary_saved",
                generated_at="2026-04-30T20:00:00+08:00",
                payload={"phase": "reflection"},
            )

            payload = build_latest_strategy_activity(runtime_root=root, save=True)

            self.assertEqual(payload["trade_date"], "2026-04-30")
            self.assertEqual(get_latest_strategy_activity(runtime_root=root), payload)
            self.assertIn("活动数: 1", format_latest_strategy_activity_prompt(payload))

    def test_activity_command_builds_and_reads_latest_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type="public_summary_saved",
                generated_at="2026-04-30T20:00:00+08:00",
                payload={"phase": "reflection"},
            )

            built = run_ai_main_selection_activity_command(
                {
                    "action": "build_latest_activity",
                    "trade_date": "2026-04-30",
                    "save": True,
                },
                runtime_root=root,
            )
            cached = run_ai_main_selection_activity_command(
                {"action": "get_latest_activity"},
                runtime_root=root,
            )

            self.assertEqual(built["interface_version"], ACTIVITY_COMMAND_INTERFACE_VERSION)
            self.assertEqual(built["action"], "build_latest_activity")
            self.assertEqual(built["latest_strategy_activity"]["activity_count"], 1)
            self.assertEqual(cached["latest_strategy_activity"], built["latest_strategy_activity"])
            self.assertIn("主策活动流 2026-04-30", cached["prompt_context"])

    def test_external_actor_event_projects_public_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            PassiveStrategyActorAdapter(event_repo).observe_event(
                agent_id="agent_a",
                agent_name="A 主策",
                event=AnalysisUpdateEvent(
                    trade_date="2026-04-30",
                    generated_at="2026-04-30T10:10:00+08:00",
                    summary="七层分析更新",
                    symbols=("600000.SH",),
                    analysis_refs=("runtime/read_models/2026-04-30/activity.json",),
                    metadata={
                        "public_note": "visible",
                        "private_thesis": "hidden",
                        "raw_live_snapshot": {"private": True},
                    },
                ),
            )

            payload = MainSelectionStrategyActivityReadModel(event_repo).build_latest_activity("2026-04-30")

            self.assertEqual(payload["stream_counts"], {"events": 1, "intents": 0, "rejections": 0})
            self.assertEqual(payload["agents"][0]["intent_count"], 0)
            self.assertEqual(payload["agents"][0]["rejection_count"], 0)
            activity = payload["activity"][0]
            self.assertEqual(activity["observation_type"], "analysis_update")
            self.assertEqual(activity["symbol"], "600000.SH")
            self.assertEqual(activity["source"], "strategy_actor_event")
            self.assertIn("analysis_update 600000.SH", payload["prompt_context"])
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("hidden", serialized)

    def test_continuous_execution_proposal_projects_public_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            PassiveStrategyActorAdapter(event_repo).preview_continuous_execution(
                agent_id="agent_a",
                agent_name="A 主策",
                event=AnalysisUpdateEvent(
                    trade_date="2026-04-30",
                    generated_at="2026-04-30T10:10:00+08:00",
                    summary="七层分析更新",
                    symbols=("600000.SH",),
                    metadata={"private_thesis": "hidden"},
                ),
                candidates=[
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
                            "raw_live_snapshot": {"private": True},
                        },
                    }
                ],
                public_summary="盘中连续执行预览",
            )

            payload = MainSelectionStrategyActivityReadModel(event_repo).build_latest_activity("2026-04-30")

            self.assertEqual(payload["stream_counts"], {"events": 1, "intents": 0, "rejections": 0})
            activity = payload["activity"][0]
            self.assertEqual(activity["type"], CONTINUOUS_EXECUTION_PROPOSAL_EVENT)
            self.assertEqual(activity["observation_type"], CONTINUOUS_EXECUTION_PROPOSAL_EVENT)
            self.assertEqual(activity["phase"], "continuous_execution")
            self.assertEqual(activity["status"], "preview")
            self.assertEqual(activity["symbol"], "600000.SH")
            self.assertEqual(activity["source"], "continuous_execution_preview")
            self.assertEqual(activity["request_source"], "explicit")
            self.assertEqual(activity["candidate_count"], 1)
            self.assertEqual(activity["actionable_candidate_count"], 1)
            self.assertEqual(activity["proposal_candidate_count"], 1)
            self.assertEqual(activity["proposal_actionable_candidate_count"], 1)
            self.assertEqual(
                activity["proposal_candidate_summary"],
                [
                    {
                        "rank": 1,
                        "symbol": "600000.SH",
                        "code": "600000",
                        "name": "浦发银行",
                        "score": 88.0,
                        "confidence": 0.8,
                        "entry_plan": "buy_now",
                        "suggested_position_pct": 0.2,
                        "risk_level": "medium",
                        "public_summary": "可买",
                        "experimental": False,
                        "review_required": False,
                    }
                ],
            )
            self.assertIn("continuous_execution_proposal_recorded 600000.SH", payload["prompt_context"])
            self.assertIn("source=explicit candidates=1 actionable=1", payload["prompt_context"])
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("hidden candidate thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn("hidden", serialized)

    def test_proposal_activity_whitelists_embedded_phase_payload_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type=CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                generated_at="2026-04-30T10:20:00+08:00",
                payload={
                    "observation_type": CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "phase": "continuous_execution",
                    "status": "preview",
                    "summary": "公开 proposal",
                    "source": "continuous_execution_preview",
                    "request_source": "public_phase_payload",
                    "phase_payload": {
                        "results": [
                            {
                                "agent_id": "agent_a",
                                "private_notes": ["hidden phase note"],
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
                                        "private_thesis": "hidden thesis",
                                        "raw_snapshot": {"hidden": True},
                                        "metadata": {
                                            "public_signal": "visible",
                                            "raw_live_snapshot": {"hidden": True},
                                        },
                                    }
                                ],
                            }
                        ]
                    },
                },
            )

            payload = MainSelectionStrategyActivityReadModel(event_repo).build_latest_activity("2026-04-30")

            activity = payload["activity"][0]
            self.assertEqual(activity["request_source"], "public_phase_payload")
            self.assertEqual(activity["proposal_candidate_count"], 1)
            self.assertEqual(activity["proposal_actionable_candidate_count"], 1)
            self.assertEqual(
                activity["proposal_candidate_summary"],
                [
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
            )
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("hidden phase note", serialized)
            self.assertNotIn("hidden thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("raw_snapshot", serialized)
            self.assertNotIn("raw_live_snapshot", serialized)
            self.assertNotIn('"metadata"', serialized)

    def test_end_to_end_proposal_audit_smoke_from_public_phase_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            root = tmp_path / "selection_agents"
            private_path = root / "agents" / "agent_a" / "2026-04-30" / "review.json"
            private_path.parent.mkdir(parents=True, exist_ok=True)
            private_path.write_text(
                json.dumps({"private_notes": ["PRIVATE_RUNTIME_SHOULD_NOT_APPEAR"]}),
                encoding="utf-8",
            )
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
                        "private_notes": ["hidden phase note"],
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
                                "raw_snapshot": {"hidden": True},
                                "metadata": {
                                    "public_signal": "visible",
                                    "raw_live_snapshot": {"hidden": True},
                                    "chain_analysis": {"hidden": True},
                                },
                            }
                        ],
                    }
                ],
            }
            actor_event = AnalysisUpdateEvent(
                trade_date="2026-04-30",
                generated_at="2026-04-30T10:11:00+08:00",
                summary="七层分析更新",
                symbols=("600000.SH",),
                analysis_refs=("runtime/master_strategy_auto/latest.json",),
                metadata={
                    "public_note": "visible",
                    "private_event_metadata": "hidden event metadata",
                    "raw_market_snapshot": {"hidden": True},
                },
            )
            event_repo = MainSelectionRuntimeEventRepository(root)
            requests = build_continuous_execution_proposal_requests_from_phase_payload(
                phase_payload,
                source="public_phase_payload",
            )

            dispatch = ContinuousExecutionProposalDispatcher(
                PassiveStrategyActorAdapter(event_repo)
            ).dispatch_event(event=actor_event, proposals=requests)
            latest_activity = MainSelectionStrategyActivityReadModel(event_repo).build_latest_activity(
                "2026-04-30"
            )

            self.assertEqual(len(requests), 1)
            self.assertEqual(dispatch["proposal_count"], 1)
            self.assertEqual(dispatch["skipped_count"], 0)
            events = event_repo.load_stream("2026-04-30", "events")
            self.assertEqual([item["type"] for item in events], [CONTINUOUS_EXECUTION_PROPOSAL_EVENT])
            self.assertEqual(event_repo.load_stream("2026-04-30", "intents"), [])
            self.assertEqual(event_repo.load_stream("2026-04-30", "rejections"), [])
            self.assertFalse((tmp_path / "paper_trading").exists())
            self.assertFalse((root / "paper_trading").exists())

            activity = latest_activity["activity"][0]
            self.assertEqual(activity["type"], CONTINUOUS_EXECUTION_PROPOSAL_EVENT)
            self.assertEqual(activity["symbol"], "600000.SH")
            self.assertEqual(activity["phase"], "continuous_execution")
            self.assertEqual(activity["status"], "ok")
            self.assertEqual(activity["request_source"], "public_phase_payload")
            self.assertEqual(activity["proposal_candidate_count"], 1)
            self.assertEqual(activity["proposal_actionable_candidate_count"], 1)
            self.assertEqual(activity["proposal_candidate_summary"][0]["symbol"], "600000.SH")
            self.assertEqual(activity["proposal_candidate_summary"][0]["entry_plan"], "buy_now")
            self.assertIn(
                "source=public_phase_payload candidates=1 actionable=1",
                latest_activity["prompt_context"],
            )

            serialized_events = json.dumps(
                {"dispatch": dispatch, "events": events},
                ensure_ascii=False,
            )
            serialized_activity = json.dumps(latest_activity, ensure_ascii=False)
            for serialized in (serialized_events, serialized_activity):
                self.assertNotIn("PRIVATE_RUNTIME_SHOULD_NOT_APPEAR", serialized)
                self.assertNotIn("hidden phase note", serialized)
                self.assertNotIn("hidden candidate thesis", serialized)
                self.assertNotIn("hidden event metadata", serialized)
                self.assertNotIn("private_thesis", serialized)
                self.assertNotIn("raw_snapshot", serialized)
                self.assertNotIn("raw_live_snapshot", serialized)
                self.assertNotIn("raw_market_snapshot", serialized)
                self.assertNotIn("chain_analysis", serialized)
                self.assertNotIn("bridge_actions", serialized)

    def test_scheduler_command_activity_projects_public_summary_and_skips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            phase_payload = {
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
                            }
                        ],
                    },
                    {
                        "agent_id": "agent_empty",
                        "agent_name": "空候选",
                        "status": "skip",
                        "candidates": [],
                    },
                    {
                        "agent_id": "agent_bad",
                        "agent_name": "坏候选",
                        "status": "ok",
                        "candidates": ["not a candidate mapping"],
                    },
                ],
            }
            event_payload = {
                "event_type": "analysis_update",
                "trade_date": "2026-04-30",
                "generated_at": "2026-04-30T10:11:00+08:00",
                "summary": "scheduler preview",
                "symbols": ["600000.SH"],
                "metadata": {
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
                    "event_payload": event_payload,
                },
                runtime_root=root,
            )
            payload = MainSelectionStrategyActivityReadModel(root=root).build_latest_activity(
                "2026-04-30"
            )

            self.assertEqual(result["proposal_count"], 1)
            self.assertEqual(result["skipped_count"], 2)
            self.assertTrue(result["activity_recorded"])
            self.assertNotIn("activity_event_id", result)
            self.assertNotIn("event_ids", result)
            self.assertEqual(payload["stream_counts"], {"events": 2, "intents": 0, "rejections": 0})
            scheduler_activity = next(
                item
                for item in payload["activity"]
                if item["type"] == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
            )
            self.assertEqual(scheduler_activity["activity_kind"], "continuous_execution_scheduler")
            self.assertEqual(scheduler_activity["scheduler_mode"], "observation_only")
            self.assertEqual(scheduler_activity["scheduler_request_source"], "manual_scheduler_preview")
            self.assertEqual(scheduler_activity["scheduled_count"], 2)
            self.assertEqual(scheduler_activity["dispatch_count"], 1)
            self.assertEqual(scheduler_activity["proposal_count"], 1)
            self.assertEqual(scheduler_activity["skipped_count"], 2)
            self.assertEqual(scheduler_activity["scheduler_agent_ids"], ["agent_a"])
            self.assertEqual(scheduler_activity["scheduler_symbols"], ["600000.SH"])
            self.assertEqual(scheduler_activity["scheduler_event_refs"][0]["agent_id"], "agent_a")
            self.assertEqual(scheduler_activity["scheduler_event_refs"][0]["symbol"], "600000.SH")
            reason_codes = {
                item["reason_code"]
                for item in scheduler_activity["scheduler_skip_summary"]
            }
            self.assertEqual(reason_codes, {"empty_candidates", "invalid_proposal"})
            self.assertIn(
                (
                    "continuous_execution_scheduler_activity_recorded "
                    "source=manual_scheduler_preview requests=2 proposals=1 skipped=2"
                ),
                payload["prompt_context"],
            )

            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("hidden candidate thesis", serialized)
            self.assertNotIn("hidden event thesis", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("raw_market_snapshot", serialized)
            self.assertNotIn("not a candidate mapping", serialized)
            self.assertNotIn("bridge_actions", serialized)
            self.assertNotIn("event_id", serialized)

    def test_read_model_sanitizes_legacy_raw_source_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type=CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                generated_at="2026-04-30T10:12:00+08:00",
                payload={
                    "observation_type": CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "phase": "continuous_execution",
                    "status": "preview",
                    "symbol": "600000.SH",
                    "summary": "/tmp/secret.txt",
                    "reason": "/var/folders/token.txt",
                    "source": "<local-wyckoff-quant-path>/runtime/read_models/review.json",
                    "request_source": "runtime/selection_agents/agents/agent_a/2026-04-30/review.json",
                    "candidate_count": "/tmp/wyckoff-private/private/count.json",
                    "actionable_candidate_count": 0,
                },
            )
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type=CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
                generated_at="2026-04-30T10:13:00+08:00",
                payload={
                    "observation_type": CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
                    "mode": "observation_only",
                    "source": "<local-wyckoff-quant-path>/runtime/scheduler.json",
                    "request_source": "<local-wyckoff-quant-path>/runtime/request.json",
                    "phase_payload_source": "runtime/selection_agents/agents/agent_a/2026-04-30/phase.json",
                    "execution_bridge_source": "runtime/raw_bridge_snapshot.json",
                    "summary": "/tmp/wyckoff-private/private/scheduler-summary.json",
                    "reason": "private_thesis hidden scheduler reason",
                    "scheduled_count": "/tmp/wyckoff-private/private/scheduled-count.json",
                    "request_count": 1,
                    "dispatch_count": 0,
                    "proposal_count": 0,
                    "skipped_count": 1,
                    "skip_reason_counts": {
                        "empty_candidates": 1,
                        "public_reason": "/tmp/wyckoff-private/private/value.json",
                    },
                    "event_refs": [
                        {
                            "event_id": "evt-public",
                            "stream": "events",
                            "agent_id": "agent_a",
                            "request_source": "<local-wyckoff-quant-path>/runtime/ref.json",
                        }
                    ],
                    "skip_summary": [
                        {
                            "stage": "payload_adapter",
                            "reason_code": "empty_candidates",
                            "source": "<local-wyckoff-quant-path>/runtime/skip.json",
                            "event_index": 0,
                        }
                    ],
                },
            )

            payload = MainSelectionStrategyActivityReadModel(event_repo).build_latest_activity(
                "2026-04-30"
            )

            proposal_activity = next(
                item
                for item in payload["activity"]
                if item["type"] == CONTINUOUS_EXECUTION_PROPOSAL_EVENT
            )
            scheduler_activity = next(
                item
                for item in payload["activity"]
                if item["type"] == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
            )
            self.assertEqual(proposal_activity["source"], "")
            self.assertEqual(proposal_activity["request_source"], "")
            self.assertEqual(scheduler_activity["source"], "")
            self.assertEqual(scheduler_activity["scheduler_request_source"], "")
            self.assertEqual(scheduler_activity["phase_payload_source"], "")
            self.assertEqual(scheduler_activity["execution_bridge_source"], "")
            self.assertIsNone(proposal_activity["candidate_count"])
            self.assertIsNone(scheduler_activity["scheduled_count"])
            self.assertEqual(
                scheduler_activity["scheduler_skip_reason_counts"],
                {"empty_candidates": 1},
            )
            self.assertNotIn("request_source", scheduler_activity["scheduler_event_refs"][0])
            self.assertNotIn("source", scheduler_activity["scheduler_skip_summary"][0])

            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("/tmp/wyckoff-private", serialized)
            self.assertNotIn("selection_agents/agents", serialized)
            self.assertNotIn("review.json", serialized)
            self.assertNotIn("scheduler.json", serialized)
            self.assertNotIn("request.json", serialized)
            self.assertNotIn("phase.json", serialized)
            self.assertNotIn("raw_bridge_snapshot", serialized)
            self.assertNotIn("skip.json", serialized)
            self.assertNotIn("event_id", serialized)
            self.assertNotIn("private_thesis", serialized)
            self.assertNotIn("summary.json", serialized)
            self.assertNotIn("secret.txt", serialized)
            self.assertNotIn("token.txt", serialized)
            self.assertNotIn("value.json", serialized)

    def test_activity_cli_outputs_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "selection_agents"
            event_repo = MainSelectionRuntimeEventRepository(root)
            event_repo.append_event(
                trade_date="2026-04-30",
                event_type="public_summary_saved",
                generated_at="2026-04-30T20:00:00+08:00",
                payload={"phase": "reflection"},
            )
            from wyckoff_quant.scripts.main_selection_activity import main as activity_cli_main

            old_argv = sys.argv
            buffer = io.StringIO()
            try:
                sys.argv = [
                    "main_selection_activity.py",
                    "--state-root",
                    str(root),
                    "--trade-date",
                    "2026-04-30",
                    "--format",
                    "prompt",
                ]
                with contextlib.redirect_stdout(buffer):
                    exit_code = activity_cli_main()
            finally:
                sys.argv = old_argv

            self.assertEqual(exit_code, 0)
            self.assertIn("主策活动流 2026-04-30", buffer.getvalue())
            self.assertIn("活动数: 1", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
