"""
第二层流动性与资金强弱引擎。

职责：
- 消费固定 THS query 结果 + 板块快照
- 统一判断资金样本是否充足、是否向最强方向集中
- 输出共享的流动性 / 资金强弱 contract
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from wyckoff_quant.core.sector_strength import merge_and_rank_sector_snapshots

FIXED_QUERY_LIBRARY: tuple[tuple[str, str], ...] = (
    ("active_turnover_pool", "成交额超过10亿的个股"),
    ("persistent_inflow_pool", "连续5日主力净流入"),
    ("intraday_inflow_pool", "主力净流入大于5000"),
)

CAPITAL_PERMISSION_LABELS = {
    "thin": "偏弱",
    "patchy": "分化",
    "supportive": "支撑",
    "focused": "聚焦",
}

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_int(value: Any) -> int | None:
    try:
        if value in ("", None):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return max(minimum, min(maximum, value))


def _dedup_symbols(values: Sequence[Any] | None) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values or []:
        text = str(value or "").strip().upper()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _normalize_query_results(
    query_results: Mapping[str, Any],
    *,
    missing_fields: list[str],
) -> dict[str, dict[str, Any]]:
    normalized: dict[str, dict[str, Any]] = {}
    library = dict(FIXED_QUERY_LIBRARY)
    for key, query in FIXED_QUERY_LIBRARY:
        entry = query_results.get(key)
        if not isinstance(entry, Mapping):
            missing_fields.append(f"query_results.{key}")
            normalized[key] = {"query": query, "count": None, "symbols": []}
            continue
        count = _safe_int(entry.get("count"))
        symbols = _dedup_symbols(entry.get("symbols"))
        if count is None and symbols:
            count = len(symbols)
        if count is None:
            missing_fields.append(f"query_results.{key}.count")
        normalized[key] = {
            "query": str(entry.get("query") or query),
            "count": count,
            "symbols": symbols,
        }
    return normalized


def _build_core_symbol_scores(
    normalized_query_results: Mapping[str, Mapping[str, Any]],
    symbol_metrics: Mapping[str, Mapping[str, Any]] | None,
    *,
    assumptions: list[str],
) -> tuple[list[dict[str, Any]], str]:
    weights = {
        "active_turnover_pool": 1.0,
        "persistent_inflow_pool": 1.15,
        "intraday_inflow_pool": 1.05,
    }
    symbol_scores: dict[str, float] = {}
    symbol_hits: dict[str, list[str]] = {}
    for key, weight in weights.items():
        for symbol in normalized_query_results.get(key, {}).get("symbols") or []:
            normalized_symbol = str(symbol or "").strip().upper()
            if not normalized_symbol:
                continue
            symbol_scores[normalized_symbol] = symbol_scores.get(normalized_symbol, 0.0) + weight
            symbol_hits.setdefault(normalized_symbol, []).append(key)

    if not symbol_scores:
        return [], "missing"

    rows: list[dict[str, Any]] = []
    for symbol, score in symbol_scores.items():
        metrics = dict((symbol_metrics or {}).get(symbol) or {})
        rows.append(
            {
                "symbol": symbol,
                "score": round(score, 4),
                "hits": symbol_hits.get(symbol, []),
                "cumulative_turnover": _safe_float(metrics.get("cumulative_turnover")),
                "minute_turnover": _safe_float(metrics.get("minute_turnover")),
            }
        )

    rows.sort(
        key=lambda item: (
            float(item.get("score") or 0.0),
            float(item.get("cumulative_turnover") or 0.0),
            float(item.get("minute_turnover") or 0.0),
            item.get("symbol") or "",
        ),
        reverse=True,
    )

    if any(item.get("cumulative_turnover") not in (None, 0.0) for item in rows):
        mode = "turnover"
    else:
        mode = "overlap_proxy"
        assumptions.append("core_turnover_concentration_proxy_from_pool_overlap")
    return rows[:8], mode


def _compute_core_concentration(
    core_rows: Sequence[Mapping[str, Any]],
    *,
    mode: str,
) -> tuple[float | None, float | None, float | None]:
    if not core_rows:
        return None, None, None

    if mode == "turnover":
        values = [float(item.get("cumulative_turnover") or 0.0) for item in core_rows]
    else:
        values = [float(item.get("score") or 0.0) for item in core_rows]

    total = sum(values)
    if total <= 0:
        return None, None, None
    top3 = sum(values[:3])
    return round(top3, 4), round(total, 4), round(top3 / total, 4)


def _confidence_from_missing(missing_fields: Sequence[str], *, sector_available: bool) -> str:
    if not sector_available or len(missing_fields) >= 3:
        return "low"
    if missing_fields:
        return "medium"
    return "high"


def _build_reason_lines(
    strongest_sector: Mapping[str, Any] | None,
    second_sector: Mapping[str, Any] | None,
    *,
    active_count: int | None,
    persistent_count: int | None,
    intraday_count: int | None,
    sector_lead_gap: float | None,
    concentration_ratio: float | None,
) -> list[str]:
    lines: list[str] = []
    if strongest_sector:
        strongest_name = strongest_sector.get("sector_name") or "未知板块"
        if second_sector:
            second_name = second_sector.get("sector_name") or "未知板块"
            lines.append(
                f"{strongest_name} 当前强于 {second_name}，板块综合领先差 {float(sector_lead_gap or 0.0):.2f}。"
            )
        else:
            lines.append(f"{strongest_name} 当前处于板块强度第一。")

    lines.append(
        "样本池规模："
        f"大成交 {active_count if active_count is not None else 'N/A'} / "
        f"持续流入 {persistent_count if persistent_count is not None else 'N/A'} / "
        f"日内流入 {intraday_count if intraday_count is not None else 'N/A'}。"
    )
    if concentration_ratio is not None:
        lines.append(f"核心资金集中度 {concentration_ratio:.2%}。")
    return lines


def generate_market_liquidity_report(
    query_results: Mapping[str, Any],
    *,
    sector_snapshots: Sequence[Mapping[str, Any]] | None,
    sector_analysis: Sequence[Mapping[str, Any]] | None = None,
    symbol_metrics: Mapping[str, Mapping[str, Any]] | None = None,
    trade_date: str | None = None,
    check_time: str | None = None,
) -> dict[str, Any]:
    missing_fields: list[str] = []
    assumptions: list[str] = []
    normalized_query_results = _normalize_query_results(query_results, missing_fields=missing_fields)
    ranked_sectors = merge_and_rank_sector_snapshots(
        sector_snapshots,
        sector_analysis=sector_analysis,
    )
    sector_available = bool(ranked_sectors)
    if not sector_available:
        missing_fields.append("sector_snapshots")

    strongest_sector = dict(ranked_sectors[0]) if ranked_sectors else None
    second_sector = dict(ranked_sectors[1]) if len(ranked_sectors) > 1 else None

    active_count = _safe_int(normalized_query_results.get("active_turnover_pool", {}).get("count"))
    persistent_count = _safe_int(normalized_query_results.get("persistent_inflow_pool", {}).get("count"))
    intraday_count = _safe_int(normalized_query_results.get("intraday_inflow_pool", {}).get("count"))

    sector_lead_gap = None
    sector_inflow_lead_gap = None
    if strongest_sector and second_sector:
        sector_lead_gap = round(
            float(strongest_sector.get("ranking_score") or 0.0)
            - float(second_sector.get("ranking_score") or 0.0),
            2,
        )
        sector_inflow_lead_gap = round(
            float(strongest_sector.get("main_net_inflow") or 0.0)
            - float(second_sector.get("main_net_inflow") or 0.0),
            4,
        )

    core_rows, concentration_mode = _build_core_symbol_scores(
        normalized_query_results,
        symbol_metrics,
        assumptions=assumptions,
    )
    core_top3_sum, core_total_sum, concentration_ratio = _compute_core_concentration(
        core_rows,
        mode=concentration_mode,
    )

    activity_signal = (
        _clamp((active_count or 0) / 120.0) * 0.36
        + _clamp((persistent_count or 0) / 80.0) * 0.22
        + _clamp((intraday_count or 0) / 100.0) * 0.22
    )
    lead_signal = _clamp((sector_lead_gap or 0.0) / 18.0) * 0.12
    concentration_signal = _clamp(((concentration_ratio or 0.0) - 0.33) / 0.35) * 0.08
    positive_inflow_bonus = 0.10 if strongest_sector and float(strongest_sector.get("main_net_inflow") or 0.0) > 0 else 0.0
    liquidity_score = round((activity_signal + lead_signal + concentration_signal + positive_inflow_bonus) * 100, 2)

    capital_permission_hint = "thin"
    if liquidity_score >= 80.0 and (sector_lead_gap or 0.0) >= 12.0 and (concentration_ratio or 0.0) >= 0.45:
        capital_permission_hint = "focused"
    elif liquidity_score >= 58.0 and strongest_sector and float(strongest_sector.get("main_net_inflow") or 0.0) > 0:
        capital_permission_hint = "supportive"
    elif liquidity_score >= 35.0:
        capital_permission_hint = "patchy"

    risk_flags: list[str] = []
    if (sector_lead_gap or 0.0) < 6.0:
        risk_flags.append("sector_gap_small")
    if strongest_sector and float(strongest_sector.get("main_net_inflow") or 0.0) <= 0:
        risk_flags.append("strongest_sector_inflow_non_positive")
    if (concentration_ratio or 0.0) < 0.38:
        risk_flags.append("core_concentration_weak")
    if (active_count or 0) < 40:
        risk_flags.append("active_pool_thin")
    if not sector_available:
        risk_flags.append("sector_snapshot_missing")

    confidence = _confidence_from_missing(missing_fields, sector_available=sector_available)
    if confidence == "low" and capital_permission_hint == "focused":
        capital_permission_hint = "supportive"
    if confidence == "low" and capital_permission_hint == "supportive":
        capital_permission_hint = "patchy"

    reason = _build_reason_lines(
        strongest_sector,
        second_sector,
        active_count=active_count,
        persistent_count=persistent_count,
        intraday_count=intraday_count,
        sector_lead_gap=sector_lead_gap,
        concentration_ratio=concentration_ratio,
    )

    result = {
        "trade_date": trade_date,
        "check_time": check_time or _iso_now(),
        "query_results": normalized_query_results,
        "sector_board": ranked_sectors[:10],
        "sector_view": {
            "strongest_sector": strongest_sector,
            "second_sector": second_sector,
            "sector_lead_gap": sector_lead_gap,
            "sector_inflow_lead_gap": sector_inflow_lead_gap,
            "strongest_sector_rise_fall_ratio": (
                strongest_sector.get("rise_fall_ratio") if strongest_sector else None
            ),
        },
        "sample_pools": {
            "active_turnover_pool_count": active_count,
            "persistent_inflow_pool_count": persistent_count,
            "intraday_inflow_pool_count": intraday_count,
        },
        "core_liquidity": {
            "core_symbols": [item.get("symbol") for item in core_rows],
            "core_symbols_turnover": core_rows,
            "core_top3_turnover_sum": core_top3_sum,
            "core_total_turnover_sum": core_total_sum,
            "core_turnover_concentration_ratio": concentration_ratio,
            "core_turnover_mode": concentration_mode,
        },
        "liquidity_assessment": {
            "capital_permission_hint": capital_permission_hint,
            "capital_permission_label": CAPITAL_PERMISSION_LABELS[capital_permission_hint],
            "confidence": confidence,
            "confidence_label": CONFIDENCE_LABELS[confidence],
            "liquidity_score": liquidity_score,
            "reason": reason,
            "risk_flags": risk_flags,
        },
        "data_quality": {
            "missing_fields": missing_fields,
            "assumptions": assumptions,
        },
    }
    return result


__all__ = ["FIXED_QUERY_LIBRARY", "generate_market_liquidity_report"]
