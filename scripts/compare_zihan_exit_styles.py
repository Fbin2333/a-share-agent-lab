#!/usr/bin/env python3
"""
比较子涵主策的三种实盘化退出法，并保留一个基准组做参考。

前提固定：
- 入场逻辑：子涵主策四硬条件 + MACD 绿柱缩短必须满足
- 买入方式：信号日收盘确认，次日开盘买入
- 默认时间止盈：持有满 20 个交易日，次日开盘退出
- 对称卖点：若先出现，则次日开盘退出

比较的三种退出法：
1. signal_low_stop
   跌破信号K低点止损
2. partial_take_15_18
   +15% 先止盈一半，+18% 再止盈剩余一半
3. day10_breakeven
   持有满 10 个交易日后，把保护位抬到成本价

同时保留：
4. baseline_time_stop20
   不加上述附加退出，只保留对称卖点 + 20日 time stop
"""

from __future__ import annotations

import argparse
import json
import statistics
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


DEFAULT_REPORT_ROOT = DEFAULT_RUNTIME_ROOT / "reports" / "zihan_exit_style_compare"
MACD_MODE = "require"
EXIT_STYLES = (
    "baseline_time_stop20",
    "signal_low_stop",
    "partial_take_15_18",
    "day10_breakeven",
)


def _macd_allows_entry(row: dict[str, Any]) -> bool:
    return bool(row.get("macd_green_shrinking"))


def _weighted_return_pct(legs: list[dict[str, Any]]) -> float:
    return sum(float(item["fraction"]) * float(item["return_pct"]) for item in legs)


def _append_leg(
    *,
    legs: list[dict[str, Any]],
    fraction: float,
    exit_price: float,
    entry_price: float,
    exit_date: str,
    exit_index: int,
    reason: str,
) -> None:
    legs.append(
        {
            "fraction": fraction,
            "exit_price": exit_price,
            "return_pct": (exit_price / entry_price - 1.0) * 100.0,
            "exit_date": exit_date,
            "exit_index": exit_index,
            "reason": reason,
        }
    )


def _signal_low_exit(
    *,
    position: dict[str, Any],
    bar: dict[str, Any],
) -> tuple[float, str] | None:
    stop_price = float(position["signal_low"])
    open_price = _safe_float(bar.get("open"))
    low = _safe_float(bar.get("low"))
    if open_price in (None, 0.0) or low is None:
        return None
    if open_price <= stop_price:
        return float(open_price), "signal_low_gap"
    if low <= stop_price:
        return stop_price, "signal_low_stop"
    return None


def _breakeven_exit(
    *,
    position: dict[str, Any],
    bar: dict[str, Any],
    holding_days: int,
) -> tuple[float, str] | None:
    if holding_days < 10:
        return None
    entry_price = float(position["entry_price"])
    open_price = _safe_float(bar.get("open"))
    low = _safe_float(bar.get("low"))
    if open_price in (None, 0.0) or low is None:
        return None
    if open_price <= entry_price:
        return float(open_price), "breakeven_gap"
    if low <= entry_price:
        return entry_price, "breakeven_stop"
    return None


