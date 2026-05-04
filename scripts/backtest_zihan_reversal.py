#!/usr/bin/env python3
"""
子涵主策历史回放。

默认使用 runtime/market_cache/tdx/screener_snapshot.json 的 180 根日线快照，
对全市场 A 股个股做一次轻量 replay：

- 信号判定：沿用 oversold_reversal_engine 的同一组参数与规则
- 买入：当日收盘满足 4/4 硬条件后，次日开盘买入
- 卖出：出现对称卖点后，次日开盘卖出
- 超时：若一直未触发对称卖点，持有满 N 个交易日后次日开盘卖出
- 尾部：若到数据末尾仍持仓，按最后一根 K 线收盘价强制平仓

这个脚本的目标不是还原盘中所有细节，而是先验证：
1. 信号稀缺度
2. 次日开盘跟随后的收益分布
3. 对称卖点 + 时间止盈/止损的可用性
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.core.oversold_reversal_engine import (  # noqa: E402
    OversoldReversalConfig,
    compute_bollinger_series,
    compute_macd_hist_series,
    compute_nine_turn_counts,
    compute_rsi_series,
    detect_doji,
)


DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
DEFAULT_REPORT_ROOT = DEFAULT_RUNTIME_ROOT / "reports" / "zihan_reversal_backtest"
DEFAULT_SOURCE = "snapshot"
DEFAULT_MAX_HOLD_DAYS = 20
FORWARD_HORIZONS = (5, 10, 20)


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _sort_bars(bars: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized = [dict(item) for item in bars if isinstance(item, Mapping)]
    normalized.sort(key=lambda item: str(item.get("date") or ""))
    return normalized


def _is_a_share_equity_code(value: Any) -> bool:
    code = str(value or "").strip()
    return len(code) == 6 and code.isdigit() and code.startswith(
        (
            "000",
            "001",
            "002",
            "003",
            "300",
            "301",
            "600",
            "601",
            "603",
            "605",
            "688",
            "689",
            "430",
            "830",
            "831",
            "832",
            "833",
            "834",
            "835",
            "836",
            "837",
            "838",
            "839",
            "920",
        )
    )


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _band_proximity(
    close_value: float | None,
    wick_value: float | None,
    band_value: float | None,
) -> float | None:
    if close_value is None or band_value is None or band_value == 0:
        return None
    distances = [abs(close_value - band_value) / abs(band_value)]
    if wick_value is not None:
        distances.append(abs(wick_value - band_value) / abs(band_value))
    return min(distances)


def _week_key(raw_date: str) -> tuple[int, int]:
    return date.fromisoformat(raw_date).isocalendar()[:2]


def _merge_week_bucket(bucket: list[Mapping[str, Any]]) -> dict[str, Any]:
    first = bucket[0]
    last = bucket[-1]
    return {
        "date": last.get("date"),
        "open": _safe_float(first.get("open")),
        "high": max(_safe_float(item.get("high")) or 0.0 for item in bucket),
        "low": min(_safe_float(item.get("low")) or 0.0 for item in bucket),
        "close": _safe_float(last.get("close")),
        "volume": sum(int(item.get("volume") or 0) for item in bucket),
        "amount": round(sum(float(item.get("amount") or 0.0) for item in bucket), 2),
        "bar_count": len(bucket),
    }


def _load_symbol_bars(
    runtime_root: Path,
    *,
    source: str,
    start_date: str | None,
    end_date: str | None,
    limit_symbols: int | None = None,
) -> dict[str, list[dict[str, Any]]]:
    cache_root = runtime_root / "market_cache" / "tdx"
    if source == "snapshot":
        payload = _read_json(cache_root / "screener_snapshot.json")
        symbols = payload.get("symbols") or {}
        if not isinstance(symbols, Mapping):
            return {}
        result = {
            str(symbol): _sort_bars(bars)
            for symbol, bars in symbols.items()
            if _is_a_share_equity_code(symbol) and isinstance(bars, list)
        }
    else:
        kline_dir = cache_root / "kline"
        result: dict[str, list[dict[str, Any]]] = {}
        for path in sorted(kline_dir.glob("*.json")):
            if not _is_a_share_equity_code(path.stem):
                continue
            payload = _read_json(path)
            bars = payload.get("bars") or []
            if not isinstance(bars, list) or not bars:
                continue
            result[path.stem] = _sort_bars(bars)
            if limit_symbols is not None and len(result) >= limit_symbols:
                break
    result = {
        symbol: _filter_bars_for_window(
            bars,
            start_date=start_date,
            end_date=end_date,
        )
        for symbol, bars in result.items()
    }
    result = {symbol: bars for symbol, bars in result.items() if bars}
    if limit_symbols is not None and source == "snapshot":
        limited: dict[str, list[dict[str, Any]]] = {}
        for symbol in sorted(result):
            limited[symbol] = result[symbol]
            if len(limited) >= limit_symbols:
                break
        return limited
    return result


def _filter_bars_for_window(
    bars: list[dict[str, Any]],
    *,
    start_date: str | None,
    end_date: str | None,
) -> list[dict[str, Any]]:
    ordered = _sort_bars(bars)
    if not ordered:
        return []
    start_bound: str | None = None
    if start_date:
        start_bound = (date.fromisoformat(start_date) - timedelta(days=400)).isoformat()
    filtered: list[dict[str, Any]] = []
    for bar in ordered:
        trade_date = str(bar.get("date") or "")
        if start_bound and trade_date < start_bound:
            continue
        if end_date and trade_date > end_date:
            continue
        filtered.append(bar)
    return filtered


def _build_signal_timeline(
    symbol: str,
    bars: list[dict[str, Any]],
    *,
    config: OversoldReversalConfig,
) -> list[dict[str, Any]]:
    daily_bars = _sort_bars(bars)
    closes = [_safe_float(item.get("close")) for item in daily_bars]
    boll = compute_bollinger_series(
        closes,
        period=config.boll_period,
        std_multiplier=config.boll_std_multiplier,
    )
    macd = compute_macd_hist_series(
        closes,
        fast_period=config.macd_fast_period,
        slow_period=config.macd_slow_period,
        signal_period=config.macd_signal_period,
    )
    histogram = macd["histogram"]
    timeline: list[dict[str, Any]] = []
    closed_weeks: list[dict[str, Any]] = []
    current_bucket: list[dict[str, Any]] = []
    current_key: tuple[int, int] | None = None

    for index, bar in enumerate(daily_bars):
        trade_date = str(bar.get("date") or "")
        if not trade_date:
            continue
        key = _week_key(trade_date)
        if current_key is None:
            current_key = key
        if key != current_key:
            if current_bucket:
                closed_weeks.append(_merge_week_bucket(current_bucket))
            current_bucket = []
            current_key = key
        current_bucket.append(bar)
        effective_weeks = list(closed_weeks)
        if current_bucket:
            effective_weeks.append(_merge_week_bucket(current_bucket))

        row = {
            "symbol": symbol,
            "index": index,
            "date": trade_date,
            "status": "ok",
            "buy_ready": False,
            "sell_ready": False,
        }
        if index + 1 < config.min_daily_bars:
            row["status"] = "insufficient_daily_bars"
            timeline.append(row)
            continue
        if len(effective_weeks) < config.min_weekly_bars:
            row["status"] = "insufficient_weekly_bars"
            timeline.append(row)
            continue

        weekly_closes = [_safe_float(item.get("close")) for item in effective_weeks]
        weekly_rsi_lines = [
            compute_rsi_series(weekly_closes, period)
            for period in config.rsi_periods
        ]
        primary_rsi = weekly_rsi_lines[config.primary_rsi_index][-1]
        nine_turn = compute_nine_turn_counts(
            weekly_closes,
            compare_offset=config.nine_turn_compare_offset,
        )
        down_count = int(nine_turn["down"][-1] or 0)
        up_count = int(nine_turn["up"][-1] or 0)

        close_value = closes[index]
        low_value = _safe_float(bar.get("low"))
        high_value = _safe_float(bar.get("high"))
        lower_band = boll["lower"][index]
        upper_band = boll["upper"][index]
        near_lower_pct = _band_proximity(close_value, low_value, lower_band)
        near_upper_pct = _band_proximity(close_value, high_value, upper_band)
        near_lower = (
            near_lower_pct is not None
            and near_lower_pct <= config.boll_near_pct
        )
        near_upper = (
            near_upper_pct is not None
            and near_upper_pct <= config.boll_near_pct
        )
        doji = detect_doji(
            bar,
            body_to_range_max=config.doji_body_to_range_max,
            min_shadow_ratio=config.doji_min_shadow_ratio,
        )
        hist_now = histogram[index]
        hist_prev = histogram[index - 1] if index >= 1 else None
        macd_green_shrinking = bool(
            hist_now is not None
            and hist_prev is not None
            and hist_now < 0
            and hist_prev < 0
            and hist_now > hist_prev
        )
        weekly_buy_gate = (
            down_count in config.nine_turn_counts
            and primary_rsi is not None
            and primary_rsi <= config.buy_rsi_max
        )
        weekly_sell_gate = (
            up_count in config.nine_turn_counts
            and primary_rsi is not None
            and primary_rsi >= config.sell_rsi_min
        )
        row.update(
            {
                "buy_ready": weekly_buy_gate and near_lower and bool(doji["is_doji"]),
                "sell_ready": weekly_sell_gate and near_upper and bool(doji["is_doji"]),
                "weekly_buy_gate": weekly_buy_gate,
                "weekly_sell_gate": weekly_sell_gate,
                "down_count": down_count,
                "up_count": up_count,
                "primary_rsi": primary_rsi,
                "near_lower": near_lower,
                "near_upper": near_upper,
                "near_lower_pct": near_lower_pct,
                "near_upper_pct": near_upper_pct,
                "doji": bool(doji["is_doji"]),
                "macd_green_shrinking": macd_green_shrinking,
                "close": close_value,
            }
        )
        timeline.append(row)
    return timeline


def _compute_forward_return_pct(
    bars: list[dict[str, Any]],
    *,
    entry_index: int,
    entry_price: float,
    horizon: int,
) -> float | None:
    target_index = entry_index + horizon - 1
    if target_index >= len(bars):
        return None
    close_value = _safe_float(bars[target_index].get("close"))
    if close_value in (None, 0.0):
        return None
    return (close_value / entry_price - 1.0) * 100.0


def _run_symbol_replay(
    symbol: str,
    bars: list[dict[str, Any]],
    *,
    config: OversoldReversalConfig,
    start_date: str | None,
    force_exit_last: bool,
    max_hold_days: int,
) -> dict[str, Any]:
    ordered_bars = _sort_bars(bars)
    timeline = _build_signal_timeline(symbol, ordered_bars, config=config)
    trades: list[dict[str, Any]] = []
    counters = {
        "buy_ready_days": 0,
        "sell_ready_days": 0,
    }
    position: dict[str, Any] | None = None

    for row in timeline:
        if row.get("status") != "ok":
            continue
        signal_date = str(row["date"])
        signal_index = int(row["index"])
        if row.get("buy_ready"):
            counters["buy_ready_days"] += 1
        if row.get("sell_ready"):
            counters["sell_ready_days"] += 1

        if position is None:
            if start_date and signal_date < start_date:
                continue
            if not row.get("buy_ready"):
                continue
            if signal_index + 1 >= len(ordered_bars):
                continue
            entry_bar = ordered_bars[signal_index + 1]
            entry_price = _safe_float(entry_bar.get("open"))
            if entry_price in (None, 0.0):
                continue
            position = {
                "symbol": symbol,
                "signal_date": signal_date,
                "signal_index": signal_index,
                "entry_date": str(entry_bar.get("date") or ""),
                "entry_index": signal_index + 1,
                "entry_price": entry_price,
                "weekly_rsi": row.get("primary_rsi"),
                "down_count": row.get("down_count"),
                "near_lower_pct": row.get("near_lower_pct"),
                "macd_green_shrinking": bool(row.get("macd_green_shrinking")),
            }
            for horizon in FORWARD_HORIZONS:
                position[f"forward_{horizon}d_pct"] = _compute_forward_return_pct(
                    ordered_bars,
                    entry_index=signal_index + 1,
                    entry_price=entry_price,
                    horizon=horizon,
                )
            continue

        holding_days = signal_index - int(position["entry_index"]) + 1
        exit_reason: str | None = None
        if row.get("sell_ready"):
            exit_reason = "sell_signal"
        elif holding_days >= max_hold_days:
            exit_reason = "time_stop"
        if exit_reason is None:
            continue
        if signal_index + 1 >= len(ordered_bars):
            break
        exit_bar = ordered_bars[signal_index + 1]
        exit_price = _safe_float(exit_bar.get("open"))
        if exit_price in (None, 0.0):
            continue
        trades.append(
            _finalize_trade(
                position,
                exit_date=str(exit_bar.get("date") or ""),
                exit_price=exit_price,
                exit_reason=exit_reason,
                holding_days=holding_days,
            )
        )
        position = None

    if position is not None and force_exit_last and ordered_bars:
        last_bar = ordered_bars[-1]
        exit_price = _safe_float(last_bar.get("close"))
        if exit_price not in (None, 0.0):
            holding_days = len(ordered_bars) - int(position["entry_index"])
            trades.append(
                _finalize_trade(
                    position,
                    exit_date=str(last_bar.get("date") or ""),
                    exit_price=exit_price,
                    exit_reason="end_of_data",
                    holding_days=holding_days,
                )
            )
            position = None

    return {
        "symbol": symbol,
        "timeline": timeline,
        "trades": trades,
        "buy_ready_days": counters["buy_ready_days"],
        "sell_ready_days": counters["sell_ready_days"],
        "open_position": position,
    }


def _finalize_trade(
    position: Mapping[str, Any],
    *,
    exit_date: str,
    exit_price: float,
    exit_reason: str,
    holding_days: int,
) -> dict[str, Any]:
    entry_price = float(position["entry_price"])
    return_pct = (exit_price / entry_price - 1.0) * 100.0
    trade = dict(position)
    trade.update(
        {
            "exit_date": exit_date,
            "exit_price": round(exit_price, 4),
            "exit_reason": exit_reason,
            "holding_days": int(holding_days),
            "return_pct": round(return_pct, 4),
        }
    )
    return trade


def _summarize_return_series(values: list[float | None]) -> dict[str, Any]:
    filtered = [float(item) for item in values if item is not None]
    if not filtered:
        return {
            "count": 0,
            "win_rate": None,
            "avg_return_pct": None,
            "median_return_pct": None,
        }
    wins = sum(1 for item in filtered if item > 0)
    return {
        "count": len(filtered),
        "win_rate": round(wins / len(filtered), 4),
        "avg_return_pct": round(sum(filtered) / len(filtered), 4),
        "median_return_pct": round(statistics.median(filtered), 4),
    }


def _compound_return_pct(values: list[float]) -> float:
    equity = 1.0
    for value in values:
        equity *= 1.0 + value / 100.0
    return round((equity - 1.0) * 100.0, 4)


def _summarize_trades(trades: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [float(item["return_pct"]) for item in trades]
    holding_days = [int(item["holding_days"]) for item in trades]
    exit_reasons = Counter(str(item.get("exit_reason") or "unknown") for item in trades)
    winners = sum(1 for item in returns if item > 0)
    return {
        "trade_count": len(trades),
        "win_rate": round(winners / len(trades), 4) if trades else None,
        "avg_return_pct": round(sum(returns) / len(trades), 4) if trades else None,
        "median_return_pct": round(statistics.median(returns), 4) if trades else None,
        "naive_trade_compound_return_pct": _compound_return_pct(returns) if trades else None,
        "avg_holding_days": round(sum(holding_days) / len(trades), 2) if trades else None,
        "median_holding_days": statistics.median(holding_days) if trades else None,
        "best_trade_pct": round(max(returns), 4) if trades else None,
        "worst_trade_pct": round(min(returns), 4) if trades else None,
        "exit_reason_counts": dict(exit_reasons),
    }


def _summarize_forward_returns(trades: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        f"{horizon}d": _summarize_return_series(
            [item.get(f"forward_{horizon}d_pct") for item in trades]
        )
        for horizon in FORWARD_HORIZONS
    }


def _summarize_bonus_split(trades: list[dict[str, Any]]) -> dict[str, Any]:
    buckets = {
        "macd_bonus_true": [item for item in trades if item.get("macd_green_shrinking")],
        "macd_bonus_false": [item for item in trades if not item.get("macd_green_shrinking")],
    }
    return {
        key: {
            "trade_count": len(items),
            "avg_return_pct": round(
                sum(float(item["return_pct"]) for item in items) / len(items), 4
            )
            if items
            else None,
            "win_rate": round(
                sum(1 for item in items if float(item["return_pct"]) > 0) / len(items),
                4,
            )
            if items
            else None,
        }
        for key, items in buckets.items()
    }


def _report_paths(report_root: Path) -> tuple[Path, Path]:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dated = report_root / f"{timestamp}.json"
    latest = report_root / "latest.json"
    return dated, latest


def _format_stdout(report: Mapping[str, Any]) -> str:
    summary = dict(report.get("summary") or {})
    forward = dict(report.get("forward_returns") or {})
    assumptions = dict(report.get("assumptions") or {})
    lines = [
        (
            f"范围: {report.get('source')} | "
            f"{assumptions.get('start_date') or 'auto'} -> {assumptions.get('end_date') or 'latest'} | "
            f"A股个股 {report.get('universe', {}).get('equity_symbol_count')} 只"
        ),
        (
            f"回放: 参与 {report.get('universe', {}).get('replayed_symbol_count')} 只 | "
            f"买点信号日 {summary.get('buy_ready_days')} | 成交 {summary.get('trade_count')} 笔"
        ),
        (
            f"结果: 胜率 {summary.get('win_rate')} | "
            f"均笔 {summary.get('avg_return_pct')}% | "
            f"中位数 {summary.get('median_return_pct')}%"
        ),
        (
            f"持有: 平均 {summary.get('avg_holding_days')} 天 | "
            f"中位数 {summary.get('median_holding_days')} 天 | "
            f"退出 {summary.get('exit_reason_counts')}"
        ),
        (
            "逐笔连乘仅供感受分布，不代表组合净值: "
            f"{summary.get('naive_trade_compound_return_pct')}%"
        ),
    ]
    for horizon in FORWARD_HORIZONS:
        item = dict(forward.get(f"{horizon}d") or {})
        lines.append(
            f"{horizon}日远期: count={item.get('count')} win_rate={item.get('win_rate')} "
            f"avg={item.get('avg_return_pct')}% median={item.get('median_return_pct')}%"
        )
    top_winners = report.get("top_winners") or []
    if top_winners:
        lines.append(
            "Top winners: "
            + " | ".join(
                f"{item['symbol']} {item['entry_date']}->{item['exit_date']} {item['return_pct']}%"
                for item in top_winners[:5]
            )
        )
    top_losers = report.get("top_losers") or []
    if top_losers:
        lines.append(
            "Top losers: "
            + " | ".join(
                f"{item['symbol']} {item['entry_date']}->{item['exit_date']} {item['return_pct']}%"
                for item in top_losers[:5]
            )
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="回放子涵主策的历史信号。")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="项目 runtime 根目录。",
    )
    parser.add_argument(
        "--source",
        choices=("snapshot", "kline"),
        default=DEFAULT_SOURCE,
        help="snapshot=近180根快照，kline=全量缓存。",
    )
    parser.add_argument(
        "--start-date",
        help="只统计该日期及之后触发的买点信号，格式 YYYY-MM-DD。",
    )
    parser.add_argument(
        "--end-date",
        help="只使用该日期及之前的 K 线，格式 YYYY-MM-DD。",
    )
    parser.add_argument(
        "--limit-symbols",
        type=int,
        help="只回放前 N 只股票，便于快速烟测。",
    )
    parser.add_argument(
        "--max-hold-days",
        type=int,
        default=DEFAULT_MAX_HOLD_DAYS,
        help="最长持有交易日数，默认 20。",
    )
    parser.add_argument(
        "--report-root",
        default=str(DEFAULT_REPORT_ROOT),
        help="JSON 报告输出目录。",
    )
    parser.add_argument(
        "--print-trades",
        type=int,
        default=0,
        help="额外打印前 N 笔成交明细。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = Path(args.runtime_root)
    report_root = Path(args.report_root)
    report_root.mkdir(parents=True, exist_ok=True)
    config = OversoldReversalConfig()

    started_at = time.time()
    symbol_bars = _load_symbol_bars(
        runtime_root,
        source=args.source,
        start_date=args.start_date,
        end_date=args.end_date,
        limit_symbols=args.limit_symbols,
    )
    if not symbol_bars:
        print("未找到可回放的 TDX 数据。", file=sys.stderr)
        return 1

    trades: list[dict[str, Any]] = []
    buy_ready_days = 0
    sell_ready_days = 0
    replayed_symbol_count = 0
    progressed = 0
    for symbol, bars in symbol_bars.items():
        replay = _run_symbol_replay(
            symbol,
            bars,
            config=config,
            start_date=args.start_date,
            force_exit_last=True,
            max_hold_days=max(1, int(args.max_hold_days)),
        )
        if any(row.get("status") == "ok" for row in replay["timeline"]):
            replayed_symbol_count += 1
        trades.extend(replay["trades"])
        buy_ready_days += int(replay["buy_ready_days"])
        sell_ready_days += int(replay["sell_ready_days"])
        progressed += 1
        if progressed % 1000 == 0:
            elapsed = time.time() - started_at
            print(
                f"[progress] {progressed}/{len(symbol_bars)} symbols | "
                f"trades={len(trades)} | elapsed={elapsed:.1f}s"
            )

    trades.sort(key=lambda item: float(item["return_pct"]), reverse=True)
    summary = _summarize_trades(trades)
    summary["buy_ready_days"] = buy_ready_days
    summary["sell_ready_days"] = sell_ready_days
    forward_returns = _summarize_forward_returns(trades)
    bonus_split = _summarize_bonus_split(trades)
    top_winners = trades[:20]
    top_losers = list(reversed(trades[-20:])) if trades else []
    dated_path, latest_path = _report_paths(report_root)
    report = {
        "interface_version": "zihan-backtest/v1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "runtime_root": str(runtime_root),
        "source": args.source,
        "assumptions": {
            "entry": "buy_next_open_after_daily_close_signal",
            "exit": "sell_next_open_after_symmetric_signal_or_time_stop",
            "force_exit_last": True,
            "max_hold_days": max(1, int(args.max_hold_days)),
            "forward_horizons": list(FORWARD_HORIZONS),
            "start_date": args.start_date,
            "end_date": args.end_date,
        },
        "universe": {
            "equity_symbol_count": len(symbol_bars),
            "replayed_symbol_count": replayed_symbol_count,
        },
        "summary": summary,
        "forward_returns": forward_returns,
        "bonus_split": bonus_split,
        "top_winners": top_winners,
        "top_losers": top_losers,
        "trades": sorted(trades, key=lambda item: (str(item["entry_date"]), str(item["symbol"]))),
    }
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    dated_path.write_text(payload, encoding="utf-8")
    latest_path.write_text(payload, encoding="utf-8")

    print(_format_stdout(report))
    print(f"report: {dated_path}")
    if args.print_trades > 0:
        print("sample_trades:")
        for item in report["trades"][: args.print_trades]:
            print(
                f"- {item['symbol']} {item['entry_date']}->{item['exit_date']} "
                f"{item['return_pct']}% reason={item['exit_reason']} "
                f"hold={item['holding_days']}d rsi={round(float(item['weekly_rsi']), 2) if item.get('weekly_rsi') is not None else None}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
