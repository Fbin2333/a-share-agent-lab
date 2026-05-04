from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
    READINESS_REASON_INVALID_CANDIDATE,
    READINESS_REASON_READY,
    READINESS_STATUS_EXECUTABLE,
    READINESS_STATUS_SKIPPED,
)
from wyckoff_quant.interfaces.ai_main_selection import run_ai_main_selection_command
from wyckoff_quant.interfaces.ai_main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION,
    run_ai_main_selection_readiness_command,
)


def _phase_payload() -> dict[str, object]:
    return {
        "interface_version": "selection-agents/v1",
        "phase": "continuous_execution",
        "trade_date": "2026-04-30",
        "generated_at": "2026-04-30T10:00:00+08:00",
        "runtime_root": "/tmp/wyckoff-private/private/runtime",
        "results": [
            {
                "agent_id": "agent_a",
                "agent_name": "A strategy",
                "status": "ok",
                "private_notes": ["hidden note"],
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
                        "public_summary": "public setup",
                        "private_thesis": "hidden thesis",
                        "metadata": {
                            "scale_in_allowed": False,
                            "private_note": "hidden metadata",
                            "raw_live_snapshot": {"secret": True},
                        },
                    }
                ],
            }
        ],
    }


def _account_context() -> dict[str, object]:
    return {
        "agents": {
            "agent_a": {
                "cash": 100000,
                "positions": [],
                "state_path": "/tmp/wyckoff-private/private/state.json",
            }
        }
    }


