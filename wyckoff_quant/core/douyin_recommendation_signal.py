"""Reusable Douyin recommendation signal ingestion and backtest helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, Iterable, Mapping
import json
import sqlite3


INTERFACE_VERSION = "douyin-recommendation-signal/v1"


def default_douyin_signal_db_path() -> Path:
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root.parent / "douyin-stock-signal-tracker" / "data" / "douyin-stock-signals.db"


@dataclass(frozen=True)
class DouyinSignalStrategyConfig:
    min_completed_mentions: int = 2
    min_win_rate: float = 0.65
    min_avg_return_pct: float = 2.0
    lookback_days: int = 7
    selection_pool_size: int = 8
    review_top_n: int = 5
    buy_position_pct: float = 0.05
    review_chase_limit_pct: float = 4.0
    close_chase_limit_pct: float = 5.5
    stop_loss_pct: float = -6.0
    take_profit_pct: float = 4.0
    max_hold_days: int = 6


@dataclass(frozen=True)
class DouyinRecommendationSignal:
    signal_id: int
    symbol: str
    code: str
    exchange: str
    stock_name: str
    signal_date: str
    signal_time: int | None
    account_id: str
    user_nickname: str
    user_completed_mentions: int
    user_win_rate: float
    user_avg_return_pct: float
    user_tier: str
    eval_status: str
    baseline_date: str | None
    baseline_open: float | None
    score: float
    confidence: float
    reason_code: str
    mention_text: str = ""
    comment_text: str = ""

    def public_signal_ref(self) -> str:
        return build_douyin_public_signal_ref(
            symbol=self.symbol,
            signal_date=self.signal_date,
            baseline_date=self.baseline_date,
        )

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "interface_version": INTERFACE_VERSION,
            "signal_ref": self.public_signal_ref(),
            "symbol": self.symbol,
            "code": self.code,
            "exchange": self.exchange,
            "stock_name": self.stock_name,
            "signal_date": self.signal_date,
            "source": "douyin_stock_signal_tracker",
            "user_completed_mentions": self.user_completed_mentions,
            "user_win_rate": round(self.user_win_rate, 4),
            "user_avg_return_pct": round(self.user_avg_return_pct, 4),
            "user_tier": self.user_tier,
            "eval_status": self.eval_status,
            "baseline_date": self.baseline_date,
            "baseline_open": self.baseline_open,
            "score": round(self.score, 4),
            "confidence": round(self.confidence, 4),
            "reason_code": self.reason_code,
        }


def build_douyin_public_signal_ref(
    *,
    symbol: Any,
    signal_date: Any,
    baseline_date: Any,
) -> str:
    symbol_part = str(symbol or "").strip().replace(".", "-") or "unknown"
    date_part = str(signal_date or baseline_date or "").strip()[:10].replace("-", "") or "unknown"
    return f"douyin:{symbol_part}:{date_part}"


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value in ("", None):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _date_from_text(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _score_signal(
    row: Mapping[str, Any],
    *,
    trade_date: str,
    config: DouyinSignalStrategyConfig,
) -> tuple[float, float, str]:
    completed = _safe_int(row.get("completed_mentions"))
    win_rate = _safe_float(row.get("win_rate"))
    avg_return = _safe_float(row.get("avg_return_pct"))
    tier = str(row.get("tier") or "normal")
    signal_date = _date_from_text(row.get("comment_date"))
    target_date = _date_from_text(trade_date)
    age_days = max(0, (target_date - signal_date).days) if signal_date and target_date else 0
    baseline_date = str(row.get("baseline_date") or "")
    baseline_bonus = 8.0 if baseline_date == trade_date else 0.0
    tier_bonus = 5.0 if tier == "elite" else 0.0
    score = (
        45.0
        + win_rate * 25.0
        + min(completed, 30) * 0.55
        + min(max(avg_return, 0.0), 12.0) * 1.25
        + baseline_bonus
        + tier_bonus
        - min(age_days, config.lookback_days) * 2.0
    )
    confidence = _clamp(
        0.48
        + win_rate * 0.28
        + min(completed, 25) * 0.006
        + min(max(avg_return, 0.0), 10.0) * 0.008,
        0.45,
        0.93,
    )
    if baseline_date == trade_date:
        reason = "fresh_baseline_match"
    elif age_days <= 1:
        reason = "fresh_recent_signal"
    else:
        reason = "recent_elite_signal"
    return round(_clamp(score, 0.0, 100.0), 4), round(confidence, 4), reason


def _row_passes_current_gate(
    row: Mapping[str, Any],
    config: DouyinSignalStrategyConfig,
) -> bool:
    if str(row.get("tier") or "normal") == "ignored":
        return False
    if _safe_int(row.get("completed_mentions")) < config.min_completed_mentions:
        return False
    if _safe_float(row.get("win_rate")) < config.min_win_rate:
        return False
    if _safe_float(row.get("avg_return_pct")) < config.min_avg_return_pct:
        return False
    return True


def _connect_readonly(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    uri = f"file:{path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _has_table(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def load_recent_douyin_recommendation_signals(
    *,
    trade_date: str,
    db_path: str | Path | None = None,
    config: DouyinSignalStrategyConfig | None = None,
) -> list[DouyinRecommendationSignal]:
    config = config or DouyinSignalStrategyConfig()
    path = Path(db_path) if db_path is not None else default_douyin_signal_db_path()
    if not path.exists():
        return []
    target_date = _date_from_text(trade_date)
    if target_date is None:
        return []
    start_date = (target_date - timedelta(days=max(config.lookback_days, 0))).isoformat()
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_readonly(path)
        has_labels = _has_table(conn, "comment_signal_labels")
        label_select = ", label.label AS signal_label" if has_labels else ", NULL AS signal_label"
        label_join = (
            "LEFT JOIN comment_signal_labels label ON label.comment_cid = m.comment_cid"
            if has_labels
            else ""
        )
        label_filter = "AND (label.label IS NULL OR label.label = 'signal')" if has_labels else ""
        rows = conn.execute(
            f"""
            SELECT
              m.id AS signal_id,
              m.symbol,
              m.code,
              m.exchange,
              m.stock_name,
              m.mention_text,
              m.comment_time,
              m.comment_date,
              m.account_id,
              m.user_nickname,
              c.text AS comment_text,
              us.completed_mentions,
              us.win_rate,
              us.avg_return_pct,
              us.tier,
              e.status AS eval_status,
              e.baseline_date,
              e.baseline_open
              {label_select}
            FROM stock_mentions m
            JOIN user_stats us
              ON us.account_id = m.account_id
             AND us.user_stable_id = m.user_stable_id
            LEFT JOIN evaluations e ON e.mention_id = m.id
            LEFT JOIN comments c ON c.cid = m.comment_cid
            {label_join}
            WHERE m.comment_date >= ?
              AND m.comment_date <= ?
              {label_filter}
            ORDER BY m.comment_time DESC, m.id DESC
            """,
            (start_date, trade_date),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        if conn is not None:
            conn.close()

    signals: list[DouyinRecommendationSignal] = []
    for row in rows:
        payload = dict(row)
        if not _row_passes_current_gate(payload, config):
            continue
        baseline_date = str(payload.get("baseline_date") or "").strip() or None
        if baseline_date and baseline_date > trade_date:
            continue
        score, confidence, reason_code = _score_signal(
            payload,
            trade_date=trade_date,
            config=config,
        )
        signals.append(
            DouyinRecommendationSignal(
                signal_id=_safe_int(payload.get("signal_id")),
                symbol=str(payload.get("symbol") or "").strip(),
                code=str(payload.get("code") or "").strip(),
                exchange=str(payload.get("exchange") or "").strip(),
                stock_name=str(payload.get("stock_name") or "").strip(),
                signal_date=str(payload.get("comment_date") or "").strip(),
                signal_time=_safe_int(payload.get("comment_time"), default=0) or None,
                account_id=str(payload.get("account_id") or "").strip(),
                user_nickname=str(payload.get("user_nickname") or "").strip(),
                user_completed_mentions=_safe_int(payload.get("completed_mentions")),
                user_win_rate=_safe_float(payload.get("win_rate")),
                user_avg_return_pct=_safe_float(payload.get("avg_return_pct")),
                user_tier=str(payload.get("tier") or "normal"),
                eval_status=str(payload.get("eval_status") or "unknown"),
                baseline_date=baseline_date,
                baseline_open=_safe_float(payload.get("baseline_open"), default=0.0) or None,
                score=score,
                confidence=confidence,
                reason_code=reason_code,
                mention_text=str(payload.get("mention_text") or "").strip(),
                comment_text=str(payload.get("comment_text") or "").strip(),
            )
        )

    deduped: dict[str, DouyinRecommendationSignal] = {}
    for signal in signals:
        current = deduped.get(signal.symbol)
        if current is None or (signal.score, signal.signal_time or 0) > (current.score, current.signal_time or 0):
            deduped[signal.symbol] = signal
    ranked = sorted(
        deduped.values(),
        key=lambda item: (item.score, item.confidence, item.signal_time or 0),
        reverse=True,
    )
    return ranked[: max(config.selection_pool_size, 0)]


def _read_all_mentions_for_backtest(db_path: str | Path) -> list[dict[str, Any]]:
    conn = _connect_readonly(db_path)
    try:
        has_labels = _has_table(conn, "comment_signal_labels")
        label_select = ", label.label AS signal_label" if has_labels else ", NULL AS signal_label"
        label_join = (
            "LEFT JOIN comment_signal_labels label ON label.comment_cid = m.comment_cid"
            if has_labels
            else ""
        )
        label_filter = "AND (label.label IS NULL OR label.label = 'signal')" if has_labels else ""
        rows = conn.execute(
            f"""
            SELECT
              m.id AS signal_id,
              m.account_id,
              m.user_stable_id,
              m.user_nickname,
              m.symbol,
              m.code,
              m.exchange,
              m.stock_name,
              m.comment_time,
              m.comment_date,
              e.status AS eval_status,
              e.baseline_date,
              e.baseline_open,
              e.window_end_date,
              e.max_close_return_pct,
              e.is_win
              {label_select}
            FROM stock_mentions m
            LEFT JOIN evaluations e ON e.mention_id = m.id
            {label_join}
            WHERE m.comment_time IS NOT NULL
              {label_filter}
            ORDER BY COALESCE(e.baseline_date, m.comment_date, ''), m.comment_time ASC, m.id ASC
            """
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _load_tdx_bars(tdx_kline_dir: str | Path, code: str) -> list[dict[str, Any]]:
    path = Path(tdx_kline_dir) / f"{code}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    bars = [dict(item) for item in payload.get("bars") or [] if isinstance(item, Mapping)]
    bars.sort(key=lambda item: str(item.get("date") or ""))
    return bars


def _simulate_trade(
    row: Mapping[str, Any],
    bars: Iterable[Mapping[str, Any]],
    *,
    config: DouyinSignalStrategyConfig,
) -> dict[str, Any] | None:
    ordered = [dict(item) for item in bars if isinstance(item, Mapping)]
    if not ordered:
        return None
    baseline_date = str(row.get("baseline_date") or "")
    entry_index = next(
        (index for index, item in enumerate(ordered) if str(item.get("date") or "") == baseline_date),
        None,
    )
    if entry_index is None:
        return None
    entry_bar = ordered[entry_index]
    entry_price = _safe_float(entry_bar.get("open"))
    if entry_price <= 0:
        return None
    exit_index: int | None = None
    exit_reason = "time_stop"
    for current_index in range(entry_index, min(len(ordered), entry_index + config.max_hold_days)):
        close_price = _safe_float(ordered[current_index].get("close"))
        close_return = (close_price / entry_price - 1.0) * 100.0 if entry_price else 0.0
        if close_return <= config.stop_loss_pct:
            exit_index = min(current_index + 1, len(ordered) - 1)
            exit_reason = "stop_loss"
            break
        if close_return >= config.take_profit_pct:
            exit_index = min(current_index + 1, len(ordered) - 1)
            exit_reason = "take_profit"
            break
    if exit_index is None:
        exit_index = min(entry_index + config.max_hold_days, len(ordered) - 1)
    exit_bar = ordered[exit_index]
    exit_price = _safe_float(exit_bar.get("open")) or _safe_float(exit_bar.get("close"))
    if exit_price <= 0:
        return None
    return_pct = (exit_price / entry_price - 1.0) * 100.0
    return {
        "signal_ref": build_douyin_public_signal_ref(
            symbol=row.get("symbol"),
            signal_date=row.get("comment_date"),
            baseline_date=baseline_date,
        ),
        "symbol": str(row.get("symbol") or ""),
        "code": str(row.get("code") or ""),
        "stock_name": str(row.get("stock_name") or ""),
        "signal_date": str(row.get("comment_date") or ""),
        "baseline_date": baseline_date,
        "entry_price": round(entry_price, 4),
        "exit_date": str(exit_bar.get("date") or ""),
        "exit_price": round(exit_price, 4),
        "exit_reason": exit_reason,
        "holding_days": max(0, exit_index - entry_index),
        "return_pct": round(return_pct, 4),
        "prior_completed_mentions": _safe_int(row.get("prior_completed_mentions")),
        "prior_win_rate": round(_safe_float(row.get("prior_win_rate")), 4),
        "prior_avg_return_pct": round(_safe_float(row.get("prior_avg_return_pct")), 4),
    }


def _summarize_trades(
    trades: list[dict[str, Any]],
    *,
    position_pct: float = 0.05,
) -> dict[str, Any]:
    returns = [float(item["return_pct"]) for item in trades]
    if not returns:
        return {
            "trade_count": 0,
            "win_rate": None,
            "avg_return_pct": None,
            "median_return_pct": None,
            "worst_trade_pct": None,
            "best_trade_pct": None,
            "position_sized_cumulative_return_pct": 0.0,
            "position_sized_max_drawdown_pct": 0.0,
            "exit_reason_counts": {},
        }
    counts: dict[str, int] = {}
    for trade in trades:
        reason = str(trade.get("exit_reason") or "unknown")
        counts[reason] = counts.get(reason, 0) + 1
    position = max(0.0, float(position_pct or 0.0))
    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for value in returns:
        equity += value * position
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity - peak)
    return {
        "trade_count": len(trades),
        "win_rate": round(sum(1 for item in returns if item > 0) / len(returns), 4),
        "avg_return_pct": round(sum(returns) / len(returns), 4),
        "median_return_pct": round(median(returns), 4),
        "worst_trade_pct": round(min(returns), 4),
        "best_trade_pct": round(max(returns), 4),
        "position_sized_cumulative_return_pct": round(equity, 4),
        "position_sized_max_drawdown_pct": round(max_drawdown, 4),
        "exit_reason_counts": counts,
    }


def backtest_douyin_signal_strategy(
    *,
    db_path: str | Path | None = None,
    tdx_kline_dir: str | Path,
    start_date: str,
    end_date: str,
    config: DouyinSignalStrategyConfig | None = None,
) -> dict[str, Any]:
    config = config or DouyinSignalStrategyConfig()
    path = Path(db_path) if db_path is not None else default_douyin_signal_db_path()
    if not path.exists():
        return {
            "interface_version": INTERFACE_VERSION,
            "status": "missing_database",
            "summary": _summarize_trades([], position_pct=config.buy_position_pct),
            "trades": [],
        }
    rows = _read_all_mentions_for_backtest(path)
    rows.sort(
        key=lambda item: (
            str(item.get("baseline_date") or item.get("comment_date") or ""),
            _safe_int(item.get("signal_id")),
        )
    )
    completed = [
        row
        for row in rows
        if row.get("eval_status") == "completed"
        and row.get("window_end_date")
        and row.get("max_close_return_pct") is not None
    ]
    completed.sort(key=lambda item: (str(item.get("window_end_date") or ""), _safe_int(item.get("signal_id"))))
    stats: dict[tuple[str, str], dict[str, float]] = {}
    completed_index = 0
    eligible: list[dict[str, Any]] = []

    for row in rows:
        gate_date = str(row.get("baseline_date") or row.get("comment_date") or "")
        while completed_index < len(completed) and str(completed[completed_index].get("window_end_date") or "") < gate_date:
            done = completed[completed_index]
            key = (str(done.get("account_id") or ""), str(done.get("user_stable_id") or ""))
            user = stats.setdefault(key, {"n": 0.0, "wins": 0.0, "sum": 0.0})
            user["n"] += 1.0
            user["wins"] += 1.0 if _safe_int(done.get("is_win")) else 0.0
            user["sum"] += _safe_float(done.get("max_close_return_pct"))
            completed_index += 1
        baseline_date = str(row.get("baseline_date") or "")
        if not baseline_date or baseline_date < start_date or baseline_date > end_date:
            continue
        if row.get("eval_status") not in {"completed", "pending"}:
            continue
        key = (str(row.get("account_id") or ""), str(row.get("user_stable_id") or ""))
        user = stats.get(key)
        if not user or user["n"] <= 0:
            continue
        prior_completed = int(user["n"])
        prior_win_rate = user["wins"] / user["n"]
        prior_avg = user["sum"] / user["n"]
        if prior_completed < config.min_completed_mentions:
            continue
        if prior_win_rate < config.min_win_rate:
            continue
        if prior_avg < config.min_avg_return_pct:
            continue
        eligible.append(
            {
                **row,
                "prior_completed_mentions": prior_completed,
                "prior_win_rate": prior_win_rate,
                "prior_avg_return_pct": prior_avg,
            }
        )

    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in eligible:
        key = (str(row.get("symbol") or ""), str(row.get("baseline_date") or ""))
        score = (
            _safe_float(row.get("prior_win_rate")),
            _safe_int(row.get("prior_completed_mentions")),
            _safe_float(row.get("prior_avg_return_pct")),
        )
        current = deduped.get(key)
        current_score = (
            _safe_float(current.get("prior_win_rate")) if current else -1.0,
            _safe_int(current.get("prior_completed_mentions")) if current else -1,
            _safe_float(current.get("prior_avg_return_pct")) if current else -1.0,
        )
        if current is None or score > current_score:
            deduped[key] = row

    bars_cache: dict[str, list[dict[str, Any]]] = {}
    trades: list[dict[str, Any]] = []
    for row in deduped.values():
        code = str(row.get("code") or "")
        if code not in bars_cache:
            bars_cache[code] = _load_tdx_bars(tdx_kline_dir, code)
        trade = _simulate_trade(row, bars_cache[code], config=config)
        if trade is not None:
            trades.append(trade)
    trades.sort(key=lambda item: (str(item.get("baseline_date") or ""), str(item.get("symbol") or "")))
    return {
        "interface_version": INTERFACE_VERSION,
        "status": "ok",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "assumptions": {
            "start_date": start_date,
            "end_date": end_date,
            "entry": "buy_baseline_open_after_douyin_comment_signal",
            "exit": "next_open_after_stop_take_or_time_stop",
            "min_completed_mentions": config.min_completed_mentions,
            "min_win_rate": config.min_win_rate,
            "min_avg_return_pct": config.min_avg_return_pct,
            "max_hold_days": config.max_hold_days,
            "stop_loss_pct": config.stop_loss_pct,
            "take_profit_pct": config.take_profit_pct,
            "buy_position_pct": config.buy_position_pct,
            "dedupe": "one_signal_per_symbol_per_baseline_date",
            "lookahead_guard": "only_prior_completed_windows_counted",
        },
        "summary": _summarize_trades(trades, position_pct=config.buy_position_pct),
        "trades": trades,
    }


__all__ = [
    "DouyinRecommendationSignal",
    "DouyinSignalStrategyConfig",
    "INTERFACE_VERSION",
    "backtest_douyin_signal_strategy",
    "build_douyin_public_signal_ref",
    "default_douyin_signal_db_path",
    "load_recent_douyin_recommendation_signals",
]
