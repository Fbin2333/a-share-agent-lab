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


def _normalized_turnover(value: Any) -> float:
    raw = _safe_float(value)
    if raw is None:
        return 0.0
    return raw / 100.0 if raw > 1 else raw


def _daily_change_pct(kline_history: list[dict[str, Any]], index: int) -> float | None:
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


def _close_percentile(window: list[dict[str, Any]], close: float) -> float:
    closes = [
        _safe_float(bar.get("close"))
        for bar in window
        if _safe_float(bar.get("close")) is not None
    ]
    if not closes:
        return 0.0
    return sum(1 for item in closes if item <= close) / len(closes)


def _is_at_high(
    kline_history: list[dict[str, Any]],
    index: int,
    *,
    high_percentile: float,
    lookback_days: int,
) -> bool:
    close = _safe_float(kline_history[index].get("close"))
    if close is None:
        return False
    window = kline_history[max(0, index - lookback_days + 1) : index + 1]
    return _close_percentile(window, close) > high_percentile


def _recent_flow_window(
    kline_history: list[dict[str, Any]],
    fund_flow_history: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if not fund_flow_history:
        return []
    flow_by_date = {
        flow.get("date"): flow
        for flow in fund_flow_history
        if isinstance(flow, dict) and flow.get("date")
    }
    aligned = [
        flow_by_date[bar.get("date")]
        for bar in kline_history[-3:]
        if bar.get("date") in flow_by_date
    ]
    if len(aligned) == 3:
        return aligned
    return fund_flow_history[-3:]


def _linear_slope(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    x_values = list(range(len(values)))
    x_mean = sum(x_values) / len(x_values)
    y_mean = sum(values) / len(values)
    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, values))
    denominator = sum((x - x_mean) ** 2 for x in x_values)
    if denominator == 0:
        return 0.0
    return numerator / denominator


def detect_distribution_warning(
    kline_history: list[dict[str, Any]],
    fund_flow_history: list[dict[str, Any]] | None = None,
    *,
    high_percentile: float = 0.80,
    lookback_days: int = 60,
) -> dict[str, Any] | None:
    """Detect whether a stock is showing high-level distribution signs."""

    if len(kline_history) < max(lookback_days, 20):
        return None

    latest_close = _safe_float(kline_history[-1].get("close"))
    if latest_close is None:
        return None

    is_at_high = _is_at_high(
        kline_history,
        len(kline_history) - 1,
        high_percentile=high_percentile,
        lookback_days=lookback_days,
    )
    days_at_high = 0
    if is_at_high:
        for index in range(len(kline_history) - 1, -1, -1):
            if not _is_at_high(
                kline_history,
                index,
                high_percentile=high_percentile,
                lookback_days=lookback_days,
            ):
                break
            days_at_high += 1

    evidence: list[str] = []
    if is_at_high:
        recent5 = kline_history[-5:]
        latest_close = _safe_float(recent5[-1].get("close"))
        reference_close = _safe_float(recent5[0].get("close"))
        avg_volume_5 = _avg_volume(recent5)
        avg_volume_20 = _avg_volume(kline_history[-20:])
        if (
            latest_close is not None
            and reference_close is not None
            and reference_close > 0
            and latest_close / reference_close - 1.0 < 0.01
            and avg_volume_20 > 0
            and avg_volume_5 / avg_volume_20 > 1.2
        ):
            evidence.append("volume_price_divergence_at_high")

        turnover_5 = sum(_normalized_turnover(bar.get("turnover_rate")) for bar in recent5)
        if turnover_5 > 0.30:
            evidence.append("high_turnover_at_peak")

        recent_flows = _recent_flow_window(kline_history, fund_flow_history)
        flow_values = [
            _safe_float(flow.get("main_net_inflow")) or 0.0 for flow in recent_flows
        ]
        if len(flow_values) == 3 and _linear_slope(flow_values) < 0 and sum(flow_values) < 0:
            evidence.append("main_outflow_accelerating")

        last3 = kline_history[-3:]
        max_gain = max(
            (_daily_change_pct(kline_history, len(kline_history) - len(last3) + idx) or 0.0)
            for idx in range(len(last3))
        )
        all_expanded = True
        for offset, _bar in enumerate(last3):
            index = len(kline_history) - len(last3) + offset
            avg20 = _avg_volume(kline_history[max(0, index - 19) : index + 1])
            volume = _safe_float(kline_history[index].get("volume")) or 0.0
            if avg20 <= 0 or volume <= avg20:
                all_expanded = False
                break
        if max_gain < 1.0 and all_expanded:
            evidence.append("price_stalling_on_volume")

    distribution_score = round(len(evidence) / 4.0, 4)
    if not is_at_high or not evidence:
        risk_level = "safe"
    elif len(evidence) == 1:
        risk_level = "caution"
    elif len(evidence) == 2:
        risk_level = "warning"
    else:
        risk_level = "danger"

    return {
        "risk_level": risk_level,
        "evidence": evidence,
        "distribution_score": distribution_score,
        "days_at_high": days_at_high if is_at_high else 0,
    }


__all__ = ["detect_distribution_warning"]
