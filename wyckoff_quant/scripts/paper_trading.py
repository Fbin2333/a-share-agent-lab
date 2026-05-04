"""
模拟盘黑箱 CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH
from wyckoff_quant.interfaces.ai_paper_trading import (
    run_ai_paper_trading_command,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="通过单一 JSON 命令调用本地模拟盘黑箱接口。"
    )
    payload_group = parser.add_mutually_exclusive_group()
    payload_group.add_argument(
        "--payload",
        help="JSON 字符串，例如 '{\"action\":\"status\"}'",
    )
    payload_group.add_argument(
        "--file",
        help="读取 JSON 文件作为命令输入。",
    )
    parser.add_argument(
        "--state-path",
        default=str(DEFAULT_STATE_PATH),
        help="模拟盘状态文件路径。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 结构或适合直接给 AI 的文本摘要。",
    )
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
    return {"action": "status"}


def main() -> int:
    args = build_parser().parse_args()
    try:
        command = _load_command(args)
        result = run_ai_paper_trading_command(
            command,
            state_path=args.state_path,
        )
    except Exception as exc:
        error = {
            "ok": False,
            "error": str(exc),
        }
        print(json.dumps(error, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    if args.format == "prompt":
        print(result["prompt_context"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
