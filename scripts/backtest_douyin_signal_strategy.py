#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.core.douyin_recommendation_signal import (  # noqa: E402
    DouyinSignalStrategyConfig,
    backtest_douyin_signal_strategy,
    default_douyin_signal_db_path,
)


DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
DEFAULT_TDX_KLINE_DIR = DEFAULT_RUNTIME_ROOT / "market_cache" / "tdx" / "kline"
DEFAULT_REPORT_ROOT = DEFAULT_RUNTIME_ROOT / "reports" / "douyin_signal_backtests"


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_markdown(path: Path, payload: dict[str, Any]) -> None:
    summary = dict(payload.get("summary") or {})
    assumptions = dict(payload.get("assumptions") or {})
    win_text = "" if summary.get("win_rate") is None else f"{float(summary['win_rate']):.2%}"
    avg_text = "" if summary.get("avg_return_pct") is None else f"{float(summary['avg_return_pct']):.2f}%"
    median_text = "" if summary.get("median_return_pct") is None else f"{float(summary['median_return_pct']):.2f}%"
    worst_text = "" if summary.get("worst_trade_pct") is None else f"{float(summary['worst_trade_pct']):.2f}%"
    sized_return_text = f"{float(summary.get('position_sized_cumulative_return_pct') or 0.0):.2f}%"
    sized_drawdown_text = f"{float(summary.get('position_sized_max_drawdown_pct') or 0.0):.2f}%"
    lines = [
        "# 抖音高手信号主策回测摘要",
        "",
        f"- 生成时间：{payload.get('generated_at')}",
        f"- 回测区间：{assumptions.get('start_date')} -> {assumptions.get('end_date')}",
        f"- 样本数：{summary.get('trade_count')}",
        f"- 胜率：{win_text}",
        f"- 均笔收益：{avg_text}",
        f"- 中位收益：{median_text}",
        f"- 最差单笔：{worst_text}",
        f"- 5%仓位累计收益估算：{sized_return_text}",
        f"- 5%仓位最大回撤估算：{sized_drawdown_text}",
        "",
        "## 参数",
        "",
        f"- prior_n >= {assumptions.get('min_completed_mentions')}",
        f"- prior_win_rate >= {float(assumptions.get('min_win_rate') or 0.0):.0%}",
        f"- prior_avg_return_pct >= {float(assumptions.get('min_avg_return_pct') or 0.0):.2f}%",
        f"- max_hold_days = {assumptions.get('max_hold_days')}",
        f"- stop_loss_pct = {assumptions.get('stop_loss_pct')}%",
        f"- take_profit_pct = {assumptions.get('take_profit_pct')}%",
        f"- buy_position_pct = {float(assumptions.get('buy_position_pct') or 0.0):.2%}",
        "",
        "## 退出原因",
        "",
    ]
    for reason, count in sorted((summary.get("exit_reason_counts") or {}).items()):
        lines.append(f"- {reason}: {count}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="回测抖音高手信号主策。")
    parser.add_argument("--db-path", default=str(default_douyin_signal_db_path()))
    parser.add_argument("--tdx-kline-dir", default=str(DEFAULT_TDX_KLINE_DIR))
    parser.add_argument("--start-date", default="2026-01-01")
    parser.add_argument("--end-date", default="2026-04-30")
    parser.add_argument("--report-root", default=str(DEFAULT_REPORT_ROOT))
    parser.add_argument("--min-completed", type=int, default=2)
    parser.add_argument("--min-win-rate", type=float, default=0.65)
    parser.add_argument("--min-avg-return", type=float, default=2.0)
    parser.add_argument("--max-hold-days", type=int, default=6)
    parser.add_argument("--stop-loss", type=float, default=-6.0)
    parser.add_argument("--take-profit", type=float, default=4.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = DouyinSignalStrategyConfig(
        min_completed_mentions=max(1, int(args.min_completed)),
        min_win_rate=float(args.min_win_rate),
        min_avg_return_pct=float(args.min_avg_return),
        max_hold_days=max(1, int(args.max_hold_days)),
        stop_loss_pct=float(args.stop_loss),
        take_profit_pct=float(args.take_profit),
    )
    payload = backtest_douyin_signal_strategy(
        db_path=args.db_path,
        tdx_kline_dir=args.tdx_kline_dir,
        start_date=str(args.start_date),
        end_date=str(args.end_date),
        config=config,
    )
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    report_root = Path(args.report_root)
    run_dir = report_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_json(run_dir / "summary.json", payload)
    _write_markdown(run_dir / "summary.md", payload)
    _write_json(report_root / "latest_summary.json", payload)
    _write_markdown(report_root / "latest_summary.md", payload)

    summary = dict(payload.get("summary") or {})
    print(f"报告目录: {run_dir}")
    print(
        "summary: "
        f"trades={summary.get('trade_count')} "
        f"win={summary.get('win_rate')} "
        f"avg={summary.get('avg_return_pct')} "
        f"worst={summary.get('worst_trade_pct')} "
        f"sized_mdd={summary.get('position_sized_max_drawdown_pct')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
