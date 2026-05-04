from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.core.time_utils import now_iso as _now_iso


@dataclass
class AgentPattern:
    pattern_id: str
    agent_id: str
    created_at: str
    signal_type: str
    condition: str
    outcome: str
    outcome_pct: float
    sample_count: int
    confidence: float
    status: str
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentPattern":
        return cls(
            pattern_id=str(payload.get("pattern_id") or str(uuid.uuid4())),
            agent_id=str(payload.get("agent_id") or ""),
            created_at=str(payload.get("created_at") or _now_iso()),
            signal_type=str(payload.get("signal_type") or ""),
            condition=str(payload.get("condition") or ""),
            outcome=str(payload.get("outcome") or "neutral"),
            outcome_pct=float(payload.get("outcome_pct") or 0.0),
            sample_count=int(payload.get("sample_count") or 0),
            confidence=float(payload.get("confidence") or 0.0),
            status=str(payload.get("status") or "pending"),
            notes=str(payload.get("notes") or ""),
        )


class AgentSkillStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _agent_root(self, agent_id: str) -> Path:
        path = self.root / str(agent_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _patterns_path(self, agent_id: str) -> Path:
        return self._agent_root(agent_id) / "patterns.json"

    def _nudge_log_path(self, agent_id: str) -> Path:
        return self._agent_root(agent_id) / "nudge_log.jsonl"

    def _session_counter_path(self, agent_id: str) -> Path:
        return self._agent_root(agent_id) / "session_counter.json"

    def _base_capability_decisions_path(self, agent_id: str) -> Path:
        return self._agent_root(agent_id) / "base_capability_decisions.json"

    def _base_capability_decision_log_path(self, agent_id: str) -> Path:
        return self._agent_root(agent_id) / "base_capability_decisions.jsonl"

    def load_patterns(self, agent_id: str) -> list[AgentPattern]:
        path = self._patterns_path(agent_id)
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return []
        return [AgentPattern.from_dict(item) for item in payload.get("patterns", []) or []]

    def save_patterns(self, agent_id: str, patterns: list[AgentPattern]) -> Path:
        path = self._patterns_path(agent_id)
        path.write_text(
            json.dumps(
                {"patterns": [item.to_dict() for item in patterns]},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return path

    def append_nudge_log(self, agent_id: str, entry: Mapping[str, Any]) -> Path:
        path = self._nudge_log_path(agent_id)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(entry), ensure_ascii=False) + "\n")
        return path

    def load_base_capability_decisions(self, agent_id: str) -> dict[str, Any]:
        path = self._base_capability_decisions_path(agent_id)
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return dict(payload) if isinstance(payload, Mapping) else {}

    def save_base_capability_decisions(
        self,
        agent_id: str,
        payload: Mapping[str, Any],
    ) -> Path:
        path = self._base_capability_decisions_path(agent_id)
        path.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def append_base_capability_decision_log(
        self,
        agent_id: str,
        payload: Mapping[str, Any],
    ) -> Path:
        path = self._base_capability_decision_log_path(agent_id)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(payload), ensure_ascii=False) + "\n")
        return path

    def get_sessions_since_nudge(self, agent_id: str) -> int:
        path = self._session_counter_path(agent_id)
        if not path.exists():
            return 0
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return 0
        return int(payload.get("sessions_since_nudge") or 0)

    def increment_session_counter(self, agent_id: str) -> int:
        current = self.get_sessions_since_nudge(agent_id) + 1
        self._session_counter_path(agent_id).write_text(
            json.dumps(
                {
                    "agent_id": agent_id,
                    "sessions_since_nudge": current,
                    "updated_at": _now_iso(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return current

    def load_active_experiments(self, agent_id: str) -> list[dict]:
        path = self._agent_root(agent_id) / "active_experiments.json"
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return []
        return payload.get("experiments", [])

    def reset_session_counter(self, agent_id: str) -> Path:
        path = self._session_counter_path(agent_id)
        path.write_text(
            json.dumps(
                {
                    "agent_id": agent_id,
                    "sessions_since_nudge": 0,
                    "updated_at": _now_iso(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return path
