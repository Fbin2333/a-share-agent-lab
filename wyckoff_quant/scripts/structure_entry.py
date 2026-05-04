#!/usr/bin/env python3
"""
第六层结构确认与买点确认 CLI。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.interfaces.ai_structure_entry import (
    DEFAULT_CODEX_STRUCTURE_MODEL,
    DEFAULT_CODEX_STRUCTURE_TIMEOUT_SECONDS,
    collect_structure_entries,
    load_cached_structure_entries,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="第六层结构确认与买点确认工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="生成结构确认与买点确认快照")
    collect.add_argument("--trade-date", help="指定交易日，默认今天")
    collect.add_argument("--structure-json", metavar="FILE", help="按 symbol 覆盖结构证据 JSON")
    collect.add_argument("--stock-context-json", metavar="FILE", help="按 symbol 提供 ai_stock_context JSON")
    collect.add_argument(
        "--news-verification-json",
        metavar="FILE",
        help="预留新闻认证 JSON；当前只透传到第六层 news_verification，不影响结构判断",
    )
    collect.add_argument("--payload-json", metavar="FILE", help="完整第六层输入卡 JSON，支持 list 或 {input_cards: [...]}")
    collect.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 文本",
    )
    collect.add_argument("--json-out", metavar="FILE", help="额外写出结构化 JSON")
    collect.add_argument("--no-persist", action="store_true", help="不刷新 runtime/structure_entry_snapshots 缓存")
    collect.add_argument(
        "--use-codex-54-referee",
        action="store_true",
        help="调用本机 codex exec 5.4 处理第六层灰区结构裁判",
    )
    collect.add_argument(
        "--codex-model",
        default=os.environ.get("WYCKOFF_CODEX_STRUCTURE_MODEL") or DEFAULT_CODEX_STRUCTURE_MODEL,
        help="Codex 结构裁判模型名，默认读 WYCKOFF_CODEX_STRUCTURE_MODEL 或 gpt-5.4",
    )
    collect.add_argument(
        "--codex-timeout",
        type=int,
        default=int(os.environ.get("WYCKOFF_CODEX_STRUCTURE_TIMEOUT") or DEFAULT_CODEX_STRUCTURE_TIMEOUT_SECONDS),
        help="Codex 结构裁判超时时间秒数",
    )

    show = subparsers.add_parser("show", help="读取已缓存的结构确认快照")
    show.add_argument("--trade-date", help="指定交易日，默认 latest")
    show.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="prompt",
        help="输出 JSON 或 prompt 文本",
    )
    return parser


def _load_json_file(path_text: str) -> object:
    path = Path(path_text)
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json_out(path_text: str, payload: dict[str, object]) -> None:
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_input_cards(payload: object) -> list[dict[str, object]] | None:
    if payload is None:
        return None
    if isinstance(payload, list):
        return [dict(item) for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        raw = payload.get("input_cards")
        if isinstance(raw, list):
            return [dict(item) for item in raw if isinstance(item, dict)]
        return [dict(payload)]
    raise ValueError("payload-json 必须是 object、list 或 {input_cards:[...]}")


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = REPO_ROOT / "runtime"

    if args.command == "collect":
        structure_inputs = _load_json_file(args.structure_json) if args.structure_json else None
        stock_contexts = _load_json_file(args.stock_context_json) if args.stock_context_json else None
        news_verification_context = (
            _load_json_file(args.news_verification_json)
            if args.news_verification_json
            else None
        )
        payload = _load_json_file(args.payload_json) if args.payload_json else None
        input_cards = _extract_input_cards(payload)
        result = collect_structure_entries(
            runtime_root=runtime_root,
            trade_date=args.trade_date,
            structure_inputs=structure_inputs,
            stock_contexts=stock_contexts,
            news_verification_context=news_verification_context,
            input_cards=input_cards,
            use_codex_54_referee=(
                args.use_codex_54_referee
                or os.environ.get("WYCKOFF_ENABLE_CODEX_STRUCTURE_REFEREE") == "1"
            ),
            codex_model=args.codex_model,
            codex_timeout_seconds=args.codex_timeout,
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
        result = load_cached_structure_entries(runtime_root=runtime_root, trade_date=args.trade_date)
        if not result:
            print("当前没有可用的结构确认缓存。", file=sys.stderr)
            return 1
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
