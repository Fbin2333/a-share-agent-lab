#!/usr/bin/env python3
"""
第一层市场许可 CLI。

用法：
  python wyckoff_quant/scripts/market_regime.py collect --format prompt
  python wyckoff_quant/scripts/market_regime.py collect --trade-date 2026-04-23 --json-out /tmp/regime.json
  python wyckoff_quant/scripts/market_regime.py show --format prompt
  python wyckoff_quant/scripts/market_regime.py show --trade-date 2026-04-22
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.interfaces.ai_market_regime import (
    collect_market_regime,
    load_cached_market_regime,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="第一层市场许可 / 接力环境工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="运行固定 query 词库并生成市场许可报告")
    collect.add_argument("--trade-date", help="指定交易日，默认今天")
    collect.add_argument("--limit", type=int, default=200, help="每条 query 拉取的候选数量上限")
    collect.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 文本",
    )
    collect.add_argument("--json-out", metavar="FILE", help="额外写出结构化 JSON")
    collect.add_argument("--no-persist", action="store_true", help="不刷新 runtime/market_regime 缓存")
    collect.add_argument(
        "--leader-symbol",
        action="append",
        default=[],
        help="手工指定当前交易日 leader symbol，可重复传入",
    )
    collect.add_argument("--limit-up-count", type=int, help="手工补充涨停家数")
    collect.add_argument("--limit-down-count", type=int, help="手工补充跌停家数")

    show = subparsers.add_parser("show", help="读取已缓存的市场许可报告")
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
        extra_metrics = {
            key: value
            for key, value in {
                "limit_up_count": args.limit_up_count,
                "limit_down_count": args.limit_down_count,
            }.items()
            if value is not None
        } or None
        result = collect_market_regime(
            runtime_root=runtime_root,
            trade_date=args.trade_date,
            leader_symbols=args.leader_symbol or None,
            extra_metrics=extra_metrics,
            limit=args.limit,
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
        result = load_cached_market_regime(runtime_root=runtime_root, trade_date=args.trade_date)
        if not result:
            print("当前没有可用的市场许可缓存。", file=sys.stderr)
            return 1
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
