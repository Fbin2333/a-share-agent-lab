from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.interfaces.ai_group_intel_sentinel import (
    run_ai_group_intel_sentinel_command,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="群情报哨兵 blackbox CLI。")
    parser.add_argument(
        "--payload",
        help='JSON 字符串，例如 \'{"action":"run_auto"}\'',
    )
    parser.add_argument(
        "--state-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="运行状态目录。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或简短文本。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    command = json.loads(args.payload) if args.payload else {"action": "run_auto"}
    result = run_ai_group_intel_sentinel_command(
        command,
        runtime_root=args.state_root,
    )
    if args.format == "prompt":
        print(
            f"alerts={len(result.get('alerts', []))} "
            f"mentions={len(result.get('mention_replies', []))} "
            f"etf_reports={len(result.get('daily_etf_reports', []))}"
        )
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
