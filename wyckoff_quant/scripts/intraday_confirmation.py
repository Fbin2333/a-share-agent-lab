#!/usr/bin/env python3
"""
第四层盘中兑现验证 CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.interfaces.ai_intraday_confirmation import (
    collect_intraday_confirmation,
    load_cached_intraday_confirmation,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="第四层盘中兑现验证工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="采集盘中结构化快照并生成第四层结论")
    collect.add_argument("--trade-date", help="指定交易日，默认今天")
    collect.add_argument(
        "--checkpoint",
        required=True,
        choices=("09:25", "09:35", "10:00"),
        help="盘中检查时点",
    )
    collect.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 文本",
    )
    collect.add_argument("--json-out", metavar="FILE", help="额外写出结构化 JSON")
    collect.add_argument("--no-persist", action="store_true", help="不刷新 runtime/intraday_confirmation_snapshots 缓存")

    show = subparsers.add_parser("show", help="读取已缓存的第四层结论")
    show.add_argument("--trade-date", help="指定交易日，默认 latest")
    show.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="prompt",
        help="输出 JSON 或 prompt 文本",
    )
    return parser


def _write_json_out(path_text: str, payload: dict[str, object]) -> None:
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = REPO_ROOT / "runtime"

    if args.command == "collect":
        result = collect_intraday_confirmation(
            runtime_root=runtime_root,
            trade_date=args.trade_date,
            checkpoint=args.checkpoint,
            persist=not args.no_persist,
        )
        if args.json_out:
            _write_json_out(args.json_out, result)
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "show":
        result = load_cached_intraday_confirmation(runtime_root=runtime_root, trade_date=args.trade_date)
        if not result:
            print("当前没有可用的第四层缓存。", file=sys.stderr)
            return 1
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
