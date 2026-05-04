"""
第三层主线识别与清晰度路由器。

职责：
- 消费强股固定池 + 板块快照 + 可选板块样本映射
- 识别主线 / 次主线 / 清晰度 / 可交易性
- 在映射不完整时仍能降级给出共享 contract
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from wyckoff_quant.core.sector_strength import merge_and_rank_sector_snapshots

FIXED_QUERY_LIBRARY: tuple[tuple[str, str], ...] = (
    ("today_limit_up", "今日涨停"),
    ("two_board", "2连板"),
    ("three_board", "3连板"),
    ("four_board", "4连板"),
    ("active_turnover_pool", "成交额超过10亿的个股"),
    ("intraday_inflow_pool", "主力净流入大于5000"),
    ("prev_limit_up_red", "昨日涨停 今日红盘"),
)

LINE_TYPE_LABELS = {
    "concept": "概念",
    "industry": "行业",
    "mixed": "混合",
}

STATUS_LABELS = {
    "new_launch": "新启动",
    "continuation": "延续",
    "reflow": "回流",
    "late_overheat": "末端过热",
    "mixed": "混合",
}

CLARITY_LABELS = {
    "high": "清晰",
    "medium": "一般",
    "low": "混沌",
}

TRADABILITY_LABELS = {
    "tradable": "可交易",
    "selective": "择强参与",
    "observe": "只观察",
}

MAPPING_STATUS_LABELS = {
    "full": "充分",
    "partial": "部分",
    "missing": "缺失",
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


def _build_symbol_weights(normalized_query_results: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    weights = {
        "today_limit_up": 1.8,
        "two_board": 1.5,
        "three_board": 2.0,
        "four_board": 2.4,
        "active_turnover_pool": 1.0,
        "intraday_inflow_pool": 1.0,
        "prev_limit_up_red": 0.8,
    }
    result: dict[str, float] = {}
    for key, weight in weights.items():
        for symbol in normalized_query_results.get(key, {}).get("symbols") or []:
            normalized_symbol = str(symbol or "").strip().upper()
            if not normalized_symbol:
                continue
            result[normalized_symbol] = result.get(normalized_symbol, 0.0) + weight
    return result


def _normalize_sector_component_map(
    ranked_sectors: Sequence[Mapping[str, Any]],
    sector_component_map: Mapping[str, Any] | None,
) -> dict[str, list[str]]:
    normalized: dict[str, list[str]] = {}
    for sector in ranked_sectors:
        sector_code = str(sector.get("sector_code") or "").strip()
        sector_name = str(sector.get("sector_name") or "").strip()
        raw = None
        if sector_component_map:
            raw = sector_component_map.get(sector_code)
            if raw is None and sector_name:
                raw = sector_component_map.get(sector_name)
        if isinstance(raw, Mapping):
            symbols = _dedup_symbols(raw.get("symbols"))
        elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
            symbols = _dedup_symbols(raw)
        else:
            symbols = []
        normalized[sector_code or sector_name] = symbols
    return normalized


def _derive_mapping_status(
    strong_universe: set[str],
    sector_components: Mapping[str, Sequence[str]],
) -> tuple[str, float | None]:
    if not strong_universe:
        return "missing", None
    mapped_symbols: set[str] = set()
    for symbols in sector_components.values():
        mapped_symbols.update(str(item or "").strip().upper() for item in symbols if str(item or "").strip())
    coverage = round(len(strong_universe & mapped_symbols) / len(strong_universe), 4) if strong_universe else None
    if coverage is None or coverage <= 0:
        return "missing", coverage
    if coverage >= 0.55:
        return "full", coverage
    return "partial", coverage


def _candidate_for_sector(
    sector: Mapping[str, Any],
    *,
    sector_symbols: Sequence[str],
    symbol_weights: Mapping[str, float],
    normalized_query_results: Mapping[str, Mapping[str, Any]],
    mapping_status: str,
) -> dict[str, Any]:
    member_set = {str(symbol or "").strip().upper() for symbol in sector_symbols if str(symbol or "").strip()}

    today_limit_up_set = set(normalized_query_results.get("today_limit_up", {}).get("symbols") or [])
    two_board_set = set(normalized_query_results.get("two_board", {}).get("symbols") or [])
    three_board_set = set(normalized_query_results.get("three_board", {}).get("symbols") or [])
    four_board_set = set(normalized_query_results.get("four_board", {}).get("symbols") or [])
    turnover_set = set(normalized_query_results.get("active_turnover_pool", {}).get("symbols") or [])
    inflow_set = set(normalized_query_results.get("intraday_inflow_pool", {}).get("symbols") or [])
    carry_set = set(normalized_query_results.get("prev_limit_up_red", {}).get("symbols") or [])

    hit_symbols = {
        symbol: weight
        for symbol, weight in symbol_weights.items()
        if symbol in member_set
    }
    hit_symbols_sorted = sorted(
        hit_symbols.items(),
        key=lambda item: (item[1], item[0]),
        reverse=True,
    )

    strong_weight = sum(weight for _, weight in hit_symbols_sorted)
    strong_signal = _clamp(strong_weight / 12.0) * 45.0
    mapping_penalty = 0.0
    if mapping_status == "partial":
        mapping_penalty = 4.0
    elif mapping_status == "missing":
        mapping_penalty = 12.0

    cluster_score = round(
        float(sector.get("ranking_score") or 0.0) * 0.7 + strong_signal - mapping_penalty,
        2,
    )

    return {
        "sector_code": sector.get("sector_code"),
        "sector_name": sector.get("sector_name"),
        "sector_type": sector.get("sector_type") or "mixed",
        "change_pct": sector.get("change_pct"),
        "main_net_inflow": sector.get("main_net_inflow"),
        "heat_score": sector.get("heat_score"),
        "current_stage": sector.get("current_stage"),
        "entry_window": sector.get("entry_window"),
        "ranking_score": sector.get("ranking_score"),
        "cluster_score": cluster_score,
        "limit_up_hits": len(member_set & today_limit_up_set),
        "two_board_hits": len(member_set & two_board_set),
        "three_board_hits": len(member_set & three_board_set),
        "four_board_hits": len(member_set & four_board_set),
        "turnover_hits": len(member_set & turnover_set),
        "inflow_hits": len(member_set & inflow_set),
        "carry_hits": len(member_set & carry_set),
        "strong_stock_hit_count": len(hit_symbols_sorted),
        "core_symbols": [symbol for symbol, _ in hit_symbols_sorted[:3]],
        "supporting_symbols": [symbol for symbol, _ in hit_symbols_sorted[3:8]],
        "member_sample_count": len(member_set),
    }


def _derive_status(mainline: Mapping[str, Any]) -> str:
    stage = str(mainline.get("current_stage") or "").upper()
    entry_window = str(mainline.get("entry_window") or "").lower()
    carry_hits = int(mainline.get("carry_hits") or 0)
    board_hits = (
        int(mainline.get("two_board_hits") or 0)
        + int(mainline.get("three_board_hits") or 0)
        + int(mainline.get("four_board_hits") or 0)
    )
    if entry_window == "avoid" or stage == "CLIMAX":
        return "late_overheat"
    if carry_hits >= 2 and board_hits >= 2:
        return "continuation"
    if carry_hits >= 1 and stage in {"AWAKENING", "LAUNCHING"}:
        return "reflow"
    if board_hits >= 2 and carry_hits == 0 and stage in {"AWAKENING", "LAUNCHING"}:
        return "new_launch"
    return "mixed"


def _derive_clarity(
    *,
    lead_gap: float | None,
    mapping_status: str,
    strong_stock_hit_count: int,
) -> str:
    clarity = "low"
    if (lead_gap or 0.0) >= 12.0 and strong_stock_hit_count >= 3 and mapping_status == "full":
        clarity = "high"
    elif (lead_gap or 0.0) >= 6.0 and (strong_stock_hit_count >= 2 or mapping_status != "missing"):
        clarity = "medium"
    if mapping_status == "missing" and clarity == "high":
        return "medium"
    return clarity


def _derive_tradability(
    *,
    status: str,
    clarity: str,
    entry_window: str,
    strong_stock_hit_count: int,
) -> str:
    if status == "late_overheat" or entry_window == "avoid":
        return "observe"
    if clarity == "high" and entry_window in {"best", "good"} and strong_stock_hit_count >= 3:
        return "tradable"
    if clarity in {"high", "medium"} and entry_window != "unknown":
        return "selective"
    return "observe"


def _build_reason_lines(
    mainline: Mapping[str, Any] | None,
    secondary: Mapping[str, Any] | None,
    *,
    lead_gap: float | None,
    mapping_status: str,
) -> list[str]:
    if not mainline:
        return ["当前缺少足够板块信息，无法形成稳定主线结论。"]
    lines = []
    if secondary:
        lines.append(
            f"{mainline.get('sector_name') or '未知主线'} 当前综合领先 "
            f"{secondary.get('sector_name') or '未知次主线'} {float(lead_gap or 0.0):.2f} 分。"
        )
    else:
        lines.append(f"{mainline.get('sector_name') or '未知主线'} 当前排名第一。")
    lines.append(
        "前排命中："
        f"涨停 {int(mainline.get('limit_up_hits') or 0)} / "
        f"连板 {int(mainline.get('two_board_hits') or 0) + int(mainline.get('three_board_hits') or 0) + int(mainline.get('four_board_hits') or 0)} / "
        f"大成交 {int(mainline.get('turnover_hits') or 0)} / "
        f"资金流 {int(mainline.get('inflow_hits') or 0)} / "
        f"昨日强股延续 {int(mainline.get('carry_hits') or 0)}。"
    )
    if mapping_status != "full":
        lines.append(f"股票到板块映射当前仅 {MAPPING_STATUS_LABELS[mapping_status]}，主线结论需降级使用。")
    return lines


def generate_mainline_router_report(
    query_results: Mapping[str, Any],
    *,
    sector_snapshots: Sequence[Mapping[str, Any]] | None,
    sector_analysis: Sequence[Mapping[str, Any]] | None = None,
    sector_component_map: Mapping[str, Any] | None = None,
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
    if not ranked_sectors:
        missing_fields.append("sector_snapshots")
    if sector_snapshots:
        raw_limit_counts = [
            _safe_int(item.get("limit_up_count"))
            for item in sector_snapshots
            if isinstance(item, Mapping)
        ]
        if raw_limit_counts and all(value is None for value in raw_limit_counts):
            assumptions.append("sector_limit_up_count_unavailable_using_query_hits")
        elif any(value is None for value in raw_limit_counts):
            assumptions.append("sector_limit_up_count_partial_using_query_hits")

    symbol_weights = _build_symbol_weights(normalized_query_results)
    strong_universe = set(symbol_weights)
    sector_components = _normalize_sector_component_map(ranked_sectors[:8], sector_component_map)
    mapping_status, mapping_coverage_ratio = _derive_mapping_status(strong_universe, sector_components)
    if mapping_status == "missing":
        missing_fields.append("sector_component_map")
    elif mapping_status == "partial":
        assumptions.append("sector_component_map_partial")

    candidates = [
        _candidate_for_sector(
            sector,
            sector_symbols=sector_components.get(str(sector.get("sector_code") or sector.get("sector_name") or ""), []),
            symbol_weights=symbol_weights,
            normalized_query_results=normalized_query_results,
            mapping_status=mapping_status,
        )
        for sector in ranked_sectors[:8]
    ]
    candidates.sort(
        key=lambda item: (
            float(item.get("cluster_score") or 0.0),
            float(item.get("ranking_score") or 0.0),
            float(item.get("heat_score") or 0.0),
        ),
        reverse=True,
    )

    mainline = dict(candidates[0]) if candidates else None
    secondary_mainline = dict(candidates[1]) if len(candidates) > 1 else None

    lead_gap = None
    heat_gap = None
    inflow_gap = None
    breadth_gap = None
    if mainline and secondary_mainline:
        lead_gap = round(
            float(mainline.get("cluster_score") or 0.0)
            - float(secondary_mainline.get("cluster_score") or 0.0),
            2,
        )
        heat_gap = round(
            float(mainline.get("heat_score") or 0.0)
            - float(secondary_mainline.get("heat_score") or 0.0),
            2,
        )
        inflow_gap = round(
            float(mainline.get("main_net_inflow") or 0.0)
            - float(secondary_mainline.get("main_net_inflow") or 0.0),
            4,
        )
        mainline_sector = next(
            (item for item in ranked_sectors if item.get("sector_code") == mainline.get("sector_code")),
            {},
        )
        secondary_sector = next(
            (item for item in ranked_sectors if item.get("sector_code") == secondary_mainline.get("sector_code")),
            {},
        )
        breadth_gap = round(
            float(mainline_sector.get("breadth_ratio") or 0.0)
            - float(secondary_sector.get("breadth_ratio") or 0.0),
            4,
        )

    status = _derive_status(mainline or {})
    clarity = _derive_clarity(
        lead_gap=lead_gap,
        mapping_status=mapping_status,
        strong_stock_hit_count=int((mainline or {}).get("strong_stock_hit_count") or 0),
    )
    tradability = _derive_tradability(
        status=status,
        clarity=clarity,
        entry_window=str((mainline or {}).get("entry_window") or "unknown").lower(),
        strong_stock_hit_count=int((mainline or {}).get("strong_stock_hit_count") or 0),
    )

    risk_flags: list[str] = []
    if mapping_status == "missing":
        risk_flags.append("mapping_missing")
    elif mapping_status == "partial":
        risk_flags.append("mapping_partial")
    if (lead_gap or 0.0) < 6.0:
        risk_flags.append("mainline_gap_small")
    if mainline and int(mainline.get("strong_stock_hit_count") or 0) < 2:
        risk_flags.append("core_leader_cluster_weak")
    if status == "late_overheat":
        risk_flags.append("mainline_overheat")

    reason = _build_reason_lines(
        mainline,
        secondary_mainline,
        lead_gap=lead_gap,
        mapping_status=mapping_status,
    )

    result = {
        "trade_date": trade_date,
        "check_time": check_time or _iso_now(),
        "query_results": normalized_query_results,
        "sector_board": ranked_sectors[:10],
        "sector_candidates": candidates[:5],
        "mainline": mainline,
        "secondary_mainline": secondary_mainline,
        "mainline_decision": {
            "line_type": str((mainline or {}).get("sector_type") or "mixed"),
            "line_type_label": LINE_TYPE_LABELS.get(str((mainline or {}).get("sector_type") or "mixed"), "混合"),
            "mainline_status": status,
            "mainline_status_label": STATUS_LABELS[status],
            "clarity": clarity,
            "clarity_label": CLARITY_LABELS[clarity],
            "tradability": tradability,
            "tradability_label": TRADABILITY_LABELS[tradability],
            "mapping_status": mapping_status,
            "mapping_status_label": MAPPING_STATUS_LABELS[mapping_status],
            "mapping_coverage_ratio": mapping_coverage_ratio,
            "lead_gap": lead_gap,
            "heat_gap": heat_gap,
            "inflow_gap": inflow_gap,
            "breadth_gap": breadth_gap,
            "reason": reason,
            "risk_flags": risk_flags,
        },
        "data_quality": {
            "missing_fields": missing_fields,
            "assumptions": assumptions,
        },
    }
    return result


__all__ = ["FIXED_QUERY_LIBRARY", "generate_mainline_router_report"]
