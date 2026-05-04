#!/usr/bin/env python3
"""
第三层主线识别 CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.interfaces.ai_mainline_router import (
    collect_mainline_router,
    load_cached_mainline_router,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="第三层主线识别与清晰度工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="运行固定 query 词库并生成主线报告")
    collect.add_argument("--trade-date", help="指定交易日，默认今天")
    collect.add_argument("--limit", type=int, default=200, help="每条 query 拉取的候选数量上限")
    collect.add_argument("--top-sector-count", type=int, default=8, help="自动采样板块数量")
    collect.add_argument("--component-limit", type=int, default=120, help="单个板块样本查询上限")
    collect.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 文本",
    )
    collect.add_argument("--json-out", metavar="FILE", help="额外写出结构化 JSON")
    collect.add_argument("--no-persist", action="store_true", help="不刷新 runtime/mainline_router 缓存")
    collect.add_argument("--no-auto-components", action="store_true", help="不自动采样板块成分股")

    show = subparsers.add_parser("show", help="读取已缓存的主线报告")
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
        result = collect_mainline_router(
            runtime_root=runtime_root,
            trade_date=args.trade_date,
            limit=args.limit,
            top_sector_count=args.top_sector_count,
            component_limit=args.component_limit,
            auto_collect_components=not args.no_auto_components,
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
        result = load_cached_mainline_router(runtime_root=runtime_root, trade_date=args.trade_date)
        if not result:
            print("当前没有可用的主线缓存。", file=sys.stderr)
            return 1
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
