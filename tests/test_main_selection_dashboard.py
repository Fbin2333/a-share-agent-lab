from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.agents.main_selection_dashboard import (
    DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
    MainSelectionDashboardSnapshotBuilder,
    build_main_selection_dashboard_snapshot,
)
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.agents.main_selection_read_model import (
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
)
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider


def fake_list_agents(*, runtime_root: str | Path, include_shadow: bool = True) -> dict[str, object]:
    del runtime_root, include_shadow
    return {
        "agents": [
            {
                "agent_id": "agent_a",
                "display_name": "A main strategy",
                "mechanism": "agent_a",
                "is_shadow": False,
            },
            {
                "agent_id": "agent_b",
                "display_name": "B main strategy",
                "mechanism": "agent_b",
                "is_shadow": False,
            },
        ]
    }


class MainSelectionDashboardSnapshotTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tempdir.name)
        self.runtime_root = self.tmp_path / "selection_agents"
        self.state_path = self.tmp_path / "paper_trading" / "state.json"
        self.quote_provider = StaticQuoteProvider(
            {
                "600000.SH": {
                    "price": 10.0,
                    "name": "Pufa Bank",
                    "as_of": "2026-04-30T10:00:00+08:00",
                }
            }
        )
        self.engine = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            now_provider=lambda: datetime.fromisoformat("2026-04-30T10:00:00+08:00"),
            enforce_fresh_quotes=False,
        )
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "agent_a",
                "display_name": "A main strategy",
                "mechanism": "agent_a",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "agent_a",
                "symbol": "600000",
                "quantity": 100,
            }
        )
        self.event_repo = MainSelectionRuntimeEventRepository(self.runtime_root)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _append_activity_streams(self) -> None:
        private_path = (
            self.runtime_root / "agents" / "agent_a" / "2026-04-30" / "review.json"
        )
        private_path.parent.mkdir(parents=True, exist_ok=True)
        private_path.write_text(
            json.dumps(
                {
                    "trade_date": "2026-04-30",
                    "phase": "review",
                    "private_notes": ["SHOULD_NOT_APPEAR"],
                    "candidates": [
                        {
                            "symbol": "600000.SH",
                            "code": "600000",
                            "name": "Pufa Bank",
                            "entry_plan": "buy_now",
                            "risk_level": "medium",
                            "score": 88,
                            "public_summary": "量能到位，回踩支撑后继续观察",
                            "private_thesis": "主筛命中量能到位并触及支撑，允许试探买入",
                            "metadata": {
                                "risk_trigger": "突破后量能确认",
                                "raw_live_snapshot": "/tmp/wyckoff-private/private/raw.json",
                            },
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.event_repo.append_event(
            trade_date="2026-04-30",
            event_type=CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
            generated_at="2026-04-30T10:10:00+08:00",
            payload={
                "observation_type": CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                "agent_id": "agent_a",
                "agent_name": "A main strategy",
                "phase": "continuous_execution",
                "status": "ok",
                "source": "continuous_execution_preview",
                "request_source": "public_phase_payload",
                "candidate_count": 1,
                "actionable_candidate_count": 1,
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
                                    "name": "Pufa Bank",
                                    "score": 88,
                                    "confidence": 0.8,
                                    "entry_plan": "buy_now",
                                    "suggested_position_pct": 0.2,
                                    "risk_level": "medium",
                                    "public_summary": "public candidate",
                                    "private_thesis": "hidden candidate thesis",
                                    "raw_snapshot": {"hidden": True},
                                    "metadata": {"raw_live_snapshot": {"hidden": True}},
                                }
                            ],
                        }
                    ]
                },
            },
        )
        self.event_repo.append_event(
            trade_date="2026-04-30",
            event_type=CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
            generated_at="2026-04-30T10:11:00+08:00",
            payload={
                "observation_type": CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
                "mode": "observation_only",
                "request_source": "manual_scheduler_preview",
                "scheduled_count": 1,
                "request_count": 1,
                "dispatch_count": 1,
                "proposal_count": 1,
                "skipped_count": 0,
                "agent_ids": ["agent_a"],
                "symbols": ["600000.SH"],
            },
        )
        self.event_repo.append_intent(
            trade_date="2026-04-30",
            intent_type="strategy_actor_intent_observed",
            generated_at="2026-04-30T10:12:00+08:00",
            payload={
                "agent_id": "agent_a",
                "agent_name": "A main strategy",
                "phase": "review",
                "symbol": "600000.SH",
                "side": "buy",
                "entry_plan": "buy_now",
            },
        )
        self.event_repo.append_rejection(
            trade_date="2026-04-30",
            rejection_type="trading_intent_rejected",
            generated_at="2026-04-30T10:13:00+08:00",
            payload={
                "agent_id": "agent_a",
                "phase": "review",
                "reason_code": "phase_window_skip",
                "intent": {"symbol": "600000.SH", "side": "buy"},
            },
        )

    def _write_public_kline_cache(self) -> None:
        kline_dir = self.runtime_root / "market_cache" / "tdx" / "kline"
        kline_dir.mkdir(parents=True, exist_ok=True)
        bars = [
            {
                "date": f"2026-04-{day:02d}",
                "open": 9.0 + index * 0.05,
                "high": 9.4 + index * 0.05,
                "low": 8.8 + index * 0.04,
                "close": 9.1 + index * 0.05,
                "volume": 100000 + index * 1000,
                "amount": 999999,
                "private_notes": "hidden",
            }
            for index, day in enumerate(range(1, 21))
        ]
        bars.append(
            {
                "date": "2026-04-30",
                "open": 10.0,
                "high": 10.8,
                "low": 9.8,
                "close": 10.6,
                "volume": 320000,
                "amount": 1234567,
                "raw_snapshot": {"hidden": True},
            }
        )
        (kline_dir / "600000.json").write_text(
            json.dumps({"bars": bars, "source": "/tmp/wyckoff-private/private/cache.json"}),
            encoding="utf-8",
        )

    def _write_weekly_discussion(self) -> None:
        discussion_path = (
            self.tmp_path / "shared_notebook" / "discussions" / "2026-04-30.json"
        )
        discussion_path.parent.mkdir(parents=True, exist_ok=True)
        discussion_path.write_text(
            json.dumps(
                {
                    "date": "2026-04-30",
                    "participating_agents": ["agent_a", "agent_b"],
                    "discussion": {
                        "consensus": [
                            "弱势环境先降低开盘冲动",
                            "公共基座只作为参考，不直接改主策",
                        ],
                        "disputes": ["是否放宽 agent_b 的情绪阈值仍有分歧"],
                        "graduation_candidates": ["agent_a_shadow"],
                    },
                    "agent_responses": {
                        "agent_a": {
                            "absorbed": ["弱势环境先降仓位"],
                            "will_try": "下周观察弱势环境仓位",
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        memory_path = self.tmp_path / "agent_skills" / "agent_a" / "discussion_memory.json"
        memory_path.parent.mkdir(parents=True, exist_ok=True)
        memory_path.write_text(
            json.dumps(
                {
                    "agent_id": "agent_a",
                    "last_discussion_date": "2026-04-30",
                    "absorbed": [],
                    "rejected": [],
                    "will_try": [],
                    "open_hypotheses": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def test_builds_public_dashboard_snapshot_from_activity_and_positions(self) -> None:
        self._append_activity_streams()
        self._write_public_kline_cache()
        self._write_weekly_discussion()

        snapshot = build_main_selection_dashboard_snapshot(
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            trade_date="2026-04-30",
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(snapshot["interface_version"], DASHBOARD_SNAPSHOT_INTERFACE_VERSION)
        self.assertEqual(snapshot["trade_date"], "2026-04-30")
        self.assertIn("activity_timeline", snapshot["sections"])
        self.assertIn("positions", snapshot["sections"])
        self.assertIn("weekly_discussion", snapshot["sections"])
        self.assertEqual(snapshot["intent_rejection_counts"]["intent_count"], 1)
        self.assertEqual(snapshot["intent_rejection_counts"]["rejection_count"], 1)
        self.assertEqual(snapshot["scheduler"]["summary_count"], 1)
        self.assertEqual(snapshot["scheduler"]["proposal_count"], 1)
        self.assertEqual(snapshot["proposals"]["record_count"], 1)
        self.assertEqual(snapshot["proposals"]["candidate_count"], 1)
        self.assertEqual(snapshot["proposals"]["actionable_candidate_count"], 1)
        self.assertEqual(snapshot["positions"]["count"], 1)
        self.assertEqual(snapshot["positions"]["items"][0]["symbol"], "600000.SH")
        self.assertEqual(snapshot["pnl_totals"]["positions_count"], 1)
        self.assertEqual(snapshot["weekly_discussion"]["status"], "ok")
        self.assertEqual(snapshot["weekly_discussion"]["date"], "2026-04-30")
        self.assertEqual(snapshot["weekly_discussion"]["participant_count"], 2)
        self.assertEqual(snapshot["weekly_discussion"]["memory_synced_count"], 1)
        self.assertEqual(snapshot["weekly_discussion"]["memory_sync_status"], "partial")
        self.assertEqual(
            snapshot["weekly_discussion"]["consensus"][0],
            "弱势环境先降低开盘冲动",
        )
        self.assertEqual(snapshot["weekly_discussion"]["graduation_candidates"], ["agent_a_shadow"])
        agent_a = next(item for item in snapshot["agents"] if item["agent_id"] == "agent_a")
        self.assertEqual(agent_a["intent_count"], 1)
        self.assertEqual(agent_a["rejection_count"], 1)
        self.assertEqual(agent_a["positions_count"], 1)
        self.assertEqual(
            agent_a["last_operation"],
            {
                "filled_at": "2026-04-30T10:00:00+08:00",
                "side": "buy",
                "symbol": "600000.SH",
                "name": "Pufa Bank",
                "quantity": 100,
            },
        )
        self.assertNotIn("order_id", agent_a["last_operation"])
        self.assertNotIn("fees", agent_a["last_operation"])
        self.assertNotIn("cash_after", agent_a["last_operation"])
        self.assertNotIn("note", agent_a["last_operation"])
        self.assertEqual(agent_a["last_decision"]["data_state"], "real_kline")
        self.assertEqual(
            agent_a["last_decision"]["operation"],
            agent_a["last_operation"],
        )
        self.assertEqual(len(agent_a["last_decision"]["bars"]), 21)
        self.assertEqual(
            sorted(agent_a["last_decision"]["bars"][0]),
            ["close", "date", "high", "low", "open", "volume"],
        )
        self.assertIn("support", agent_a["last_decision"]["levels"])
        self.assertIn("resistance", agent_a["last_decision"]["levels"])
        self.assertIn("volume_ratio", agent_a["last_decision"]["levels"])
        self.assertTrue(
            any("最近一次操作" in note for note in agent_a["last_decision"]["notes"])
        )
        self.assertEqual(
            agent_a["last_decision"]["strategy_logic"]["state"],
            "matched_strategy_runtime",
        )
        self.assertTrue(
            any(
                "量能到位" in note
                for note in agent_a["last_decision"]["strategy_logic"]["notes"]
            )
        )
        self.assertTrue(
            any(
                "理由拆解" in note and "触及支撑" in note
                for note in agent_a["last_decision"]["strategy_logic"]["notes"]
            )
        )
        self.assertTrue(
            any(
                ref.get("phase") == "review"
                for ref in agent_a["last_decision"]["strategy_logic"].get("source_refs", [])
            )
        )

        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn("SHOULD_NOT_APPEAR", serialized)
        self.assertNotIn("hidden phase note", serialized)
        self.assertNotIn("hidden candidate thesis", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("private_notes", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("amount", serialized)
        self.assertNotIn("cache.json", serialized)
        self.assertNotIn("主筛命中", serialized)
        self.assertNotIn("第四层", serialized)
        self.assertNotIn("cancel_attack", serialized)

    def test_dashboard_builder_is_read_only_for_streams_and_ledger(self) -> None:
        self._append_activity_streams()
        before_streams = self.event_repo.load_all_streams("2026-04-30")
        before_state = self.state_path.read_text(encoding="utf-8")

        with patch("wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge") as bridge_cls:
            snapshot = MainSelectionDashboardSnapshotBuilder(
                runtime_root=self.runtime_root,
                state_path=self.state_path,
            ).build_snapshot(
                trade_date="2026-04-30",
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        bridge_cls.assert_not_called()
        self.assertEqual(snapshot["health"]["position_count"], 1)
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertEqual(self.state_path.read_text(encoding="utf-8"), before_state)

    def test_injected_payloads_are_compacted_and_do_not_leak_private_refs(self) -> None:
        activity_payload = {
            "interface_version": "main-selection-read-model/v1",
            "trade_date": "2026-04-30",
            "stream_counts": {"events": 2, "intents": 0, "rejections": 0},
            "by_agent": {
                "agent_a": {
                    "agent_id": "agent_a",
                    "agent_name": "A main strategy",
                    "event_count": 2,
                    "intent_count": 0,
                    "rejection_count": 0,
                    "last_event_at": "2026-04-30T10:12:00+08:00",
                    "last_phase": "continuous_execution",
                    "last_status": "ok",
                }
            },
            "activity": [
                {
                    "event_id": "/tmp/wyckoff-private/private/event.json",
                    "stream": "events",
                    "type": CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                    "activity_kind": "continuous_execution_proposal",
                    "generated_at": "2026-04-30T10:10:00+08:00",
                    "agent_id": "agent_a",
                    "phase": "continuous_execution",
                    "status": "ok",
                    "symbol": "600000.SH",
                    "summary": "private_thesis hidden text",
                    "source": "/tmp/wyckoff-private/runtime/raw.json",
                    "request_source": "runtime/selection_agents/agents/agent_a/review.json",
                    "phase_payload": {"private_notes": ["hidden"]},
                    "proposal_candidate_count": 1,
                    "proposal_actionable_candidate_count": 1,
                    "proposal_candidate_summary": [
                        {
                            "symbol": "600000.SH",
                            "entry_plan": "buy_now",
                            "public_summary": "public candidate",
                            "private_thesis": "hidden",
                            "metadata": {"raw_snapshot": {"hidden": True}},
                        }
                    ],
                },
                {
                    "event_id": "file:///tmp/wyckoff-private/private/scheduler.json",
                    "stream": "events",
                    "type": CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
                    "activity_kind": "continuous_execution_scheduler",
                    "generated_at": "2026-04-30T10:12:00+08:00",
                    "scheduler_request_source": "/tmp/wyckoff-private/private/request.json",
                    "scheduled_count": 1,
                    "proposal_count": 0,
                    "skipped_count": 1,
                    "scheduler_skip_reason_counts": {
                        "ok_reason": 1,
                        "public_reason": "/tmp/wyckoff-private/private/value.json",
                    },
                    "scheduler_skip_summary": [
                        {
                            "stage": "payload_adapter",
                            "reason_code": "empty_candidates",
                            "source": "/tmp/wyckoff-private/private/skip.json",
                        }
                    ],
                    "scheduler_event_refs": [
                        {"event_id": "/tmp/wyckoff-private/private/proposal.json"}
                    ],
                },
            ],
        }
        positions_payload = {
            "interface_version": "main-positions/v1",
            "scope": "main",
            "state_path": "/tmp/wyckoff-private/private/state.json",
            "runtime_root": "/tmp/wyckoff-private/private/selection_agents",
            "summary": {
                "scope": "main",
                "scope_label": "main",
                "generated_at": "2026-04-30T10:12:00+08:00",
                "positions_count": 0,
                "total_pnl": 0,
                "total_return_pct": 0,
            },
            "strategies": [
                {
                    "strategy_id": "agent_a",
                    "display_name": "A main strategy",
                    "label": "A main strategy",
                    "exists": True,
                    "is_shadow": False,
                    "registration_status": "registered",
                    "metadata": {"private_notes": ["hidden"]},
                    "last_order": {
                        "order_id": "/tmp/wyckoff-private/private/order.json",
                        "filled_at": "2026-04-30T10:12:00+08:00",
                        "side": "buy",
                        "symbol": "600000.SH",
                        "name": "Pufa Bank",
                        "quantity": 100,
                        "fees": {"total": 1.0},
                        "cash_after": 98980,
                        "note": "private_thesis hidden text",
                    },
                    "positions": [],
                    "totals": {
                        "positions_count": 0,
                        "equity": 100000,
                        "total_pnl": 0,
                        "total_return_pct": 0,
                    },
                }
            ],
        }

        snapshot = MainSelectionDashboardSnapshotBuilder(
            runtime_root=self.runtime_root,
            state_path=self.state_path,
        ).build_snapshot(
            activity_payload=activity_payload,
            positions_payload=positions_payload,
        )

        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("selection_agents/agents", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("private_notes", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("scheduler_event_refs", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("runtime_root", serialized)
        agent_a = next(item for item in snapshot["agents"] if item["agent_id"] == "agent_a")
        self.assertEqual(
            agent_a["last_operation"],
            {
                "filled_at": "2026-04-30T10:12:00+08:00",
                "side": "buy",
                "symbol": "600000.SH",
                "name": "Pufa Bank",
                "quantity": 100,
            },
        )
        self.assertNotIn("order_id", agent_a["last_operation"])
        self.assertNotIn("fees", agent_a["last_operation"])
        self.assertNotIn("cash_after", agent_a["last_operation"])
        self.assertNotIn("note", agent_a["last_operation"])
        self.assertTrue(
            any(
                "public candidate" in note
                for note in agent_a["last_decision"]["strategy_logic"]["notes"]
            )
        )
        self.assertEqual(snapshot["proposals"]["items"][0]["candidates"][0]["symbol"], "600000.SH")
        self.assertEqual(
            snapshot["scheduler"]["items"][0]["skip_summary"][0]["reason_code"],
            "empty_candidates",
        )
        self.assertEqual(
            snapshot["scheduler"]["items"][0]["skip_reason_counts"],
            {"ok_reason": 1},
        )

    def test_supplied_readiness_snapshot_is_compacted_without_private_fields(self) -> None:
        activity_payload = {
            "interface_version": "main-selection-read-model/v1",
            "trade_date": "2026-04-30",
            "stream_counts": {"events": 0, "intents": 0, "rejections": 0},
            "by_agent": {},
            "activity": [],
        }
        positions_payload = {
            "interface_version": "main-positions/v1",
            "scope": "main",
            "summary": {"scope": "main", "positions_count": 0},
            "strategies": [],
        }
        readiness_snapshot = {
            "interface_version": "main-selection-continuous-execution-readiness/v1",
            "mode": "dry_run_readiness",
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:10:00+08:00",
            "runtime_root": "/tmp/wyckoff-private/private/runtime",
            "candidate_count": 2,
            "status_counts": {"executable": 1, "blocked": 1, "queued": "bad", "skipped": 0},
            "reason_counts": {
                "ready": "bad",
                "budget_below_minimum": 1,
                "event_id": 1,
                "metadata": 1,
            },
            "items": [
                {
                    "agent_id": "agent_a",
                    "agent_name": "A main strategy",
                    "symbol": "600000.SH",
                    "entry_plan": "buy_now",
                    "status": "executable",
                    "reason_code": "ready",
                    "reason": "public dry-run guardrails passed",
                    "private_thesis": "hidden",
                    "raw_snapshot": {"hidden": True},
                },
                {
                    "agent_id": "agent_b",
                    "agent_name": "B main strategy",
                    "symbol": "000001.SZ",
                    "entry_plan": "buy_now",
                    "status": "blocked",
                    "reason_code": "budget_below_minimum",
                    "reason": "estimated buy budget is below the minimum threshold",
                    "state_path": "/tmp/wyckoff-private/private/state.json",
                    "source_event_id": "evt-private",
                    "candidate_metadata": {"raw": "hidden"},
                },
                {
                    "agent_id": "agent_c",
                    "symbol": "000002.SZ",
                    "entry_plan": "buy_now",
                    "status": "blocked",
                    "reason_code": "event_id",
                    "reason": "/tmp/wyckoff-private/private/reason.json",
                    "metadata": {"private": "hidden"},
                },
            ],
        }

        snapshot = MainSelectionDashboardSnapshotBuilder(
            runtime_root=self.runtime_root,
            state_path=self.state_path,
        ).build_snapshot(
            activity_payload=activity_payload,
            positions_payload=positions_payload,
            readiness_snapshot=readiness_snapshot,
        )

        self.assertIn("readiness", snapshot["sections"])
        readiness = snapshot["readiness"]
        self.assertEqual(readiness["candidate_count"], 2)
        self.assertEqual(readiness["status_counts"]["executable"], 1)
        self.assertEqual(readiness["status_counts"]["blocked"], 1)
        self.assertEqual(readiness["status_counts"]["queued"], 0)
        self.assertNotIn("ready", readiness["reason_counts"])
        self.assertEqual(readiness["reason_counts"]["budget_below_minimum"], 1)
        self.assertEqual(readiness["recent_reasons"][0]["agent_id"], "agent_b")
        self.assertEqual(
            readiness["recent_reasons"][0]["reason_code"],
            "budget_below_minimum",
        )
        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("candidate_metadata", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("source_event_id", serialized)
        self.assertNotIn("metadata", serialized)

    def test_supplied_rehearsal_snapshot_is_compacted_without_private_fields(self) -> None:
        activity_payload = {
            "interface_version": "main-selection-read-model/v1",
            "trade_date": "2026-04-30",
            "stream_counts": {"events": 0, "intents": 0, "rejections": 0},
            "by_agent": {},
            "activity": [],
        }
        positions_payload = {
            "interface_version": "main-positions/v1",
            "scope": "main",
            "summary": {"scope": "main", "positions_count": 0},
            "strategies": [],
        }
        rehearsal_snapshot = {
            "interface_version": "main-selection-continuous-execution-rehearsal/v1",
            "mode": "dry_run_rehearsal",
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:16:00+08:00",
            "overall_status": "would_block",
            "runtime_root": "/tmp/wyckoff-private/private/runtime",
            "candidate_counts": {"total": 2, "actionable": 2, "metadata": 1},
            "action_counts": {"buy_now": 2, "event_id": 1},
            "status_counts": {"executable": 1, "blocked": 1, "queued": "bad", "skipped": 0},
            "reason_counts": {
                "ready": 1,
                "budget_below_minimum": 1,
                "event_id": 1,
                "metadata": 1,
            },
            "item_summaries": [
                {
                    "agent_id": "agent_a",
                    "agent_name": "A main strategy",
                    "symbol": "600000.SH",
                    "entry_plan": "buy_now",
                    "status": "executable",
                    "reason_code": "ready",
                    "reason": "public dry-run guardrails passed",
                    "private_thesis": "hidden",
                    "raw_snapshot": {"hidden": True},
                },
                {
                    "agent_id": "agent_b",
                    "agent_name": "B main strategy",
                    "symbol": "000001.SZ",
                    "entry_plan": "buy_now",
                    "status": "blocked",
                    "reason_code": "budget_below_minimum",
                    "reason": "estimated buy budget is below the minimum threshold",
                    "state_path": "/tmp/wyckoff-private/private/state.json",
                    "source_event_id": "evt-private",
                    "candidate_metadata": {"raw": "hidden"},
                },
                {
                    "agent_id": "agent_c",
                    "symbol": "000002.SZ",
                    "entry_plan": "buy_now",
                    "status": "blocked",
                    "reason_code": "event_id",
                    "reason": "/tmp/wyckoff-private/private/reason.json",
                    "metadata": {"private": "hidden"},
                },
            ],
        }

        snapshot = MainSelectionDashboardSnapshotBuilder(
            runtime_root=self.runtime_root,
            state_path=self.state_path,
        ).build_snapshot(
            activity_payload=activity_payload,
            positions_payload=positions_payload,
            rehearsal_snapshot=rehearsal_snapshot,
        )

        self.assertIn("rehearsal", snapshot["sections"])
        rehearsal = snapshot["rehearsal"]
        self.assertEqual(rehearsal["overall_status"], "would_block")
        self.assertEqual(rehearsal["candidate_count"], 2)
        self.assertEqual(rehearsal["candidate_counts"]["total"], 2)
        self.assertEqual(rehearsal["action_counts"]["buy_now"], 2)
        self.assertEqual(rehearsal["status_counts"]["executable"], 1)
        self.assertEqual(rehearsal["status_counts"]["blocked"], 1)
        self.assertEqual(rehearsal["status_counts"]["queued"], 0)
        self.assertEqual(rehearsal["reason_counts"]["budget_below_minimum"], 1)
        self.assertEqual(rehearsal["recent_reasons"][0]["agent_id"], "agent_b")
        self.assertEqual(
            rehearsal["recent_reasons"][0]["reason_code"],
            "budget_below_minimum",
        )
        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("candidate_metadata", serialized)
        self.assertNotIn("item_summaries", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("source_event_id", serialized)
        self.assertNotIn("metadata", serialized)


if __name__ == "__main__":
    unittest.main()