def _partial_take_intraday(
    *,
    position: dict[str, Any],
    bar: dict[str, Any],
    trade_date: str,
    trade_index: int,
    event_counter: Counter[str],
) -> bool:
    entry_price = float(position["entry_price"])
    open_price = _safe_float(bar.get("open"))
    high = _safe_float(bar.get("high"))
    if open_price in (None, 0.0) or high is None:
        return False

    first_target = entry_price * 1.15
    second_target = entry_price * 1.18

    if not position["target1_hit"]:
        if open_price >= second_target:
            _append_leg(
                legs=position["legs"],
                fraction=1.0,
                exit_price=float(open_price),
                entry_price=entry_price,
                exit_date=trade_date,
                exit_index=trade_index,
                reason="take_profit_18_gap_full",
            )
            position["remaining_fraction"] = 0.0
            event_counter["take_profit_18_gap_full"] += 1
            return True
        if open_price >= first_target:
            _append_leg(
                legs=position["legs"],
                fraction=0.5,
                exit_price=float(open_price),
                entry_price=entry_price,
                exit_date=trade_date,
                exit_index=trade_index,
                reason="take_profit_15_gap",
            )
            position["remaining_fraction"] = 0.5
            position["target1_hit"] = True
            event_counter["take_profit_15_gap"] += 1
        elif high >= first_target:
            _append_leg(
                legs=position["legs"],
                fraction=0.5,
                exit_price=first_target,
                entry_price=entry_price,
                exit_date=trade_date,
                exit_index=trade_index,
                reason="take_profit_15",
            )
            position["remaining_fraction"] = 0.5
            position["target1_hit"] = True
            event_counter["take_profit_15"] += 1

    if position["remaining_fraction"] <= 0:
        return True

    if position["target1_hit"]:
        if open_price >= second_target:
            _append_leg(
                legs=position["legs"],
                fraction=position["remaining_fraction"],
                exit_price=float(open_price),
                entry_price=entry_price,
                exit_date=trade_date,
                exit_index=trade_index,
                reason="take_profit_18_gap",
            )
            event_counter["take_profit_18_gap"] += 1
            position["remaining_fraction"] = 0.0
            return True
        if high >= second_target:
            _append_leg(
                legs=position["legs"],
                fraction=position["remaining_fraction"],
                exit_price=second_target,
                entry_price=entry_price,
                exit_date=trade_date,
                exit_index=trade_index,
                reason="take_profit_18",
            )
            event_counter["take_profit_18"] += 1
            position["remaining_fraction"] = 0.0
            return True
    return False


def _finalize_trade(
    *,
    style_state: dict[str, Any],
    position: dict[str, Any],
    final_reason: str,
) -> None:
    weighted_return = _weighted_return_pct(position["legs"])
    style_state["trade_count"] += 1
    style_state["returns"].append(weighted_return)
    style_state["holding_days"].append(int(position["final_holding_days"]))
    style_state["exit_reason_counts"][final_reason] += 1
    if weighted_return > 0:
        style_state["wins"] += 1


def _close_remaining_position(
    *,
    style_state: dict[str, Any],
    position: dict[str, Any],
    exit_date: str,
    exit_index: int,
    exit_price: float,
    reason: str,
    holding_days: int,
) -> None:
    remaining = float(position["remaining_fraction"])
    if remaining > 0:
        _append_leg(
            legs=position["legs"],
            fraction=remaining,
            exit_price=exit_price,
            entry_price=float(position["entry_price"]),
            exit_date=exit_date,
            exit_index=exit_index,
            reason=reason,
        )
        position["remaining_fraction"] = 0.0
    position["final_holding_days"] = holding_days
    _finalize_trade(style_state=style_state, position=position, final_reason=reason)


