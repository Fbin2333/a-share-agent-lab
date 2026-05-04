"""
主选股 agent CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.interfaces.selection_agents import (
    list_selection_agents,
    run_selection_agents_phase,
)
from wyckoff_quant.interfaces.main_selection_workflow import (
    run_main_selection_workflow_auto,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="运行主选股 agent 编排流程。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    registry = subparsers.add_parser("list", help="列出当前主选股 agent")
    registry.add_argument(
        "--state-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主选股 agent 运行状态目录。",
    )
    registry.add_argument(
        "--no-shadow",
        action="store_true",
        help="只列出主 agent，不包含 shadow 分支。",
    )
    registry.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或文本摘要。",
    )

    run_phase = subparsers.add_parser("run-phase", help="执行指定 phase")
    run_phase.add_argument(
        "--phase",
        required=True,
        choices=(
            "selection",
            "review",
            "close_review_prep",
            "pre_close_prep",
            "close_review",
            "pre_close_review",
            "reflection",
            "ten_am_review",
            "night_review",
        ),
        help="执行阶段。",
    )
    run_phase.add_argument(
        "--agent",
        action="append",
        default=[],
        help="仅运行指定 agent_id，可重复传入。",
    )
    run_phase.add_argument("--trade-date", help="指定交易日，格式 YYYY-MM-DD。")
    run_phase.add_argument(
        "--state-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主选股 agent 运行状态目录。",
    )
    run_phase.add_argument(
        "--no-shadow",
        action="store_true",
        help="只运行主 agent，不包含 shadow 分支。",
    )
    run_phase.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或文本摘要。",
    )

    auto = subparsers.add_parser("run-auto", help="按当前时间窗口自动执行应运行的 phase")
    auto.add_argument(
        "--agent",
        action="append",
        default=[],
        help="仅运行指定 agent_id，可重复传入。",
    )
    auto.add_argument(
        "--state-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主选股 agent 运行状态目录。",
    )
    auto.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或文本摘要。",
    )

    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "list":
        result = list_selection_agents(
            runtime_root=args.state_root,
            include_shadow=not args.no_shadow,
        )
        if args.format == "prompt":
            print(result["prompt_context"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "run-auto":
        result = run_main_selection_workflow_auto(
            agent_ids=args.agent or None,
            runtime_root=args.state_root,
        )
        if args.format == "prompt":
            print(result["prompt_context"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    result = run_selection_agents_phase(
        args.phase,
        agent_ids=args.agent or None,
        runtime_root=args.state_root,
        trade_date=args.trade_date,
        include_shadow=not args.no_shadow,
    )
    if args.format == "prompt":
        print(result["prompt_context"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
