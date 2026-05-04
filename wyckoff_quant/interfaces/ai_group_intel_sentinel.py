from __future__ import annotations

from pathlib import Path
from typing import Any

from wyckoff_quant.agents.group_intel_sentinel import GroupIntelSentinel
from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT


def run_ai_group_intel_sentinel_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    sentinel: GroupIntelSentinel | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    payload = dict(command or {})
    action = str(payload.get("action") or "run_auto").strip().lower()
    sentinel = sentinel or GroupIntelSentinel(runtime_root=runtime_root, **kwargs)

    if action == "run_auto":
        result = sentinel.run_auto()
        result["action"] = action
        return result

    if action == "get_state":
        state = sentinel._load_state()
        return {
            "action": action,
            "agent_id": "intel_sentinel",
            "state": state,
            "state_path": str(sentinel.state_path),
        }

    raise ValueError(f"不支持的情报哨兵 action: {action}")


__all__ = ["run_ai_group_intel_sentinel_command"]