class AiMainSelectionReadinessCommandTest(unittest.TestCase):
    def test_readiness_interface_command_builds_public_snapshot(self) -> None:
        result = run_ai_main_selection_readiness_command(
            {
                "action": "build_continuous_execution_readiness",
                "phase_payload": _phase_payload(),
                "account_context": _account_context(),
                "now": "2026-04-30T10:10:00+08:00",
            }
        )

        self.assertEqual(
            result["interface_version"],
            CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION,
        )
        self.assertEqual(
            result["readiness_interface_version"],
            CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
        )
        self.assertEqual(result["action"], "build_continuous_execution_readiness")
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["status_counts"][READINESS_STATUS_EXECUTABLE], 1)
        item = result["readiness_snapshot"]["items"][0]
        self.assertEqual(item["status"], READINESS_STATUS_EXECUTABLE)
        self.assertEqual(item["reason_code"], READINESS_REASON_READY)
        self.assertIn("连续执行 readiness 2026-04-30", result["prompt_context"])
        self.assertIn("executable: 1", result["prompt_context"])

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/tmp/wyckoff-private", serialized)
        self.assertNotIn("private", serialized.lower())
        self.assertNotIn("raw_live_snapshot", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)

    def test_main_selection_action_is_read_only_and_avoids_runtime_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            with (
                patch("wyckoff_quant.interfaces.ai_main_selection.AgentRuntimeStore") as store_cls,
                patch("wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge") as bridge_cls,
                patch("wyckoff_quant.interfaces.agent_trading_bridge.PaperTradingEngine") as paper_cls,
            ):
                result = run_ai_main_selection_command(
                    {
                        "action": "build_continuous_execution_readiness",
                        "phase_payload": _phase_payload(),
                        "account_context": _account_context(),
                        "now": "2026-04-30T10:10:00+08:00",
                        "enable_bridge": True,
                        "enable_continuous_execution": True,
                    },
                    runtime_root=runtime_root,
                )

            store_cls.assert_not_called()
            bridge_cls.assert_not_called()
            paper_cls.assert_not_called()
            self.assertEqual(result["candidate_count"], 1)
            self.assertFalse(runtime_root.exists())
            self.assertFalse((Path(tmp) / "paper_trading").exists())

    def test_readiness_command_accepts_file_inputs_and_cli_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runtime_root = tmp_path / "selection_agents"
            phase_path = tmp_path / "phase_payload.json"
            account_path = tmp_path / "account_context.json"
            phase_path.write_text(
                json.dumps(_phase_payload(), ensure_ascii=False),
                encoding="utf-8",
            )
            account_path.write_text(
                json.dumps(_account_context(), ensure_ascii=False),
                encoding="utf-8",
            )

            result = run_ai_main_selection_readiness_command(
                {
                    "action": "readiness_snapshot",
                    "phase_payload_file": str(phase_path),
                    "account_context_file": str(account_path),
                    "now": "2026-04-30T10:10:00+08:00",
                },
                runtime_root=runtime_root,
            )
            self.assertEqual(result["action"], "build_continuous_execution_readiness")
            self.assertEqual(result["candidate_count"], 1)
            self.assertFalse(runtime_root.exists())

            from wyckoff_quant.scripts.main_selection import main as main_selection_cli

            old_argv = sys.argv
            buffer = io.StringIO()
            try:
                sys.argv = [
                    "main_selection.py",
                    "--state-root",
                    str(runtime_root),
                    "--payload",
                    json.dumps(
                        {
                            "action": "build_continuous_execution_readiness",
                            "phase_payload_file": str(phase_path),
                            "account_context_file": str(account_path),
                            "now": "2026-04-30T10:10:00+08:00",
                        },
                        ensure_ascii=False,
                    ),
                    "--format",
                    "prompt",
                ]
                with contextlib.redirect_stdout(buffer):
                    exit_code = main_selection_cli()
            finally:
                sys.argv = old_argv

            self.assertEqual(exit_code, 0)
            self.assertIn("连续执行 readiness 2026-04-30", buffer.getvalue())
            self.assertIn("executable: 1", buffer.getvalue())
            self.assertFalse(runtime_root.exists())

    def test_malformed_input_returns_public_errors_or_skips_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "selection_agents"
            with self.assertRaisesRegex(ValueError, "phase_payload"):
                run_ai_main_selection_readiness_command(
                    {
                        "action": "build_continuous_execution_readiness",
                        "phase_payload": [],
                    },
                    runtime_root=runtime_root,
                )
            self.assertFalse(runtime_root.exists())

            result = run_ai_main_selection_readiness_command(
                {
                    "action": "build_continuous_execution_readiness",
                    "proposal_requests": ["bad request"],
                    "trade_date": "2026-04-30",
                    "now": "2026-04-30T10:10:00+08:00",
                },
                runtime_root=runtime_root,
            )

            self.assertEqual(result["candidate_count"], 1)
            self.assertEqual(result["status_counts"][READINESS_STATUS_SKIPPED], 1)
            self.assertEqual(
                result["reason_counts"][READINESS_REASON_INVALID_CANDIDATE],
                1,
            )
            self.assertFalse(runtime_root.exists())

    def test_main_selection_cli_redacts_missing_readiness_file_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = Path(tmp) / "private" / "phase_payload.json"
            runtime_root = Path(tmp) / "selection_agents"

            from wyckoff_quant.scripts.main_selection import main as main_selection_cli

            old_argv = sys.argv
            buffer = io.StringIO()
            try:
                sys.argv = [
                    "main_selection.py",
                    "--state-root",
                    str(runtime_root),
                    "--payload",
                    json.dumps(
                        {
                            "action": "build_continuous_execution_readiness",
                            "phase_payload_file": str(missing_path),
                        },
                        ensure_ascii=False,
                    ),
                ]
                with contextlib.redirect_stderr(buffer):
                    exit_code = main_selection_cli()
            finally:
                sys.argv = old_argv

            self.assertEqual(exit_code, 1)
            stderr = buffer.getvalue()
            self.assertIn("输入文件不存在或不可读取", stderr)
            self.assertNotIn(str(missing_path), stderr)
            self.assertNotIn(str(Path(tmp)), stderr)
            self.assertFalse(runtime_root.exists())

    def test_readiness_api_redacts_missing_file_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = Path(tmp) / "private" / "phase_payload.json"
            runtime_root = Path(tmp) / "selection_agents"

            with self.assertRaisesRegex(ValueError, "文件不存在或不可读取") as context:
                run_ai_main_selection_readiness_command(
                    {
                        "action": "build_continuous_execution_readiness",
                        "phase_payload_file": str(missing_path),
                    },
                    runtime_root=runtime_root,
                )

            error_text = str(context.exception)
            self.assertNotIn(str(missing_path), error_text)
            self.assertNotIn(str(Path(tmp)), error_text)
            self.assertFalse(runtime_root.exists())


if __name__ == "__main__":
    unittest.main()
