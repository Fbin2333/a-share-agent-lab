import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.core.agent_data_requests import AgentDataRequestStore
from wyckoff_quant.core.chain_data_requests import ChainDataRequestStore
from wyckoff_quant.core.obsidian_agent_inbox import ObsidianAgentInbox


class ObsidianAgentInboxTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tempdir.name) / "runtime"
        self.inbox_path = Path(self.tempdir.name) / "wyckoff-agent-收件箱.md"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_sync_renders_pending_and_fulfilled_requests(self) -> None:
        store = AgentDataRequestStore(self.runtime_root)
        first = store.ensure_request(
            requested_by="wyckoff",
            data_type="macro_snapshot",
            params={"trade_date": "2026-04-13"},
            priority="high",
            notes="需要更稳定的宏观快照",
        )
        second = store.ensure_request(
            requested_by="chain",
            data_type="ths_industry_stock_list",
            params={"query": "储能"},
            priority="medium",
            notes="需要产业链补数",
        )
        store.mark_fulfilled(second.request_id, notes="已补数")

        inbox = ObsidianAgentInbox(
            runtime_root=self.runtime_root,
            inbox_path=self.inbox_path,
        )
        path = inbox.sync()
        self.assertEqual(path, self.inbox_path)
        text = self.inbox_path.read_text(encoding="utf-8")
        self.assertIn("待处理：1", text)
        self.assertIn("已完成：1", text)
        self.assertIn(first.request_id, text)
        self.assertIn(second.request_id, text)

    def test_store_ensure_request_triggers_obsidian_sync(self) -> None:
        with patch(
            "wyckoff_quant.core.obsidian_agent_inbox.ObsidianAgentInbox.sync"
        ) as sync_mock:
            store = AgentDataRequestStore(self.runtime_root)
            store.ensure_request(
                requested_by="wkfnew",
                data_type="etf_snapshot_freshness",
                params={"trade_date": "2026-04-13"},
                notes="ETF 日期连续失配",
            )
        sync_mock.assert_called()

    def test_sync_includes_legacy_chain_requests(self) -> None:
        chain_store = ChainDataRequestStore(self.runtime_root)
        request = chain_store.ensure_request(
            requested_by="chain",
            data_type="ths_concept_list",
            params={"query": "机器人"},
            notes="旧链路遗留请求",
        )
        global_pending = AgentDataRequestStore(self.runtime_root).list_pending()
        pending_path = (
            self.runtime_root
            / "agent_data_requests"
            / "pending"
            / f"{request.request_id}.json"
        )
        pending_path.unlink()
        self.assertEqual(len(global_pending), 1)

        inbox = ObsidianAgentInbox(
            runtime_root=self.runtime_root,
            inbox_path=self.inbox_path,
        )
        inbox.sync()
        text = self.inbox_path.read_text(encoding="utf-8")
        self.assertIn("待处理：1", text)
        self.assertIn(request.request_id, text)


if __name__ == "__main__":
    unittest.main()
