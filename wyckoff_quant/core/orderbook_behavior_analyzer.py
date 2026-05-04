from __future__ import annotations

from datetime import datetime
from statistics import mean
from typing import Any


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_time_label(point: dict[str, Any]) -> str | None:
    raw = point.get("as_of") or point.get("time")
    if not raw:
        return None
    if isinstance(raw, str):
        if len(raw) == 5 and raw[2] == ":":
            return raw
        try:
            return datetime.fromisoformat(raw).strftime("%H:%M")
        except ValueError:
            parts = raw.split()
            if parts:
                time_part = parts[-1]
                if len(time_part) >= 5:
                    return time_part[:5]
    return None


def _point_price(point: dict[str, Any]) -> float | None:
    return _safe_float(point.get("price")) or _safe_float(point.get("close_price"))


def _point_volume(point: dict[str, Any]) -> float:
    return (
        _safe_float(point.get("minute_volume"))
        or _safe_float(point.get("volume"))
        or 0.0
    )


def _parse_levels(levels: list[Any]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for index, level in enumerate(levels, start=1):
        if isinstance(level, dict):
            price = _safe_float(level.get("price"))
            queued_volume = (
                _safe_float(level.get("queued_volume"))
                or _safe_float(level.get("volume"))
                or _safe_float(level.get("size"))
            )
            parsed.append(
                {
                    "level": level.get("level") or index,
                    "price": price,
                    "queued_volume": queued_volume or 0.0,
                }
            )
        elif isinstance(level, (list, tuple)) and len(level) >= 2:
            parsed.append(
                {
                    "level": index,
                    "price": _safe_float(level[0]),
                    "queued_volume": _safe_float(level[1]) or 0.0,
                }
            )
    return parsed


def _extract_pressure_levels(
    intraday_bundle: dict[str, Any],
    *,
    side: str,
) -> list[dict[str, Any]]:
    snapshot_items = list(((intraday_bundle.get("snapshot") or {}).get("items") or []))
    item = snapshot_items[0] if snapshot_items else {}
    order_book = item.get("order_book")
    if isinstance(order_book, dict):
        raw_levels = (
            order_book.get(side)
            or order_book.get(f"{side}_levels")
            or order_book.get(f"{side}_queue")
            or []
        )
        parsed = _parse_levels(list(raw_levels))
        if parsed:
            return parsed

    queue = intraday_bundle.get(f"{side}_queue") or {}
    parsed = _parse_levels(list(queue.get("levels") or []))
    if parsed:
        return parsed

    price_key = f"{side}_price_1"
    volume_key = f"{side}_volume_1"
    if item.get(price_key) is not None or item.get(volume_key) is not None:
        return [
            {
                "level": 1,
                "price": _safe_float(item.get(price_key)),
                "queued_volume": _safe_float(item.get(volume_key)) or 0.0,
            }
        ]
    return []


def _price_return(points: list[dict[str, Any]]) -> float:
    if len(points) < 2:
        return 0.0
    first_price = _point_price(points[0])
    last_price = _point_price(points[-1])
    if first_price is None or last_price is None or first_price <= 0:
        return 0.0
    return last_price / first_price - 1.0


def _key_level_defense(levels: list[dict[str, Any]]) -> dict[str, Any]:
    if not levels:
        return {"detected": False, "level": None, "defense_strength": None}

    strongest = max(levels, key=lambda item: item.get("queued_volume") or 0.0)
    strongest_volume = strongest.get("queued_volume") or 0.0
    peer_volumes = [
        item.get("queued_volume") or 0.0
        for item in levels
        if item is not strongest
    ]
    baseline = mean(peer_volumes) if peer_volumes else strongest_volume
    if baseline <= 0:
        strength = "weak"
    else:
        ratio = strongest_volume / baseline
        if ratio > 3:
            strength = "strong"
        elif ratio > 2:
            strength = "moderate"
        else:
            strength = "weak"
    return {
        "detected": strongest_volume > 0,
        "level": strongest.get("price"),
        "defense_strength": strength,
    }


def _active_sweep(points: list[dict[str, Any]]) -> dict[str, Any]:
    minute_volumes = [_point_volume(point) for point in points if _point_volume(point) > 0]
    if len(points) < 2 or not minute_volumes:
        return {"detected": False, "direction": None, "swept_volume": 0.0}

    avg_minute_volume = sum(minute_volumes) / len(minute_volumes)
    best_direction: str | None = None
    best_volume = 0.0
    for index in range(1, len(points)):
        current_volume = _point_volume(points[index])
        prev_price = _point_price(points[index - 1])
        current_price = _point_price(points[index])
        if (
            avg_minute_volume <= 0
            or current_volume <= avg_minute_volume * 3
            or prev_price is None
            or current_price is None
            or current_price == prev_price
        ):
            continue
        if current_volume > best_volume:
            best_volume = current_volume
            best_direction = "buy" if current_price > prev_price else "sell"

    return {
        "detected": best_direction is not None,
        "direction": best_direction,
        "swept_volume": round(best_volume, 4),
    }


def _session_phase_strength(points: list[dict[str, Any]]) -> str:
    morning = [
        point
        for point in points
        if (time_label := _extract_time_label(point)) is not None
        and "09:30" <= time_label <= "11:30"
    ]
    afternoon = [
        point
        for point in points
        if (time_label := _extract_time_label(point)) is not None
        and "13:00" <= time_label <= "15:00"
    ]
    eod = [
        point
        for point in points
        if (time_label := _extract_time_label(point)) is not None
        and time_label >= "14:30"
    ]

    eod_return = _price_return(eod)
    if eod_return > 0.005:
        return "eod_spike"
    if eod_return < -0.005:
        return "eod_dump"

    morning_return = _price_return(morning)
    afternoon_return = _price_return(afternoon)
    if morning_return > 0.005 and afternoon_return >= 0:
        return "morning_strong"
    if afternoon_return > morning_return:
        return "afternoon_strong"
    return "balanced"


def analyze_orderbook_behavior(
    intraday_bundle: dict[str, Any],
) -> dict[str, Any] | None:
    """Analyze a captured intraday bundle without performing network I/O."""

    if not isinstance(intraday_bundle, dict):
        return None
    required_keys = ["snapshot", "trend", "buy_queue", "sell_queue", "price_queue"]
    if any(not isinstance(intraday_bundle.get(key), dict) for key in required_keys):
        return None

    snapshot_items = list(((intraday_bundle.get("snapshot") or {}).get("items") or []))
    trend_points = list(((intraday_bundle.get("trend") or {}).get("points") or []))
    if not snapshot_items or not trend_points:
        return None

    buy_levels = _extract_pressure_levels(intraday_bundle, side="buy")
    sell_levels = _extract_pressure_levels(intraday_bundle, side="sell")
    if not buy_levels or not sell_levels:
        return None

    buy_total = sum(level.get("queued_volume") or 0.0 for level in buy_levels)
    sell_total = sum(level.get("queued_volume") or 0.0 for level in sell_levels)
    total_pressure = buy_total + sell_total
    if total_pressure <= 0:
        buy_pressure = 0.5
        sell_pressure = 0.5
    else:
        buy_pressure = buy_total / total_pressure
        sell_pressure = sell_total / total_pressure
    pressure_ratio = buy_total / max(sell_total, 1.0)

    if pressure_ratio > 1.5:
        queue_imbalance = "buy_heavy"
    elif pressure_ratio < 0.67:
        queue_imbalance = "sell_heavy"
    else:
        queue_imbalance = "balanced"

    return {
        "buy_pressure": round(buy_pressure, 4),
        "sell_pressure": round(sell_pressure, 4),
        "pressure_ratio": round(pressure_ratio, 4),
        "key_level_defense": _key_level_defense(
            _parse_levels(list((intraday_bundle.get("buy_queue") or {}).get("levels") or []))
        ),
        "active_sweep": _active_sweep(trend_points),
        "queue_imbalance": queue_imbalance,
        "session_phase_strength": _session_phase_strength(trend_points),
    }


__all__ = ["analyze_orderbook_behavior"]
