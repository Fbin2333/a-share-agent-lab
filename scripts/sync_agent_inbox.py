from __future__ import annotations

import argparse
import sys
from pathlib import Path

_script_dir = Path(__file__).resolve().parent
_project_root = _script_dir.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.obsidian_agent_inbox import DEFAULT_INBOX_PATH, ObsidianAgentInbox


def main() -> None:
    parser = argparse.ArgumentParser(description="把 agent requests 同步到 Obsidian 收件箱")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT.parent),
        help=f"runtime 根目录（默认: {DEFAULT_RUNTIME_ROOT.parent}）",
    )
    parser.add_argument(
        "--inbox-path",
        default=str(DEFAULT_INBOX_PATH),
        help=f"Obsidian 收件箱路径（默认: {DEFAULT_INBOX_PATH}）",
    )
    args = parser.parse_args()

    path = ObsidianAgentInbox(
        runtime_root=Path(args.runtime_root),
        inbox_path=Path(args.inbox_path),
    ).sync()
    print(path)


if __name__ == "__main__":
    main()
