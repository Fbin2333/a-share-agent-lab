from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any, Iterable, Mapping
import json

from wyckoff_quant.core.oversold_reversal_engine import (
    OversoldReversalConfig,
    aggregate_weekly_bars,
    build_provisional_bar_from_quote,
    compute_bollinger_series,
    compute_macd_hist_series,
    compute_nine_turn_counts,
    compute_rsi_series,
    merge_provisional_bar,
)


ENGINE_VERSION = "obvious-reversal-strategies/v1"
DEFAULT_HORIZON_DAYS = (5, 10, 15, 20)


@dataclass(frozen=True)
class ObviousReversalStrategyProfile:
    strategy_id: str
    display_name: str
    description: str
    hold_days: int
    review_chase_limit_pct: float
    close_chase_limit_pct: float
    stop_loss_pct: float
    take_profit_pct: float
    buy_position_pct: float
    selection_pool_size: int
    review_top_n: int


STRATEGY_PROFILES: tuple[ObviousReversalStrategyProfile, ...] = (
    ObviousReversalStrategyProfile(
        strategy_id="oversold-hammer",
        display_name="超跌锤子反转",
        description="周线极弱门槛成立后，日线在下轨附近打出长下影锤子并收红。",
        hold_days=20,
        review_chase_limit_pct=3.5,
        close_chase_limit_pct=6.0,
        stop_loss_pct=-8.0,
        take_profit_pct=18.0,
        buy_position_pct=0.11,
        selection_pool_size=10,
        review_top_n=6,
    ),
    ObviousReversalStrategyProfile(
        strategy_id="oversold-engulf",
        display_name="超跌吞没反转",
        description="周线极弱门槛成立后，日线在下轨附近打出阳包阴反包。",
        hold_days=15,
        review_chase_limit_pct=3.0,
        close_chase_limit_pct=5.5,
        stop_loss_pct=-7.0,
        take_profit_pct=16.0,
        buy_position_pct=0.10,
        selection_pool_size=10,
        review_top_n=6,
    ),
    ObviousReversalStrategyProfile(
        strategy_id="stopping-volume-reversal",
        display_name="放量止跌反转",
        description="周线极弱门槛成立后，最近 10 日出现放量止跌，且当日仍贴近下轨。",
        hold_days=15,
        review_chase_limit_pct=2.8,
        close_chase_limit_pct=5.0,
        stop_loss_pct=-7.0,
        take_profit_pct=15.0,
        buy_position_pct=0.10,
        selection_pool_size=10,
        review_top_n=6,
    ),
    ObviousReversalStrategyProfile(
        strategy_id="ma5-reclaim-reversal",
        display_name="五日线收复反转",
        description="周线极弱门槛成立后，日线贴下轨并重新站回 5 日线，MACD 绿柱缩短。",
        hold_days=15,
        review_chase_limit_pct=2.5,
        close_chase_limit_pct=4.5,
        stop_loss_pct=-6.5,
        take_profit_pct=14.0,
        buy_position_pct=0.09,
        selection_pool_size=8,
        review_top_n=5,
    ),
    ObviousReversalStrategyProfile(
        strategy_id="oversold-gap-reversal",
        display_name="跳空反包反转",
        description="周线极弱门槛成立后，10 日急跌背景下出现低开转强反包，MACD 绿柱缩短。",
        hold_days=10,
        review_chase_limit_pct=2.5,
        close_chase_limit_pct=4.0,
        stop_loss_pct=-6.0,
        take_profit_pct=12.0,
        buy_position_pct=0.09,
        selection_pool_size=6,
        review_top_n=4,
    ),
)

PROFILE_BY_ID = {
    profile.strategy_id: profile
    for profile in STRATEGY_PROFILES
}


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _sort_bars(bars: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized = [dict(item) for item in bars if isinstance(item, Mapping)]
    normalized.sort(key=lambda item: str(item.get("date") or ""))
    return normalized


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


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
        )
    )


def _body_ratio(bar: Mapping[str, Any]) -> float | None:
    open_price = _safe_float(bar.get("open"))
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    close = _safe_float(bar.get("close"))
    if None in {open_price, high, low, close}:
        return None
    trading_range = high - low
    if trading_range <= 0:
        return None
    return abs(close - open_price) / trading_range


