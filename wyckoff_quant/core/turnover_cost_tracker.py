from __future__ import annotations

from typing import Any


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _typical_price(bar: dict[str, Any]) -> float | None:
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    close = _safe_float(bar.get("close"))
    if high is None or low is None or close is None:
        return close
    return (high + low + close) / 3.0


def _normalized_turnover(value: Any) -> float:
    raw = _safe_float(value)
    if raw is None:
        return 0.0
    return raw / 100.0 if raw > 1 else raw


def _volume_weighted_center(window: list[dict[str, Any]]) -> float | None:
    weighted_sum = 0.0
    total_volume = 0.0
    fallback_prices: list[float] = []
    for bar in window:
        price = _typical_price(bar)
        volume = _safe_float(bar.get("volume")) or 0.0
        if price is None:
            continue
        fallback_prices.append(price)
        weighted_sum += price * max(volume, 0.0)
        total_volume += max(volume, 0.0)
    if total_volume > 0:
        return weighted_sum / total_volume
    if fallback_prices:
        return sum(fallback_prices) / len(fallback_prices)
    return None


def compute_turnover_cost(
    kline_history: list[dict[str, Any]],
    *,
    short_window: int = 5,
    long_window: int = 20,
) -> dict[str, Any] | None:
    """Compute cost-center migration from price-volume history."""

    if len(kline_history) < max(short_window, long_window):
        return None

    short_slice = kline_history[-short_window:]
    long_slice = kline_history[-long_window:]
    cost_center_short = _volume_weighted_center(short_slice)
    cost_center_long = _volume_weighted_center(long_slice)
    if (
        cost_center_short is None
        or cost_center_long is None
        or cost_center_long <= 0
    ):
        return None

    elevation_rate = cost_center_short / cost_center_long - 1.0
    if elevation_rate > 0.02:
        migration_direction = "up"
    elif elevation_rate < -0.02:
        migration_direction = "down"
    else:
        migration_direction = "flat"

    turnover_short = sum(_normalized_turnover(bar.get("turnover_rate")) for bar in short_slice)
    turnover_long = sum(_normalized_turnover(bar.get("turnover_rate")) for bar in long_slice)

    latest_close = _safe_float(kline_history[-1].get("close"))
    reference_close = _safe_float(kline_history[-short_window].get("close"))
    high_turnover_with_hold = bool(
        turnover_short > 0.25
        and latest_close is not None
        and reference_close is not None
        and latest_close >= reference_close * 0.97
    )

    return {
        "cost_center_short": round(cost_center_short, 4),
        "cost_center_long": round(cost_center_long, 4),
        "migration_direction": migration_direction,
        "elevation_rate": round(elevation_rate, 4),
        "turnover_short": round(turnover_short, 4),
        "turnover_long": round(turnover_long, 4),
        "high_turnover_with_hold": high_turnover_with_hold,
    }


__all__ = ["compute_turnover_cost"]
