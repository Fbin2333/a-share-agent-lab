from __future__ import annotations

import argparse
import sys
from pathlib import Path

_script_dir = Path(__file__).resolve().parent
_project_root = _script_dir.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.agent_skill_store import AgentSkillStore


def main() -> None:
    parser = argparse.ArgumentParser(description="查看各 agent 的自主学习模式")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT.parent),
        help=f"runtime 根目录（默认: {DEFAULT_RUNTIME_ROOT.parent}）",
    )
    parser.add_argument(
        "--agent-id",
        help="只查看单个 agent",
    )
    args = parser.parse_args()

    skill_root = Path(args.runtime_root) / "agent_skills"
    store = AgentSkillStore(skill_root.parent)
    if args.agent_id:
        agent_ids = [args.agent_id]
    else:
        if not skill_root.exists():
            print("no agent skills yet")
            return
        agent_ids = sorted(path.name for path in skill_root.iterdir() if path.is_dir())
        if not agent_ids:
            print("no agent skills yet")
            return

    for agent_id in agent_ids:
        patterns = store.load_patterns(agent_id)
        print(f"[{agent_id}] patterns={len(patterns)} sessions_since_nudge={store.get_sessions_since_nudge(agent_id)}")
        for item in patterns:
            print(
                f"- {item.status} | {item.signal_type} | {item.condition} | "
                f"outcome={item.outcome} {item.outcome_pct:+.2f}% | samples={item.sample_count}"
            )


if __name__ == "__main__":
    main()
