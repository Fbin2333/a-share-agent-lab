import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.agents.main_selection_web_static_publish import (
    build_continuous_paper_order_signature,
    publish_main_selection_web_static_bundle,
)


class MainSelectionWebStaticPublishTest(unittest.TestCase):
    def _state(self) -> dict[str, object]:
        return {
            "store_version": "continuous-paper-trading-store/v1",
            "strategies": {
                "wyckoff": {
                    "orders": [
                        {
                            "order_id": "order-1",
                            "side": "buy",
                            "symbol": "600000.SH",
                            "quantity": 500,
                            "fill_price": 10.0,
                            "filled_at": "2026-05-04T09:31:00+08:00",
                            "fees_paid": 5,
                        }
                    ]
                },
                "chan": {
                    "orders": [
                        {
                            "order_id": "order-2",
                            "side": "observe",
                            "symbol": "000001.SZ",
                            "quantity": 0,
                        }
                    ]
                },
            },
        }

    def test_order_signature_only_tracks_buy_sell_order_refs(self) -> None:
        signature = build_continuous_paper_order_signature(self._state())
        self.assertEqual(signature["order_count"], 1)
        self.assertEqual(signature["latest_order"]["account_id"], "wyckoff")
        self.assertEqual(signature["latest_order"]["side"], "buy")
        serialized = json.dumps(signature, ensure_ascii=False)
        self.assertNotIn("fees_paid", serialized)

    def test_publish_skips_when_order_signature_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state_path = base / "state.json"
            signature_path = base / "signature.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")
            current = build_continuous_paper_order_signature(self._state())
            signature_path.write_text(json.dumps(current), encoding="utf-8")

            with patch(
                "wyckoff_quant.agents.main_selection_web_static_publish.run_ai_main_selection_dashboard_command",
                side_effect=AssertionError("unchanged orders should not rebuild bundle"),
            ):
                result = publish_main_selection_web_static_bundle(
                    runtime_root=base / "selection_agents",
                    state_path=state_path,
                    bundle_dir=base / "bundle",
                    signature_file=signature_path,
                    only_if_order_changed=True,
                    remote_host="203.0.113.10",
                )

        self.assertEqual(result["status"], "skipped")
        self.assertFalse(result["published"])

    def test_publish_builds_bundle_and_promotes_remote_when_order_changed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state_path = base / "state.json"
            signature_path = base / "signature.json"
            bundle_dir = base / "bundle"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")
            commands: list[list[str]] = []

            def fake_runner(args):
                commands.append(list(args))
                class Completed:
                    stdout = ""
                    stderr = ""
                    returncode = 0
                return Completed()

            fake_dashboard_result = {
                "web_bundle": {
                    "manifest": {
                        "interface_version": "main-selection-dashboard-web-bundle/v1",
                        "generated_at": "2026-05-04T09:32:00+08:00",
                        "trade_date": "2026-05-04",
                        "files": [
                            {"path": "dashboard.json"},
                            {"path": "index.html"},
                        ],
                    }
                }
            }
            with patch(
                "wyckoff_quant.agents.main_selection_web_static_publish.run_ai_main_selection_dashboard_command",
                return_value=fake_dashboard_result,
            ):
                result = publish_main_selection_web_static_bundle(
                    runtime_root=base / "selection_agents",
                    state_path=state_path,
                    bundle_dir=bundle_dir,
                    signature_file=signature_path,
                    only_if_order_changed=True,
                    remote_host="203.0.113.10",
                    remote_user="root",
                    remote_root="/var/www/wyckoff-quant-console",
                    ssh_key=base / "id_ed25519",
                    runner=fake_runner,
                )
            self.assertTrue(signature_path.exists())

        self.assertEqual(result["status"], "published")
        self.assertTrue(result["published"])
        self.assertEqual(result["remote"]["remote_ref"], "wyckoff_web_ops_static_current")
        flattened = "\n".join(" ".join(command) for command in commands)
        self.assertIn("rsync", flattened)
        self.assertIn("ln -sfn", flattened)


if __name__ == "__main__":
    unittest.main()
