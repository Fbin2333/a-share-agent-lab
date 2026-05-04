from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_agents import DEFAULT_AGENT_RUNTIME_ROOT


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        delete=False,
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temp_path = Path(handle.name)
    temp_path.replace(path)


def _now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class AgentBulletinBoard:
    def __init__(
        self,
        agent_id: str,
        runtime_root: str | Path = DEFAULT_AGENT_RUNTIME_ROOT,
    ) -> None:
        self.agent_id = agent_id
        self.runtime_root = Path(runtime_root)

    @property
    def board_path(self) -> Path:
        return self.runtime_root / self.agent_id / "intel_board" / "board.json"

    def write_note(self, key: str, content: str) -> None:
        board = self.get_board()
        notes = board["notes"]
        now = _now_local()
        existing = notes.get(key, {})
        notes[key] = {
            "content": content,
            "created_at": existing.get("created_at") or now,
            "updated_at": now,
        }
        _write_json_atomic(self.board_path, board)

    def delete_note(self, key: str) -> bool:
        board = self.get_board()
        notes = board["notes"]
        if key not in notes:
            return False
        del notes[key]
        _write_json_atomic(self.board_path, board)
        return True

    def get_board(self) -> dict[str, Any]:
        if not self.board_path.exists():
            return {
                "agent_id": self.agent_id,
                "notes": {},
            }
        return json.loads(self.board_path.read_text(encoding="utf-8"))

    def render_for_ai(self) -> str:
        board = self.get_board()
        notes = board.get("notes", {})
        if not isinstance(notes, dict) or not notes:
            return "留言板为空，尚无宏观见解。"

        sections: list[str] = []
        for key in sorted(notes):
            note = notes.get(key, {})
            updated_at = str(note.get("updated_at") or "未知时间")
            content = str(note.get("content") or "")
            sections.append(f"=== [{key}] (updated: {updated_at}) ===\n{content}")
        return "\n\n".join(sections)

    def list_keys(self) -> list[str]:
        board = self.get_board()
        notes = board.get("notes", {})
        if not isinstance(notes, dict):
            return []
        return sorted(notes.keys())
