#!/usr/bin/env python3
"""
Run the autonomous seven-layer Wyckoff master strategy once.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.interfaces.ai_master_strategy_auto import (  # noqa: E402
    DEFAULT_MASTER_AGENT_ID,
    run_master_strategy_auto,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="七层 Wyckoff 主策自动巡检。")
    parser.add_argument("--trade-date", help="指定交易日，默认今天")
    parser.add_argument(
        "--agent-id",
        default=os.environ.get("WYCKOFF_MASTER_AUTO_AGENT_ID") or DEFAULT_MASTER_AGENT_ID,
        help="模拟盘策略账户 ID，默认 wyckoff",
    )
    parser.add_argument("--no-paper", action="store_true", help="只刷新七层缓存，不交给模拟盘执行")
    parser.add_argument(
        "--allow-outside-market-hours",
        action="store_true",
        help="盘外也允许刷新缓存；默认盘外跳过",
    )
    parser.add_argument(
        "--allow-off-window-execution",
        action="store_true",
        help="允许在旧 review/close_review 窗口外执行第七层模拟盘动作",
    )
    parser.add_argument(
        "--execute-queue-board-proxy",
        action="store_true",
        help="把 queue_board 作为立即买入代理执行；默认只观察",
    )
    parser.add_argument(
        "--no-codex-referees",
        action="store_true",
        help="禁用第五层 mini 和第六层 5.4 本机 Codex 裁判",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 prompt 摘要",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    result = run_master_strategy_auto(
        runtime_root=REPO_ROOT / "runtime",
        trade_date=args.trade_date,
        agent_id=args.agent_id,
        execute_paper=not args.no_paper,
        allow_outside_market_hours=args.allow_outside_market_hours,
        allow_off_window_execution=args.allow_off_window_execution,
        execute_queue_board_proxy=args.execute_queue_board_proxy,
        use_codex_referees=not args.no_codex_referees,
        persist=True,
    )
    if args.format == "prompt":
        print(result.get("prompt_context") or "")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") in {"ok", "skipped", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