def _lower_shadow_ratio(bar: Mapping[str, Any]) -> float | None:
    open_price = _safe_float(bar.get("open"))
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    close = _safe_float(bar.get("close"))
    if None in {open_price, high, low, close}:
        return None
    trading_range = high - low
    if trading_range <= 0:
        return None
    return (min(open_price, close) - low) / trading_range


def _sma(values: list[float | None], index: int, period: int) -> float | None:
    if index + 1 < period:
        return None
    window = values[index - period + 1 : index + 1]
    if any(item is None for item in window):
        return None
    return sum(float(item) for item in window if item is not None) / period


def _pct_change(previous: float | None, current: float | None) -> float | None:
    if previous in (None, 0.0) or current is None:
        return None
    return current / previous - 1.0


def _band_proximity(
    close_value: float | None,
    wick_value: float | None,
    band_value: float | None,
) -> float | None:
    if close_value is None or band_value in (None, 0.0):
        return None
    distances = [abs(close_value - band_value) / abs(band_value)]
    if wick_value is not None:
        distances.append(abs(wick_value - band_value) / abs(band_value))
    return min(distances)


def _avg_volume(
    bars: list[dict[str, Any]],
    *,
    start: int,
    end: int,
) -> float | None:
    values = [
        _safe_float(bars[index].get("volume"))
        for index in range(start, end + 1)
        if 0 <= index < len(bars)
    ]
    filtered = [item for item in values if item is not None]
    if not filtered:
        return None
    return sum(filtered) / len(filtered)


def _daily_change_pct(bars: list[dict[str, Any]], index: int) -> float | None:
    raw = _safe_float(bars[index].get("change_pct"))
    if raw is not None:
        return raw / 100.0 if abs(raw) > 1.5 else raw
    if index <= 0:
        return None
    previous_close = _safe_float(bars[index - 1].get("close"))
    current_close = _safe_float(bars[index].get("close"))
    return _pct_change(previous_close, current_close)


def _has_stopping_volume(
    bars: list[dict[str, Any]],
    index: int,
) -> bool:
    start_index = max(1, index - 9)
    for current_index in range(start_index, index):
        change_pct = _daily_change_pct(bars, current_index)
        avg20 = _avg_volume(
            bars,
            start=max(0, current_index - 19),
            end=current_index,
        )
        volume = _safe_float(bars[current_index].get("volume")) or 0.0
        current_close = _safe_float(bars[current_index].get("close"))
        next_close = _safe_float(bars[current_index + 1].get("close"))
        if (
            change_pct is not None
            and change_pct < -0.02
            and avg20 not in (None, 0.0)
            and volume > avg20 * 1.5
            and current_close is not None
            and next_close is not None
            and next_close >= current_close
        ):
            return True
    return False


def _score_signal(
    strategy_id: str,
    row: Mapping[str, Any],
) -> float:
    near_lower_pct = _safe_float(row.get("near_lower_pct")) or 0.0
    lower_shadow = _safe_float(row.get("lower_shadow_ratio")) or 0.0
    down_count = int(row.get("down_count") or 0)
    score = 60.0
    score += max(0.0, 12.0 * (1.0 - near_lower_pct / 0.025))
    score += min(lower_shadow, 0.65) * 18.0
    if bool(row.get("macd_green_shrinking")):
        score += 8.0
    if bool(row.get("stopping_volume")):
        score += 8.0
    if strategy_id == "oversold-gap-reversal":
        ret10 = _safe_float(row.get("ret10"))
        if ret10 is not None:
            score += min(abs(ret10) * 50.0, 14.0)
    if strategy_id == "ma5-reclaim-reversal":
        score += 4.0
    if down_count == 9:
        score += 4.0
    elif down_count == 8:
        score += 2.0
    return round(score, 4)


