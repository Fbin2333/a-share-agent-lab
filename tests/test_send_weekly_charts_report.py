from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.scripts.send_weekly_charts_report import send_weekly_report


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class SendWeeklyChartsReportTests(unittest.TestCase):
    def test_send_weekly_report_builds_bundle_and_respects_weekly_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            runtime_root = root / "runtime"
            selection_root = runtime_root / "selection_agents"
            output_dir = runtime_root / "reports" / "charts"
            weekly_dir = output_dir / "weekly"
            daily_path = runtime_root / "reports" / "daily_screener" / "latest.json"
            state_path = runtime_root / "paper_trading" / "state.json"

            _write_json(
                daily_path,
                {
                    "trade_date": "2026-04-10",
                    "market_breadth": {"up": 1, "down": 1, "flat": 0, "total": 2},
                    "market_ok": True,
                    "candidate_a": [{"code": "600001", "close": 10.0, "change_pct": 1.2, "stars": ["⭐ A"]}],
                    "combined": [{"code": "600001", "close": 10.0, "change_pct": 1.2, "stars": ["⭐ A"]}],
                },
            )
            _write_json(
                state_path,
                {
                    "updated_at": "2026-04-10T18:00:00+08:00",
                    "strategies": {
                        "alpha": {
                            "display_name": "Alpha",
                            "initial_cash": 100000,
                            "cash": 90000,
                            "realized_pnl": 200,
                            "positions": {},
                            "orders": [],
                        }
                    },
                },
            )
            _write_json(
                selection_root / "league" / "registry.json",
                {
                    "alpha": {"display_name": "Alpha Main"},
                },
            )
            _write_json(
                runtime_root / "openclaw_group_target.json",
                {
                    "enabled": True,
                    "account_id": "main",
                    "chat_id": "oc_test_group",
                    "openclaw_home": str(root / ".openclaw"),
                },
            )
            _write_json(
                root / ".openclaw" / "openclaw.json",
                {
                    "channels": {
                        "feishu": {
                            "accounts": {
                                "main": {
                                    "appId": "fake",
                                    "appSecret": "fake",
                                    "domain": "https://open.feishu.cn",
                                }
                            }
                        }
                    }
                },
            )

            sent_files: list[str] = []

            class FakeNotifier:
                def notify_file(self, **kwargs):
                    sent_files.append(str(kwargs["file_path"]))
                    return {"status": "ok", "message_id": "file-1", "file_key": "file-key"}

            with patch(
                "wyckoff_quant.scripts.send_weekly_charts_report.OpenClawGroupNotifier.from_runtime_root",
                return_value=FakeNotifier(),
            ):
                first = send_weekly_report(
                    daily_report_path=daily_path,
                    state_path=state_path,
                    output_dir=output_dir,
                    selection_runtime_root=selection_root,
                    runtime_root=runtime_root,
                    weekly_dir=weekly_dir,
                    force=False,
                    dry_run=False,
                )
                second = send_weekly_report(
                    daily_report_path=daily_path,
                    state_path=state_path,
                    output_dir=output_dir,
                    selection_runtime_root=selection_root,
                    runtime_root=runtime_root,
                    weekly_dir=weekly_dir,
                    force=False,
                    dry_run=False,
                )

            self.assertTrue(first["sent"])
            self.assertFalse(first["skipped"])
            self.assertEqual(first["week_key"], "2026-W15")
            self.assertEqual(len(sent_files), 1)

            bundle_path = Path(first["bundle_path"])
            self.assertTrue(bundle_path.exists())
            with zipfile.ZipFile(bundle_path) as zf:
                names = sorted(zf.namelist())
            self.assertIn("daily_screener_2026-04-10.html", names)
            self.assertIn("portfolio_2026-04-10.html", names)
            self.assertIn("orders_2026-04-10.html", names)
            self.assertIn("manifest.json", names)

            self.assertTrue(second["skipped"])
            self.assertIn("already sent", second["skip_reason"])

    def test_send_weekly_report_dry_run_skips_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            runtime_root = root / "runtime"
            selection_root = runtime_root / "selection_agents"
            output_dir = runtime_root / "reports" / "charts"
            weekly_dir = output_dir / "weekly"
            daily_path = runtime_root / "reports" / "daily_screener" / "latest.json"
            state_path = runtime_root / "paper_trading" / "state.json"

            _write_json(
                daily_path,
                {
                    "trade_date": "2026-04-11",
                    "market_breadth": {"up": 2, "down": 0, "flat": 0, "total": 2},
                    "market_ok": True,
                    "candidate_a": [],
                    "combined": [],
                },
            )
            _write_json(
                state_path,
                {
                    "updated_at": "2026-04-11T19:00:00+08:00",
                    "strategies": {},
                },
            )

            result = send_weekly_report(
                daily_report_path=daily_path,
                state_path=state_path,
                output_dir=output_dir,
                selection_runtime_root=selection_root,
                runtime_root=runtime_root,
                weekly_dir=weekly_dir,
                force=False,
                dry_run=True,
            )

            self.assertEqual(result["status"], "dry_run")
            self.assertFalse(result["sent"])
            self.assertTrue(Path(result["bundle_path"]).exists())


if __name__ == "__main__":
    unittest.main()
