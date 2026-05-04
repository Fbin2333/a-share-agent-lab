from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import wyckoff_quant.interfaces as interfaces_public
from wyckoff_quant.interfaces.ai_main_selection import run_ai_main_selection_command
from wyckoff_quant.interfaces.ai_main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
    ORCHESTRATION_ACTION_BUILD,
    format_continuous_execution_orchestration_prompt,
    run_ai_main_selection_continuous_orchestration_command,
)


def _candidate(symbol: str, *, entry_plan: str = "buy_now") -> dict[str, object]:
    return {
        "rank": 1,
        "symbol": symbol,
        "code": symbol.split(".", 1)[0] if symbol else "",
        "name": "公开候选",
        "score": 88,
        "confidence": 0.8,
        "entry_plan": entry_plan,
        "suggested_position_pct": 0.2,
        "risk_level": "medium",
        "public_summary": "公开理由",
        "private_thesis": "hidden thesis",
        "metadata": {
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


class AiMainSelectionContinuousOrchestrationCommandTest(unittest.TestCase):
    def test_orchestration_command_builds_public_result_from_inline_inputs(self) -> None:
        result = run_ai_main_selection_continuous_orchestration_command(
            {
                "action": ORCHESTRATION_ACTION_BUILD,
                "phase_payload": _phase_payload(),
                "account_context": {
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
                "now": "2026-04-30T10:10:00+08:00",
            },
            runtime_root="/tmp/wyckoff-private/private/runtime-root",
        )

        self.assertEqual(
            result["interface_version"],
            CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
        )
        self.assertEqual(result["action"], ORCHESTRATION_ACTION_BUILD)
        self.assertEqual(result["mode"], "dry_run_only")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["candidate_counts"]["total"], 2)
        self.assertEqual(result["status_counts"]["executable"], 2)
        self.assertIn("连续执行 orchestration 2026-04-30", result["prompt_context"])
        self.assertIn("side_effects=none", result["prompt_context"])

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("hidden thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)

    def test_orchestration_interface_exports_are_stable(self) -> None:
        self.assertIs(
            interfaces_public.run_ai_main_selection_continuous_orchestration_command,
            run_ai_main_selection_continuous_orchestration_command,
        )
        self.assertEqual(
            interfaces_public.CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
            CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
        )
        self.assertIn(
            "run_ai_main_selection_continuous_orchestration_command",
            interfaces_public.__all__,
        )
        self.assertIn(
            "CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION",
            interfaces_public.__all__,
        )

    def test_orchestration_command_accepts_file_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            phase_path = tmp_path / "phase_payload.json"
            account_path = tmp_path / "account_context.json"
            phase_path.write_text(
                json.dumps(_phase_payload(), ensure_ascii=False),
                encoding="utf-8",
            )
            account_path.write_text(
                json.dumps(
                    {"agent_a": {"cash": 100000, "positions": []}},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            result = run_ai_main_selection_continuous_orchestration_command(
                {
                    "action": "build_continuous_execution_orchestration",
                    "phase_payload_file": str(phase_path),
                    "account_context_file": str(account_path),
                    "now": "2026-04-30T10:10:00+08:00",
                },
                runtime_root=tmp_path / "runtime-must-not-be-used",
            )

        self.assertEqual(result["action"], ORCHESTRATION_ACTION_BUILD)
        self.assertEqual(result["candidate_counts"]["total"], 2)
        self.assertEqual(result["status_counts"]["executable"], 1)
        self.assertEqual(result["status_counts"]["blocked"], 1)
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(str(phase_path), serialized)
        self.assertNotIn(str(account_path), serialized)

    def test_orchestration_file_errors_do_not_echo_paths(self) -> None:
        missing_path = "/tmp/wyckoff-private/private/missing-phase.json"
        with self.assertRaises(ValueError) as ctx:
            run_ai_main_selection_continuous_orchestration_command(
                {
                    "action": ORCHESTRATION_ACTION_BUILD,
                    "phase_payload_file": missing_path,
                }
            )
        self.assertIn("phase_payload 文件不存在或不可读取", str(ctx.exception))
        self.assertNotIn(missing_path, str(ctx.exception))

    def test_orchestration_directory_file_error_does_not_echo_path(self) -> None:
        directory_path = "<local-wyckoff-quant-path>"
        with self.assertRaises(ValueError) as ctx:
            run_ai_main_selection_continuous_orchestration_command(
                {
                    "action": ORCHESTRATION_ACTION_BUILD,
                    "phase_payload_file": directory_path,
                }
            )
        self.assertIn("phase_payload 文件不存在或不可读取", str(ctx.exception))
        self.assertNotIn(directory_path, str(ctx.exception))

    def test_orchestration_prompt_formatter_sanitizes_direct_input(self) -> None:
        prompt = format_continuous_execution_orchestration_prompt(
            {
                "trade_date": "/tmp/wyckoff-private/private/date.json",
                "mode": "dry_run_only",
                "side_effect_policy": {"mode": "dry_run_only"},
                "status_counts": {"executable": 1},
                "rehearsal_report": {"candidate_counts": {"total": 1}},
                "execution_handoff": {
                    "execution_authorized": False,
                    "reason_code": "/tmp/wyckoff-private/private/reason.json",
                    "candidate_refs": [
                        {
                            "agent_id": "/tmp/wyckoff-private/private/agent.json",
                            "symbol": "600000.SH",
                            "entry_plan": "buy_now",
                            "status": "executable",
                        }
                    ],
                },
            }
        )

        self.assertIn("连续执行 orchestration", prompt)
        self.assertIn("600000.SH", prompt)
        self.assertNotIn("/tmp/wyckoff-private", prompt)
        self.assertNotIn("private", prompt.lower())
        self.assertNotIn("reason.json", prompt)

    def test_main_selection_command_routes_orchestration_before_runtime_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            with (
                patch("wyckoff_quant.interfaces.ai_main_selection.AgentRuntimeStore") as store_cls,
                patch(
                    "wyckoff_quant.interfaces.ai_main_selection.MainSelectionRuntimeEventRepository"
                ) as event_repo_cls,
                patch("wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge") as bridge_cls,
            ):
                result = run_ai_main_selection_command(
                    {
                        "action": ORCHESTRATION_ACTION_BUILD,
                        "phase_payload": _phase_payload(),
                        "account_context": {
                            "agent_a": {"cash": 100000, "positions": []}
                        },
                        "now": "2026-04-30T10:10:00+08:00",
                    },
                    runtime_root=runtime_root,
                )

            store_cls.assert_not_called()
            event_repo_cls.assert_not_called()
            bridge_cls.assert_not_called()
            self.assertFalse(runtime_root.exists())

        self.assertEqual(result["action"], ORCHESTRATION_ACTION_BUILD)
        self.assertEqual(result["candidate_counts"]["total"], 2)

    def test_main_selection_payload_cli_exposes_orchestration_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            command = {
                "action": ORCHESTRATION_ACTION_BUILD,
                "phase_payload": _phase_payload(),
                "account_context": {
                    "agent_a": {"cash": 100000, "positions": []}
                },
                "now": "2026-04-30T10:10:00+08:00",
            }
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            completed = subprocess.run(
                [
                    sys.executable,
                    "wyckoff_quant/scripts/main_selection.py",
                    "--payload",
                    json.dumps(command, ensure_ascii=False),
                    "--state-root",
                    str(runtime_root),
                    "--format",
                    "prompt",
                ],
                cwd=Path(__file__).resolve().parents[1],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )

        self.assertIn("连续执行 orchestration 2026-04-30", completed.stdout)
        self.assertIn("execution_authorized=False", completed.stdout)
        self.assertNotIn(str(runtime_root), completed.stdout)


if __name__ == "__main__":
    unittest.main()
