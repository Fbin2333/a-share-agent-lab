"""
市场许可 / 接力环境引擎。

职责：
- 消费结构化的第一层输入（固定 query 结果 + 昨日快照）
- 计算晋级率、炸板率、高位反馈等固定指标
- 输出可被主策 / AI / shell 复用的统一 market regime 结论

刻意保持为“纯逻辑模块”：
- 不直接依赖同花顺 provider
- 不直接写 runtime 文件
- 方便后续被多种上游数据源复用
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

FIXED_QUERY_LIBRARY: tuple[tuple[str, str], ...] = (
    ("yesterday_limit_up", "昨日涨停"),
    ("two_board", "2连板"),
    ("three_board", "3连板"),
    ("four_plus_board", "4连板"),
    ("touch_limit_up", "触及涨停"),
    ("broken_limit_up", "炸板"),
    ("prev_limit_up_high_open", "昨日涨停 今日高开"),
    ("prev_limit_up_low_open", "昨日涨停 今日低开"),
    ("prev_limit_up_red", "昨日涨停 今日红盘"),
    ("prev_limit_up_drop_gt_3", "昨日涨停 今日跌幅大于3%"),
)

SUPPLEMENTAL_QUERY_LIBRARY: tuple[tuple[str, str], ...] = (
    ("today_limit_up", "今日涨停"),
    ("today_limit_down", "今日跌停"),
)

ALL_QUERY_KEYS = tuple(key for key, _ in FIXED_QUERY_LIBRARY + SUPPLEMENTAL_QUERY_LIBRARY)

ATTACK_LEVEL_LABELS = {
    "forbid": "禁止",
    "light": "轻仓",
    "normal": "正常",
    "focused": "集中",
}

CYCLE_STATE_LABELS = {
    "cooldown": "退潮",
    "repair": "冰点修复",
    "warmup": "回暖",
    "markup": "主升",
    "late_markup": "高潮末端",
    "mixed": "混沌",
}

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}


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


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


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


def _dedup_texts(values: Sequence[Any] | None) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _safe_ratio(numerator: int | float | None, denominator: int | float | None) -> float | None:
    if numerator is None or denominator in (None, 0, 0.0):
        return None
    return round(float(numerator) / float(denominator), 4)


def _clamp(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, value))


def _score_to_band(score: float | None) -> str:
    if score is None:
        return "yellow"
    if score >= 70.0:
        return "green"
    if score >= 45.0:
        return "yellow"
    return "red"


def _mean(scores: Sequence[float | None]) -> float | None:
    values = [float(item) for item in scores if item is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def _extract_symbols_from_snapshot(
    snapshot: Mapping[str, Any] | None,
    *,
    canonical_key: str,
    carry_key: str,
) -> list[str]:
    if not snapshot:
        return []

    for container_key in ("carry_forward_snapshot", "snapshot_refs"):
        container = snapshot.get(container_key)
        if isinstance(container, Mapping):
            values = container.get(carry_key)
            if isinstance(values, Sequence) and not isinstance(values, (str, bytes)):
                return _dedup_symbols(values)

    query_results = snapshot.get("query_results")
    if isinstance(query_results, Mapping):
        entry = query_results.get(canonical_key)
        if isinstance(entry, Mapping):
            values = entry.get("symbols")
            if isinstance(values, Sequence) and not isinstance(values, (str, bytes)):
                return _dedup_symbols(values)

    raw_values = snapshot.get(carry_key)
    if isinstance(raw_values, Sequence) and not isinstance(raw_values, (str, bytes)):
        return _dedup_symbols(raw_values)
    return []


def _derive_leader_symbols(
    four_plus_symbols: Sequence[str],
    three_board_symbols: Sequence[str],
    two_board_symbols: Sequence[str],
) -> list[str]:
    for pool in (four_plus_symbols, three_board_symbols, two_board_symbols):
        symbols = _dedup_symbols(pool)
        if symbols:
            return symbols[:2]
    return []


def _normalize_query_results(
    query_results: Mapping[str, Any],
    *,
    missing_fields: list[str],
) -> dict[str, dict[str, Any]]:
    normalized: dict[str, dict[str, Any]] = {}
    library = dict(FIXED_QUERY_LIBRARY + SUPPLEMENTAL_QUERY_LIBRARY)

    for key in ALL_QUERY_KEYS:
        entry = query_results.get(key)
        query = library[key]
        if not isinstance(entry, Mapping):
            missing_fields.append(f"query_results.{key}")
            normalized[key] = {"query": query, "count": None, "symbols": []}
            continue
        count = _safe_int(entry.get("count"))
        symbols = _dedup_symbols(entry.get("symbols"))
        if count is None and symbols:
            count = len(symbols)
        normalized[key] = {
            "query": str(entry.get("query") or query),
            "count": count,
            "symbols": symbols,
        }
        if count is None:
            missing_fields.append(f"query_results.{key}.count")
    return normalized


def _build_snapshot_refs(
    normalized_query_results: Mapping[str, Mapping[str, Any]],
    *,
    previous_snapshot: Mapping[str, Any] | None,
    leader_symbols: Sequence[str] | None,
    assumptions: list[str],
    missing_fields: list[str],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    current_two = _dedup_symbols(normalized_query_results.get("two_board", {}).get("symbols"))
    current_three = _dedup_symbols(normalized_query_results.get("three_board", {}).get("symbols"))
    current_four = _dedup_symbols(normalized_query_results.get("four_plus_board", {}).get("symbols"))
    current_high = _dedup_symbols(current_two + current_three + current_four)

    current_leaders = _dedup_symbols(leader_symbols)
    if not current_leaders:
        current_leaders = _derive_leader_symbols(current_four, current_three, current_two)
        if current_leaders:
            assumptions.append("leader_symbols_derived_from_highest_board_pool")
        else:
            missing_fields.append("leader_symbols")

    carry_forward_snapshot = {
        "current_two_board_symbols": current_two,
        "current_three_board_symbols": current_three,
        "current_four_plus_symbols": current_four,
        "current_high_pool_symbols": current_high,
        "current_leader_symbols": current_leaders,
    }

    if not previous_snapshot:
        missing_fields.append("previous_snapshot")
        return (
            {
                "yesterday_two_board_symbols": [],
                "yesterday_three_board_symbols": [],
                "yesterday_four_plus_symbols": [],
                "yesterday_high_pool_symbols": [],
                "yesterday_leader_symbols": [],
            },
            carry_forward_snapshot,
        )

    yesterday_two = _extract_symbols_from_snapshot(
        previous_snapshot,
        canonical_key="two_board",
        carry_key="current_two_board_symbols",
    )
    yesterday_three = _extract_symbols_from_snapshot(
        previous_snapshot,
        canonical_key="three_board",
        carry_key="current_three_board_symbols",
    )
    yesterday_four = _extract_symbols_from_snapshot(
        previous_snapshot,
        canonical_key="four_plus_board",
        carry_key="current_four_plus_symbols",
    )
    yesterday_high = _extract_symbols_from_snapshot(
        previous_snapshot,
        canonical_key="three_board",
        carry_key="current_high_pool_symbols",
    )
    if not yesterday_high:
        yesterday_high = _dedup_symbols(yesterday_two + yesterday_three + yesterday_four)
        if yesterday_high:
            assumptions.append("yesterday_high_pool_derived_from_board_pools")

    yesterday_leaders = _extract_symbols_from_snapshot(
        previous_snapshot,
        canonical_key="four_plus_board",
        carry_key="current_leader_symbols",
    )
    if not yesterday_leaders:
        yesterday_leaders = _derive_leader_symbols(yesterday_four, yesterday_three, yesterday_two)
        if yesterday_leaders:
            assumptions.append("yesterday_leader_symbols_derived_from_highest_board_pool")

    return (
        {
            "yesterday_two_board_symbols": yesterday_two,
            "yesterday_three_board_symbols": yesterday_three,
            "yesterday_four_plus_symbols": yesterday_four,
            "yesterday_high_pool_symbols": yesterday_high,
            "yesterday_leader_symbols": yesterday_leaders,
        },
        carry_forward_snapshot,
    )


def _build_metrics(
    normalized_query_results: Mapping[str, Mapping[str, Any]],
    snapshot_refs: Mapping[str, Sequence[str]],
    *,
    extra_metrics: Mapping[str, Any] | None,
) -> dict[str, Any]:
    yesterday_limit_up_count = normalized_query_results["yesterday_limit_up"]["count"]
    two_board_count = normalized_query_results["two_board"]["count"]
    three_board_count = normalized_query_results["three_board"]["count"]
    four_plus_board_count = normalized_query_results["four_plus_board"]["count"]
    touch_limit_up_count = normalized_query_results["touch_limit_up"]["count"]
    broken_limit_up_count = normalized_query_results["broken_limit_up"]["count"]
    prev_limit_up_high_open_count = normalized_query_results["prev_limit_up_high_open"]["count"]
    prev_limit_up_low_open_count = normalized_query_results["prev_limit_up_low_open"]["count"]
    prev_limit_up_red_count = normalized_query_results["prev_limit_up_red"]["count"]
    prev_limit_up_drop_gt_3_count = normalized_query_results["prev_limit_up_drop_gt_3"]["count"]
    broken_limit_up_denominator = touch_limit_up_count
    broken_limit_up_ratio_adjusted = False
    if (
        broken_limit_up_count is not None
        and touch_limit_up_count is not None
        and broken_limit_up_count > touch_limit_up_count
    ):
        broken_limit_up_denominator = broken_limit_up_count
        broken_limit_up_ratio_adjusted = True

    today_three_symbols = set(normalized_query_results["three_board"]["symbols"])
    today_four_symbols = set(normalized_query_results["four_plus_board"]["symbols"])
    today_high_symbols = today_three_symbols | today_four_symbols

    yesterday_two_symbols = set(snapshot_refs.get("yesterday_two_board_symbols") or [])
    yesterday_three_symbols = set(snapshot_refs.get("yesterday_three_board_symbols") or [])
    yesterday_high_symbols = set(snapshot_refs.get("yesterday_high_pool_symbols") or [])
    yesterday_leader_symbols = set(snapshot_refs.get("yesterday_leader_symbols") or [])

    leader_high_open_hits = len(
        yesterday_leader_symbols & set(normalized_query_results["prev_limit_up_high_open"]["symbols"])
    )
    leader_red_hits = len(
        yesterday_leader_symbols & set(normalized_query_results["prev_limit_up_red"]["symbols"])
    )
    leader_drop_hits = len(
        yesterday_leader_symbols & set(normalized_query_results["prev_limit_up_drop_gt_3"]["symbols"])
    )

    limit_up_count = _safe_int((extra_metrics or {}).get("limit_up_count"))
    if limit_up_count is None:
        limit_up_count = normalized_query_results["today_limit_up"]["count"]

    limit_down_count = _safe_int((extra_metrics or {}).get("limit_down_count"))
    if limit_down_count is None:
        limit_down_count = normalized_query_results["today_limit_down"]["count"]

    metrics = {
        "yesterday_limit_up_count": yesterday_limit_up_count,
        "two_board_count": two_board_count,
        "three_board_count": three_board_count,
        "four_plus_board_count": four_plus_board_count,
        "touch_limit_up_count": touch_limit_up_count,
        "broken_limit_up_count": broken_limit_up_count,
        "broken_limit_up_ratio": _safe_ratio(broken_limit_up_count, broken_limit_up_denominator),
        "broken_limit_up_ratio_denominator": broken_limit_up_denominator,
        "broken_limit_up_ratio_adjusted": broken_limit_up_ratio_adjusted,
        "prev_limit_up_high_open_count": prev_limit_up_high_open_count,
        "prev_limit_up_low_open_count": prev_limit_up_low_open_count,
        "prev_limit_up_red_count": prev_limit_up_red_count,
        "prev_limit_up_red_ratio": _safe_ratio(prev_limit_up_red_count, yesterday_limit_up_count),
        "prev_limit_up_low_open_ratio": _safe_ratio(prev_limit_up_low_open_count, yesterday_limit_up_count),
        "prev_limit_up_drop_gt_3_count": prev_limit_up_drop_gt_3_count,
        "prev_limit_up_drop_gt_3_ratio": _safe_ratio(
            prev_limit_up_drop_gt_3_count,
            yesterday_limit_up_count,
        ),
        "two_to_three_promotion_ratio": _safe_ratio(
            len(today_three_symbols & yesterday_two_symbols),
            len(yesterday_two_symbols),
        ),
        "three_to_four_promotion_ratio": _safe_ratio(
            len(today_four_symbols & yesterday_three_symbols),
            len(yesterday_three_symbols),
        ),
        "high_level_survival_ratio": _safe_ratio(
            len(today_high_symbols & yesterday_high_symbols),
            len(yesterday_high_symbols),
        ),
        "leader_open_premium_ratio": _safe_ratio(
            leader_high_open_hits,
            len(yesterday_leader_symbols),
        ),
        "leader_red_support_ratio": _safe_ratio(
            leader_red_hits,
            len(yesterday_leader_symbols),
        ),
        "leader_drop_gt_3_ratio": _safe_ratio(
            leader_drop_hits,
            len(yesterday_leader_symbols),
        ),
        "limit_up_count": limit_up_count,
        "limit_down_count": limit_down_count,
        "limit_down_pressure_ratio": _safe_ratio(limit_down_count, limit_up_count),
    }

    collective_weakness_flag = False
    if (
        metrics["prev_limit_up_red_ratio"] is not None
        and metrics["prev_limit_up_red_ratio"] < 0.35
        and metrics["prev_limit_up_drop_gt_3_ratio"] is not None
        and metrics["prev_limit_up_drop_gt_3_ratio"] > 0.2
    ):
        collective_weakness_flag = True
    if (
        metrics["high_level_survival_ratio"] is not None
        and metrics["high_level_survival_ratio"] < 0.25
        and metrics["broken_limit_up_ratio"] is not None
        and metrics["broken_limit_up_ratio"] > 0.35
    ):
        collective_weakness_flag = True
    if (
        metrics["limit_down_pressure_ratio"] is not None
        and metrics["limit_down_pressure_ratio"] >= 0.8
        and metrics["prev_limit_up_red_ratio"] is not None
        and metrics["prev_limit_up_red_ratio"] < 0.45
    ):
        collective_weakness_flag = True
    metrics["collective_weakness_flag"] = collective_weakness_flag
    return metrics


def _build_component_scores(metrics: Mapping[str, Any]) -> dict[str, float | None]:
    promotion_score = _mean(
        [
            None
            if metrics.get("two_to_three_promotion_ratio") is None
            else metrics["two_to_three_promotion_ratio"] * 100.0,
            None
            if metrics.get("three_to_four_promotion_ratio") is None
            else metrics["three_to_four_promotion_ratio"] * 100.0,
            None
            if metrics.get("high_level_survival_ratio") is None
            else metrics["high_level_survival_ratio"] * 100.0,
        ]
    )
    feedback_score = _mean(
        [
            None
            if metrics.get("prev_limit_up_red_ratio") is None
            else metrics["prev_limit_up_red_ratio"] * 100.0,
            None
            if metrics.get("leader_open_premium_ratio") is None
            else metrics["leader_open_premium_ratio"] * 100.0,
            None
            if metrics.get("leader_red_support_ratio") is None
            else metrics["leader_red_support_ratio"] * 100.0,
        ]
    )
    failure_pressure_score = _mean(
        [
            None
            if metrics.get("broken_limit_up_ratio") is None
            else (1.0 - metrics["broken_limit_up_ratio"]) * 100.0,
            None
            if metrics.get("prev_limit_up_drop_gt_3_ratio") is None
            else (1.0 - metrics["prev_limit_up_drop_gt_3_ratio"]) * 100.0,
        ]
    )
    stability_inputs: list[float | None] = [
        None
        if metrics.get("high_level_survival_ratio") is None
        else metrics["high_level_survival_ratio"] * 100.0,
        None
        if metrics.get("prev_limit_up_low_open_ratio") is None
        else (1.0 - metrics["prev_limit_up_low_open_ratio"]) * 100.0,
        None
        if metrics.get("limit_down_pressure_ratio") is None
        else (1.0 - min(metrics["limit_down_pressure_ratio"], 1.0)) * 100.0,
    ]
    stability_score = _mean(stability_inputs)
    if metrics.get("collective_weakness_flag"):
        stability_score = min(stability_score or 35.0, 25.0)
    return {
        "promotion": None if promotion_score is None else round(_clamp(promotion_score), 2),
        "strong_feedback": None if feedback_score is None else round(_clamp(feedback_score), 2),
        "failure_pressure": None
        if failure_pressure_score is None
        else round(_clamp(failure_pressure_score), 2),
        "high_pool_stability": None
        if stability_score is None
        else round(_clamp(stability_score), 2),
    }


def _build_market_permission(
    metrics: Mapping[str, Any],
    component_scores: Mapping[str, float | None],
    *,
    missing_fields: Sequence[str],
    assumptions: Sequence[str],
) -> dict[str, Any]:
    overall_score = _mean(
        [
            component_scores.get("promotion"),
            component_scores.get("strong_feedback"),
            component_scores.get("failure_pressure"),
            component_scores.get("high_pool_stability"),
        ]
    )
    overall_score = 50.0 if overall_score is None else overall_score

    risk_flags: list[str] = []
    reasons: list[str] = []

    if metrics.get("collective_weakness_flag"):
        risk_flags.append("collective_weakness")
        reasons.append("昨日高位池出现集体承压信号")
    if (
        metrics.get("leader_open_premium_ratio") is not None
        and metrics["leader_open_premium_ratio"] < 0.3
    ):
        risk_flags.append("leader_premium_weak")
        reasons.append("昨日龙头溢价承接偏弱")
    if (
        metrics.get("broken_limit_up_ratio") is not None
        and metrics["broken_limit_up_ratio"] > 0.35
    ):
        risk_flags.append("broken_limit_pressure")
        reasons.append("炸板率偏高，接力失败压力较重")
    if (
        metrics.get("prev_limit_up_drop_gt_3_ratio") is not None
        and metrics["prev_limit_up_drop_gt_3_ratio"] > 0.2
    ):
        risk_flags.append("big_loss_feedback")
        reasons.append("昨日强股大面占比偏高")
    if "previous_snapshot" in missing_fields:
        risk_flags.append("previous_snapshot_missing")
    if "leader_symbols" in missing_fields:
        risk_flags.append("leader_symbols_missing")
    if assumptions:
        risk_flags.append("derived_snapshot_refs")

    hard_block = False
    if metrics.get("collective_weakness_flag"):
        hard_block = True
    if (
        metrics.get("leader_open_premium_ratio") is not None
        and metrics["leader_open_premium_ratio"] <= 0.0
        and metrics.get("prev_limit_up_red_ratio") is not None
        and metrics["prev_limit_up_red_ratio"] < 0.35
    ):
        hard_block = True
    if (
        metrics.get("broken_limit_up_ratio") is not None
        and metrics["broken_limit_up_ratio"] >= 0.45
        and metrics.get("prev_limit_up_drop_gt_3_ratio") is not None
        and metrics["prev_limit_up_drop_gt_3_ratio"] >= 0.25
    ):
        hard_block = True

    if hard_block or overall_score < 45.0:
        attack_permission = False
        attack_level = "forbid"
    elif overall_score < 60.0:
        attack_permission = True
        attack_level = "light"
    elif overall_score < 75.0:
        attack_permission = True
        attack_level = "normal"
    else:
        attack_permission = True
        attack_level = "focused"

    if hard_block:
        cycle_state = "cooldown"
    elif overall_score < 48.0:
        cycle_state = "mixed"
    elif overall_score < 58.0:
        cycle_state = "repair"
    elif overall_score < 70.0:
        cycle_state = "warmup"
    else:
        late_markup_signal = (
            metrics.get("limit_down_pressure_ratio") is not None
            and metrics["limit_down_pressure_ratio"] >= 0.35
            and metrics.get("broken_limit_up_ratio") is not None
            and metrics["broken_limit_up_ratio"] >= 0.22
        )
        cycle_state = "late_markup" if late_markup_signal else "markup"

    if (
        component_scores.get("promotion") is not None
        and component_scores["promotion"] >= 65.0
        and component_scores.get("strong_feedback") is not None
        and component_scores["strong_feedback"] >= 60.0
        and attack_level in {"normal", "focused"}
    ):
        reasons.insert(0, "高位晋级与反馈同步改善")
    elif (
        component_scores.get("failure_pressure") is not None
        and component_scores["failure_pressure"] < 45.0
    ):
        reasons.insert(0, "失败压力仍高，市场许可不足")
    elif (
        component_scores.get("promotion") is not None
        and component_scores["promotion"] < 45.0
    ):
        reasons.insert(0, "高位晋级仍弱，尚未确认有效修复")

    if not reasons:
        reasons.append("当前证据分裂，先按中性市场许可处理")

    confidence = "high"
    if len(missing_fields) >= 3 or "previous_snapshot" in missing_fields:
        confidence = "low"
    elif hard_block or 48.0 <= overall_score <= 62.0:
        confidence = "medium"

    if "broken_limit_pressure" in risk_flags:
        if attack_level == "focused":
            attack_level = "normal"
        if (
            metrics.get("broken_limit_up_ratio") is not None
            and metrics["broken_limit_up_ratio"] >= 0.5
            and attack_level == "normal"
        ):
            attack_level = "light"

    if confidence == "low" and attack_level in {"normal", "focused"}:
        attack_level = "light"

    attack_permission = attack_level != "forbid"

    next_check_time = "09:35" if attack_level in {"normal", "focused"} else "10:00"
    return {
        "attack_permission": attack_permission,
        "attack_level": attack_level,
        "attack_level_label": ATTACK_LEVEL_LABELS[attack_level],
        "cycle_state": cycle_state,
        "cycle_state_label": CYCLE_STATE_LABELS[cycle_state],
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS[confidence],
        "reason": reasons[:3],
        "risk_flags": _dedup_texts(risk_flags),
        "next_check_time": next_check_time,
        "overall_score": round(overall_score, 2),
    }


def generate_market_regime_report(
    query_results: Mapping[str, Any],
    *,
    trade_date: str,
    previous_snapshot: Mapping[str, Any] | None = None,
    leader_symbols: Sequence[str] | None = None,
    extra_metrics: Mapping[str, Any] | None = None,
    check_time: str | None = None,
) -> dict[str, Any]:
    missing_fields: list[str] = []
    assumptions: list[str] = []

    normalized_query_results = _normalize_query_results(
        query_results,
        missing_fields=missing_fields,
    )
    snapshot_refs, carry_forward_snapshot = _build_snapshot_refs(
        normalized_query_results,
        previous_snapshot=previous_snapshot,
        leader_symbols=leader_symbols,
        assumptions=assumptions,
        missing_fields=missing_fields,
    )
    metrics = _build_metrics(
        normalized_query_results,
        snapshot_refs,
        extra_metrics=extra_metrics,
    )
    component_scores = _build_component_scores(metrics)
    market_permission = _build_market_permission(
        metrics,
        component_scores,
        missing_fields=missing_fields,
        assumptions=assumptions,
    )
    evidence_scorecard = {
        key: _score_to_band(value)
        for key, value in component_scores.items()
    }
    return {
        "trade_date": trade_date,
        "check_time": check_time or _iso_now(),
        "query_results": normalized_query_results,
        "snapshot_refs": snapshot_refs,
        "carry_forward_snapshot": carry_forward_snapshot,
        "market_permission": market_permission,
        "evidence_metrics": metrics,
        "component_scores": component_scores,
        "evidence_scorecard": evidence_scorecard,
        "data_quality": {
            "missing_fields": missing_fields,
            "assumptions": assumptions,
        },
    }


__all__ = [
    "ALL_QUERY_KEYS",
    "ATTACK_LEVEL_LABELS",
    "CONFIDENCE_LABELS",
    "CYCLE_STATE_LABELS",
    "FIXED_QUERY_LIBRARY",
    "SUPPLEMENTAL_QUERY_LIBRARY",
    "generate_market_regime_report",
]
