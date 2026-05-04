#!/usr/bin/env python3
"""
盘中巡检脚本。
每 30 分钟由 launchd 触发，09:30-15:00 期间运行。
每次触发让各 agent 决策一次：是否获取新信息，是否调整仓位。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.core.time_utils import is_a_share_trade_day

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("intraday_check")

MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(15, 0)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="主策盘中自治巡检。")
    parser.add_argument(
        "--state-root",
        default=None,
        help="主选股运行状态目录，默认 runtime/selection_agents。",
    )
    parser.add_argument(
        "--no-bridge",
        action="store_true",
        help="只生成盘中巡检结果，不交给模拟盘 bridge 执行动作。",
    )
    parser.add_argument(
        "--no-master-auto",
        action="store_true",
        help="禁用七层主策自动巡检，只运行旧盘中安全自治。",
    )
    parser.add_argument(
        "--master-agent-id",
        default=os.environ.get("WYCKOFF_MASTER_AUTO_AGENT_ID") or "nirvana",
        help="七层主策模拟盘策略账户 ID，默认 nirvana。",
    )
    parser.add_argument(
        "--master-no-paper",
        action="store_true",
        help="七层主策只刷新缓存，不交给模拟盘执行。",
    )
    parser.add_argument(
        "--master-allow-off-window-execution",
        action="store_true",
        help="允许七层主策在旧 review/close_review 窗口外执行模拟盘动作。",
    )
    parser.add_argument(
        "--master-execute-queue-board-proxy",
        action="store_true",
        help="允许七层主策把 queue_board 作为立即买入代理执行。",
    )
    parser.add_argument(
        "--master-no-codex-referees",
        action="store_true",
        help="禁用七层主策第五层 mini 和第六层 5.4 本机 Codex 裁判。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "log"),
        default="json",
        help="输出格式。",
    )
    return parser


def _checkpoint_for_time(current_time: time) -> str | None:
    if time(9, 30) <= current_time <= time(9, 49, 59):
        return "09:35"
    if time(9, 50) <= current_time <= time(10, 29, 59):
        return "10:00"
    return None


def _maybe_collect_intraday_confirmation(
    *,
    runtime_root: Path,
    trade_date: str,
    checkpoint: str | None,
) -> dict[str, object] | None:
    if checkpoint is None:
        return None
    try:
        from wyckoff_quant.interfaces.ai_intraday_confirmation import (
            collect_intraday_confirmation,
            load_cached_intraday_confirmation,
        )

        cached = load_cached_intraday_confirmation(
            runtime_root=runtime_root,
            trade_date=trade_date,
        )
        if checkpoint in ((cached or {}).get("snapshots") or {}):
            return {
                "status": "skipped",
                "checkpoint": checkpoint,
                "reason": "checkpoint already cached",
            }
        result = collect_intraday_confirmation(
            runtime_root=runtime_root,
            trade_date=trade_date,
            checkpoint=checkpoint,
            persist=True,
        )
        return {
            "status": "ok",
            "checkpoint": checkpoint,
            "decision": result.get("decision"),
            "hard_failure": result.get("hard_failure"),
        }
    except Exception as exc:
        return {
            "status": "error",
            "checkpoint": checkpoint,
            "error": str(exc),
        }


def _confirmation_status_from_master_auto(payload: dict[str, object] | None) -> dict[str, object] | None:
    if not payload:
        return None
    for layer in payload.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        if layer.get("name") != "intraday_confirmation":
            continue
        return {
            "status": layer.get("status"),
            "checkpoint": payload.get("checkpoint"),
            "summary": layer.get("summary"),
            "reason": layer.get("reason"),
            "error": layer.get("error"),
            "source": "master_strategy_auto",
        }
    return None


def _maybe_run_master_strategy_auto(
    *,
    runtime_root: Path,
    trade_date: str,
    now: datetime,
    args: argparse.Namespace,
) -> dict[str, object]:
    try:
        from wyckoff_quant.interfaces.ai_master_strategy_auto import run_master_strategy_auto

        return run_master_strategy_auto(
            runtime_root=runtime_root,
            trade_date=trade_date,
            now=now,
            agent_id=args.master_agent_id,
            execute_paper=not args.master_no_paper,
            allow_off_window_execution=args.master_allow_off_window_execution,
            execute_queue_board_proxy=args.master_execute_queue_board_proxy,
            use_codex_referees=not args.master_no_codex_referees,
            persist=True,
        )
    except Exception as exc:
        return {
            "interface_version": "master-strategy-auto/v1",
            "status": "error",
            "trade_date": trade_date,
            "generated_at": now.isoformat(timespec="seconds"),
            "agent_id": args.master_agent_id,
            "error": str(exc),
        }


def main() -> int:
    args = _build_parser().parse_args()
    now = datetime.now().astimezone()
    current_time = now.time()

    if not is_a_share_trade_day(now):
        log.info(f"当前日期 {now.date().isoformat()} 为非交易日，跳过。")
        if args.format == "json":
            print(json.dumps({
                "status": "skipped",
                "reason": "non_trade_day",
                "generated_at": now.isoformat(timespec="seconds"),
            }, ensure_ascii=False, indent=2))
        return 0

    if not (MARKET_OPEN <= current_time <= MARKET_CLOSE):
        log.info(f"当前时间 {current_time} 不在交易时段，跳过。")
        if args.format == "json":
            print(json.dumps({
                "status": "skipped",
                "reason": "outside_market_hours",
                "generated_at": now.isoformat(timespec="seconds"),
            }, ensure_ascii=False, indent=2))
        return 0

    from wyckoff_quant.agents.main_selection_agents import (
        build_default_main_selection_registry,
        AgentRuntimeStore,
        DEFAULT_RUNTIME_ROOT,
        INTRADAY_CHECK_PHASE,
        build_main_selection_prompt_context,
    )
    from wyckoff_quant.interfaces.agent_trading_bridge import AgentTradingBridge

    trade_date = now.date().isoformat()
    state_root = Path(args.state_root) if args.state_root else DEFAULT_RUNTIME_ROOT
    store = AgentRuntimeStore(state_root)
    registry = build_default_main_selection_registry(runtime_root=state_root)
    runtime_root = store.root.parent
    master_auto_status = None
    if args.no_master_auto:
        confirmation_status = _maybe_collect_intraday_confirmation(
            runtime_root=runtime_root,
            trade_date=trade_date,
            checkpoint=_checkpoint_for_time(current_time),
        )
    else:
        log.info("开始七层主策自动巡检")
        master_auto_status = _maybe_run_master_strategy_auto(
            runtime_root=runtime_root,
            trade_date=trade_date,
            now=now,
            args=args,
        )
        confirmation_status = _confirmation_status_from_master_auto(master_auto_status)

    log.info(f"开始盘中巡检 trade_date={trade_date}")
    results = registry.run_intraday_phase(
        trade_date=trade_date,
        store=store,
        quota_root=runtime_root,
    )
    public_results = []
    for result in results:
        store.save_agent_result(result, update_schedule=False)
        public_results.append(result.to_public_dict())

    for result in results:
        log.info(f"  {result.agent_id}: {len(result.candidates)} 个候选，"
                 f"metadata={result.metadata.get('note') or result.metadata.get('quota_status') or ''}")

    payload = {
        "interface_version": "selection-agents/v1",
        "mode": "intraday_auto",
        "phase": INTRADAY_CHECK_PHASE,
        "trade_date": trade_date,
        "generated_at": now.isoformat(timespec="seconds"),
        "agent_count": len(public_results),
        "results": public_results,
        "intraday_confirmation": confirmation_status,
        "master_strategy_auto": master_auto_status,
    }
    payload["prompt_context"] = build_main_selection_prompt_context(payload)
    store.save_public_summary(trade_date, INTRADAY_CHECK_PHASE, payload)

    if not args.no_bridge:
        bridge = AgentTradingBridge(
            performance_root=runtime_root / "performance",
            runtime_root=store.root,
        )
        payload["bridge"] = bridge.execute(payload)
        store.save_public_summary(trade_date, INTRADAY_CHECK_PHASE, payload)

    log.info("盘中巡检完成")
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
