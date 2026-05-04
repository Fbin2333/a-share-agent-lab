from __future__ import annotations

from typing import Any


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _align_bars(
    stock_bars: list[dict[str, Any]],
    benchmark_bars: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    benchmark_by_date = {
        bar.get("date"): bar
        for bar in benchmark_bars
        if isinstance(bar, dict) and bar.get("date")
    }
    aligned: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for stock_bar in stock_bars:
        if not isinstance(stock_bar, dict):
            continue
        date = stock_bar.get("date")
        benchmark_bar = benchmark_by_date.get(date)
        if not date or not isinstance(benchmark_bar, dict):
            continue
        stock_close = _safe_float(stock_bar.get("close"))
        benchmark_close = _safe_float(benchmark_bar.get("close"))
        if (
            stock_close is None
            or benchmark_close is None
            or stock_close <= 0
            or benchmark_close <= 0
        ):
            continue
        aligned.append((stock_bar, benchmark_bar))
    return aligned


def _relative_ratio(
    aligned_bars: list[tuple[dict[str, Any], dict[str, Any]]],
    window: int,
) -> float | None:
    if len(aligned_bars) <= window:
        return None

    latest_stock = _safe_float(aligned_bars[-1][0].get("close"))
    latest_benchmark = _safe_float(aligned_bars[-1][1].get("close"))
    start_stock = _safe_float(aligned_bars[-(window + 1)][0].get("close"))
    start_benchmark = _safe_float(aligned_bars[-(window + 1)][1].get("close"))
    if (
        latest_stock is None
        or latest_benchmark is None
        or start_stock is None
        or start_benchmark is None
        or start_stock <= 0
        or start_benchmark <= 0
    ):
        return None

    stock_ratio = latest_stock / start_stock
    benchmark_ratio = latest_benchmark / start_benchmark
    if benchmark_ratio <= 0:
        return None
    return stock_ratio / benchmark_ratio


def _against_market_days(
    aligned_bars: list[tuple[dict[str, Any], dict[str, Any]]],
) -> int:
    days = 0
    for stock_bar, benchmark_bar in reversed(aligned_bars):
        benchmark_change = _safe_float(benchmark_bar.get("change_pct"))
        stock_change = _safe_float(stock_bar.get("change_pct"))
        if benchmark_change is None or stock_change is None:
            break
        if benchmark_change < -0.3 and stock_change > benchmark_change * 0.5:
            days += 1
            continue
        break
    return days


def compute_relative_strength(
    stock_bars: list[dict[str, Any]],
    benchmark_bars: list[dict[str, Any]],
    *,
    short_window: int = 5,
    long_window: int = 20,
) -> dict[str, Any] | None:
    """Compute stock-vs-benchmark strength on aligned daily bars."""

    required = max(short_window, long_window) + 1
    aligned_bars = _align_bars(stock_bars, benchmark_bars)
    if len(aligned_bars) < required:
        return None

    rs_5d = _relative_ratio(aligned_bars, short_window)
    rs_20d = _relative_ratio(aligned_bars, long_window)
    if rs_5d is None or rs_20d is None:
        return None

    if rs_5d > rs_20d * 1.03:
        rs_trend = "improving"
    elif rs_5d < rs_20d * 0.97:
        rs_trend = "declining"
    else:
        rs_trend = "stable"

    against_market_days = _against_market_days(aligned_bars)
    return {
        "rs_5d": round(rs_5d, 4),
        "rs_20d": round(rs_20d, 4),
        "rs_trend": rs_trend,
        "against_market": against_market_days >= 2,
        "against_market_days": against_market_days,
    }


__all__ = ["compute_relative_strength"]
