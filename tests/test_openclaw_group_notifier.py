import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from wyckoff_quant.interfaces.openclaw_group_notifier import OpenClawGroupNotifier


class FakeSender:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def __call__(self, text: str) -> dict[str, Any]:
        self.messages.append(text)
        return {"message_id": f"msg-{len(self.messages)}"}


class FakeImageUploader:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def __call__(self, path: Path) -> str:
        self.paths.append(str(path))
        return "img_key_123"


class FakeImageSender:
    def __init__(self) -> None:
        self.keys: list[str] = []

    def __call__(self, image_key: str) -> dict[str, Any]:
        self.keys.append(image_key)
        return {"message_id": f"img-{len(self.keys)}"}


class FakeFileUploader:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def __call__(self, path: Path) -> str:
        self.paths.append(str(path))
        return "file_key_123"


class FakeFileSender:
    def __init__(self) -> None:
        self.keys: list[str] = []

    def __call__(self, file_key: str) -> dict[str, Any]:
        self.keys.append(file_key)
        return {"message_id": f"file-{len(self.keys)}"}


class OpenClawGroupNotifierTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.runtime_root = self.root / "runtime" / "selection_agents"
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.openclaw_home = self.root / ".openclaw"
        self.openclaw_home.mkdir(parents=True, exist_ok=True)
        (self.openclaw_home / "openclaw.json").write_text(
            json.dumps(
                {
                    "channels": {
                        "feishu": {
                            "accounts": {
                                "main": {
                                    "appId": "fake_app",
                                    "appSecret": "dummy",
                                    "domain": "https://open.feishu.cn",
                                }
                            }
                        }
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.root / "runtime" / "openclaw_group_target.json").write_text(
            json.dumps(
                {
                    "enabled": True,
                    "account_id": "main",
                    "chat_id": "oc_test_group",
                    "openclaw_home": str(self.openclaw_home),
                    "blackbox_mode": "agent_isolated_outbound_only",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.sender = FakeSender()
        self.image_uploader = FakeImageUploader()
        self.image_sender = FakeImageSender()
        self.file_uploader = FakeFileUploader()
        self.file_sender = FakeFileSender()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_from_runtime_root_builds_notifier_and_writes_phase_outbox(self) -> None:
        notifier = OpenClawGroupNotifier.from_runtime_root(
            self.runtime_root,
            sender=self.sender,
            image_uploader=self.image_uploader,
            image_sender=self.image_sender,
            file_uploader=self.file_uploader,
            file_sender=self.file_sender,
        )
        assert notifier is not None
        result = notifier.notify_phase_result(
            {
                "agent_id": "wyckoff",
                "agent_name": "wyckoff",
                "phase": "selection",
                "trade_date": "2026-04-07",
                "status": "ok",
                "public_summary": "盘前偏向继续观察白马与趋势强化。",
                "metadata": {
                    "intel_posture": "balanced",
                    "intel_used": ["pizza_index", "sse_etf_tracker"],
                },
                "candidates": [
                    {
                        "symbol": "600519.SH",
                        "entry_plan": "buy_at_open",
                        "risk_level": "medium",
                        "suggested_position_pct": 0.15,
                        "metadata": {},
                    }
                ],
            }
        )
        self.assertEqual(result["status"], "suppressed")
        self.assertEqual(len(self.sender.messages), 0)

    def test_notify_bridge_actions_suppresses_text_trade_messages(self) -> None:
        notifier = OpenClawGroupNotifier.from_runtime_root(
            self.runtime_root,
            sender=self.sender,
            image_uploader=self.image_uploader,
            image_sender=self.image_sender,
            file_uploader=self.file_uploader,
            file_sender=self.file_sender,
        )
        assert notifier is not None
        records = notifier.notify_bridge_actions(
            {
                "phase": "close_review",
                "trade_date": "2026-04-07",
                "results": [
                    {
                        "agent_id": "chan",
                        "agent_name": "chan",
                        "public_summary": "收盘前保留一只强势候选。",
                    }
                ],
            },
            {
                "phase": "close_review",
                "trade_date": "2026-04-07",
                "bridge_actions": [
                    {
                        "agent_id": "chan",
                        "symbol": "600056.SH",
                        "op": "buy",
                        "status": "ok",
                        "order": {
                            "symbol": "600056.SH",
                            "code": "600056",
                            "name": "中国医药",
                            "quantity": 700,
                            "fill_price": 11.3357,
                        },
                    }
                ],
                "agent_reports": {
                    "chan": {
                        "strategy": {
                            "positions": [
                                {
                                    "symbol": "600056.SH",
                                    "name": "中国医药",
                                    "quantity": 700,
                                    "sellable_quantity": 700,
                                }
                            ]
                        },
                        "exploration": {"available": False},
                    }
                },
            },
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "suppressed")
        self.assertIn("仅发送主策持仓图", records[0]["reason"])
        self.assertEqual(len(self.sender.messages), 0)

    def test_notify_agent_portfolio_card_writes_public_outbox(self) -> None:
        notifier = OpenClawGroupNotifier.from_runtime_root(
            self.runtime_root,
            sender=self.sender,
            image_uploader=self.image_uploader,
            image_sender=self.image_sender,
            file_uploader=self.file_uploader,
            file_sender=self.file_sender,
        )
        assert notifier is not None
        report_dir = self.root / "runtime" / "reports" / "agent_portfolio_cards" / "2026-04-07" / "review"
        report_dir.mkdir(parents=True, exist_ok=True)
        image_path = report_dir / "chan.png"
        image_path.write_bytes(b"fakepng")
        manifest_path = report_dir / "chan.json"
        manifest_path.write_text(json.dumps({"hello": "world"}, ensure_ascii=False), encoding="utf-8")
        record = notifier.notify_agent_portfolio_card(
            {
                "agent_id": "chan",
                "trade_date": "2026-04-07",
                "phase": "review",
                "summary_text": "主策二号·缠策",
                "image_path": str(image_path),
                "manifest_path": str(manifest_path),
            }
        )
        self.assertEqual(record["status"], "ok")
        self.assertEqual(record["image_key"], "img_key_123")
        self.assertEqual(self.image_sender.keys, ["img_key_123"])
        outbox = (
            self.root
            / "runtime"
            / "reports"
            / "agent_portfolio_cards"
            / "outbox"
            / "2026-04-07.jsonl"
        )
        self.assertTrue(outbox.exists())
        payload = json.loads(outbox.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(payload["kind"], "agent_portfolio_card")
        self.assertEqual(payload["message_id"], "img-1")

    def test_notify_file_uploads_and_writes_public_outbox(self) -> None:
        notifier = OpenClawGroupNotifier.from_runtime_root(
            self.runtime_root,
            sender=self.sender,
            image_uploader=self.image_uploader,
            image_sender=self.image_sender,
            file_uploader=self.file_uploader,
            file_sender=self.file_sender,
        )
        assert notifier is not None
        report_path = self.root / "runtime" / "reports" / "charts" / "weekly_bundle.zip"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_bytes(b"zip")

        record = notifier.notify_file(
            agent_id="charts_report",
            trade_date="2026-04-11",
            phase="weekly_report",
            file_path=report_path,
            title="周报",
            payload={"week_key": "2026-W15"},
        )

        self.assertEqual(record["status"], "ok")
        self.assertEqual(record["file_key"], "file_key_123")
        self.assertEqual(self.file_sender.keys, ["file_key_123"])
        outbox = (
            self.root
            / "runtime"
            / "reports"
            / "group_portfolio_cards"
            / "outbox"
            / "2026-04-11.jsonl"
        )
        self.assertTrue(outbox.exists())
        payload = json.loads(outbox.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(payload["kind"], "file_message")
        self.assertEqual(payload["message_id"], "file-1")


if __name__ == "__main__":
    unittest.main()
