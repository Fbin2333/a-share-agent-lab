#!/usr/bin/env python3
"""
Seventh-layer v0 execution bridge CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.interfaces.ai_execution_bridge import (
    build_agent_phase_result_from_execution_bridge,
    collect_execution_bridge,
    execute_execution_bridge_with_agent_bridge,
    load_cached_execution_bridge,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="第七层 v0：前六层到模拟盘动作的最小翻译桥。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="生成第七层 v0 执行桥快照")
    collect.add_argument("--trade-date", help="指定交易日，默认今天")
    collect.add_argument(
        "--payload-json",
        metavar="FILE",
        help="完整第七层输入卡 JSON，支持 list 或 {input_cards: [...]}",
    )
    collect.add_argument(
        "--news-verification-json",
        metavar="FILE",
        help="预留新闻认证 JSON；当前只透传到 news_verification，不影响执行判断",
    )
    collect.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 文本",
    )
    collect.add_argument("--json-out", metavar="FILE", help="额外写出结构化 JSON")
    collect.add_argument("--no-persist", action="store_true", help="不刷新 runtime/execution_bridge_snapshots 缓存")
    collect.add_argument(
        "--phase-result-out",
        metavar="FILE",
        help="额外写出可交给 AgentTradingBridge 的 phase_result JSON",
    )
    collect.add_argument("--agent-id", default="wyckoff", help="phase_result 使用的策略账户 ID")
    collect.add_argument(
        "--phase",
        choices=("review", "close_review"),
        default="review",
        help="phase_result / execute-paper 使用的阶段",
    )
    collect.add_argument(
        "--execute-queue-board-proxy",
        action="store_true",
        help="把 queue_board 作为模拟盘立即买入代理执行；默认只列入观察",
    )
    collect.add_argument(
        "--execute-paper",
        action="store_true",
        help="将第七层 v0 结果交给现有 AgentTradingBridge 执行模拟盘动作",
    )
    collect.add_argument(
        "--allow-off-window-execution",
        action="store_true",
        help="执行模拟盘时跳过 review/close_review 时间窗保护",
    )

    show = subparsers.add_parser("show", help="读取已缓存的第七层 v0 快照")
    show.add_argument("--trade-date", help="指定交易日，默认 latest")
    show.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="prompt",
        help="输出 JSON 或 prompt 文本",
    )
    return parser


def _load_json_file(path_text: str) -> object:
    return json.loads(Path(path_text).read_text(encoding="utf-8"))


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
        payload = _load_json_file(args.payload_json) if args.payload_json else None
        input_cards = _extract_input_cards(payload)
        news_verification_context = (
            _load_json_file(args.news_verification_json)
            if args.news_verification_json
            else None
        )
        result = collect_execution_bridge(
            runtime_root=runtime_root,
            trade_date=args.trade_date,
            news_verification_context=news_verification_context,
            input_cards=input_cards,
            persist=not args.no_persist,
        )
        if args.phase_result_out:
            phase_result = build_agent_phase_result_from_execution_bridge(
                result,
                agent_id=args.agent_id,
                phase=args.phase,
                execute_queue_board_proxy=args.execute_queue_board_proxy,
            )
            _write_json_out(args.phase_result_out, phase_result)
        if args.execute_paper:
            result["paper_execution"] = execute_execution_bridge_with_agent_bridge(
                result,
                agent_id=args.agent_id,
                phase=args.phase,
                runtime_root=REPO_ROOT / "runtime" / "selection_agents",
                performance_root=REPO_ROOT / "runtime" / "performance",
                enforce_phase_windows=not args.allow_off_window_execution,
                execute_queue_board_proxy=args.execute_queue_board_proxy,
            )
        if args.json_out:
            _write_json_out(args.json_out, result)
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
            if args.execute_paper:
                print("")
                print("模拟盘执行摘要:")
                print(json.dumps(result.get("paper_execution") or {}, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "show":
        result = load_cached_execution_bridge(runtime_root=runtime_root, trade_date=args.trade_date)
        if not result:
            print("当前没有可用的第七层 v0 缓存。", file=sys.stderr)
            return 1
        if args.format == "prompt":
            print(result.get("prompt_context") or "")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
