from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider
from wyckoff_quant.interfaces.ai_main_selection import run_ai_main_selection_command
from wyckoff_quant.interfaces.ai_main_selection_dashboard import (
    DASHBOARD_ACTION_EXPORT_BUNDLE,
    DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
    DASHBOARD_COMMAND_INTERFACE_VERSION,
    DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
    run_ai_main_selection_dashboard_command,
)


def fake_list_agents(*, runtime_root: str | Path, include_shadow: bool = True) -> dict[str, object]:
    del runtime_root, include_shadow
    return {
        "agents": [
            {
                "agent_id": "agent_a",
                "display_name": "A main strategy",
                "mechanism": "agent_a",
                "is_shadow": False,
            }
        ]
    }


class AiMainSelectionDashboardCommandTest(unittest.TestCase):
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
        self.event_repo.append_event(
            trade_date="2026-04-30",
            event_type="public_summary_saved",
            generated_at="2026-04-30T10:10:00+08:00",
            payload={
                "agent_id": "agent_a",
                "agent_name": "A main strategy",
                "phase": "review",
                "status": "ok",
                "candidate_count": 1,
                "actionable_candidate_count": 1,
                "summary": "public summary",
            },
        )
        self.event_repo.append_intent(
            trade_date="2026-04-30",
            intent_type="strategy_actor_intent_observed",
            generated_at="2026-04-30T10:11:00+08:00",
            payload={
                "agent_id": "agent_a",
                "phase": "review",
                "symbol": "600000.SH",
                "side": "buy",
                "entry_plan": "buy_now",
            },
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _command(self) -> dict[str, object]:
        return {
            "action": "build_dashboard_snapshot",
            "trade_date": "2026-04-30",
            "limit": 20,
            "activity_cache_mode": "build",
            "position_scope": "main",
            "state_path": str(self.state_path),
        }

    def _readiness_snapshot(self) -> dict[str, object]:
        return {
            "interface_version": "main-selection-continuous-execution-readiness/v1",
            "mode": "dry_run_readiness",
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:15:00+08:00",
            "candidate_count": 1,
            "status_counts": {"executable": 1, "queued": 0, "blocked": 0, "skipped": 0},
            "reason_counts": {"ready": 1},
            "items": [
                {
                    "agent_id": "agent_a",
                    "symbol": "600000.SH",
                    "entry_plan": "buy_now",
                    "status": "executable",
                    "reason_code": "ready",
                    "reason": "public dry-run guardrails passed",
                }
            ],
        }

    def _rehearsal_snapshot(self) -> dict[str, object]:
        return {
            "interface_version": "main-selection-continuous-execution-rehearsal/v1",
            "mode": "dry_run_rehearsal",
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:16:00+08:00",
            "overall_status": "would_block",
            "candidate_counts": {"total": 2, "actionable": 2},
            "action_counts": {"buy_now": 2},
            "status_counts": {"executable": 1, "queued": 0, "blocked": 1, "skipped": 0},
            "reason_counts": {"ready": 1, "budget_below_minimum": 1},
            "item_summaries": [
                {
                    "agent_id": "agent_a",
                    "symbol": "600000.SH",
                    "entry_plan": "buy_now",
                    "status": "executable",
                    "reason_code": "ready",
                    "reason": "public dry-run guardrails passed",
                },
                {
                    "agent_id": "agent_a",
                    "symbol": "000001.SZ",
                    "entry_plan": "buy_now",
                    "status": "blocked",
                    "reason_code": "budget_below_minimum",
                    "reason": "estimated buy budget is below the minimum threshold",
                    "private_thesis": "hidden",
                    "metadata": {"raw_snapshot": {"hidden": True}},
                },
            ],
        }

    def test_dashboard_interface_command_builds_public_snapshot(self) -> None:
        result = run_ai_main_selection_dashboard_command(
            self._command(),
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(result["interface_version"], DASHBOARD_COMMAND_INTERFACE_VERSION)
        self.assertEqual(result["action"], "build_dashboard_snapshot")
        self.assertEqual(result["activity_cache"]["mode"], "build")
        snapshot = result["dashboard_snapshot"]
        self.assertEqual(snapshot["trade_date"], "2026-04-30")
        self.assertEqual(snapshot["positions"]["count"], 1)
        self.assertEqual(snapshot["intent_rejection_counts"]["intent_count"], 1)
        self.assertIn("主策 dashboard 2026-04-30", result["prompt_context"])
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn(str(self.state_path), serialized)

    def test_dashboard_accepts_supplied_readiness_snapshot(self) -> None:
        result = run_ai_main_selection_dashboard_command(
            {**self._command(), "readiness_snapshot": self._readiness_snapshot()},
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        readiness = result["dashboard_snapshot"]["readiness"]
        self.assertEqual(readiness["candidate_count"], 1)
        self.assertEqual(readiness["status_counts"]["executable"], 1)
        self.assertIn("readiness: executable 1", result["prompt_context"])
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn(str(self.state_path), serialized)

    def test_dashboard_readiness_projection_rejects_cache_save_mode(self) -> None:
        read_model_path = self.runtime_root / "read_models" / "latest_strategy_activity.json"

        with self.assertRaisesRegex(ValueError, "readiness projection"):
            run_ai_main_selection_dashboard_command(
                {
                    **self._command(),
                    "activity_cache_mode": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
                    "readiness_snapshot": self._readiness_snapshot(),
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertFalse(read_model_path.exists())

    def test_dashboard_accepts_supplied_rehearsal_snapshot(self) -> None:
        result = run_ai_main_selection_dashboard_command(
            {**self._command(), "rehearsal_snapshot": self._rehearsal_snapshot()},
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        rehearsal = result["dashboard_snapshot"]["rehearsal"]
        self.assertEqual(rehearsal["overall_status"], "would_block")
        self.assertEqual(rehearsal["candidate_counts"]["total"], 2)
        self.assertEqual(rehearsal["status_counts"]["blocked"], 1)
        self.assertEqual(
            rehearsal["recent_reasons"][0]["reason_code"],
            "budget_below_minimum",
        )
        self.assertIn("rehearsal: would_block", result["prompt_context"])
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("item_summaries", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn(str(self.state_path), serialized)

    def test_dashboard_rehearsal_projection_rejects_cache_save_mode(self) -> None:
        read_model_path = self.runtime_root / "read_models" / "latest_strategy_activity.json"

        with self.assertRaisesRegex(ValueError, "rehearsal projection"):
            run_ai_main_selection_dashboard_command(
                {
                    **self._command(),
                    "activity_cache_mode": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
                    "rehearsal_snapshot": self._rehearsal_snapshot(),
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertFalse(read_model_path.exists())

    def test_dashboard_does_not_run_readiness_without_explicit_inputs(self) -> None:
        with patch(
            "wyckoff_quant.agents.main_selection_readiness."
            "build_continuous_execution_readiness_snapshot",
            side_effect=AssertionError("readiness should not run"),
        ):
            result = run_ai_main_selection_dashboard_command(
                self._command(),
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertEqual(result["dashboard_snapshot"]["readiness"], {})

    def test_dashboard_does_not_run_rehearsal_without_explicit_snapshot(self) -> None:
        with patch(
            "wyckoff_quant.agents.main_selection_rehearsal."
            "build_continuous_execution_rehearsal_report",
            side_effect=AssertionError("rehearsal should not run"),
        ):
            result = run_ai_main_selection_dashboard_command(
                self._command(),
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertEqual(result["dashboard_snapshot"]["rehearsal"], {})

    def test_dashboard_does_not_run_rehearsal_from_raw_inputs(self) -> None:
        with patch(
            "wyckoff_quant.agents.main_selection_rehearsal."
            "build_continuous_execution_rehearsal_report",
            side_effect=AssertionError("rehearsal should not run"),
        ):
            result = run_ai_main_selection_dashboard_command(
                {
                    **self._command(),
                    "phase_payload": {"phase": "continuous_execution"},
                    "proposal_requests": [{"agent_id": "agent_a", "candidates": []}],
                    "account_context": {"agents": {"agent_a": {"cash": 100000}}},
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertEqual(result["dashboard_snapshot"]["rehearsal"], {})

    def test_dashboard_can_run_readiness_from_explicit_public_inputs(self) -> None:
        phase_payload = {
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:10:00+08:00",
            "results": [
                {
                    "agent_id": "agent_a",
                    "status": "preview",
                    "candidates": [
                        {
                            "symbol": "600000.SH",
                            "entry_plan": "buy_now",
                            "suggested_position_pct": 0.1,
                        }
                    ],
                }
            ],
        }

        result = run_ai_main_selection_dashboard_command(
            {
                **self._command(),
                "readiness_phase_payload": phase_payload,
                "readiness_account_context": {
                    "agents": {"agent_a": {"cash": 100000, "positions": []}}
                },
                "readiness_now": "2026-04-30T10:10:00+08:00",
            },
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        readiness = result["dashboard_snapshot"]["readiness"]
        self.assertEqual(readiness["status_counts"]["executable"], 1)
        self.assertEqual(readiness["reason_counts"]["ready"], 1)
        self.assertNotIn("phase_payload", json.dumps(result, ensure_ascii=False))

    def test_main_selection_command_exposes_dashboard_action_without_bridge(self) -> None:
        with (
            patch("wyckoff_quant.interfaces.ai_main_selection.AgentRuntimeStore") as store_cls,
            patch("wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge") as bridge_cls,
        ):
            result = run_ai_main_selection_command(
                self._command(),
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        store_cls.assert_not_called()
        bridge_cls.assert_not_called()
        self.assertEqual(result["action"], "build_dashboard_snapshot")
        self.assertEqual(result["dashboard_snapshot"]["positions"]["count"], 1)

    def test_dashboard_command_exports_static_web_bundle_without_private_paths(self) -> None:
        bundle_dir = self.tmp_path / "web_bundle"
        before_streams = self.event_repo.load_all_streams("2026-04-30")
        before_state = self.state_path.read_text(encoding="utf-8")

        result = run_ai_main_selection_dashboard_command(
            {
                **self._command(),
                "action": DASHBOARD_ACTION_EXPORT_BUNDLE,
                "bundle_output_dir": str(bundle_dir),
            },
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(result["action"], DASHBOARD_ACTION_EXPORT_BUNDLE)
        self.assertEqual(
            result["web_bundle"]["interface_version"],
            DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
        )
        manifest_path = bundle_dir / "manifest.json"
        dashboard_path = bundle_dir / "dashboard.json"
        html_path = bundle_dir / "index.html"
        self.assertTrue(manifest_path.exists())
        self.assertTrue(dashboard_path.exists())
        self.assertTrue(html_path.exists())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
        html_text = html_path.read_text(encoding="utf-8")
        self.assertEqual(manifest["interface_version"], DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION)
        self.assertEqual(manifest["trade_date"], "2026-04-30")
        self.assertEqual(
            manifest["source"]["dashboard_snapshot_contract"],
            "main-selection-dashboard-snapshot/v1",
        )
        manifest_paths = {item["path"] for item in manifest["files"]}
        self.assertIn("dashboard.json", manifest_paths)
        self.assertIn("index.html", manifest_paths)
        self.assertTrue(any(path.startswith("agents/") for path in manifest_paths))
        self.assertEqual(dashboard["trade_date"], "2026-04-30")
        self.assertIn("activity-health", html_text)
        serialized = json.dumps(
            {
                "result": result,
                "manifest": manifest,
                "dashboard": dashboard,
                "html": html_text,
            },
            ensure_ascii=False,
        )
        self.assertNotIn(str(bundle_dir), serialized)
        self.assertNotIn(str(self.runtime_root), serialized)
        self.assertNotIn(str(self.state_path), serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertEqual(self.state_path.read_text(encoding="utf-8"), before_state)
        self.assertFalse((self.runtime_root / "read_models").exists())

    def test_dashboard_bundle_export_rejects_cache_writes_before_side_effects(self) -> None:
        bundle_dir = self.tmp_path / "web_bundle_cache_write"
        read_models_root = self.runtime_root / "read_models"
        before_streams = self.event_repo.load_all_streams("2026-04-30")
        before_state = self.state_path.read_text(encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "must not write activity cache"):
            run_ai_main_selection_dashboard_command(
                {
                    **self._command(),
                    "action": DASHBOARD_ACTION_EXPORT_BUNDLE,
                    "activity_cache_mode": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
                    "bundle_output_dir": str(bundle_dir),
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertFalse(bundle_dir.exists())
        self.assertFalse(read_models_root.exists())
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertEqual(self.state_path.read_text(encoding="utf-8"), before_state)

    def test_dashboard_bundle_export_requires_output_before_cache_build(self) -> None:
        read_models_root = self.runtime_root / "read_models"
        before_streams = self.event_repo.load_all_streams("2026-04-30")
        before_state = self.state_path.read_text(encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "output_dir is required"):
            run_ai_main_selection_dashboard_command(
                {
                    **self._command(),
                    "action": DASHBOARD_ACTION_EXPORT_BUNDLE,
                    "activity_cache_mode": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertFalse(read_models_root.exists())
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertEqual(self.state_path.read_text(encoding="utf-8"), before_state)

    def test_main_selection_command_exposes_dashboard_bundle_action_without_bridge(self) -> None:
        bundle_dir = self.tmp_path / "compat_bundle"
        with (
            patch("wyckoff_quant.interfaces.ai_main_selection.AgentRuntimeStore") as store_cls,
            patch("wyckoff_quant.interfaces.agent_trading_bridge.AgentTradingBridge") as bridge_cls,
        ):
            result = run_ai_main_selection_command(
                {
                    **self._command(),
                    "action": DASHBOARD_ACTION_EXPORT_BUNDLE,
                    "bundle_output_dir": str(bundle_dir),
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        store_cls.assert_not_called()
        bridge_cls.assert_not_called()
        self.assertEqual(result["action"], DASHBOARD_ACTION_EXPORT_BUNDLE)
        self.assertTrue((bundle_dir / "manifest.json").exists())

    def test_malformed_dashboard_command_does_not_mutate_streams_or_ledger(self) -> None:
        before_streams = self.event_repo.load_all_streams("2026-04-30")
        before_state = self.state_path.read_text(encoding="utf-8")
        read_models_root = self.runtime_root / "read_models"

        with self.assertRaisesRegex(ValueError, "position_scope"):
            run_ai_main_selection_dashboard_command(
                {
                    **self._command(),
                    "activity_cache_mode": "build_and_save",
                    "position_scope": "../private",
                },
                runtime_root=self.runtime_root,
                quote_provider=self.quote_provider,
                list_agents_fn=fake_list_agents,
            )

        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertEqual(self.state_path.read_text(encoding="utf-8"), before_state)
        self.assertFalse(read_models_root.exists())

    def test_cached_mode_can_read_saved_activity(self) -> None:
        built = run_ai_main_selection_dashboard_command(
            {**self._command(), "activity_cache_mode": "build_and_save"},
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )
        cached = run_ai_main_selection_dashboard_command(
            {**self._command(), "action": "get_dashboard_snapshot", "activity_cache_mode": "cached"},
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        self.assertTrue(built["activity_cache"]["saved"])
        self.assertTrue(cached["activity_cache"]["hit"])
        self.assertEqual(cached["action"], "get_dashboard_snapshot")
        self.assertEqual(cached["dashboard_snapshot"]["activity_timeline"], built["dashboard_snapshot"]["activity_timeline"])

    def test_dashboard_cli_outputs_prompt_json_and_static_html(self) -> None:
        from wyckoff_quant.scripts.main_selection_dashboard import main as dashboard_cli_main

        json_out = self.tmp_path / "dashboard.json"
        html_out = self.tmp_path / "dashboard.html"
        bundle_out = self.tmp_path / "dashboard_bundle"
        readiness_file = self.tmp_path / "readiness.json"
        rehearsal_file = self.tmp_path / "rehearsal.json"
        readiness_file.write_text(
            json.dumps({"readiness_snapshot": self._readiness_snapshot()}),
            encoding="utf-8",
        )
        rehearsal_file.write_text(
            json.dumps({"report": self._rehearsal_snapshot()}),
            encoding="utf-8",
        )
        empty_state_path = self.tmp_path / "paper_trading" / "empty_state.json"
        old_argv = sys.argv
        buffer = io.StringIO()
        try:
            sys.argv = [
                "main_selection_dashboard.py",
                "--runtime-root",
                str(self.runtime_root),
                "--state-path",
                str(empty_state_path),
                "--trade-date",
                "2026-04-30",
                "--position-scope",
                "all",
                "--readiness-snapshot-file",
                str(readiness_file),
                "--rehearsal-snapshot-file",
                str(rehearsal_file),
                "--format",
                "prompt",
                "--json-out",
                str(json_out),
                "--html-out",
                str(html_out),
                "--bundle-out",
                str(bundle_out),
            ]
            with contextlib.redirect_stdout(buffer):
                exit_code = dashboard_cli_main()
        finally:
            sys.argv = old_argv

        self.assertEqual(exit_code, 0)
        self.assertIn("主策 dashboard 2026-04-30", buffer.getvalue())
        self.assertIn("readiness: executable 1", buffer.getvalue())
        self.assertIn("rehearsal: would_block", buffer.getvalue())
        payload = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(payload["interface_version"], DASHBOARD_COMMAND_INTERFACE_VERSION)
        self.assertEqual(payload["dashboard_snapshot"]["readiness"]["candidate_count"], 1)
        self.assertEqual(payload["dashboard_snapshot"]["rehearsal"]["candidate_count"], 2)
        html_text = html_out.read_text(encoding="utf-8")
        self.assertIn("activity-health", html_text)
        self.assertNotIn("latest-operations", html_text)
        self.assertIn("readiness-summary", html_text)
        self.assertIn("主策卡片", html_text)
        self.assertNotIn("positions-pnl", html_text)
        self.assertNotIn("rehearsal-summary", html_text)
        self.assertIn("main-selection-dashboard-snapshot/v1", html_text)
        manifest = json.loads((bundle_out / "manifest.json").read_text(encoding="utf-8"))
        bundled_dashboard = json.loads((bundle_out / "dashboard.json").read_text(encoding="utf-8"))
        bundled_html = (bundle_out / "index.html").read_text(encoding="utf-8")
        self.assertEqual(manifest["interface_version"], DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION)
        self.assertEqual(bundled_dashboard["readiness"]["candidate_count"], 1)
        self.assertEqual(bundled_dashboard["rehearsal"]["candidate_count"], 2)
        self.assertIn("readiness-summary", bundled_html)
        self.assertNotIn("latest-operations", bundled_html)
        self.assertNotIn("rehearsal-summary", bundled_html)

    def test_dashboard_cli_redacts_missing_readiness_file_path(self) -> None:
        from wyckoff_quant.scripts.main_selection_dashboard import main as dashboard_cli_main

        missing_path = self.tmp_path / "private" / "readiness.json"
        old_argv = sys.argv
        buffer = io.StringIO()
        try:
            sys.argv = [
                "main_selection_dashboard.py",
                "--runtime-root",
                str(self.runtime_root),
                "--state-path",
                str(self.state_path),
                "--readiness-snapshot-file",
                str(missing_path),
            ]
            with contextlib.redirect_stderr(buffer):
                exit_code = dashboard_cli_main()
        finally:
            sys.argv = old_argv

        self.assertEqual(exit_code, 1)
        stderr = buffer.getvalue()
        self.assertIn("输入文件不存在或不可读取", stderr)
        self.assertNotIn(str(missing_path), stderr)
        self.assertNotIn(str(self.tmp_path), stderr)

    def test_dashboard_api_redacts_missing_snapshot_file_paths(self) -> None:
        cases = (
            ("readiness_snapshot_file", self.tmp_path / "private" / "readiness.json"),
            ("rehearsal_snapshot_file", self.tmp_path / "private" / "rehearsal.json"),
            (
                "readiness_phase_payload_file",
                self.tmp_path / "private" / "phase_payload.json",
            ),
        )
        for key, missing_path in cases:
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "input file") as context:
                    run_ai_main_selection_dashboard_command(
                        {**self._command(), key: str(missing_path)},
                        runtime_root=self.runtime_root,
                        quote_provider=self.quote_provider,
                        list_agents_fn=fake_list_agents,
                    )
                error_text = str(context.exception)
                self.assertNotIn(str(missing_path), error_text)
                self.assertNotIn(str(self.tmp_path), error_text)

    def test_dashboard_command_redacts_path_like_top_level_trade_date(self) -> None:
        private_trade_date = str(self.tmp_path / "private" / "date.json")

        result = run_ai_main_selection_dashboard_command(
            {**self._command(), "trade_date": private_trade_date},
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertEqual(result["trade_date"], "")
        self.assertEqual(result["dashboard_snapshot"]["trade_date"], "")
        self.assertNotIn(private_trade_date, serialized)
        self.assertNotIn(str(self.tmp_path), serialized)

    def test_dashboard_cli_redacts_missing_rehearsal_file_path(self) -> None:
        from wyckoff_quant.scripts.main_selection_dashboard import main as dashboard_cli_main

        missing_path = self.tmp_path / "private" / "rehearsal.json"
        old_argv = sys.argv
        buffer = io.StringIO()
        try:
            sys.argv = [
                "main_selection_dashboard.py",
                "--runtime-root",
                str(self.runtime_root),
                "--state-path",
                str(self.state_path),
                "--rehearsal-snapshot-file",
                str(missing_path),
            ]
            with contextlib.redirect_stderr(buffer):
                exit_code = dashboard_cli_main()
        finally:
            sys.argv = old_argv

        self.assertEqual(exit_code, 1)
        stderr = buffer.getvalue()
        self.assertIn("输入文件不存在或不可读取", stderr)
        self.assertNotIn(str(missing_path), stderr)
        self.assertNotIn(str(self.tmp_path), stderr)


if __name__ == "__main__":
    unittest.main()