def _simulate_style(
    symbol: str,
    bars: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    *,
    style: str,
    start_date: str | None,
    max_hold_days: int,
) -> dict[str, Any]:
    del symbol
    state = {
        "trade_count": 0,
        "wins": 0,
        "returns": [],
        "holding_days": [],
        "buy_ready_days": 0,
        "exit_reason_counts": Counter(),
        "event_counts": Counter(),
    }
    position: dict[str, Any] | None = None

    for row in timeline:
        if row.get("status") != "ok":
            continue
        signal_date = str(row["date"])
        signal_index = int(row["index"])
        if row.get("buy_ready") and _macd_allows_entry(row):
            state["buy_ready_days"] += 1

        if position is not None and signal_index >= int(position["entry_index"]):
            holding_days = signal_index - int(position["entry_index"]) + 1
            current_bar = bars[signal_index]
            if style == "signal_low_stop":
                stop_hit = _signal_low_exit(position=position, bar=current_bar)
                if stop_hit is not None:
                    exit_price, reason = stop_hit
                    _close_remaining_position(
                        style_state=state,
                        position=position,
                        exit_date=signal_date,
                        exit_index=signal_index,
                        exit_price=float(exit_price),
                        reason=reason,
                        holding_days=holding_days,
                    )
                    position = None
            elif style == "day10_breakeven":
                stop_hit = _breakeven_exit(
                    position=position,
                    bar=current_bar,
                    holding_days=holding_days,
                )
                if stop_hit is not None:
                    exit_price, reason = stop_hit
                    _close_remaining_position(
                        style_state=state,
                        position=position,
                        exit_date=signal_date,
                        exit_index=signal_index,
                        exit_price=float(exit_price),
                        reason=reason,
                        holding_days=holding_days,
                    )
                    position = None
            elif style == "partial_take_15_18":
                assert position is not None
                fully_closed = _partial_take_intraday(
                    position=position,
                    bar=current_bar,
                    trade_date=signal_date,
                    trade_index=signal_index,
                    event_counter=state["event_counts"],
                )
                if fully_closed:
                    position["final_holding_days"] = holding_days
                    last_reason = str(position["legs"][-1]["reason"])
                    _finalize_trade(style_state=state, position=position, final_reason=last_reason)
                    position = None

        if position is None:
            if start_date and signal_date < start_date:
                continue
            if not row.get("buy_ready") or not _macd_allows_entry(row):
                continue
            if signal_index + 1 >= len(bars):
                continue
            entry_bar = bars[signal_index + 1]
            entry_price = _safe_float(entry_bar.get("open"))
            signal_low = _safe_float(bars[signal_index].get("low"))
            if entry_price in (None, 0.0) or signal_low is None:
                continue
            position = {
                "entry_index": signal_index + 1,
                "entry_price": float(entry_price),
                "signal_low": float(signal_low),
                "remaining_fraction": 1.0,
                "target1_hit": False,
                "legs": [],
            }
            continue

        holding_days = signal_index - int(position["entry_index"]) + 1
        exit_reason: str | None = None
        if holding_days >= max_hold_days:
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
        _close_remaining_position(
            style_state=state,
            position=position,
            exit_date=str(exit_bar.get("date") or signal_date),
            exit_index=signal_index + 1,
            exit_price=float(exit_price),
            reason=exit_reason,
            holding_days=holding_days,
        )
        position = None

    if position is not None and bars:
        last_bar = bars[-1]
        exit_price = _safe_float(last_bar.get("close"))
        if exit_price not in (None, 0.0):
            holding_days = len(bars) - int(position["entry_index"])
            _close_remaining_position(
                style_state=state,
                position=position,
                exit_date=str(last_bar.get("date") or ""),
                exit_index=len(bars) - 1,
                exit_price=float(exit_price),
                reason="end_of_data",
                holding_days=holding_days,
            )
    return state


def _summarize_style(style: str, state: dict[str, Any]) -> dict[str, Any]:
    returns = [float(item) for item in state["returns"]]
    holds = [int(item) for item in state["holding_days"]]
    trade_count = int(state["trade_count"])
    return {
        "style": style,
        "trade_count": trade_count,
        "win_rate": round(int(state["wins"]) / trade_count, 4) if trade_count else None,
        "avg_return_pct": round(sum(returns) / trade_count, 4) if trade_count else None,
        "median_return_pct": round(statistics.median(returns), 4) if trade_count else None,
        "avg_holding_days": round(sum(holds) / len(holds), 2) if holds else None,
        "best_trade_pct": round(max(returns), 4) if returns else None,
        "worst_trade_pct": round(min(returns), 4) if returns else None,
        "buy_ready_days": int(state["buy_ready_days"]),
        "exit_reason_counts": dict(state["exit_reason_counts"]),
        "event_counts": dict(state["event_counts"]),
    }


def _report_paths(report_root: Path) -> tuple[Path, Path]:
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    return report_root / f"{timestamp}.json", report_root / "latest.json"


def _rank_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            float(row.get("win_rate") or -9999.0),
            float(row.get("avg_return_pct") or -9999.0),
            int(row.get("trade_count") or 0),
        ),
        reverse=True,
    )


