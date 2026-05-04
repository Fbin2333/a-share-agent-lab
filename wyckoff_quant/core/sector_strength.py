"""
板块强度统一排序器。

职责：
- 合并东方财富板块快照与情绪阶段分析结果
- 统一计算 breadth / rise_fall_ratio / ranking_score
- 给第二层资金强弱和第三层主线识别提供共享的 sector board
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None, "-"):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        if value in ("", None, "-"):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_ratio(numerator: int | float | None, denominator: int | float | None) -> float | None:
    if numerator is None or denominator in (None, 0, 0.0):
        return None
    return round(float(numerator) / float(denominator), 4)


def _percentile_scores(values: Sequence[float | None]) -> list[float]:
    total = len(values)
    if total == 0:
        return []
    if total == 1:
        return [100.0]

    ordered = sorted(
        range(total),
        key=lambda index: (
            values[index] is not None,
            float(values[index]) if values[index] is not None else float("-inf"),
        ),
        reverse=True,
    )
    scores = [0.0] * total
    for rank, index in enumerate(ordered):
        scores[index] = round(100.0 * (total - rank) / total, 2)
    return scores


def merge_and_rank_sector_snapshots(
    sector_snapshots: Sequence[Mapping[str, Any]] | None,
    *,
    sector_analysis: Sequence[Mapping[str, Any]] | None = None,
    topn: int | None = None,
) -> list[dict[str, Any]]:
    analysis_by_code: dict[str, Mapping[str, Any]] = {}
    analysis_by_name: dict[str, Mapping[str, Any]] = {}
    for entry in sector_analysis or []:
        if not isinstance(entry, Mapping):
            continue
        code = str(entry.get("sector_code") or "").strip()
        name = str(entry.get("sector_name") or "").strip()
        if code:
            analysis_by_code[code] = entry
        if name:
            analysis_by_name[name] = entry

    merged: list[dict[str, Any]] = []
    for raw in sector_snapshots or []:
        if not isinstance(raw, Mapping):
            continue
        sector_code = str(raw.get("code") or raw.get("sector_code") or "").strip()
        sector_name = str(raw.get("name") or raw.get("sector_name") or "").strip()
        analysis = analysis_by_code.get(sector_code) or analysis_by_name.get(sector_name) or {}

        rise_count = _safe_int(raw.get("rise_count")) or 0
        fall_count = _safe_int(raw.get("fall_count")) or 0
        breadth_ratio = _safe_ratio(rise_count, rise_count + fall_count)
        rise_fall_ratio = _safe_ratio(rise_count, max(fall_count, 1))

        merged.append(
            {
                "sector_code": sector_code,
                "sector_name": sector_name,
                "sector_type": str(raw.get("sector_type") or analysis.get("sector_type") or "").strip(),
                "change_pct": _safe_float(raw.get("change_pct")) or 0.0,
                "main_net_inflow": _safe_float(raw.get("main_net_inflow")) or 0.0,
                "rise_count": rise_count,
                "fall_count": fall_count,
                "limit_up_count": _safe_int(raw.get("limit_up_count")) or 0,
                "member_count": _safe_int(raw.get("member_count")),
                "breadth_ratio": breadth_ratio,
                "rise_fall_ratio": rise_fall_ratio,
                "heat_score": _safe_int(analysis.get("heat_score")) or 0,
                "current_stage": str(analysis.get("current_stage") or "").strip() or "UNKNOWN",
                "entry_window": str(analysis.get("entry_window") or "").strip() or "unknown",
                "ai_summary": str(analysis.get("ai_summary") or "").strip(),
            }
        )

    if not merged:
        return []

    heat_scores = _percentile_scores([float(item.get("heat_score") or 0) for item in merged])
    change_scores = _percentile_scores([_safe_float(item.get("change_pct")) for item in merged])
    inflow_scores = _percentile_scores([_safe_float(item.get("main_net_inflow")) for item in merged])
    limit_up_scores = _percentile_scores([float(item.get("limit_up_count") or 0) for item in merged])
    breadth_scores = _percentile_scores([_safe_float(item.get("breadth_ratio")) for item in merged])

    for index, item in enumerate(merged):
        ranking_score = (
            heat_scores[index] * 0.28
            + change_scores[index] * 0.24
            + inflow_scores[index] * 0.22
            + limit_up_scores[index] * 0.16
            + breadth_scores[index] * 0.10
        )
        item["ranking_score"] = round(ranking_score, 2)

    merged.sort(
        key=lambda item: (
            float(item.get("ranking_score") or 0.0),
            float(item.get("heat_score") or 0.0),
            float(item.get("change_pct") or 0.0),
            float(item.get("main_net_inflow") or 0.0),
            int(item.get("limit_up_count") or 0),
        ),
        reverse=True,
    )

    for index, item in enumerate(merged, start=1):
        item["sector_rank"] = index

    if topn is not None:
        return merged[: max(1, int(topn))]
    return merged


__all__ = ["merge_and_rank_sector_snapshots"]
