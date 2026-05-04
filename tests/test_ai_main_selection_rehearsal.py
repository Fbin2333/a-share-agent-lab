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
from wyckoff_quant.interfaces.ai_main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
    REHEARSAL_ACTION_BUILD,
    run_ai_main_selection_rehearsal_command,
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


class AiMainSelectionRehearsalCommandTest(unittest.TestCase):
    def test_rehearsal_command_builds_public_report_from_inline_inputs(self) -> None:
        result = run_ai_main_selection_rehearsal_command(
            {
                "action": REHEARSAL_ACTION_BUILD,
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
            CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
        )
        self.assertEqual(result["action"], REHEARSAL_ACTION_BUILD)
        self.assertEqual(result["candidate_counts"]["total"], 2)
        self.assertEqual(result["status_counts"]["executable"], 2)
        self.assertEqual(result["overall_status"], "would_execute_if_authorized")
        self.assertIn("连续执行 rehearsal 2026-04-30", result["prompt_context"])
        self.assertIn("would_execute: 2", result["prompt_context"])

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private", serialized.lower())
        self.assertNotIn("raw_snapshot", serialized)
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)

    def test_rehearsal_interface_exports_are_stable(self) -> None:
        self.assertIs(
            interfaces_public.run_ai_main_selection_rehearsal_command,
            run_ai_main_selection_rehearsal_command,
        )
        self.assertEqual(
            interfaces_public.CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
            CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
        )
        self.assertIn(
            "run_ai_main_selection_rehearsal_command",
            interfaces_public.__all__,
        )
        self.assertIn(
            "CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION",
            interfaces_public.__all__,
        )

    def test_rehearsal_command_accepts_file_inputs(self) -> None:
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

            result = run_ai_main_selection_rehearsal_command(
                {
                    "action": REHEARSAL_ACTION_BUILD,
                    "phase_payload_file": str(phase_path),
                    "account_context_file": str(account_path),
                    "now": "2026-04-30T10:10:00+08:00",
                },
                runtime_root=tmp_path / "runtime-must-not-be-used",
            )

        self.assertEqual(result["candidate_counts"]["total"], 2)
        self.assertEqual(result["status_counts"]["executable"], 1)
        self.assertEqual(result["status_counts"]["blocked"], 1)
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(str(phase_path), serialized)
        self.assertNotIn(str(account_path), serialized)

    def test_rehearsal_command_accepts_public_readiness_snapshot_file(self) -> None:
        readiness_snapshot = {
            "interface_version": "main-selection-continuous-execution-readiness/v1",
            "mode": "dry_run_readiness",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:05:00+08:00",
            "runtime_root": "/tmp/wyckoff-private/private/runtime",
            "market": {"trade_day": True, "trading_session": True},
            "status_counts": {"executable": 1, "queued": 0, "blocked": 0, "skipped": 0},
            "reason_counts": {
                "ready": 1,
                "/tmp/wyckoff-private/private/reason.json": 1,
            },
            "items": [
                {
                    "agent_id": "agent_a",
                    "symbol": "600000.SH",
                    "entry_plan": "buy_now",
                    "status": "executable",
                    "reason_code": "ready",
                    "public_summary": "/tmp/wyckoff-private/private/summary.json",
                    "metadata": {"private_note": "hidden"},
                }
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            snapshot_path = Path(tmp) / "readiness_snapshot.json"
            snapshot_path.write_text(
                json.dumps(readiness_snapshot, ensure_ascii=False),
                encoding="utf-8",
            )
            result = run_ai_main_selection_rehearsal_command(
                {
                    "action": "build_continuous_execution_rehearsal_report",
                    "readiness_snapshot_file": str(snapshot_path),
                },
            )

        self.assertEqual(result["action"], REHEARSAL_ACTION_BUILD)
        self.assertEqual(result["status_counts"]["executable"], 1)
        self.assertEqual(result["reason_counts"], {"ready": 1})
        self.assertNotIn("public_summary", result["report"]["item_summaries"][0])
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(str(snapshot_path), serialized)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("private", serialized.lower())

    def test_main_selection_command_routes_rehearsal_before_runtime_store(self) -> None:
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
                        "action": REHEARSAL_ACTION_BUILD,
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

        self.assertEqual(result["action"], REHEARSAL_ACTION_BUILD)
        self.assertEqual(result["candidate_counts"]["total"], 2)

    def test_main_selection_payload_cli_exposes_rehearsal_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            command = {
                "action": REHEARSAL_ACTION_BUILD,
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

        self.assertIn("连续执行 rehearsal 2026-04-30", completed.stdout)
        self.assertIn("would_execute:", completed.stdout)
        self.assertNotIn(str(runtime_root), completed.stdout)
        self.assertNotIn("/tmp/wyckoff-private", completed.stdout)
        self.assertNotIn("phase_payload", completed.stdout)
        self.assertNotIn("private", completed.stdout.lower())

    def test_cli_file_error_does_not_echo_local_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = Path(tmp) / "private-missing-phase.json"
            command = {
                "action": REHEARSAL_ACTION_BUILD,
                "phase_payload_file": str(missing_path),
            }
            completed = subprocess.run(
                [
                    sys.executable,
                    "wyckoff_quant/scripts/main_selection.py",
                    "--payload",
                    json.dumps(command, ensure_ascii=False),
                    "--format",
                    "json",
                ],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("文件不存在或不可读取", completed.stderr)
        self.assertNotIn(str(missing_path), completed.stderr)


if __name__ == "__main__":
    unittest.main()
