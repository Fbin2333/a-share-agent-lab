from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.group_intel_sentinel import GroupIntelSentinel


class FailingMentionNotifier:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def notify_custom_message(
        self,
        *,
        agent_id: str,
        trade_date: str,
        phase: str,
        title: str,
        lines: list[str],
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = {
            "agent_id": agent_id,
            "trade_date": trade_date,
            "phase": phase,
            "title": title,
            "lines": list(lines),
            "payload": dict(payload or {}),
            "status": "ok",
            "message_id": f"msg-{len(self.records) + 1}",
        }
        self.records.append(record)
        return record

    def fetch_recent_messages(self, *, page_size: int = 20) -> list[dict[str, Any]]:
        raise RuntimeError("SSL handshake failed")

    def fetch_chat_members(self, *, page_size: int = 50) -> list[dict[str, Any]]:
        return []


def _fixed_now() -> datetime:
    return datetime.fromisoformat("2026-04-23T20:30:00+08:00")


def _fake_etf_snapshot(*, as_of_date: str | None = None) -> dict[str, Any]:
    return {
        "source": "sse_etf_tracker",
        "requested_trade_date": as_of_date,
        "stat_date": "2026-04-22",
        "previous_stat_date": "2026-04-21",
        "signal": "national_team_outflow",
        "total_volume": 9617460.64,
        "total_delta": -73290.0,
        "by_code": [
            {
                "sec_code": "510300",
                "sec_name": "300ETF",
                "delta": -62550.0,
            },
            {
                "sec_code": "510310",
                "sec_name": "HS300ETF",
                "delta": -10260.0,
            },
        ],
    }


class GroupIntelSentinelTest(unittest.TestCase):
    def test_run_auto_keeps_etf_summary_when_mentions_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            notifier = FailingMentionNotifier()
            sentinel = GroupIntelSentinel(
                runtime_root=tempdir,
                notifier=notifier,
                intel_getter=lambda _: {},
                etf_getter=_fake_etf_snapshot,
                now_provider=_fixed_now,
            )

            result = sentinel.run_auto()

            self.assertEqual(len(result["daily_etf_reports"]), 1)
            self.assertEqual(result["mention_replies"], [])
            self.assertEqual(result["daily_etf_reports"][0]["phase"], "daily_etf_summary")
            self.assertEqual(notifier.records[0]["title"], "ETF份额晚报")

            state = json.loads(Path(result["state_path"]).read_text(encoding="utf-8"))
            self.assertEqual(state["last_daily_etf_key"], "2026-04-23:2026-04-22")
            self.assertEqual(state["last_mention_reply_error"]["trade_date"], "2026-04-23")
            self.assertIn("SSL handshake failed", state["last_mention_reply_error"]["error"])


if __name__ == "__main__":
    unittest.main()
