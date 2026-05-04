#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.core.obvious_reversal_strategies import (  # noqa: E402
    PROFILE_BY_ID,
    STRATEGY_PROFILES,
    backtest_all_strategies,
    load_tdx_kline_bars,
)


DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
DEFAULT_REPORT_ROOT = DEFAULT_RUNTIME_ROOT / "reports" / "obvious_reversal_backtests"


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_markdown(path: Path, payload: dict[str, Any], *, pass_line: float) -> None:
    lines = [
        "# 新主策回测摘要",
        "",
        f"- 生成时间：{payload.get('generated_at')}",
        f"- 回测区间：{payload.get('assumptions', {}).get('start_date')} -> {payload.get('assumptions', {}).get('end_date')}",
        f"- 胜率门槛：{pass_line:.2%}",
        "",
        "| 策略 | 交易数 | 胜率 | 均笔收益 | 中位收益 | 持有天数 | 过线 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for item in payload.get("ranked_summary", []) or []:
        win_rate = item.get("win_rate")
        passed = bool(win_rate is not None and float(win_rate) >= pass_line)
        avg_text = (
            ""
            if item.get("avg_return_pct") is None
            else f"{float(item.get('avg_return_pct')):.2f}%"
        )
        median_text = (
            ""
            if item.get("median_return_pct") is None
            else f"{float(item.get('median_return_pct')):.2f}%"
        )
        holding_text = (
            ""
            if item.get("avg_holding_days") is None
            else f"{float(item.get('avg_holding_days')):.2f}"
        )
        lines.append(
            "| "
            f"{item.get('display_name')} "
            f"| {item.get('trade_count')} "
            f"| {'' if win_rate is None else f'{float(win_rate):.2%}'} "
            f"| {avg_text} "
            f"| {median_text} "
            f"| {holding_text} "
            f"| {'是' if passed else '否'} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_csv(path: Path, payload: dict[str, Any]) -> None:
    rows = payload.get("ranked_summary", []) or []
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="回测 5 条明显可解释的超跌反转主策。")
    parser.add_argument("--runtime-root", default=str(DEFAULT_RUNTIME_ROOT))
    parser.add_argument("--start-date", default="2025-01-01")
    parser.add_argument("--end-date", default="2026-04-24")
    parser.add_argument("--pass-line", type=float, default=0.65)
    parser.add_argument("--report-root", default=str(DEFAULT_REPORT_ROOT))
    parser.add_argument("--limit-symbols", type=int, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    runtime_root = Path(args.runtime_root)
    report_root = Path(args.report_root)
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    bars = load_tdx_kline_bars(
        runtime_root,
        start_date="2024-01-01",
        end_date=args.end_date,
        limit_symbols=args.limit_symbols,
    )
    payload = backtest_all_strategies(
        bars,
        start_date=args.start_date,
        end_date=args.end_date,
    )
    payload["generated_at"] = generated_at
    payload["runtime_root"] = str(runtime_root)
    payload["strategy_profiles"] = [
        {
            "strategy_id": profile.strategy_id,
            "display_name": profile.display_name,
            "description": profile.description,
            "hold_days": profile.hold_days,
        }
        for profile in STRATEGY_PROFILES
    ]
    payload["passed_strategies"] = [
        item["strategy_id"]
        for item in payload.get("ranked_summary", []) or []
        if item.get("win_rate") is not None and float(item["win_rate"]) >= args.pass_line
    ]
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = report_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_json(run_dir / "summary.json", payload)
    _write_markdown(run_dir / "summary.md", payload, pass_line=args.pass_line)
    _write_csv(run_dir / "summary.csv", payload)
    latest_json = report_root / "latest_summary.json"
    latest_md = report_root / "latest_summary.md"
    latest_csv = report_root / "latest_summary.csv"
    _write_json(latest_json, payload)
    _write_markdown(latest_md, payload, pass_line=args.pass_line)
    _write_csv(latest_csv, payload)

    print(f"报告目录: {run_dir}")
    for item in payload.get("ranked_summary", []) or []:
        win_rate = item.get("win_rate")
        marker = "PASS" if win_rate is not None and float(win_rate) >= args.pass_line else "FAIL"
        print(
            f"{marker} {item.get('strategy_id')}: "
            f"trades={item.get('trade_count')} "
            f"win={win_rate} avg={item.get('avg_return_pct')}"
        )
    print("通过阈值:", ", ".join(payload.get("passed_strategies") or []) or "无")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
