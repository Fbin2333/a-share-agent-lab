#!/usr/bin/env python3
"""
Main-selection activity read-model CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.interfaces.ai_main_selection_activity import (
    run_ai_main_selection_activity_command,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="查询主策 append-only 活动流 read model。")
    payload_group = parser.add_mutually_exclusive_group()
    payload_group.add_argument(
        "--payload",
        help='JSON 字符串，例如 \'{"action":"build_latest_activity","save":true}\'',
    )
    payload_group.add_argument(
        "--file",
        help="读取 JSON 文件作为命令输入。",
    )
    parser.add_argument("--trade-date", help="指定交易日，格式 YYYY-MM-DD。")
    parser.add_argument(
        "--state-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主选股运行状态目录。",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="最多返回最近多少条活动。",
    )
    parser.add_argument(
        "--cached",
        action="store_true",
        help="只读取已保存的 latest_strategy_activity，不从事件流重建。",
    )
    parser.add_argument(
        "--save",
        action="store_true",
        help="从事件流构建后同步写入 read_models/latest_strategy_activity.json。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 结构或适合直接给 AI / OpenClaw 的文本摘要。",
    )
    parser.add_argument("--json-out", help="把 JSON 结果写到指定文件。")
    return parser


def _load_command(args: argparse.Namespace) -> dict[str, object]:
    if args.file:
        return json.loads(Path(args.file).read_text(encoding="utf-8"))
    if args.payload:
        return json.loads(args.payload)
    if not sys.stdin.isatty():
        raw = sys.stdin.read().strip()
        if raw:
            return json.loads(raw)
    return {
        "action": "get_latest_activity" if args.cached else "build_latest_activity",
        "trade_date": args.trade_date,
        "limit": args.limit,
        "save": args.save,
    }


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = run_ai_main_selection_activity_command(
            _load_command(args),
            runtime_root=args.state_root,
        )
    except Exception as exc:
        error = {"ok": False, "error": str(exc)}
        print(json.dumps(error, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    if args.json_out:
        path = Path(args.json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.format == "prompt":
        print(result.get("prompt_context") or "")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
