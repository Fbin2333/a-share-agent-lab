from __future__ import annotations

from typing import Any


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _avg_volume(bars: list[dict[str, Any]]) -> float:
    volumes = [
        _safe_float(bar.get("volume"))
        for bar in bars
        if isinstance(bar, dict) and _safe_float(bar.get("volume")) is not None
    ]
    if not volumes:
        return 0.0
    return sum(volumes) / len(volumes)


def _daily_change_pct(
    kline_history: list[dict[str, Any]],
    index: int,
) -> float | None:
    raw = _safe_float(kline_history[index].get("change_pct"))
    if raw is not None:
        return raw
    if index <= 0:
        return None
    prev_close = _safe_float(kline_history[index - 1].get("close"))
    close = _safe_float(kline_history[index].get("close"))
    if prev_close is None or close is None or prev_close <= 0:
        return None
    return (close / prev_close - 1.0) * 100.0


def _close_percentile(closes: list[float], latest_close: float) -> float:
    if not closes:
        return 0.0
    at_or_below = sum(1 for close in closes if close <= latest_close)
    return at_or_below / len(closes)


def analyze_volume_price(
    kline_history: list[dict[str, Any]],
    *,
    lookback: int = 20,
) -> dict[str, Any] | None:
    """Analyze whether price action is confirmed by recent volume."""

    if len(kline_history) < max(lookback, 5):
        return None

    recent5 = kline_history[-5:]
    volume_baseline = _avg_volume(kline_history[-20:])
    recent_volume = _avg_volume(recent5)
    volume_ratio = recent_volume / volume_baseline if volume_baseline > 0 else 1.0

    latest_close = _safe_float(kline_history[-1].get("close"))
    ref_close = _safe_float(kline_history[-5].get("close"))
    if latest_close is None or ref_close is None or ref_close <= 0:
        return None
    price_return_5d = latest_close / ref_close - 1.0

    price_up = price_return_5d > 0.005
    price_down = price_return_5d < -0.005
    volume_expand = volume_ratio > 1.1
    volume_shrink = volume_ratio < 0.9

    daily_confirmation = "neutral"
    divergence_type: str | None = None
    if (price_up and volume_expand) or (price_down and volume_shrink):
        daily_confirmation = "confirmed"
    elif price_up and volume_shrink:
        daily_confirmation = "divergent"
        divergence_type = "price_up_volume_down"
    elif price_down and volume_expand:
        daily_confirmation = "divergent"
        divergence_type = "price_down_volume_up"

    divergence_days = 0
    for index in range(len(kline_history) - 1, 0, -1):
        recent_window = kline_history[max(0, index - 5) : index]
        avg_prev5 = _avg_volume(recent_window)
        current_volume = _safe_float(kline_history[index].get("volume")) or 0.0
        change_pct = _daily_change_pct(kline_history, index)
        if avg_prev5 <= 0 or change_pct is None:
            break
        is_divergent = (
            (change_pct > 0 and current_volume < avg_prev5)
            or (change_pct < 0 and current_volume > avg_prev5)
        )
        if not is_divergent:
            break
        divergence_days += 1

    trailing60 = [
        _safe_float(bar.get("close"))
        for bar in kline_history[-60:]
        if _safe_float(bar.get("close")) is not None
    ]
    close_percentile = _close_percentile(trailing60, latest_close)
    if volume_expand and close_percentile > 0.8:
        volume_at_position = "high_volume_at_resistance"
    elif volume_expand and close_percentile < 0.2:
        volume_at_position = "high_volume_at_support"
    else:
        volume_at_position = "normal"

    stopping_volume = False
    start_index = max(1, len(kline_history) - 10)
    for index in range(start_index, len(kline_history) - 1):
        change_pct = _daily_change_pct(kline_history, index)
        avg20 = _avg_volume(kline_history[max(0, index - 19) : index + 1])
        volume = _safe_float(kline_history[index].get("volume")) or 0.0
        current_close = _safe_float(kline_history[index].get("close"))
        next_close = _safe_float(kline_history[index + 1].get("close"))
        if (
            change_pct is not None
            and change_pct < -2.0
            and avg20 > 0
            and volume > avg20 * 1.5
            and current_close is not None
            and next_close is not None
            and next_close >= current_close
        ):
            stopping_volume = True
            break

    climax_volume = False
    recent5_max_volume = max(
        (_safe_float(bar.get("volume")) or 0.0) for bar in recent5
    )
    if volume_baseline > 0 and recent5_max_volume > volume_baseline * 2.5:
        climax_volume = True

    low_volume_test = False
    for index in range(max(5, len(kline_history) - 5), len(kline_history)):
        current_close = _safe_float(kline_history[index].get("close"))
        reference_close = _safe_float(kline_history[index - 5].get("close"))
        avg20 = _avg_volume(kline_history[max(0, index - 19) : index + 1])
        volume = _safe_float(kline_history[index].get("volume")) or 0.0
        if (
            current_close is not None
            and reference_close is not None
            and reference_close > 0
            and current_close < reference_close * 0.98
            and avg20 > 0
            and volume < avg20 * 0.6
        ):
            low_volume_test = True
            break

    return {
        "daily_confirmation": daily_confirmation,
        "divergence_type": divergence_type,
        "divergence_days": divergence_days,
        "volume_at_position": volume_at_position,
        "stopping_volume": stopping_volume,
        "climax_volume": climax_volume,
        "low_volume_test": low_volume_test,
    }


__all__ = ["analyze_volume_price"]
