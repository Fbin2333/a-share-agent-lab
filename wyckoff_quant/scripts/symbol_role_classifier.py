#!/usr/bin/env python3
"""
第五层个股角色识别 CLI。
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

from wyckoff_quant.interfaces.ai_symbol_role_classifier import (
    DEFAULT_CODEX_MINI_MODEL,
    DEFAULT_CODEX_MINI_TIMEOUT_SECONDS,
    collect_symbol_roles,
    load_cached_symbol_roles,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="第五层个股角色识别工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="生成主线内个股角色快照")
    collect.add_argument("--trade-date", help="指定交易日，默认今天")
    collect.add_argument("--features-json", metavar="FILE", help="候选股特征覆盖 JSON")
    collect.add_argument("--payload-json", metavar="FILE", help="完整第五层输入卡 JSON")
    collect.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 文本",
    )
    collect.add_argument("--json-out", metavar="FILE", help="额外写出结构化 JSON")
    collect.add_argument("--no-persist", action="store_true", help="不刷新 runtime/symbol_role_snapshots 缓存")
    collect.add_argument(
        "--use-codex-mini-referee",
        action="store_true",
        help="调用本机 codex exec mini 处理 ai_referee_queue 边界样本",
    )
    collect.add_argument(
        "--codex-model",
        default=os.environ.get("WYCKOFF_CODEX_MINI_MODEL") or DEFAULT_CODEX_MINI_MODEL,
        help="Codex mini 裁判模型名，默认读 WYCKOFF_CODEX_MINI_MODEL 或 gpt-5.4-mini",
    )
    collect.add_argument(
        "--codex-timeout",
        type=int,
        default=int(os.environ.get("WYCKOFF_CODEX_MINI_TIMEOUT") or DEFAULT_CODEX_MINI_TIMEOUT_SECONDS),
        help="Codex mini 裁判超时时间秒数",
    )

    show = subparsers.add_parser("show", help="读取已缓存的角色快照")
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


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = REPO_ROOT / "runtime"

    if args.command == "collect":
        candidate_features = _load_json_file(args.features_json) if args.features_json else None
        input_card = _load_json_file(args.payload_json) if args.payload_json else None
        if input_card is not None and not isinstance(input_card, dict):
            print("payload-json 必须是 JSON object。", file=sys.stderr)
            return 2
        result = collect_symbol_roles(
            runtime_root=runtime_root,
            trade_date=args.trade_date,
            candidate_features=candidate_features,
            input_card=input_card,
            use_codex_mini_referee=(
                args.use_codex_mini_referee
                or os.environ.get("WYCKOFF_ENABLE_CODEX_MINI_REFEREE") == "1"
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
        result = load_cached_symbol_roles(runtime_root=runtime_root, trade_date=args.trade_date)
        if not result:
            print("当前没有可用的个股角色缓存。", file=sys.stderr)
            return 1
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
