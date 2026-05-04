from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from wyckoff_quant.core.discussion_engine import DiscussionEngine


class StubDiscussionEngine(DiscussionEngine):
    def __init__(self, runtime_root: str | Path) -> None:
        super().__init__(runtime_root)
        self.call_count = 0

    def _call_llm(self, system: str, user: str) -> str:
        self.call_count += 1
        if self.call_count == 1:
            return json.dumps(
                {
                    "consensus": ["放量突破后需要次日确认"],
                    "disputes": ["情绪权重是否应该降级"],
                    "suggestions_by_agent": {"wyckoff": ["降低弱势环境开盘仓位"]},
                    "graduation_candidates": [],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "wyckoff": {
                    "absorbed": ["弱势环境先降开盘仓位"],
                    "rejected": [],
                    "will_try": "下轮 selection 降低开盘仓位",
                }
            },
            ensure_ascii=False,
        )


class FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeHTTPResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class DiscussionEngineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tmp.name) / "runtime"
        self.today = date.today().isoformat()
        self.registry_path = (
            self.runtime_root / "selection_agents" / "league" / "registry.json"
        )
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry_path.write_text(
            json.dumps(
                {
                    "wyckoff": {
                        "agent_id": "wyckoff",
                        "display_name": "主策一号",
                        "status": "rookie",
                        "current_capital": 100000.0,
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        entry_path = (
            self.runtime_root
            / "shared_notebook"
            / "entries"
            / self.today
            / "wyckoff.json"
        )
        entry_path.parent.mkdir(parents=True, exist_ok=True)
        entry_path.write_text(
            json.dumps(
                {
                    "agent_id": "wyckoff",
                    "trade_date": self.today,
                    "observation": {"what_i_noticed": "弱势环境开盘胜率下降"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_reads_selection_agent_league_and_writes_awards_there(self) -> None:
        engine = StubDiscussionEngine(self.runtime_root)

        result = engine.run_discussion(trade_date=self.today)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["participating_agents"], ["wyckoff"])
        self.assertEqual(result["notification"]["status"], "skipped")
        self.assertFalse((self.runtime_root / "league" / "registry.json").exists())

        registry = json.loads(self.registry_path.read_text(encoding="utf-8"))
        self.assertEqual(registry["wyckoff"]["current_capital"], 102000.0)

        awards_path = (
            self.runtime_root
            / "selection_agents"
            / "league"
            / "discussion_awards.jsonl"
        )
        awards = [
            json.loads(line)
            for line in awards_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(awards[0]["agent_id"], "wyckoff")
        self.assertEqual(awards[0]["amount"], 2000)

        discussion_path = (
            self.runtime_root / "shared_notebook" / "discussions" / f"{self.today}.json"
        )
        self.assertTrue(discussion_path.exists())

        insights_path = (
            self.runtime_root / "agent_skills" / "wyckoff" / "absorbed_insights.json"
        )
        insights = json.loads(insights_path.read_text(encoding="utf-8"))
        self.assertEqual(insights, ["弱势环境先降开盘仓位"])
        discussion_memory_path = (
            self.runtime_root / "agent_skills" / "wyckoff" / "discussion_memory.json"
        )
        discussion_memory = json.loads(discussion_memory_path.read_text(encoding="utf-8"))
        self.assertEqual(discussion_memory["last_discussion_date"], self.today)
        self.assertEqual(
            discussion_memory["absorbed"][0]["text"],
            "弱势环境先降开盘仓位",
        )
        self.assertEqual(
            discussion_memory["will_try"][0]["text"],
            "下轮 selection 降低开盘仓位",
        )
        self.assertEqual(
            discussion_memory["open_hypotheses"][0]["hypothesis"],
            "下轮 selection 降低开盘仓位",
        )

    def test_missing_llm_key_does_not_award_or_mark_discussion_done(self) -> None:
        engine = DiscussionEngine(self.runtime_root)

        with mock.patch.dict(
            os.environ,
            {
                "ANTHROPIC_API_KEY": "",
                "DEEPSEEK_API_KEY": "",
                "WYCKOFF_DISCUSSION_PROVIDER": "",
            },
            clear=False,
        ):
            result = engine.run_discussion(trade_date=self.today)

        self.assertEqual(result["status"], "llm_unavailable")
        self.assertIn("ANTHROPIC_API_KEY", result["error"])
        self.assertFalse(
            (
                self.runtime_root
                / "selection_agents"
                / "league"
                / "discussion_awards.jsonl"
            ).exists()
        )
        self.assertFalse(
            (
                self.runtime_root
                / "shared_notebook"
                / "discussions"
                / f"{self.today}.json"
            ).exists()
        )
        registry = json.loads(self.registry_path.read_text(encoding="utf-8"))
        self.assertEqual(registry["wyckoff"]["current_capital"], 100000.0)

    def test_deepseek_provider_uses_openai_compatible_json_response(self) -> None:
        engine = DiscussionEngine(self.runtime_root)
        first_response = FakeHTTPResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "consensus": ["弱势环境减少开盘冲动"],
                                    "disputes": [],
                                    "suggestions_by_agent": {
                                        "wyckoff": ["只在量价确认后提高仓位"]
                                    },
                                    "graduation_candidates": [],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }
        )
        second_response = FakeHTTPResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "wyckoff": {
                                        "absorbed": ["量价确认前不提高仓位"],
                                        "rejected": [],
                                        "will_try": "下周观察弱势环境仓位",
                                    }
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }
        )

        with mock.patch.dict(
            os.environ,
            {
                "WYCKOFF_DISCUSSION_PROVIDER": "deepseek",
                "DEEPSEEK_API_KEY": "test-key",
                "WYCKOFF_DISCUSSION_MODEL": "deepseek-v4-flash",
            },
            clear=False,
        ), mock.patch(
            "wyckoff_quant.core.discussion_engine.urllib.request.urlopen",
            side_effect=[first_response, second_response],
        ) as urlopen_mock:
            result = engine.run_discussion(trade_date=self.today)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(urlopen_mock.call_count, 2)
        request = urlopen_mock.call_args_list[0].args[0]
        self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
        request_payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request_payload["model"], "deepseek-v4-flash")
        self.assertEqual(request_payload["response_format"], {"type": "json_object"})
        self.assertEqual(request_payload["thinking"], {"type": "disabled"})
        insights_path = (
            self.runtime_root / "agent_skills" / "wyckoff" / "absorbed_insights.json"
        )
        insights = json.loads(insights_path.read_text(encoding="utf-8"))
        self.assertEqual(insights, ["量价确认前不提高仓位"])
        discussion_memory = json.loads(
            (
                self.runtime_root / "agent_skills" / "wyckoff" / "discussion_memory.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(discussion_memory["last_suggestions"][0]["text"], "只在量价确认后提高仓位")
        self.assertEqual(discussion_memory["will_try"][0]["text"], "下周观察弱势环境仓位")


if __name__ == "__main__":
    unittest.main()