def _is_signal_ready(strategy_id: str, row: Mapping[str, Any]) -> bool:
    weekly_buy_gate = bool(row.get("weekly_buy_gate"))
    near_lower = bool(row.get("near_lower"))
    bullish = bool(row.get("bullish"))
    lower_shadow = _safe_float(row.get("lower_shadow_ratio"))
    body_ratio = _safe_float(row.get("body_ratio"))
    macd_green_shrinking = bool(row.get("macd_green_shrinking"))
    gap_down = bool(row.get("gap_down"))
    flush = bool(row.get("flush"))
    stopping_volume = bool(row.get("stopping_volume"))
    ma5_reclaim = bool(row.get("ma5_reclaim"))
    bullish_engulf = bool(row.get("bullish_engulf"))
    ret10 = _safe_float(row.get("ret10"))

    if strategy_id == "oversold-hammer":
        return (
            weekly_buy_gate
            and near_lower
            and bullish
            and lower_shadow is not None
            and lower_shadow >= 0.45
            and body_ratio is not None
            and body_ratio <= 0.35
        )
    if strategy_id == "oversold-engulf":
        return weekly_buy_gate and near_lower and bullish_engulf
    if strategy_id == "stopping-volume-reversal":
        return weekly_buy_gate and near_lower and stopping_volume and macd_green_shrinking
    if strategy_id == "ma5-reclaim-reversal":
        return weekly_buy_gate and near_lower and ma5_reclaim and macd_green_shrinking
    if strategy_id == "oversold-gap-reversal":
        return (
            weekly_buy_gate
            and ret10 is not None
            and ret10 <= -0.12
            and gap_down
            and bullish
            and macd_green_shrinking
        )
    raise KeyError(f"unknown strategy_id: {strategy_id}")


def load_tdx_kline_bars(
    runtime_root: str | Path,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    limit_symbols: int | None = None,
) -> dict[str, list[dict[str, Any]]]:
    root = Path(runtime_root) / "market_cache" / "tdx" / "kline"
    if not root.exists():
        return {}
    result: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(root.glob("*.json")):
        if not _is_a_share_equity_code(path.stem):
            continue
        payload = _read_json(path)
        bars = _sort_bars(payload.get("bars") or [])
        if not bars:
            continue
        filtered = [
            bar
            for bar in bars
            if (start_date is None or str(bar.get("date") or "") >= start_date)
            and (end_date is None or str(bar.get("date") or "") <= end_date)
        ]
        if filtered:
            result[path.stem] = filtered
        if limit_symbols is not None and len(result) >= limit_symbols:
            break
    return result


