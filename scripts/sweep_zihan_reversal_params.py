#!/usr/bin/env python3
"""
对子涵主策做参数扫描：

- 止损阈值
- 止盈阈值
- MACD 绿柱缩短是否作为入场过滤

设计原则：
- 仍然沿用子涵主策同一套买点定义
- 买入仍是“信号日收盘确认，次日开盘进”
- 止盈/止损按日线 OHLC 模拟盘中触发
- 若同日既命中止盈又命中止损，按保守口径先记止损
- 未命中止盈/止损时，仍沿用 20 日 time stop
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from backtest_zihan_reversal import (
    DEFAULT_MAX_HOLD_DAYS,
    DEFAULT_RUNTIME_ROOT,
    DEFAULT_SOURCE,
    OversoldReversalConfig,
    _build_signal_timeline,
    _load_symbol_bars,
    _safe_float,
)


DEFAULT_REPORT_ROOT = DEFAULT_RUNTIME_ROOT / "reports" / "zihan_reversal_sweeps"
DEFAULT_STOP_LOSS_GRID = "none,5,7,10"
DEFAULT_TAKE_PROFIT_GRID = "none,10,15,20"
DEFAULT_MACD_MODES = "all,require"
VALID_MACD_MODES = {"all", "require", "exclude"}


def _parse_pct_grid(raw: str) -> list[float | None]:
    values: list[float | None] = []
    for part in str(raw or "").split(","):
        token = part.strip().lower()
        if not token:
            continue
        if token in {"none", "null", "na"}:
            values.append(None)
            continue
        values.append(float(token))
    if not values:
        raise ValueError("参数网格不能为空")
    seen: list[float | None] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _parse_macd_modes(raw: str) -> list[str]:
    modes = []
    for part in str(raw or "").split(","):
        token = part.strip().lower()
        if not token:
            continue
        if token not in VALID_MACD_MODES:
            raise ValueError(f"不支持的 macd mode: {token}")
        if token not in modes:
            modes.append(token)
    if not modes:
        raise ValueError("至少指定一个 macd mode")
    return modes


def _macd_allows_entry(row: dict[str, Any], macd_mode: str) -> bool:
    shrinking = bool(row.get("macd_green_shrinking"))
    if macd_mode == "all":
        return True
    if macd_mode == "require":
        return shrinking
    if macd_mode == "exclude":
        return not shrinking
    raise ValueError(f"unsupported macd_mode={macd_mode}")


def _format_pct(value: float | None) -> str:
    if value is None:
        return "none"
    return f"{value:g}%"


def _evaluate_intraday_exit(
    *,
    position: dict[str, Any],
    bar: dict[str, Any],
    stop_loss_pct: float | None,
    take_profit_pct: float | None,
) -> tuple[float, str] | None:
    entry_price = float(position["entry_price"])
    open_price = _safe_float(bar.get("open"))
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    if open_price in (None, 0.0) or high is None or low is None:
        return None

    stop_price = (
        entry_price * (1.0 - stop_loss_pct / 100.0)
        if stop_loss_pct is not None
        else None
    )
    take_price = (
        entry_price * (1.0 + take_profit_pct / 100.0)
        if take_profit_pct is not None
        else None
    )

    if stop_price is not None and open_price <= stop_price:
        return open_price, "stop_loss_gap"
    if take_price is not None and open_price >= take_price:
        return open_price, "take_profit_gap"

    hit_stop = stop_price is not None and low <= stop_price
    hit_take = take_price is not None and high >= take_price
    if hit_stop and hit_take:
        return float(stop_price), "stop_loss_same_day_conflict"
    if hit_stop:
        return float(stop_price), "stop_loss"
    if hit_take:
        return float(take_price), "take_profit"
    return None


def _simulate_symbol(
    symbol: str,
    bars: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    *,
    start_date: str | None,
    max_hold_days: int,
    stop_loss_pct: float | None,
    take_profit_pct: float | None,
    macd_mode: str,
) -> dict[str, Any]:
    del symbol
    position: dict[str, Any] | None = None
    returns: list[float] = []
    holding_days: list[int] = []
    exit_reason_counts: Counter[str] = Counter()
    buy_ready_days = 0

    for row in timeline:
        if row.get("status") != "ok":
            continue
        signal_date = str(row["date"])
        signal_index = int(row["index"])
        macd_ok = _macd_allows_entry(row, macd_mode)
        if row.get("buy_ready") and macd_ok:
            buy_ready_days += 1

        if position is not None and signal_index >= int(position["entry_index"]):
            intraday_exit = _evaluate_intraday_exit(
                position=position,
                bar=bars[signal_index],
                stop_loss_pct=stop_loss_pct,
                take_profit_pct=take_profit_pct,
            )
            if intraday_exit is not None:
                exit_price, exit_reason = intraday_exit
                return_pct = (exit_price / float(position["entry_price"]) - 1.0) * 100.0
                returns.append(return_pct)
                holding_days.append(signal_index - int(position["entry_index"]) + 1)
                exit_reason_counts[exit_reason] += 1
                position = None

        if position is None:
            if start_date and signal_date < start_date:
                continue
            if not row.get("buy_ready") or not macd_ok:
                continue
            if signal_index + 1 >= len(bars):
                continue
            entry_bar = bars[signal_index + 1]
            entry_price = _safe_float(entry_bar.get("open"))
            if entry_price in (None, 0.0):
                continue
            position = {
                "entry_index": signal_index + 1,
                "entry_price": float(entry_price),
            }
            continue

        holding = signal_index - int(position["entry_index"]) + 1
        exit_reason: str | None = None
        if holding >= max_hold_days:
            exit_reason = "time_stop"
        elif row.get("sell_ready"):
            exit_reason = "sell_signal"
        if exit_reason is None:
            continue
        if signal_index + 1 >= len(bars):
            break
        exit_bar = bars[signal_index + 1]
        exit_price = _safe_float(exit_bar.get("open"))
        if exit_price in (None, 0.0):
            continue
        return_pct = (float(exit_price) / float(position["entry_price"]) - 1.0) * 100.0
        returns.append(return_pct)
        holding_days.append(holding)
        exit_reason_counts[exit_reason] += 1
        position = None

    if position is not None and bars:
        last_bar = bars[-1]
        exit_price = _safe_float(last_bar.get("close"))
        if exit_price not in (None, 0.0):
            holding = len(bars) - int(position["entry_index"])
            return_pct = (float(exit_price) / float(position["entry_price"]) - 1.0) * 100.0
            returns.append(return_pct)
            holding_days.append(holding)
            exit_reason_counts["end_of_data"] += 1

    return {
        "buy_ready_days": buy_ready_days,
        "returns": returns,
        "holding_days": holding_days,
        "exit_reason_counts": dict(exit_reason_counts),
    }


def _empty_state(
    *,
    stop_loss_pct: float | None,
    take_profit_pct: float | None,
    macd_mode: str,
) -> dict[str, Any]:
    return {
        "stop_loss_pct": stop_loss_pct,
        "take_profit_pct": take_profit_pct,
        "macd_mode": macd_mode,
        "buy_ready_days": 0,
        "returns": [],
        "holding_days": [],
        "exit_reason_counts": Counter(),
    }


def _finalize_state(state: dict[str, Any]) -> dict[str, Any]:
    returns = [float(item) for item in state["returns"]]
    holds = [int(item) for item in state["holding_days"]]
    trade_count = len(returns)
    wins = sum(1 for item in returns if item > 0)
    positives = [item for item in returns if item > 0]
    negatives = [item for item in returns if item <= 0]
    return {
        "stop_loss_pct": state["stop_loss_pct"],
        "take_profit_pct": state["take_profit_pct"],
        "macd_mode": state["macd_mode"],
        "buy_ready_days": state["buy_ready_days"],
        "trade_count": trade_count,
        "win_rate": round(wins / trade_count, 4) if trade_count else None,
        "avg_return_pct": round(sum(returns) / trade_count, 4) if trade_count else None,
        "median_return_pct": round(sorted(returns)[trade_count // 2], 4) if trade_count else None,
        "avg_holding_days": round(sum(holds) / len(holds), 2) if holds else None,
        "avg_win_pct": round(sum(positives) / len(positives), 4) if positives else None,
        "avg_loss_pct": round(sum(negatives) / len(negatives), 4) if negatives else None,
        "exit_reason_counts": dict(state["exit_reason_counts"]),
    }


def _rank_rows(
    rows: list[dict[str, Any]],
    *,
    min_trades: int,
) -> list[dict[str, Any]]:
    eligible = [row for row in rows if int(row.get("trade_count") or 0) >= min_trades]
    target = eligible or rows
    return sorted(
        target,
        key=lambda row: (
            float(row.get("avg_return_pct") or -9999.0),
            float(row.get("win_rate") or -9999.0),
            int(row.get("trade_count") or 0),
        ),
        reverse=True,
    )


def _report_paths(report_root: Path) -> tuple[Path, Path]:
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    return report_root / f"{timestamp}.json", report_root / "latest.json"


def _stdout_table(rows: list[dict[str, Any]], *, top_n: int) -> str:
    lines = []
    header = "rank | stop | take | macd | trades | win_rate | avg_ret | med_ret | avg_hold | exits"
    lines.append(header)
    lines.append("-" * len(header))
    for index, row in enumerate(rows[:top_n], start=1):
        lines.append(
            f"{index:>4} | "
            f"{_format_pct(row['stop_loss_pct']):>5} | "
            f"{_format_pct(row['take_profit_pct']):>5} | "
            f"{row['macd_mode']:<7} | "
            f"{int(row['trade_count']):>6} | "
            f"{row['win_rate']!s:>8} | "
            f"{row['avg_return_pct']!s:>7}% | "
            f"{row['median_return_pct']!s:>7}% | "
            f"{row['avg_holding_days']!s:>8} | "
            f"{row['exit_reason_counts']}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="扫描子涵主策的止盈/止损/MACD 参数。")
    parser.add_argument("--runtime-root", default=str(DEFAULT_RUNTIME_ROOT))
    parser.add_argument("--source", choices=("snapshot", "kline"), default=DEFAULT_SOURCE)
    parser.add_argument("--start-date", default="2025-01-01")
    parser.add_argument("--end-date", default="2026-04-24")
    parser.add_argument("--limit-symbols", type=int)
    parser.add_argument("--max-hold-days", type=int, default=DEFAULT_MAX_HOLD_DAYS)
    parser.add_argument("--stop-loss-grid", default=DEFAULT_STOP_LOSS_GRID)
    parser.add_argument("--take-profit-grid", default=DEFAULT_TAKE_PROFIT_GRID)
    parser.add_argument("--macd-modes", default=DEFAULT_MACD_MODES)
    parser.add_argument("--min-trades", type=int, default=100)
    parser.add_argument("--top-n", type=int, default=15)
    parser.add_argument("--report-root", default=str(DEFAULT_REPORT_ROOT))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = Path(args.runtime_root)
    report_root = Path(args.report_root)
    report_root.mkdir(parents=True, exist_ok=True)
    config = OversoldReversalConfig()

    stop_grid = _parse_pct_grid(args.stop_loss_grid)
    take_grid = _parse_pct_grid(args.take_profit_grid)
    macd_modes = _parse_macd_modes(args.macd_modes)
    combos = [
        (stop_loss_pct, take_profit_pct, macd_mode)
        for stop_loss_pct in stop_grid
        for take_profit_pct in take_grid
        for macd_mode in macd_modes
    ]

    symbol_bars = _load_symbol_bars(
        runtime_root,
        source=args.source,
        start_date=args.start_date,
        end_date=args.end_date,
        limit_symbols=args.limit_symbols,
    )
    if not symbol_bars:
        raise SystemExit("未找到可扫描的 TDX 数据")

    states = {
        (stop_loss_pct, take_profit_pct, macd_mode): _empty_state(
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
            macd_mode=macd_mode,
        )
        for stop_loss_pct, take_profit_pct, macd_mode in combos
    }

    started = time.time()
    total = len(symbol_bars)
    for index, (symbol, bars) in enumerate(symbol_bars.items(), start=1):
        ordered_bars = list(bars)
        timeline = _build_signal_timeline(symbol, ordered_bars, config=config)
        for stop_loss_pct, take_profit_pct, macd_mode in combos:
            result = _simulate_symbol(
                symbol,
                ordered_bars,
                timeline,
                start_date=args.start_date,
                max_hold_days=max(1, int(args.max_hold_days)),
                stop_loss_pct=stop_loss_pct,
                take_profit_pct=take_profit_pct,
                macd_mode=macd_mode,
            )
            state = states[(stop_loss_pct, take_profit_pct, macd_mode)]
            state["buy_ready_days"] += int(result["buy_ready_days"])
            state["returns"].extend(float(item) for item in result["returns"])
            state["holding_days"].extend(int(item) for item in result["holding_days"])
            state["exit_reason_counts"].update(result["exit_reason_counts"])
        if index % 500 == 0:
            elapsed = time.time() - started
            print(f"[progress] {index}/{total} symbols | combos={len(combos)} | elapsed={elapsed:.1f}s")

    rows = [_finalize_state(state) for state in states.values()]
    ranked = _rank_rows(rows, min_trades=max(1, int(args.min_trades)))
    dated_path, latest_path = _report_paths(report_root)
    report = {
        "interface_version": "zihan-parameter-sweep/v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runtime_root": str(runtime_root),
        "source": args.source,
        "assumptions": {
            "entry": "buy_next_open_after_daily_close_signal",
            "intraday_stop_take": "ohlc_conservative_stop_first_on_same_day_conflict",
            "time_stop_days": max(1, int(args.max_hold_days)),
            "start_date": args.start_date,
            "end_date": args.end_date,
            "stop_loss_grid": stop_grid,
            "take_profit_grid": take_grid,
            "macd_modes": macd_modes,
            "min_trades_for_ranking": max(1, int(args.min_trades)),
        },
        "universe": {
            "equity_symbol_count": len(symbol_bars),
        },
        "ranked_results": ranked,
        "all_results": rows,
    }
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    dated_path.write_text(payload, encoding="utf-8")
    latest_path.write_text(payload, encoding="utf-8")

    print(
        f"source={args.source} | {args.start_date}->{args.end_date} | "
        f"symbols={len(symbol_bars)} | combos={len(combos)}"
    )
    print(_stdout_table(ranked, top_n=max(1, int(args.top_n))))
    print(f"report: {dated_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
