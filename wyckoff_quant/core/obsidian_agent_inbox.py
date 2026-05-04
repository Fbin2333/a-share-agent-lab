from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wyckoff_quant.core.agent_data_requests import AgentDataRequestStore, DataRequest
from wyckoff_quant.core.chain_data_requests import ChainDataRequestStore
from wyckoff_quant.core.time_utils import now_iso as _now_iso


WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_INBOX_PATH = (
    WORKSPACE_ROOT / "aidate" / "10-你的空间" / "wyckoff-agent-收件箱.md"
)


def _json_inline(payload: dict[str, Any]) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if len(text) <= 160:
        return text
    return text[:157] + "..."


class ObsidianAgentInbox:
    def __init__(
        self,
        *,
        runtime_root: str | Path,
        inbox_path: str | Path = DEFAULT_INBOX_PATH,
    ) -> None:
        self.runtime_root = Path(runtime_root)
        self.inbox_path = Path(inbox_path)

    def sync(self) -> Path:
        pending = self._load_status("pending")
        fulfilled = self._load_status("fulfilled")
        rejected = self._load_status("rejected")

        lines: list[str] = [
            "# Wyckoff Agent 收件箱",
            "",
            f"最后同步：`{_now_iso()}`",
            "",
            "这里汇总 wyckoff 项目里各 agent 主动提出、需要你处理的请求。",
            "当前来源：`runtime/agent_data_requests/`。",
            "",
            "## 概览",
            "",
            f"- 待处理：{len(pending)}",
            f"- 已完成：{len(fulfilled)}",
            f"- 已拒绝：{len(rejected)}",
            "",
        ]
        lines.extend(self._section("待处理", pending, checkbox=True))
        lines.extend(self._section("已完成", fulfilled, checkbox=False))
        lines.extend(self._section("已拒绝", rejected, checkbox=False))

        self.inbox_path.parent.mkdir(parents=True, exist_ok=True)
        self.inbox_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        return self.inbox_path

    def _load_status(self, status: str) -> list[DataRequest]:
        global_store = AgentDataRequestStore(self.runtime_root)
        chain_store = ChainDataRequestStore(self.runtime_root)
        if status == "pending":
            primary = global_store.list_pending()
            legacy = chain_store.list_pending()
        elif status == "fulfilled":
            primary = global_store.list_fulfilled()
            legacy = chain_store.list_fulfilled()
        elif status == "rejected":
            primary = global_store.list_rejected()
            legacy = chain_store.list_rejected()
        else:
            raise ValueError(f"unknown status: {status}")
        merged: dict[str, DataRequest] = {item.request_id: item for item in primary}
        for item in legacy:
            merged.setdefault(item.request_id, item)
        return sorted(
            merged.values(),
            key=lambda item: (item.created_at, item.request_id),
        )

    def _section(
        self,
        title: str,
        records: list[DataRequest],
        *,
        checkbox: bool,
    ) -> list[str]:
        lines = [f"## {title}", ""]
        if not records:
            lines.append("- 无")
            lines.append("")
            return lines
        for item in records:
            prefix = "- [ ]" if checkbox else "-"
            lines.append(
                f"{prefix} `{item.request_id}` | `{item.requested_by}` | "
                f"`{item.data_type}` | priority=`{item.priority}`"
            )
            lines.append(f"  created_at: `{item.created_at}`")
            lines.append(f"  status: `{item.status}`")
            if item.params:
                lines.append(f"  params: `{_json_inline(item.params)}`")
            if item.notes:
                lines.append(f"  notes: {item.notes}")
            lines.append("")
        return lines
