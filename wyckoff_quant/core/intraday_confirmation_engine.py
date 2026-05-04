"""
第四层盘中兑现验证引擎。

职责：
- 消费固定结构化小卡片
- 做硬失效拦截与灰区裁决
- 输出 `confirm / downgrade / observe / cancel` 的统一 contract
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

DECISION_LABELS = {
    "confirm_attack": "按计划执行",
    "downgrade_to_light": "降级轻仓",
    "observe_only": "仅观察",
    "cancel_attack": "取消进攻",
}

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}

CHECKPOINT_ORDER = ("09:25", "09:35", "10:00")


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


def _safe_bool(value: Any) -> bool | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y"}:
            return True
        if normalized in {"false", "0", "no", "n"}:
            return False
    return bool(value)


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


def _clamp(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, value))


def _score_to_band(score: float | None) -> str:
    if score is None:
        return "yellow"
    if score >= 72.0:
        return "green"
    if score >= 45.0:
        return "yellow"
    return "red"


def _next_checkpoint(current: str) -> str | None:
    try:
        index = CHECKPOINT_ORDER.index(current)
    except ValueError:
        return None
    if index + 1 >= len(CHECKPOINT_ORDER):
        return None
    return CHECKPOINT_ORDER[index + 1]


def _normalize_input_card(
    input_card: Mapping[str, Any],
    *,
    missing_fields: list[str],
) -> dict[str, Any]:
    normalized = {
        "attack_permission_preopen": _safe_bool(input_card.get("attack_permission_preopen")),
        "attack_level_preopen": str(input_card.get("attack_level_preopen") or "").strip() or None,
        "mainline": str(input_card.get("mainline") or "").strip() or None,
        "runner_up": str(input_card.get("runner_up") or "").strip() or None,
        "core_symbols": _dedup_symbols(input_card.get("core_symbols")),
        "runner_up_core_symbols": _dedup_symbols(input_card.get("runner_up_core_symbols")),
        "risk_flags_preopen": _dedup_texts(input_card.get("risk_flags_preopen")),
        "yesterday_high_pool_size": _safe_int(input_card.get("yesterday_high_pool_size")),
        "high_pool_open_negative_ratio": _safe_float(input_card.get("high_pool_open_negative_ratio")),
        "high_pool_red_ratio_0935": _safe_float(input_card.get("high_pool_red_ratio_0935")),
        "high_pool_alive_ratio_1000": _safe_float(input_card.get("high_pool_alive_ratio_1000")),
        "collective_weakness_flag": _safe_bool(input_card.get("collective_weakness_flag")),
        "leader_open_premium_pct": _safe_float(input_card.get("leader_open_premium_pct")),
        "leader_premium_hold_pct_0935": _safe_float(input_card.get("leader_premium_hold_pct_0935")),
        "leader_premium_hold_pct_1000": _safe_float(input_card.get("leader_premium_hold_pct_1000")),
        "mainline_core_alive_count_0935": _safe_int(input_card.get("mainline_core_alive_count_0935")),
        "mainline_core_alive_count_1000": _safe_int(input_card.get("mainline_core_alive_count_1000")),
        "runner_up_core_alive_count_0935": _safe_int(input_card.get("runner_up_core_alive_count_0935")),
        "runner_up_core_alive_count_1000": _safe_int(input_card.get("runner_up_core_alive_count_1000")),
        "core_pullback_score_0935": _safe_float(input_card.get("core_pullback_score_0935")),
        "core_pullback_score_1000": _safe_float(input_card.get("core_pullback_score_1000")),
        "orderbook_support_score_0935": _safe_float(input_card.get("orderbook_support_score_0935")),
        "orderbook_support_score_1000": _safe_float(input_card.get("orderbook_support_score_1000")),
        "mainline_lead_gap_preopen": _safe_float(input_card.get("mainline_lead_gap_preopen")),
        "mainline_lead_gap_0935": _safe_float(input_card.get("mainline_lead_gap_0935")),
        "mainline_lead_gap_1000": _safe_float(input_card.get("mainline_lead_gap_1000")),
        "mainline_breadth_score_preopen": _safe_float(input_card.get("mainline_breadth_score_preopen")),
        "mainline_breadth_score_0935": _safe_float(input_card.get("mainline_breadth_score_0935")),
        "mainline_breadth_score_1000": _safe_float(input_card.get("mainline_breadth_score_1000")),
    }
    required = ("attack_permission_preopen", "mainline", "core_symbols")
    for field in required:
        value = normalized.get(field)
        if value in (None, [], ""):
            missing_fields.append(field)
    return normalized


def _current_suffix(checkpoint: str) -> str | None:
    if checkpoint == "10:00":
        return "1000"
    if checkpoint == "09:35":
        return "0935"
    return None


def _current_value(normalized: Mapping[str, Any], prefix: str, checkpoint: str) -> float | int | None:
    suffix = _current_suffix(checkpoint)
    if suffix is None:
        return None
    return normalized.get(f"{prefix}_{suffix}")


def _preservation_score(current: float | None, baseline: float | None) -> float | None:
    if current is None:
        return None
    if baseline in (None, 0, 0.0):
        return _clamp(50.0 + current * 25.0)
    ratio = current / baseline
    if ratio >= 1.08:
        return 88.0
    if ratio >= 0.95:
        return 74.0
    if ratio >= 0.80:
        return 58.0
    if ratio >= 0.60:
        return 38.0
    return 18.0


def _build_component_scores(normalized: Mapping[str, Any], *, checkpoint: str) -> dict[str, float | None]:
    current_leader_hold = _current_value(normalized, "leader_premium_hold_pct", checkpoint)
    current_core_alive = _current_value(normalized, "mainline_core_alive_count", checkpoint)
    current_runner_alive = _current_value(normalized, "runner_up_core_alive_count", checkpoint)
    current_pullback = _current_value(normalized, "core_pullback_score", checkpoint)
    current_orderbook = _current_value(normalized, "orderbook_support_score", checkpoint)
    current_lead_gap = _current_value(normalized, "mainline_lead_gap", checkpoint)
    current_breadth = _current_value(normalized, "mainline_breadth_score", checkpoint)

    open_negative_ratio = _safe_float(normalized.get("high_pool_open_negative_ratio"))
    red_ratio_0935 = _safe_float(normalized.get("high_pool_red_ratio_0935"))
    alive_ratio_1000 = _safe_float(normalized.get("high_pool_alive_ratio_1000"))
    current_high_pool_ratio = alive_ratio_1000 if checkpoint == "10:00" else red_ratio_0935

    high_pool_parts: list[float] = []
    if open_negative_ratio is not None:
        high_pool_parts.append(_clamp((1.0 - open_negative_ratio) * 100.0))
    if current_high_pool_ratio is not None:
        high_pool_parts.append(_clamp(current_high_pool_ratio * 100.0))
    high_pool_feedback = None
    if high_pool_parts:
        high_pool_feedback = round(sum(high_pool_parts) / len(high_pool_parts), 2)
        if normalized.get("collective_weakness_flag"):
            high_pool_feedback = _clamp(high_pool_feedback - 28.0)

    leader_hold = None
    open_premium = _safe_float(normalized.get("leader_open_premium_pct"))
    if current_leader_hold is not None:
        if open_premium is not None and open_premium > 0:
            retention = current_leader_hold / open_premium
            leader_hold = _clamp((retention + 0.25) / 1.25 * 100.0)
        else:
            leader_hold = _clamp(50.0 + current_leader_hold * 10.0)

    core_survival = None
    planned_core_count = max(len(normalized.get("core_symbols") or []), 1)
    if current_core_alive is not None:
        survival_component = _clamp(current_core_alive / planned_core_count * 100.0)
        dominance_component = 50.0
        if current_runner_alive is not None:
            dominance_component = _clamp(
                ((current_core_alive - current_runner_alive) + planned_core_count)
                / (planned_core_count * 2.0)
                * 100.0
            )
        core_survival = round(survival_component * 0.72 + dominance_component * 0.28, 2)

    lead_gap_trend = _preservation_score(
        _safe_float(current_lead_gap),
        _safe_float(normalized.get("mainline_lead_gap_preopen")),
    )
    if current_lead_gap is not None and current_lead_gap <= 0:
        lead_gap_trend = 8.0

    breadth_trend = _preservation_score(
        _safe_float(current_breadth),
        _safe_float(normalized.get("mainline_breadth_score_preopen")),
    )

    orderbook_support = None
    orderbook_parts = [item for item in (current_pullback, current_orderbook) if item is not None]
    if orderbook_parts:
        orderbook_support = round(sum(float(item) for item in orderbook_parts) / len(orderbook_parts), 2)

    return {
        "high_pool_feedback": high_pool_feedback,
        "leader_hold": leader_hold,
        "core_survival": core_survival,
        "lead_gap_trend": lead_gap_trend,
        "breadth_trend": breadth_trend,
        "orderbook_support": orderbook_support,
    }


def _detect_hard_failure(
    normalized: Mapping[str, Any],
    *,
    checkpoint: str,
) -> tuple[bool, list[str], str | None]:
    if checkpoint == "09:25":
        return False, [], None

    reasons: list[str] = []
    current_lead_gap = _safe_float(_current_value(normalized, "mainline_lead_gap", checkpoint))
    preopen_lead_gap = _safe_float(normalized.get("mainline_lead_gap_preopen"))
    current_core_alive = _safe_int(_current_value(normalized, "mainline_core_alive_count", checkpoint))
    current_runner_alive = _safe_int(_current_value(normalized, "runner_up_core_alive_count", checkpoint))
    planned_core_count = len(normalized.get("core_symbols") or [])
    current_leader_hold = _safe_float(_current_value(normalized, "leader_premium_hold_pct", checkpoint))
    leader_open_premium = _safe_float(normalized.get("leader_open_premium_pct"))

    if preopen_lead_gap is not None and preopen_lead_gap > 0 and current_lead_gap is not None and current_lead_gap <= 0:
        reasons.append("mainline_reversed_by_runner_up")
    if (
        planned_core_count >= 3
        and current_core_alive is not None
        and current_core_alive <= max(0, planned_core_count - 2)
    ):
        reasons.append("mainline_core_dropoff")
    if (
        current_core_alive is not None
        and current_runner_alive is not None
        and current_core_alive < current_runner_alive
    ):
        reasons.append("runner_up_core_overtakes_mainline")
    if (
        leader_open_premium is not None
        and leader_open_premium > 0
        and current_leader_hold is not None
        and current_leader_hold <= 0
    ):
        reasons.append("leader_premium_lost")
    if normalized.get("collective_weakness_flag") is True:
        reasons.append("collective_weakness")

    hard_failure = bool(reasons)
    decision = None
    if hard_failure:
        severe = set(reasons)
        if (
            "mainline_reversed_by_runner_up" in severe
            or len(severe) >= 2
            or {"collective_weakness", "leader_premium_lost"} <= severe
        ):
            decision = "cancel_attack"
        else:
            decision = "observe_only"
    return hard_failure, reasons, decision


def _build_decision(
    normalized: Mapping[str, Any],
    component_scores: Mapping[str, float | None],
    *,
    checkpoint: str,
    missing_fields: Sequence[str],
    hard_failure: bool,
    hard_failure_reasons: Sequence[str],
    hard_failure_decision: str | None,
) -> tuple[str, list[str], list[str], str, str | None, float | None]:
    risk_flags = list(_dedup_texts(normalized.get("risk_flags_preopen")))
    if normalized.get("attack_permission_preopen") is False:
        risk_flags.append("preopen_forbid")
        return (
            "cancel_attack",
            ["盘前市场许可已禁止开新仓，第四层不做反向放行。"],
            _dedup_texts(risk_flags),
            "high",
            None,
            None,
        )

    if checkpoint == "09:25":
        return (
            "observe_only",
            ["09:25 只记录竞价印象，不做最终放行，等待 09:35 正式确认。"],
            _dedup_texts(risk_flags),
            "low",
            "09:35",
            None,
        )

    if hard_failure:
        risk_flags.extend(hard_failure_reasons)
        reasons_map = {
            "mainline_reversed_by_runner_up": "主线领先已被次主线反超",
            "mainline_core_dropoff": "主线核心掉队过快",
            "runner_up_core_overtakes_mainline": "次主线核心活跃度已反超主线",
            "leader_premium_lost": "昨日龙头开盘溢价已明显失守",
            "collective_weakness": "昨日高位池出现集体补跌",
        }
        reasons = [reasons_map[item] for item in hard_failure_reasons if item in reasons_map]
        confidence = "high" if len(hard_failure_reasons) >= 2 else "medium"
        return (
            hard_failure_decision or "observe_only",
            reasons[:3] or ["盘中兑现失败，先暂停执行。"],
            _dedup_texts(risk_flags),
            confidence,
            None if hard_failure_decision == "cancel_attack" else _next_checkpoint(checkpoint),
            None,
        )

    weighted_scores: list[tuple[float, float]] = []
    weights = {
        "high_pool_feedback": 0.18,
        "leader_hold": 0.16,
        "core_survival": 0.24,
        "lead_gap_trend": 0.18,
        "breadth_trend": 0.10,
        "orderbook_support": 0.14,
    }
    for key, weight in weights.items():
        value = component_scores.get(key)
        if value is not None:
            weighted_scores.append((float(value), weight))
    overall_score = None
    if weighted_scores:
        total_weight = sum(weight for _, weight in weighted_scores)
        overall_score = round(
            sum(score * weight for score, weight in weighted_scores) / max(total_weight, 0.0001),
            2,
        )

    scorecard = {key: _score_to_band(value) for key, value in component_scores.items()}
    red_components = [key for key, band in scorecard.items() if band == "red"]
    yellow_components = [key for key, band in scorecard.items() if band == "yellow"]

    if red_components:
        risk_flags.extend(red_components)
    if checkpoint == "10:00" and overall_score is not None and overall_score < 48.0:
        decision = "observe_only"
    elif overall_score is not None and overall_score >= 72.0 and "core_survival" not in red_components and "lead_gap_trend" not in red_components:
        decision = "confirm_attack"
    elif overall_score is not None and overall_score >= 50.0:
        decision = "downgrade_to_light"
    else:
        decision = "observe_only"

    reasons: list[str] = []
    if decision == "confirm_attack":
        reasons.append("主线核心与领先差都仍在兑现，盘前判断继续成立")
    elif decision == "downgrade_to_light":
        reasons.append("主线没有完全失效，但盘中兑现一般，先降级到轻仓")
    else:
        reasons.append("盘中兑现偏弱，先观察，不急着执行")

    reason_templates = {
        "high_pool_feedback": "高位反馈仍在承接",
        "leader_hold": "昨日龙头溢价仍有保留",
        "core_survival": "主线核心大多仍站在前排",
        "lead_gap_trend": "主线领先差没有被明显吞噬",
        "breadth_trend": "主线扩散没有明显收缩",
        "orderbook_support": "盘口承接仍能支撑交易",
    }
    for key in ("core_survival", "lead_gap_trend", "leader_hold", "orderbook_support", "high_pool_feedback"):
        if _score_to_band(component_scores.get(key)) == "green":
            reasons.append(reason_templates[key])
        if len(reasons) >= 3:
            break

    confidence = "high"
    if checkpoint == "09:35" or len(missing_fields) >= 6:
        confidence = "medium"
    if len(missing_fields) >= 10 or overall_score is None:
        confidence = "low"
    if overall_score is not None and 48.0 <= overall_score <= 72.0 and confidence == "high":
        confidence = "medium"
    if yellow_components and len(yellow_components) >= 3 and confidence == "high":
        confidence = "medium"

    next_check_time = None if checkpoint == "10:00" else _next_checkpoint(checkpoint)
    return decision, reasons[:3], _dedup_texts(risk_flags), confidence, next_check_time, overall_score


def generate_intraday_confirmation_report(
    input_card: Mapping[str, Any],
    *,
    trade_date: str,
    checkpoint: str,
    check_time: str | None = None,
) -> dict[str, Any]:
    if checkpoint not in CHECKPOINT_ORDER:
        raise ValueError(f"不支持的 checkpoint: {checkpoint}")

    missing_fields: list[str] = []
    normalized = _normalize_input_card(input_card, missing_fields=missing_fields)
    hard_failure, hard_failure_reasons, hard_failure_decision = _detect_hard_failure(
        normalized,
        checkpoint=checkpoint,
    )
    component_scores = _build_component_scores(normalized, checkpoint=checkpoint)
    scorecard = {key: _score_to_band(value) for key, value in component_scores.items()}
    decision, reasons, risk_flags, confidence, next_check_time, overall_score = _build_decision(
        normalized,
        component_scores,
        checkpoint=checkpoint,
        missing_fields=missing_fields,
        hard_failure=hard_failure,
        hard_failure_reasons=hard_failure_reasons,
        hard_failure_decision=hard_failure_decision,
    )

    return {
        "trade_date": trade_date,
        "check_time": check_time or _iso_now(),
        "checkpoint": checkpoint,
        "mainline": normalized.get("mainline"),
        "runner_up": normalized.get("runner_up"),
        "decision": decision,
        "decision_label": DECISION_LABELS[decision],
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS[confidence],
        "reason": reasons,
        "risk_flags": risk_flags,
        "hard_failure": hard_failure,
        "hard_failure_reasons": _dedup_texts(hard_failure_reasons),
        "scorecard": scorecard,
        "component_scores": component_scores,
        "next_check_time": next_check_time,
        "overall_score": overall_score,
        "input_card": normalized,
        "data_quality": {
            "missing_fields": missing_fields,
            "assumptions": [],
        },
    }


__all__ = [
    "CHECKPOINT_ORDER",
    "DECISION_LABELS",
    "CONFIDENCE_LABELS",
    "generate_intraday_confirmation_report",
]