class ObviousReversalSignalEngine:
    def __init__(self, config: OversoldReversalConfig | None = None) -> None:
        self.config = config or OversoldReversalConfig()

    def build_feature_timeline(
        self,
        symbol: str,
        daily_bars: Iterable[Mapping[str, Any]],
        *,
        live_quote: Mapping[str, Any] | None = None,
        trade_date: str | None = None,
    ) -> list[dict[str, Any]]:
        bars = _sort_bars(daily_bars)
        if live_quote is not None and trade_date:
            provisional = build_provisional_bar_from_quote(live_quote, trade_date=trade_date)
            bars = merge_provisional_bar(bars, provisional)
        if len(bars) < self.config.min_daily_bars:
            return []

        closes = [_safe_float(item.get("close")) for item in bars]
        boll = compute_bollinger_series(
            closes,
            period=self.config.boll_period,
            std_multiplier=self.config.boll_std_multiplier,
        )
        macd = compute_macd_hist_series(
            closes,
            fast_period=self.config.macd_fast_period,
            slow_period=self.config.macd_slow_period,
            signal_period=self.config.macd_signal_period,
        )
        histogram = macd["histogram"]
        timeline: list[dict[str, Any]] = []

        for index, bar in enumerate(bars):
            effective_bars = bars[: index + 1]
            weekly_bars = aggregate_weekly_bars(effective_bars)
            row: dict[str, Any] = {
                "symbol": symbol,
                "index": index,
                "date": str(bar.get("date") or ""),
                "status": "ok",
            }
            if index + 1 < self.config.min_daily_bars:
                row["status"] = "insufficient_daily_bars"
                timeline.append(row)
                continue
            if len(weekly_bars) < self.config.min_weekly_bars:
                row["status"] = "insufficient_weekly_bars"
                timeline.append(row)
                continue

            weekly_closes = [_safe_float(item.get("close")) for item in weekly_bars]
            primary_rsi = compute_rsi_series(
                weekly_closes,
                period=self.config.rsi_periods[self.config.primary_rsi_index],
            )[-1]
            nine_turn = compute_nine_turn_counts(
                weekly_closes,
                compare_offset=self.config.nine_turn_compare_offset,
            )
            down_count = int(nine_turn["down"][-1] or 0)
            lower_band = boll["lower"][index]
            close_value = closes[index]
            low_value = _safe_float(bar.get("low"))
            near_lower_pct = _band_proximity(close_value, low_value, lower_band)
            near_lower = (
                near_lower_pct is not None
                and near_lower_pct <= self.config.boll_near_pct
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
            ma5 = _sma(closes, index, 5)
            previous_close = closes[index - 1] if index >= 1 else None
            open_price = _safe_float(bar.get("open"))
            ret10 = _pct_change(closes[index - 10], close_value) if index >= 10 else None
            gap_down = (
                previous_close is not None
                and open_price is not None
                and open_price < previous_close * 0.985
            )
            previous_open = _safe_float(bars[index - 1].get("open")) if index >= 1 else None
            previous_low = _safe_float(bars[index - 1].get("low")) if index >= 1 else None
            bullish = (
                open_price is not None
                and close_value is not None
                and close_value > open_price
            )
            bullish_engulf = (
                index >= 1
                and open_price is not None
                and close_value is not None
                and previous_open is not None
                and previous_close is not None
                and close_value > previous_open
                and open_price < previous_close
            )
            flush = (
                previous_low is not None
                and low_value is not None
                and low_value < previous_low * 0.99
            )
            ma5_reclaim = (
                ma5 is not None
                and previous_close is not None
                and close_value is not None
                and previous_close < ma5
                and close_value > ma5
            )

            row.update(
                {
                    "weekly_buy_gate": (
                        down_count in self.config.nine_turn_counts
                        and primary_rsi is not None
                        and primary_rsi <= self.config.buy_rsi_max
                    ),
                    "down_count": down_count,
                    "primary_rsi": primary_rsi,
                    "near_lower": near_lower,
                    "near_lower_pct": near_lower_pct,
                    "body_ratio": _body_ratio(bar),
                    "lower_shadow_ratio": _lower_shadow_ratio(bar),
                    "macd_green_shrinking": macd_green_shrinking,
                    "bullish": bullish,
                    "bullish_engulf": bullish_engulf,
                    "gap_down": gap_down,
                    "flush": flush,
                    "ma5_reclaim": ma5_reclaim,
                    "ret10": ret10,
                    "stopping_volume": _has_stopping_volume(bars, index),
                    "latest_bar": dict(bar),
                    "signal_low": low_value,
                    "signal_close": close_value,
                    "signal_open": open_price,
                    "ma5": ma5,
                }
            )
            row["signals"] = {
                strategy_id: _is_signal_ready(strategy_id, row)
                for strategy_id in PROFILE_BY_ID
            }
            timeline.append(row)
        return timeline

    def evaluate_symbol(
        self,
        strategy_id: str,
        symbol: str,
        daily_bars: Iterable[Mapping[str, Any]],
        *,
        live_quote: Mapping[str, Any] | None = None,
        trade_date: str | None = None,
    ) -> dict[str, Any]:
        profile = PROFILE_BY_ID[strategy_id]
        timeline = self.build_feature_timeline(
            symbol,
            daily_bars,
            live_quote=live_quote,
            trade_date=trade_date,
        )
        if not timeline:
            return {
                "interface_version": ENGINE_VERSION,
                "strategy_id": strategy_id,
                "symbol": symbol,
                "status": "insufficient_daily_bars",
            }
        row = timeline[-1]
        if row.get("status") != "ok":
            return {
                "interface_version": ENGINE_VERSION,
                "strategy_id": strategy_id,
                "symbol": symbol,
                "status": row.get("status"),
            }
        signal_ready = bool((row.get("signals") or {}).get(strategy_id))
        return {
            "interface_version": ENGINE_VERSION,
            "strategy_id": strategy_id,
            "strategy_display_name": profile.display_name,
            "symbol": symbol,
            "status": "ok",
            "effective_trade_date": row.get("date"),
            "signal_ready": signal_ready,
            "score": _score_signal(strategy_id, row) if signal_ready else 0.0,
            "weekly_buy_gate": bool(row.get("weekly_buy_gate")),
            "description": profile.description,
            "signal_fields": {
                "down_count": row.get("down_count"),
                "primary_rsi": round(float(row.get("primary_rsi")), 4)
                if row.get("primary_rsi") is not None
                else None,
                "near_lower_pct": round(float(row.get("near_lower_pct")), 6)
                if row.get("near_lower_pct") is not None
                else None,
                "lower_shadow_ratio": round(float(row.get("lower_shadow_ratio")), 6)
                if row.get("lower_shadow_ratio") is not None
                else None,
                "macd_green_shrinking": bool(row.get("macd_green_shrinking")),
                "stopping_volume": bool(row.get("stopping_volume")),
                "bullish_engulf": bool(row.get("bullish_engulf")),
                "gap_down": bool(row.get("gap_down")),
                "ret10_pct": round(float(row.get("ret10")) * 100.0, 4)
                if row.get("ret10") is not None
                else None,
                "ma5_reclaim": bool(row.get("ma5_reclaim")),
            },
            "metadata": {
                "signal_low": row.get("signal_low"),
                "signal_close": row.get("signal_close"),
                "signal_open": row.get("signal_open"),
                "latest_bar": dict(row.get("latest_bar") or {}),
            },
        }

    def screen_buy_candidates(
        self,
        strategy_id: str,
        symbol_bars: Mapping[str, Iterable[Mapping[str, Any]]],
        *,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        scored: list[dict[str, Any]] = []
        for symbol, bars in symbol_bars.items():
            card = self.evaluate_symbol(strategy_id, symbol, bars)
            if card.get("status") != "ok" or not card.get("signal_ready"):
                continue
            scored.append(card)
        scored.sort(
            key=lambda item: (
                float(item.get("score") or 0.0),
                float(dict(item.get("signal_fields") or {}).get("primary_rsi") or 99.0) * -1.0,
                int(dict(item.get("signal_fields") or {}).get("down_count") or 0),
            ),
            reverse=True,
        )
        if limit is not None:
            return scored[: max(int(limit), 0)]
        return scored


def _summarize_trades(
    strategy_id: str,
    profile: ObviousReversalStrategyProfile,
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    returns = [float(item["return_pct"]) for item in trades]
    if not returns:
        return {
            "strategy_id": strategy_id,
            "display_name": profile.display_name,
            "trade_count": 0,
            "win_rate": None,
            "avg_return_pct": None,
            "median_return_pct": None,
            "avg_holding_days": None,
        }
    wins = sum(1 for item in returns if item > 0)
    holding_days = [int(item["holding_days"]) for item in trades]
    return {
        "strategy_id": strategy_id,
        "display_name": profile.display_name,
        "trade_count": len(trades),
        "win_rate": round(wins / len(trades), 4),
        "avg_return_pct": round(sum(returns) / len(returns), 4),
        "median_return_pct": round(median(returns), 4),
        "avg_holding_days": round(sum(holding_days) / len(holding_days), 2),
        "best_trade_pct": round(max(returns), 4),
        "worst_trade_pct": round(min(returns), 4),
        "hold_days_rule": profile.hold_days,
    }


def backtest_strategy(
    strategy_id: str,
    symbol_bars: Mapping[str, Iterable[Mapping[str, Any]]],
    *,
    start_date: str,
    end_date: str,
    force_exit_last: bool = True,
    engine: ObviousReversalSignalEngine | None = None,
) -> dict[str, Any]:
    profile = PROFILE_BY_ID[strategy_id]
    signal_engine = engine or ObviousReversalSignalEngine()
    trades: list[dict[str, Any]] = []
    forward_returns: dict[int, list[float]] = {
        horizon: []
        for horizon in DEFAULT_HORIZON_DAYS
    }
    for symbol, bars in symbol_bars.items():
        ordered_bars = _sort_bars(bars)
        timeline = signal_engine.build_feature_timeline(symbol, ordered_bars)
        position: dict[str, Any] | None = None
        for row in timeline:
            if row.get("status") != "ok":
                continue
            signal_date = str(row.get("date") or "")
            index = int(row.get("index") or 0)
            if signal_date < start_date or signal_date > end_date:
                continue
            if position is None:
                if not bool((row.get("signals") or {}).get(strategy_id)):
                    continue
                if index + 1 >= len(ordered_bars):
                    continue
                entry_bar = ordered_bars[index + 1]
                entry_price = _safe_float(entry_bar.get("open"))
                if entry_price in (None, 0.0):
                    continue
                position = {
                    "symbol": symbol,
                    "signal_date": signal_date,
                    "entry_date": str(entry_bar.get("date") or ""),
                    "entry_index": index + 1,
                    "entry_price": entry_price,
                    "down_count": row.get("down_count"),
                    "primary_rsi": row.get("primary_rsi"),
                    "signal_score": _score_signal(strategy_id, row),
                }
                for horizon in DEFAULT_HORIZON_DAYS:
                    if index + horizon < len(ordered_bars):
                        exit_close = _safe_float(ordered_bars[index + horizon].get("close"))
                        if exit_close not in (None, 0.0):
                            forward_returns[horizon].append((exit_close / entry_price - 1.0) * 100.0)
                continue

            holding_days = index - int(position["entry_index"]) + 1
            if holding_days < profile.hold_days:
                continue
            if index + 1 >= len(ordered_bars):
                break
            exit_bar = ordered_bars[index + 1]
            exit_price = _safe_float(exit_bar.get("open"))
            if exit_price in (None, 0.0):
                continue
            trades.append(
                {
                    **dict(position),
                    "exit_date": str(exit_bar.get("date") or ""),
                    "exit_price": round(float(exit_price), 4),
                    "holding_days": holding_days,
                    "return_pct": round((exit_price / float(position["entry_price"]) - 1.0) * 100.0, 4),
                    "exit_reason": "time_stop",
                }
            )
            position = None

        if position is not None and force_exit_last and ordered_bars:
            exit_price = _safe_float(ordered_bars[-1].get("close"))
            if exit_price not in (None, 0.0):
                trades.append(
                    {
                        **dict(position),
                        "exit_date": str(ordered_bars[-1].get("date") or ""),
                        "exit_price": round(float(exit_price), 4),
                        "holding_days": len(ordered_bars) - int(position["entry_index"]),
                        "return_pct": round((exit_price / float(position["entry_price"]) - 1.0) * 100.0, 4),
                        "exit_reason": "end_of_data",
                    }
                )

    summary = _summarize_trades(strategy_id, profile, trades)
    summary["forward_returns"] = {
        f"{horizon}d": {
            "count": len(values),
            "win_rate": round(sum(1 for item in values if item > 0) / len(values), 4)
            if values
            else None,
            "avg_return_pct": round(sum(values) / len(values), 4) if values else None,
        }
        for horizon, values in forward_returns.items()
    }
    return {
        "interface_version": ENGINE_VERSION,
        "strategy_id": strategy_id,
        "display_name": profile.display_name,
        "description": profile.description,
        "assumptions": {
            "entry": "buy_next_open_after_daily_close_signal",
            "exit": f"sell_next_open_after_{profile.hold_days}_trading_days",
            "start_date": start_date,
            "end_date": end_date,
            "force_exit_last": force_exit_last,
        },
        "summary": summary,
        "trades": trades,
    }


def backtest_all_strategies(
    symbol_bars: Mapping[str, Iterable[Mapping[str, Any]]],
    *,
    start_date: str,
    end_date: str,
    force_exit_last: bool = True,
    engine: ObviousReversalSignalEngine | None = None,
) -> dict[str, Any]:
    signal_engine = engine or ObviousReversalSignalEngine()
    trades_by_strategy: dict[str, list[dict[str, Any]]] = {
        profile.strategy_id: []
        for profile in STRATEGY_PROFILES
    }
    forward_returns_by_strategy: dict[str, dict[int, list[float]]] = {
        profile.strategy_id: {
            horizon: []
            for horizon in DEFAULT_HORIZON_DAYS
        }
        for profile in STRATEGY_PROFILES
    }

    for symbol, bars in symbol_bars.items():
        ordered_bars = _sort_bars(bars)
        timeline = signal_engine.build_feature_timeline(symbol, ordered_bars)
        positions: dict[str, dict[str, Any] | None] = {
            profile.strategy_id: None
            for profile in STRATEGY_PROFILES
        }
        for row in timeline:
            if row.get("status") != "ok":
                continue
            signal_date = str(row.get("date") or "")
            if signal_date < start_date or signal_date > end_date:
                continue
            index = int(row.get("index") or 0)
            signals = dict(row.get("signals") or {})
            for profile in STRATEGY_PROFILES:
                position = positions[profile.strategy_id]
                if position is None:
                    if not bool(signals.get(profile.strategy_id)):
                        continue
                    if index + 1 >= len(ordered_bars):
                        continue
                    entry_bar = ordered_bars[index + 1]
                    entry_price = _safe_float(entry_bar.get("open"))
                    if entry_price in (None, 0.0):
                        continue
                    positions[profile.strategy_id] = {
                        "symbol": symbol,
                        "signal_date": signal_date,
                        "entry_date": str(entry_bar.get("date") or ""),
                        "entry_index": index + 1,
                        "entry_price": entry_price,
                        "down_count": row.get("down_count"),
                        "primary_rsi": row.get("primary_rsi"),
                        "signal_score": _score_signal(profile.strategy_id, row),
                    }
                    for horizon in DEFAULT_HORIZON_DAYS:
                        if index + horizon >= len(ordered_bars):
                            continue
                        exit_close = _safe_float(ordered_bars[index + horizon].get("close"))
                        if exit_close in (None, 0.0):
                            continue
                        forward_returns_by_strategy[profile.strategy_id][horizon].append(
                            (exit_close / entry_price - 1.0) * 100.0
                        )
                    continue

                holding_days = index - int(position["entry_index"]) + 1
                if holding_days < profile.hold_days:
                    continue
                if index + 1 >= len(ordered_bars):
                    continue
                exit_bar = ordered_bars[index + 1]
                exit_price = _safe_float(exit_bar.get("open"))
                if exit_price in (None, 0.0):
                    continue
                trades_by_strategy[profile.strategy_id].append(
                    {
                        **dict(position),
                        "exit_date": str(exit_bar.get("date") or ""),
                        "exit_price": round(float(exit_price), 4),
                        "holding_days": holding_days,
                        "return_pct": round((exit_price / float(position["entry_price"]) - 1.0) * 100.0, 4),
                        "exit_reason": "time_stop",
                    }
                )
                positions[profile.strategy_id] = None

        if force_exit_last and ordered_bars:
            exit_bar = ordered_bars[-1]
            exit_price = _safe_float(exit_bar.get("close"))
            if exit_price not in (None, 0.0):
                for profile in STRATEGY_PROFILES:
                    position = positions.get(profile.strategy_id)
                    if position is None:
                        continue
                    trades_by_strategy[profile.strategy_id].append(
                        {
                            **dict(position),
                            "exit_date": str(exit_bar.get("date") or ""),
                            "exit_price": round(float(exit_price), 4),
                            "holding_days": len(ordered_bars) - int(position["entry_index"]),
                            "return_pct": round((exit_price / float(position["entry_price"]) - 1.0) * 100.0, 4),
                            "exit_reason": "end_of_data",
                        }
                    )
                    positions[profile.strategy_id] = None

    strategies = []
    for profile in STRATEGY_PROFILES:
        trades = trades_by_strategy[profile.strategy_id]
        summary = _summarize_trades(profile.strategy_id, profile, trades)
        summary["forward_returns"] = {
            f"{horizon}d": {
                "count": len(values),
                "win_rate": round(sum(1 for item in values if item > 0) / len(values), 4)
                if values
                else None,
                "avg_return_pct": round(sum(values) / len(values), 4) if values else None,
            }
            for horizon, values in forward_returns_by_strategy[profile.strategy_id].items()
        }
        strategies.append(
            {
                "interface_version": ENGINE_VERSION,
                "strategy_id": profile.strategy_id,
                "display_name": profile.display_name,
                "description": profile.description,
                "assumptions": {
                    "entry": "buy_next_open_after_daily_close_signal",
                    "exit": f"sell_next_open_after_{profile.hold_days}_trading_days",
                    "start_date": start_date,
                    "end_date": end_date,
                    "force_exit_last": force_exit_last,
                },
                "summary": summary,
                "trades": trades,
            }
        )
    ranked = sorted(
        (
            {
                "strategy_id": item["strategy_id"],
                "display_name": item["display_name"],
                **dict(item["summary"]),
            }
            for item in strategies
        ),
        key=lambda item: (
            float(item.get("win_rate") or 0.0),
            float(item.get("avg_return_pct") or 0.0),
            int(item.get("trade_count") or 0),
        ),
        reverse=True,
    )
    return {
        "interface_version": ENGINE_VERSION,
        "generated_strategies": strategies,
        "ranked_summary": ranked,
        "assumptions": {
            "start_date": start_date,
            "end_date": end_date,
            "force_exit_last": force_exit_last,
            "strategy_count": len(strategies),
        },
    }


__all__ = [
    "DEFAULT_HORIZON_DAYS",
    "ENGINE_VERSION",
    "ObviousReversalSignalEngine",
    "ObviousReversalStrategyProfile",
    "PROFILE_BY_ID",
    "STRATEGY_PROFILES",
    "backtest_all_strategies",
    "backtest_strategy",
    "load_tdx_kline_bars",
]