def _stdout(rows: list[dict[str, Any]]) -> str:
    lines = [
        "rank | style | trades | win_rate | avg_ret | med_ret | avg_hold | exits"
    ]
    lines.append("-" * len(lines[0]))
    for index, row in enumerate(rows, start=1):
        lines.append(
            f"{index:>4} | "
            f"{row['style']:<19} | "
            f"{int(row['trade_count']):>6} | "
            f"{row['win_rate']!s:>8} | "
            f"{row['avg_return_pct']!s:>7}% | "
            f"{row['median_return_pct']!s:>7}% | "
            f"{row['avg_holding_days']!s:>8} | "
            f"{row['exit_reason_counts']}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="比较子涵主策三种退出法。")
    parser.add_argument("--runtime-root", default=str(DEFAULT_RUNTIME_ROOT))
    parser.add_argument("--source", choices=("snapshot", "kline"), default=DEFAULT_SOURCE)
    parser.add_argument("--start-date", default="2025-01-01")
    parser.add_argument("--end-date", default="2026-04-24")
    parser.add_argument("--limit-symbols", type=int)
    parser.add_argument("--max-hold-days", type=int, default=DEFAULT_MAX_HOLD_DAYS)
    parser.add_argument("--report-root", default=str(DEFAULT_REPORT_ROOT))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = Path(args.runtime_root)
    report_root = Path(args.report_root)
    report_root.mkdir(parents=True, exist_ok=True)
    config = OversoldReversalConfig()

    symbol_bars = _load_symbol_bars(
        runtime_root,
        source=args.source,
        start_date=args.start_date,
        end_date=args.end_date,
        limit_symbols=args.limit_symbols,
    )
    if not symbol_bars:
        raise SystemExit("未找到可比较的 TDX 数据")

    style_states = {
        style: {
            "trade_count": 0,
            "wins": 0,
            "returns": [],
            "holding_days": [],
            "buy_ready_days": 0,
            "exit_reason_counts": Counter(),
            "event_counts": Counter(),
        }
        for style in EXIT_STYLES
    }

    started = time.time()
    total = len(symbol_bars)
    for index, (symbol, bars) in enumerate(symbol_bars.items(), start=1):
        ordered_bars = list(bars)
        timeline = _build_signal_timeline(symbol, ordered_bars, config=config)
        for style in EXIT_STYLES:
            symbol_state = _simulate_style(
                symbol,
                ordered_bars,
                timeline,
                style=style,
                start_date=args.start_date,
                max_hold_days=max(1, int(args.max_hold_days)),
            )
            aggregate = style_states[style]
            aggregate["trade_count"] += int(symbol_state["trade_count"])
            aggregate["wins"] += int(symbol_state["wins"])
            aggregate["returns"].extend(float(item) for item in symbol_state["returns"])
            aggregate["holding_days"].extend(int(item) for item in symbol_state["holding_days"])
            aggregate["buy_ready_days"] += int(symbol_state["buy_ready_days"])
            aggregate["exit_reason_counts"].update(symbol_state["exit_reason_counts"])
            aggregate["event_counts"].update(symbol_state["event_counts"])
        if index % 500 == 0:
            elapsed = time.time() - started
            print(f"[progress] {index}/{total} symbols | styles={len(EXIT_STYLES)} | elapsed={elapsed:.1f}s")

    rows = [_summarize_style(style, state) for style, state in style_states.items()]
    ranked = _rank_rows(rows)
    dated_path, latest_path = _report_paths(report_root)
    report = {
        "interface_version": "zihan-exit-style-compare/v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runtime_root": str(runtime_root),
        "source": args.source,
        "assumptions": {
            "entry_filter": "zihan_hard_conditions_plus_macd_green_shrinking_required",
            "entry": "buy_next_open_after_signal_close",
            "fallback_exit": "sell_signal_or_time_stop20_or_end_of_data",
            "time_stop_days": max(1, int(args.max_hold_days)),
            "start_date": args.start_date,
            "end_date": args.end_date,
            "styles": list(EXIT_STYLES),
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
        f"symbols={len(symbol_bars)} | entry_filter={MACD_MODE}"
    )
    print(_stdout(ranked))
    print(f"report: {dated_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
