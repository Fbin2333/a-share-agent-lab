from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from math import sqrt
from pathlib import Path
from typing import Any, Iterable, Mapping
import json


ENGINE_VERSION = "oversold-reversal-engine/v1"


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
    normalized = [dict(item) for item in bars or [] if isinstance(item, Mapping)]
    normalized.sort(key=lambda item: str(item.get("date") or ""))
    return normalized


def aggregate_weekly_bars(daily_bars: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    grouped: list[dict[str, Any]] = []
    bucket: list[dict[str, Any]] = []
    current_key: tuple[int, int] | None = None

    for bar in _sort_bars(daily_bars):
        raw_date = str(bar.get("date") or "").strip()
        if not raw_date:
            continue
        current_date = date.fromisoformat(raw_date)
        key = current_date.isocalendar()[:2]
        if current_key is None:
            current_key = key
        if key != current_key:
            if bucket:
                grouped.append(_merge_week_bucket(bucket))
            bucket = []
            current_key = key
        bucket.append(bar)

    if bucket:
        grouped.append(_merge_week_bucket(bucket))
    return grouped


def _merge_week_bucket(bucket: list[dict[str, Any]]) -> dict[str, Any]:
    first = bucket[0]
    last = bucket[-1]
    volume = sum(int(item.get("volume") or 0) for item in bucket)
    amount = sum(float(item.get("amount") or 0.0) for item in bucket)
    return {
        "date": last.get("date"),
        "open": _safe_float(first.get("open")),
        "high": max(_safe_float(item.get("high")) or 0.0 for item in bucket),
        "low": min(_safe_float(item.get("low")) or 0.0 for item in bucket),
        "close": _safe_float(last.get("close")),
        "volume": volume,
        "amount": round(amount, 2),
        "bar_count": len(bucket),
    }


def compute_rsi_series(closes: Iterable[float | None], period: int) -> list[float | None]:
    values = [value if value is None else float(value) for value in closes]
    if period <= 0:
        raise ValueError("period must be > 0")
    if len(values) < period + 1:
        return [None] * len(values)

    gains: list[float] = []
    losses: list[float] = []
    for index in range(1, len(values)):
        current = values[index]
        previous = values[index - 1]
        if current is None or previous is None:
            gains.append(0.0)
            losses.append(0.0)
            continue
        delta = current - previous
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    result: list[float | None] = [None] * len(values)
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    result[period] = _rsi_from_average(avg_gain, avg_loss)

    for index in range(period, len(gains)):
        avg_gain = ((avg_gain * (period - 1)) + gains[index]) / period
        avg_loss = ((avg_loss * (period - 1)) + losses[index]) / period
        result[index + 1] = _rsi_from_average(avg_gain, avg_loss)
    return result


def _rsi_from_average(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0:
        if avg_gain == 0:
            return 50.0
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def compute_ema_series(closes: Iterable[float | None], period: int) -> list[float | None]:
    values = [value if value is None else float(value) for value in closes]
    if period <= 0:
        raise ValueError("period must be > 0")
    result: list[float | None] = []
    multiplier = 2.0 / (period + 1.0)
    ema: float | None = None
    for value in values:
        if value is None:
            result.append(ema)
            continue
        if ema is None:
            ema = value
        else:
            ema = (value - ema) * multiplier + ema
        result.append(ema)
    return result


def compute_macd_hist_series(
    closes: Iterable[float | None],
    *,
    fast_period: int,
    slow_period: int,
    signal_period: int,
) -> dict[str, list[float | None]]:
    values = [value if value is None else float(value) for value in closes]
    fast = compute_ema_series(values, fast_period)
    slow = compute_ema_series(values, slow_period)
    macd_line: list[float | None] = []
    for fast_value, slow_value in zip(fast, slow, strict=False):
        if fast_value is None or slow_value is None:
            macd_line.append(None)
        else:
            macd_line.append(fast_value - slow_value)
    signal_line = compute_ema_series(macd_line, signal_period)
    histogram: list[float | None] = []
    for macd_value, signal_value in zip(macd_line, signal_line, strict=False):
        if macd_value is None or signal_value is None:
            histogram.append(None)
        else:
            histogram.append(macd_value - signal_value)
    return {
        "macd_line": macd_line,
        "signal_line": signal_line,
        "histogram": histogram,
    }


def compute_bollinger_series(
    closes: Iterable[float | None],
    *,
    period: int,
    std_multiplier: float,
) -> dict[str, list[float | None]]:
    values = [value if value is None else float(value) for value in closes]
    middle: list[float | None] = [None] * len(values)
    upper: list[float | None] = [None] * len(values)
    lower: list[float | None] = [None] * len(values)
    if period <= 1:
        raise ValueError("period must be > 1")
    for index in range(period - 1, len(values)):
        window = values[index - period + 1 : index + 1]
        if any(item is None for item in window):
            continue
        sample = [float(item) for item in window if item is not None]
        mean = sum(sample) / period
        variance = sum((item - mean) ** 2 for item in sample) / period
        deviation = sqrt(variance)
        middle[index] = mean
        upper[index] = mean + std_multiplier * deviation
        lower[index] = mean - std_multiplier * deviation
    return {"middle": middle, "upper": upper, "lower": lower}


def compute_nine_turn_counts(
    closes: Iterable[float | None],
    *,
    compare_offset: int = 4,
) -> dict[str, list[int]]:
    values = [value if value is None else float(value) for value in closes]
    down_counts = [0] * len(values)
    up_counts = [0] * len(values)
    for index in range(compare_offset, len(values)):
        current = values[index]
        compare = values[index - compare_offset]
        if current is None or compare is None:
            continue
        if current < compare:
            down_counts[index] = down_counts[index - 1] + 1 if down_counts[index - 1] > 0 else 1
        if current > compare:
            up_counts[index] = up_counts[index - 1] + 1 if up_counts[index - 1] > 0 else 1
    return {"down": down_counts, "up": up_counts}


def build_provisional_bar_from_quote(
    quote: Mapping[str, Any],
    *,
    trade_date: str,
) -> dict[str, Any] | None:
    open_price = _safe_float(quote.get("open_price"))
    high = _safe_float(quote.get("high"))
    low = _safe_float(quote.get("low"))
    close = _safe_float(quote.get("price"))
    if None in {open_price, high, low, close}:
        return None
    return {
        "date": trade_date,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": int(quote.get("volume") or 0),
        "amount": float(quote.get("amount") or 0.0),
        "source": "realtime_quote",
    }


def merge_provisional_bar(
    daily_bars: Iterable[Mapping[str, Any]],
    provisional_bar: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    bars = _sort_bars(daily_bars)
    if provisional_bar is None:
        return bars
    merged = [dict(item) for item in bars]
    trade_date = str(provisional_bar.get("date") or "").strip()
    if merged and str(merged[-1].get("date") or "").strip() == trade_date:
        merged[-1] = dict(provisional_bar)
        return merged
    merged.append(dict(provisional_bar))
    return merged


def detect_doji(
    bar: Mapping[str, Any],
    *,
    body_to_range_max: float,
    min_shadow_ratio: float,
) -> dict[str, Any]:
    open_price = _safe_float(bar.get("open"))
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    close = _safe_float(bar.get("close"))
    if None in {open_price, high, low, close}:
        return {
            "is_doji": False,
            "body_to_range_ratio": None,
            "upper_shadow_ratio": None,
            "lower_shadow_ratio": None,
        }
    trading_range = max(high - low, 0.0)
    if trading_range <= 0:
        return {
            "is_doji": False,
            "body_to_range_ratio": 1.0,
            "upper_shadow_ratio": 0.0,
            "lower_shadow_ratio": 0.0,
        }
    body = abs(close - open_price)
    upper_shadow = high - max(open_price, close)
    lower_shadow = min(open_price, close) - low
    body_ratio = body / trading_range
    upper_ratio = max(0.0, upper_shadow) / trading_range
    lower_ratio = max(0.0, lower_shadow) / trading_range
    return {
        "is_doji": (
            body_ratio <= body_to_range_max
            and upper_ratio >= min_shadow_ratio
            and lower_ratio >= min_shadow_ratio
        ),
        "body_to_range_ratio": round(body_ratio, 6),
        "upper_shadow_ratio": round(upper_ratio, 6),
        "lower_shadow_ratio": round(lower_ratio, 6),
    }


@dataclass(frozen=True)
class OversoldReversalConfig:
    rsi_periods: tuple[int, int, int] = (2, 2, 11)
    primary_rsi_index: int = 0
    buy_rsi_max: float = 5.0
    sell_rsi_min: float = 95.0
    nine_turn_counts: tuple[int, ...] = (7, 8, 9)
    nine_turn_compare_offset: int = 4
    boll_period: int = 20
    boll_std_multiplier: float = 2.0
    boll_near_pct: float = 0.025
    doji_body_to_range_max: float = 0.18
    doji_min_shadow_ratio: float = 0.2
    macd_fast_period: int = 5
    macd_slow_period: int = 10
    macd_signal_period: int = 5
    min_daily_bars: int = 40
    min_weekly_bars: int = 12


class OversoldReversalEngine:
    def __init__(self, config: OversoldReversalConfig | None = None) -> None:
        self.config = config or OversoldReversalConfig()

    def evaluate_symbol(
        self,
        symbol: str,
        daily_bars: Iterable[Mapping[str, Any]],
        *,
        live_quote: Mapping[str, Any] | None = None,
        trade_date: str | None = None,
    ) -> dict[str, Any]:
        bars = _sort_bars(daily_bars)
        if len(bars) < self.config.min_daily_bars:
            return {
                "interface_version": ENGINE_VERSION,
                "symbol": symbol,
                "status": "insufficient_daily_bars",
                "daily_bar_count": len(bars),
            }

        if live_quote is not None and trade_date:
            provisional = build_provisional_bar_from_quote(live_quote, trade_date=trade_date)
            bars = merge_provisional_bar(bars, provisional)

        weekly_bars = aggregate_weekly_bars(bars)
        if len(weekly_bars) < self.config.min_weekly_bars:
            return {
                "interface_version": ENGINE_VERSION,
                "symbol": symbol,
                "status": "insufficient_weekly_bars",
                "daily_bar_count": len(bars),
                "weekly_bar_count": len(weekly_bars),
            }

        weekly_closes = [_safe_float(item.get("close")) for item in weekly_bars]
        daily_closes = [_safe_float(item.get("close")) for item in bars]

        weekly_rsi_lines = [
            compute_rsi_series(weekly_closes, period)
            for period in self.config.rsi_periods
        ]
        primary_rsi_line = weekly_rsi_lines[self.config.primary_rsi_index]
        nine_turn = compute_nine_turn_counts(
            weekly_closes,
            compare_offset=self.config.nine_turn_compare_offset,
        )
        down_count = nine_turn["down"][-1]
        up_count = nine_turn["up"][-1]
        primary_rsi = primary_rsi_line[-1]

        boll = compute_bollinger_series(
            daily_closes,
            period=self.config.boll_period,
            std_multiplier=self.config.boll_std_multiplier,
        )
        latest_bar = bars[-1]
        latest_close = _safe_float(latest_bar.get("close"))
        latest_low = _safe_float(latest_bar.get("low"))
        lower_band = boll["lower"][-1]
        upper_band = boll["upper"][-1]
        near_lower_pct = _band_proximity(latest_close, latest_low, lower_band)
        near_upper_pct = _band_proximity(
            latest_close,
            _safe_float(latest_bar.get("high")),
            upper_band,
        )
        doji = detect_doji(
            latest_bar,
            body_to_range_max=self.config.doji_body_to_range_max,
            min_shadow_ratio=self.config.doji_min_shadow_ratio,
        )

        macd = compute_macd_hist_series(
            daily_closes,
            fast_period=self.config.macd_fast_period,
            slow_period=self.config.macd_slow_period,
            signal_period=self.config.macd_signal_period,
        )
        histogram = macd["histogram"]
        hist_now = histogram[-1]
        hist_prev = histogram[-2] if len(histogram) >= 2 else None

        weekly_buy_gate = (
            down_count in self.config.nine_turn_counts
            and primary_rsi is not None
            and primary_rsi <= self.config.buy_rsi_max
        )
        weekly_sell_gate = (
            up_count in self.config.nine_turn_counts
            and primary_rsi is not None
            and primary_rsi >= self.config.sell_rsi_min
        )
        near_lower = (
            near_lower_pct is not None
            and near_lower_pct <= self.config.boll_near_pct
        )
        near_upper = (
            near_upper_pct is not None
            and near_upper_pct <= self.config.boll_near_pct
        )
        macd_green_shrinking = bool(
            hist_now is not None
            and hist_prev is not None
            and hist_now < 0
            and hist_prev < 0
            and hist_now > hist_prev
        )

        buy_ready = weekly_buy_gate and near_lower and bool(doji["is_doji"])
        sell_ready = weekly_sell_gate and near_upper and bool(doji["is_doji"])

        buy_score = 0.0
        if weekly_buy_gate:
            buy_score += 60.0
        if near_lower and near_lower_pct is not None:
            buy_score += 20.0 * (1.0 - _clamp(near_lower_pct / self.config.boll_near_pct, 0.0, 1.0))
        if doji["is_doji"]:
            buy_score += 15.0
        if macd_green_shrinking:
            buy_score += 5.0
        if down_count == 9:
            buy_score += 4.0
        elif down_count == 8:
            buy_score += 2.0

        sell_score = 0.0
        if weekly_sell_gate:
            sell_score += 60.0
        if near_upper and near_upper_pct is not None:
            sell_score += 20.0 * (1.0 - _clamp(near_upper_pct / self.config.boll_near_pct, 0.0, 1.0))
        if doji["is_doji"]:
            sell_score += 15.0
        if up_count == 9:
            sell_score += 4.0
        elif up_count == 8:
            sell_score += 2.0

        return {
            "interface_version": ENGINE_VERSION,
            "symbol": symbol,
            "status": "ok",
            "daily_bar_count": len(bars),
            "weekly_bar_count": len(weekly_bars),
            "effective_trade_date": latest_bar.get("date"),
            "daily": {
                "latest_bar": dict(latest_bar),
                "boll": {
                    "upper": _round_or_none(upper_band),
                    "middle": _round_or_none(boll["middle"][-1]),
                    "lower": _round_or_none(lower_band),
                    "near_lower": near_lower,
                    "near_lower_pct": _round_or_none(near_lower_pct, 6),
                    "near_upper": near_upper,
                    "near_upper_pct": _round_or_none(near_upper_pct, 6),
                    "near_pct_threshold": self.config.boll_near_pct,
                },
                "doji": dict(doji),
                "macd": {
                    "hist_now": _round_or_none(hist_now, 6),
                    "hist_prev": _round_or_none(hist_prev, 6),
                    "green_shrinking": macd_green_shrinking,
                },
            },
            "weekly": {
                "latest_bar": dict(weekly_bars[-1]),
                "nine_turn_down_count": down_count,
                "nine_turn_up_count": up_count,
                "rsi_lines": [
                    {
                        "period": period,
                        "value": _round_or_none(series[-1], 6),
                    }
                    for period, series in zip(self.config.rsi_periods, weekly_rsi_lines, strict=False)
                ],
                "primary_rsi": _round_or_none(primary_rsi, 6),
                "buy_gate": weekly_buy_gate,
                "sell_gate": weekly_sell_gate,
                "buy_rsi_max": self.config.buy_rsi_max,
                "sell_rsi_min": self.config.sell_rsi_min,
            },
            "buy_signal": {
                "ready": buy_ready,
                "score": round(buy_score, 4),
                "hard_conditions": {
                    "weekly_nine_turn_7_8_9": down_count in self.config.nine_turn_counts,
                    "weekly_rsi_le_5": primary_rsi is not None and primary_rsi <= self.config.buy_rsi_max,
                    "daily_boll_near_lower": near_lower,
                    "daily_doji": bool(doji["is_doji"]),
                },
                "bonus": {
                    "daily_macd_green_shrinking": macd_green_shrinking,
                },
            },
            "sell_signal": {
                "ready": sell_ready,
                "score": round(sell_score, 4),
                "hard_conditions": {
                    "weekly_nine_turn_7_8_9": up_count in self.config.nine_turn_counts,
                    "weekly_rsi_ge_95": primary_rsi is not None and primary_rsi >= self.config.sell_rsi_min,
                    "daily_boll_near_upper": near_upper,
                    "daily_doji": bool(doji["is_doji"]),
                },
            },
        }

    def screen_buy_candidates(
        self,
        symbol_bars: Mapping[str, Iterable[Mapping[str, Any]]],
        *,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        scored: list[dict[str, Any]] = []
        for symbol, bars in symbol_bars.items():
            card = self.evaluate_symbol(symbol, bars)
            if card.get("status") != "ok":
                continue
            weekly = dict(card.get("weekly") or {})
            if not weekly.get("buy_gate"):
                continue
            scored.append(card)
        scored.sort(
            key=lambda item: (
                bool(dict(item.get("buy_signal") or {}).get("ready")),
                float(dict(item.get("buy_signal") or {}).get("score") or 0.0),
                int(dict(item.get("weekly") or {}).get("nine_turn_down_count") or 0),
            ),
            reverse=True,
        )
        if limit is not None:
            return scored[: max(int(limit), 0)]
        return scored

    def load_tdx_snapshot_bars(self, runtime_root: str | Path) -> dict[str, list[dict[str, Any]]]:
        root = Path(runtime_root)
        snapshot_path = root / "market_cache" / "tdx" / "screener_snapshot.json"
        if snapshot_path.exists():
            payload = _read_json(snapshot_path)
            symbols = payload.get("symbols") or {}
            if isinstance(symbols, Mapping):
                return {
                    str(symbol): _sort_bars(bars)
                    for symbol, bars in symbols.items()
                    if isinstance(bars, list)
                }

        kline_dir = root / "market_cache" / "tdx" / "kline"
        if not kline_dir.exists():
            return {}
        bars_by_symbol: dict[str, list[dict[str, Any]]] = {}
        for path in kline_dir.glob("*.json"):
            payload = _read_json(path)
            bars = payload.get("bars") or []
            if not isinstance(bars, list) or not bars:
                continue
            bars_by_symbol[path.stem] = _sort_bars(bars[-180:])
        return bars_by_symbol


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


def _round_or_none(value: float | None, ndigits: int = 4) -> float | None:
    if value is None:
        return None
    return round(float(value), ndigits)


__all__ = [
    "ENGINE_VERSION",
    "OversoldReversalConfig",
    "OversoldReversalEngine",
    "aggregate_weekly_bars",
    "build_provisional_bar_from_quote",
    "compute_bollinger_series",
    "compute_macd_hist_series",
    "compute_nine_turn_counts",
    "compute_rsi_series",
    "detect_doji",
    "merge_provisional_bar",
]
