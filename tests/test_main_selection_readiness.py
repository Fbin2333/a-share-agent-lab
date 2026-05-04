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
    ContinuousExecutionReadinessEvaluator,
    READINESS_REASON_BUDGET_BELOW_MINIMUM,
    READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN,
    READINESS_REASON_INVALID_STATUS,
    READINESS_REASON_MISSING_ACCOUNT_CONTEXT,
    READINESS_REASON_MISSING_SYMBOL,
    READINESS_REASON_NO_SELLABLE_POSITION,
    READINESS_REASON_NON_TRADE_DAY,
    READINESS_REASON_NON_TRADING_SESSION,
    READINESS_REASON_NO_POSITION_TO_SELL,
    READINESS_REASON_READY,
    READINESS_REASON_UNSUPPORTED_ENTRY_PLAN,
    READINESS_STATUS_BLOCKED,
    READINESS_STATUS_EXECUTABLE,
    READINESS_STATUS_QUEUED,
    READINESS_STATUS_SKIPPED,
    build_continuous_execution_readiness_snapshot,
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
            "public_signal": "visible",
            "private_note": "hidden metadata",
            "raw_live_snapshot": {"secret": True},
            **dict(metadata or {}),
        },
    }


class ContinuousExecutionReadinessEvaluatorTest(unittest.TestCase):
    def test_classifies_public_phase_payload_candidates(self) -> None:
        phase_payload = {
            "interface_version": "main-selection-continuous-execution/v1",
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:05:00+08:00",
            "results": [
                {
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "status": "ok",
                    "public_summary": "公开 proposal",
                    "private_notes": ["hidden note"],
                    "candidates": [
                        _candidate("600000.SH"),
                        _candidate("000001.SZ"),
                        _candidate("000002.SZ", entry_plan="cancel"),
                        _candidate("", entry_plan="buy_now"),
                        _candidate("000003.SZ", entry_plan="buy_before_close"),
                        _candidate("000004.SZ", pct=0.01),
                    ],
                },
                {
                    "agent_id": "agent_b",
                    "agent_name": "B 主策",
                    "status": "blocked",
                    "candidates": [_candidate("300001.SZ")],
                },
            ],
        }
        account_context = {
            "strategies": [
                {
                    "strategy_id": "agent_a",
                    "totals": {"cash": 100000},
                    "positions": [{"symbol": "000001.SZ", "quantity": 100}],
                },
                {
                    "strategy_id": "agent_b",
                    "totals": {"cash": 100000},
                    "positions": [],
                },
            ]
        }

        snapshot = ContinuousExecutionReadinessEvaluator().build_snapshot(
            phase_payload=phase_payload,
            account_context=account_context,
            now="2026-04-30T10:10:00+08:00",
        )

        self.assertEqual(
            snapshot["interface_version"],
            CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
        )
        self.assertEqual(snapshot["mode"], "dry_run_readiness")
        self.assertEqual(snapshot["candidate_count"], 7)
        self.assertEqual(
            snapshot["status_counts"],
            {
                READINESS_STATUS_EXECUTABLE: 1,
                READINESS_STATUS_QUEUED: 0,
                READINESS_STATUS_BLOCKED: 3,
                READINESS_STATUS_SKIPPED: 3,
            },
        )
        by_symbol = {
            item.get("symbol") or f"missing-{item['candidate_index']}": item
            for item in snapshot["items"]
        }
        self.assertEqual(by_symbol["600000.SH"]["status"], READINESS_STATUS_EXECUTABLE)
        self.assertEqual(by_symbol["600000.SH"]["reason_code"], READINESS_REASON_READY)
        self.assertEqual(by_symbol["600000.SH"]["estimated_budget"], 20000)
        self.assertEqual(
            by_symbol["000001.SZ"]["reason_code"],
            READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN,
        )
        self.assertEqual(
            by_symbol["000002.SZ"]["reason_code"],
            READINESS_REASON_NO_POSITION_TO_SELL,
        )
        self.assertEqual(
            by_symbol["000003.SZ"]["reason_code"],
            READINESS_REASON_UNSUPPORTED_ENTRY_PLAN,
        )
        self.assertEqual(
            by_symbol["000004.SZ"]["reason_code"],
            READINESS_REASON_BUDGET_BELOW_MINIMUM,
        )
        self.assertEqual(snapshot["reason_counts"][READINESS_REASON_MISSING_SYMBOL], 1)
        self.assertEqual(snapshot["reason_counts"][READINESS_REASON_INVALID_STATUS], 1)

    def test_proposal_request_temporal_guards_queue_candidates(self) -> None:
        request = ContinuousExecutionProposalRequest(
            agent_id="agent_a",
            agent_name="A 主策",
            candidates=(_candidate("600000.SH"),),
            status="scheduled",
            source="manual_preview",
        )
        account_context = {
            "agents": {
                "agent_a": {
                    "cash": 100000,
                    "positions": [],
                }
            }
        }

        saturday = build_continuous_execution_readiness_snapshot(
            proposal_requests=[request],
            account_context=account_context,
            trade_date="2026-05-02",
            now="2026-05-02T10:00:00+08:00",
        )
        lunch = build_continuous_execution_readiness_snapshot(
            proposal_requests=[request],
            account_context=account_context,
            trade_date="2026-04-30",
            now="2026-04-30T12:00:00+08:00",
        )

        self.assertEqual(saturday["items"][0]["status"], READINESS_STATUS_QUEUED)
        self.assertEqual(saturday["items"][0]["reason_code"], READINESS_REASON_NON_TRADE_DAY)
        self.assertEqual(lunch["items"][0]["status"], READINESS_STATUS_QUEUED)
        self.assertEqual(lunch["items"][0]["reason_code"], READINESS_REASON_NON_TRADING_SESSION)

    def test_missing_public_account_context_queues_account_dependent_candidates(self) -> None:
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

        snapshot = build_continuous_execution_readiness_snapshot(
            proposal_requests=[request],
            trade_date="2026-04-30",
            now="2026-04-30T10:10:00+08:00",
        )

        self.assertEqual(snapshot["status_counts"][READINESS_STATUS_EXECUTABLE], 0)
        self.assertEqual(snapshot["status_counts"][READINESS_STATUS_QUEUED], 2)
        self.assertEqual(
            snapshot["reason_counts"][READINESS_REASON_MISSING_ACCOUNT_CONTEXT],
            2,
        )
        self.assertFalse(snapshot["account_context_evaluated"])
        self.assertTrue(
            all(
                item["reason_code"] == READINESS_REASON_MISSING_ACCOUNT_CONTEXT
                for item in snapshot["items"]
            )
        )

    def test_scale_in_and_sell_with_position_can_be_executable(self) -> None:
        request = ContinuousExecutionProposalRequest(
            agent_id="agent_a",
            agent_name="A 主策",
            candidates=(
                _candidate(
                    "600000.SH",
                    metadata={
                        "scale_in_allowed": True,
                        "scale_in_position_pct": 0.05,
                    },
                ),
                _candidate("600000.SH", entry_plan="cancel"),
            ),
            status="scheduled",
        )
        account_context = {
            "agent_a": {
                "available_cash": 100000,
                "positions": {"600000.SH": {"quantity": 100}},
            }
        }

        snapshot = build_continuous_execution_readiness_snapshot(
            proposal_requests=request,
            account_context=account_context,
            trade_date="2026-04-30",
            now="2026-04-30T10:00:00+08:00",
        )

        self.assertEqual(snapshot["status_counts"][READINESS_STATUS_EXECUTABLE], 2)
        self.assertEqual(snapshot["items"][0]["estimated_budget"], 5000)
        self.assertEqual(snapshot["items"][0]["reason_code"], READINESS_REASON_READY)
        self.assertEqual(snapshot["items"][1]["reason_code"], READINESS_REASON_READY)

    def test_sell_candidate_requires_public_sellable_position(self) -> None:
        request = ContinuousExecutionProposalRequest(
            agent_id="agent_a",
            agent_name="A 主策",
            candidates=(_candidate("600000.SH", entry_plan="cancel"),),
            status="scheduled",
        )
        account_context = {
            "agent_a": {
                "cash": 100000,
                "positions": {
                    "600000.SH": {
                        "quantity": 100,
                        "sellable_quantity": 0,
                        "t1_blocked_quantity": 100,
                    }
                },
            }
        }

        snapshot = build_continuous_execution_readiness_snapshot(
            proposal_requests=request,
            account_context=account_context,
            trade_date="2026-04-30",
            now="2026-04-30T10:00:00+08:00",
        )

        self.assertEqual(snapshot["status_counts"][READINESS_STATUS_BLOCKED], 1)
        self.assertEqual(
            snapshot["items"][0]["reason_code"],
            READINESS_REASON_NO_SELLABLE_POSITION,
        )

    def test_malformed_typed_proposal_request_becomes_invalid_candidate(self) -> None:
        request = ContinuousExecutionProposalRequest(
            agent_id="agent_a",
            agent_name="A 主策",
            candidates=("bad candidate",),  # type: ignore[arg-type]
            status="scheduled",
        )

        snapshot = build_continuous_execution_readiness_snapshot(
            proposal_requests=request,
            account_context={"agent_a": {"cash": 100000, "positions": []}},
            trade_date="2026-04-30",
            now="2026-04-30T10:00:00+08:00",
        )

        self.assertEqual(snapshot["status_counts"][READINESS_STATUS_SKIPPED], 1)
        self.assertEqual(snapshot["items"][0]["reason_code"], "invalid_candidate")

    def test_malformed_mapping_candidate_becomes_invalid_candidate(self) -> None:
        snapshot = build_continuous_execution_readiness_snapshot(
            proposal_requests=[
                {
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "status": "scheduled",
                    "candidates": [
                        {
                            "symbol": "600000.SH",
                            "entry_plan": "buy_now",
                            "rank": "bad",
                        }
                    ],
                }
            ],
            account_context={"agent_a": {"cash": 100000, "positions": []}},
            trade_date="2026-04-30",
            now="2026-04-30T10:00:00+08:00",
        )

        self.assertEqual(snapshot["status_counts"][READINESS_STATUS_SKIPPED], 1)
        self.assertEqual(snapshot["items"][0]["reason_code"], "invalid_candidate")

    def test_snapshot_whitelists_public_fields_and_omits_private_runtime_data(self) -> None:
        phase_payload = {
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:05:00+08:00",
            "runtime_root": "/tmp/wyckoff-private/private/selection_agents",
            "state_path": "/tmp/wyckoff-private/private/state.json",
            "event_id": "/tmp/wyckoff-private/private/event.json",
            "results": [
                {
                    "agent_id": "agent_a",
                    "agent_name": "A 主策",
                    "source": "/tmp/wyckoff-private/private/source.json",
                    "status": "ok",
                    "private_notes": ["private note"],
                    "raw_snapshot": {"secret": True},
                    "candidates": [
                        {
                            **_candidate("600000.SH"),
                            "public_summary": "/tmp/wyckoff-private/private/summary.json",
                            "metadata": {
                                "private_note": "hidden metadata",
                                "raw_snapshot": {"secret": True},
                                "public_signal": "visible but not returned",
                            },
                        }
                    ],
                }
            ],
        }
        account_context = {
            "strategies": [
                {
                    "strategy_id": "agent_a",
                    "totals": {
                        "cash": 100000,
                        "state_path": "/tmp/wyckoff-private/private/state.json",
                    },
                    "positions": [],
                    "metadata": {"private_notes": ["hidden"]},
                }
            ]
        }

        snapshot = build_continuous_execution_readiness_snapshot(
            phase_payload=phase_payload,
            account_context=account_context,
            now="2026-04-30T10:00:00+08:00",
        )

        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private", serialized.lower())
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("private_notes", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertEqual(snapshot["items"][0]["symbol"], "600000.SH")
        self.assertNotIn("public_signal", serialized)

    def test_snapshot_sanitizes_path_like_timing_fields(self) -> None:
        snapshot = build_continuous_execution_readiness_snapshot(
            phase_payload={
                "phase": "continuous_execution",
                "trade_date": "/tmp/wyckoff-private/private/date.json",
                "generated_at": "/tmp/wyckoff-private/private/generated.json",
                "results": [
                    {
                        "agent_id": "agent_a",
                        "status": "ok",
                        "candidates": [_candidate("600000.SH")],
                    }
                ],
            },
            account_context={"agent_a": {"cash": 100000, "positions": []}},
            now="2026-04-30T10:00:00+08:00",
        )

        serialized = json.dumps(snapshot, ensure_ascii=False)
        self.assertEqual(snapshot["trade_date"], "2026-04-30")
        self.assertEqual(snapshot["generated_at"], "2026-04-30T10:00:00+08:00")
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("date.json", serialized)
        self.assertNotIn("generated.json", serialized)

    def test_readiness_public_exports_are_backward_compatible(self) -> None:
        self.assertIs(
            legacy_main_selection_agents.ContinuousExecutionReadinessEvaluator,
            ContinuousExecutionReadinessEvaluator,
        )
        self.assertIs(
            agents_public.ContinuousExecutionReadinessEvaluator,
            ContinuousExecutionReadinessEvaluator,
        )
        self.assertIs(
            legacy_main_selection_agents.build_continuous_execution_readiness_snapshot,
            build_continuous_execution_readiness_snapshot,
        )
        self.assertIs(
            agents_public.build_continuous_execution_readiness_snapshot,
            build_continuous_execution_readiness_snapshot,
        )
        self.assertEqual(
            legacy_main_selection_agents.CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
            CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
        )
        for public_name in (
            "ContinuousExecutionReadinessEvaluator",
            "build_continuous_execution_readiness_snapshot",
            "CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION",
        ):
            self.assertIn(public_name, legacy_main_selection_agents.__all__)
            self.assertIn(public_name, agents_public.__all__)

    def test_readiness_module_has_no_execution_runtime_dependency(self) -> None:
        source = Path("wyckoff_quant/agents/main_selection_readiness.py").read_text()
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
            side_effect=AssertionError("readiness must not instantiate bridge"),
        ) as bridge_cls, patch(
            "wyckoff_quant.interfaces.agent_trading_bridge.PaperTradingEngine",
            side_effect=AssertionError("readiness must not instantiate paper engine"),
        ) as paper_cls:
            snapshot = build_continuous_execution_readiness_snapshot(
                proposal_requests=[request],
                account_context={"agent_a": {"cash": 100000, "positions": []}},
                now="2026-04-30T10:00:00+08:00",
            )

        self.assertEqual(snapshot["items"][0]["status"], READINESS_STATUS_EXECUTABLE)
        bridge_cls.assert_not_called()
        paper_cls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
