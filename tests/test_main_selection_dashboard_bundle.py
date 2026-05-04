from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_dashboard import DASHBOARD_SNAPSHOT_INTERFACE_VERSION
from wyckoff_quant.agents.main_selection_dashboard_bundle import (
    DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
    export_main_selection_dashboard_web_bundle,
)


class MainSelectionDashboardBundleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tempdir.name)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _snapshot(self) -> dict[str, object]:
        return {
            "interface_version": DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:20:00+08:00",
            "sections": ["health", "activity_timeline", "positions"],
            "health": {"activity_count": 0, "position_count": 0},
            "activity_timeline": [
                {
                    "stream": "intents",
                    "type": "strategy_actor_intent_observed",
                    "generated_at": "2026-04-30T10:03:00+08:00",
                    "agent_id": "agent_a",
                    "phase": "review",
                    "symbol": "600000.SH",
                    "side": "buy",
                    "entry_plan": "buy_now",
                }
            ],
            "scheduler": {"summary_count": 0},
            "proposals": {"record_count": 0},
            "readiness": {},
            "intent_rejection_counts": {"intent_count": 0, "rejection_count": 0},
            "positions": {
                "scope": "main",
                "count": 1,
                "items": [
                    {
                        "strategy_id": "agent_a",
                        "symbol": "600000.SH",
                        "name": "Pufa Bank",
                        "quantity": 100,
                        "market_value": 1020,
                        "unrealized_pnl": 12.5,
                    }
                ],
            },
            "pnl_totals": {"cash": 100000, "total_pnl": 0, "total_return_pct": 0},
            "agents": [
                {
                    "agent_id": "agent_a",
                    "agent_name": "A main strategy",
                    "activity_count": 1,
                    "positions_count": 1,
                    "last_status": "ok",
                    "last_operation": {
                        "filled_at": "2026-04-30T10:03:00+08:00",
                        "side": "buy",
                        "symbol": "600000.SH",
                        "name": "Pufa Bank",
                        "quantity": 100,
                    },
                }
            ],
        }

    def test_exports_public_dashboard_json_html_and_manifest(self) -> None:
        bundle_dir = self.tmp_path / "bundle"

        manifest = export_main_selection_dashboard_web_bundle(
            self._snapshot(),
            bundle_dir,
        )

        self.assertEqual(manifest["interface_version"], DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION)
        self.assertEqual(manifest["generated_at"], "2026-04-30T10:20:00+08:00")
        self.assertEqual(manifest["trade_date"], "2026-04-30")
        self.assertEqual(
            manifest["source"]["dashboard_snapshot_contract"],
            DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
        )
        self.assertFalse(manifest["privacy"]["execution_enabled"])
        self.assertTrue((bundle_dir / "dashboard.json").exists())
        self.assertTrue((bundle_dir / "index.html").exists())
        self.assertTrue((bundle_dir / "agents" / "agent-agent-a.html").exists())
        self.assertTrue((bundle_dir / "manifest.json").exists())
        snapshot_payload = json.loads((bundle_dir / "dashboard.json").read_text(encoding="utf-8"))
        manifest_payload = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        html_text = (bundle_dir / "index.html").read_text(encoding="utf-8")
        agent_html_text = (bundle_dir / "agents" / "agent-agent-a.html").read_text(encoding="utf-8")
        self.assertEqual(snapshot_payload["trade_date"], "2026-04-30")
        self.assertEqual(manifest_payload, manifest)
        self.assertIn("activity-health", html_text)
        self.assertIn('href="agents/agent-agent-a.html"', html_text)
        self.assertIn("全部持仓", agent_html_text)
        self.assertIn(
            {"path": "agents/agent-agent-a.html", "kind": "static_agent_detail_html"},
            [{key: item[key] for key in ("path", "kind")} for item in manifest["files"]],
        )
        serialized = json.dumps(
            {
                "manifest": manifest_payload,
                "snapshot": snapshot_payload,
                "html": html_text,
                "agent_html": agent_html_text,
            },
            ensure_ascii=False,
        )
        self.assertNotIn(str(bundle_dir), serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)

    def test_rejects_non_public_snapshot_fields_before_writing(self) -> None:
        bundle_dir = self.tmp_path / "private_bundle"
        snapshot = {
            **self._snapshot(),
            "RuntimeRoot": "redacted",
        }

        with self.assertRaisesRegex(ValueError, "private field"):
            export_main_selection_dashboard_web_bundle(snapshot, bundle_dir)

        self.assertFalse(bundle_dir.exists())

    def test_rejects_private_path_like_values_before_writing(self) -> None:
        bundle_dir = self.tmp_path / "private_text_bundle"
        snapshot = {
            **self._snapshot(),
            "health": {
                "activity_count": 0,
                "position_count": 0,
                "summary": "state_path=/tmp/private_state.json event_id=abc",
            },
        }

        with self.assertRaisesRegex(ValueError, "private value"):
            export_main_selection_dashboard_web_bundle(snapshot, bundle_dir)

        self.assertFalse(bundle_dir.exists())


if __name__ == "__main__":
    unittest.main()
