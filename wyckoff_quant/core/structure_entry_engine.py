"""
第六层结构确认与买点确认引擎。

职责：
- 消费单股结构化证据卡
- 先做硬失效拦截
- 再输出结构标签、执行方式、失效条件
- 只把灰区样本放入 AI 裁判队列
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

STRUCTURE_LABELS = (
    "sos_breakout",
    "lps_pullback",
    "markup_continuation",
    "spring_reclaim",
    "false_breakout",
    "distribution_risk",
    "no_trade",
)

EXECUTION_MODES = (
    "breakout_buy",
    "pullback_buy",
    "board_buy",
    "observe_only",
)

STRUCTURE_LABEL_TEXT = {
    "sos_breakout": "SOS突破确认",
    "lps_pullback": "LPS回踩确认",
    "markup_continuation": "主升延续",
    "spring_reclaim": "Spring收回",
    "false_breakout": "假突破",
    "distribution_risk": "分发风险",
    "no_trade": "不交易",
}

EXECUTION_MODE_TEXT = {
    "breakout_buy": "半路/突破买",
    "pullback_buy": "回踩买",
    "board_buy": "打板/排板",
    "observe_only": "只观察",
}

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}

TRADEABLE_STRUCTURES = {
    "sos_breakout",
    "lps_pullback",
    "markup_continuation",
    "spring_reclaim",
}

AI_REFEREE_POLICY = {
    "mode": "evidence_first_codex_54_referee",
    "rules_weight": 0.6,
    "ai_weight": 0.4,
    "recommended_ai_profile": "codex_5_4_structured_structure_judge",
    "requirements": [
        "只吃结构化证据卡",
        "先尊重硬失效层",
        "输出固定 JSON",
        "只裁判灰区结构和执行方式",
    ],
    "boundary_cases": [
        "good_daily_weak_intraday",
        "good_orderbook_weak_daily",
        "lps_pullback_vs_weak_rebound",
        "sos_breakout_vs_false_breakout",
    ],
}
NEWS_VERIFICATION_CONTRACT_VERSION = "news-verification-hook/v0"


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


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
        if normalized in {"true", "1", "yes", "y", "是"}:
            return True
        if normalized in {"false", "0", "no", "n", "否"}:
            return False
    return bool(value)


def _clamp(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
    return max(minimum, min(maximum, value))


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


def _normalize_score(value: Any) -> float | None:
    raw = _safe_float(value)
    if raw is None:
        return None
    if 0.0 <= raw <= 1.0:
        raw *= 100.0
    return _clamp(raw)


def _weighted_average(parts: Sequence[tuple[float | None, float]]) -> float | None:
    available = [(float(score), weight) for score, weight in parts if score is not None]
    if not available:
        return None
    total_weight = sum(weight for _, weight in available)
    return round(sum(score * weight for score, weight in available) / max(total_weight, 0.0001), 2)


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_text_list(value: Any) -> list[str]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return _dedup_texts(value)
    if value in (None, ""):
        return []
    return [str(value)]


def _news_verification_hook(value: Any) -> dict[str, Any]:
    payload = dict(value) if isinstance(value, Mapping) else {}
    enabled = bool(payload.get("enabled"))
    return {
        "contract_version": NEWS_VERIFICATION_CONTRACT_VERSION,
        "enabled": enabled,
        "status": str(payload.get("status") or ("provided_not_applied" if enabled else "reserved_not_connected")),
        "provider": payload.get("provider"),
        "checked_at": payload.get("checked_at"),
        "summary": payload.get("summary"),
        "evidence": _dedup_texts(payload.get("evidence") or []),
        "risk_flags": _dedup_texts(payload.get("risk_flags") or []),
        "decision_impact": "none",
        "notes": _dedup_texts(
            payload.get("notes")
            or ["Reserved hook only; not connected to structure decisions in v0."]
        ),
    }


def _key_defense_state(value: Any) -> tuple[float | None, str | None]:
    if isinstance(value, Mapping):
        detected = _safe_bool(value.get("detected"))
        strength = str(value.get("defense_strength") or value.get("strength") or "").strip().lower()
        if detected is False:
            return 8.0, "failed"
        if strength in {"strong", "强"}:
            return 88.0, "strong"
        if strength in {"moderate", "medium", "中"}:
            return 68.0, "moderate"
        if strength in {"weak", "弱"}:
            return 32.0, "weak"
        if detected is True:
            return 55.0, "detected"
        return None, None
    if isinstance(value, bool):
        return (78.0, "detected") if value else (8.0, "failed")
    text = str(value or "").strip().lower()
    if text in {"strong", "defended", "success", "ok"}:
        return 82.0, text
    if text in {"moderate", "medium"}:
        return 65.0, text
    if text in {"failed", "fail", "weak", "lost", "false"}:
        return 12.0, text
    return None, None


def _active_sweep_state(value: Any) -> tuple[float | None, str | None]:
    if isinstance(value, Mapping):
        detected = _safe_bool(value.get("detected"))
        direction = str(value.get("direction") or "").strip().lower()
        if detected is False:
            return 50.0, None
        if direction in {"buy", "up", "主动买"}:
            return 82.0, "buy"
        if direction in {"sell", "down", "主动卖"}:
            return 16.0, "sell"
        if detected is True:
            return 58.0, "unknown"
    text = str(value or "").strip().lower()
    if text in {"buy", "up", "buy_sweep"}:
        return 82.0, "buy"
    if text in {"sell", "down", "sell_sweep"}:
        return 16.0, "sell"
    return None, None


def _session_strength_score(value: Any) -> float | None:
    text = str(value or "").strip().lower()
    mapping = {
        "eod_spike": 86.0,
        "afternoon_strong": 78.0,
        "morning_strong": 72.0,
        "balanced": 55.0,
        "eod_dump": 12.0,
        "weak": 25.0,
    }
    return mapping.get(text)


def _rs_score(relative_strength: Mapping[str, Any]) -> float | None:
    rs_5d = _safe_float(relative_strength.get("rs_5d"))
    rs_20d = _safe_float(relative_strength.get("rs_20d"))
    trend = str(relative_strength.get("rs_trend") or "").strip().lower()
    against_market = _safe_bool(relative_strength.get("against_market"))
    parts: list[tuple[float | None, float]] = []
    if rs_5d is not None:
        parts.append((_clamp((rs_5d - 0.92) / 0.18 * 100.0), 0.34))
    if rs_20d is not None:
        parts.append((_clamp((rs_20d - 0.92) / 0.20 * 100.0), 0.26))
    trend_score = {"improving": 82.0, "stable": 58.0, "declining": 22.0}.get(trend)
    parts.append((trend_score, 0.24))
    if against_market is not None:
        parts.append((82.0 if against_market else 48.0, 0.16))
    return _weighted_average(parts)


def _operator_score(operator_behavior: Mapping[str, Any]) -> float | None:
    behavior = str(operator_behavior.get("behavior_type") or "").strip().upper()
    base = {
        "LIFTING": 86.0,
        "ACCUMULATING": 76.0,
        "WASHING": 68.0,
        "CONTROLLING": 58.0,
        "UNKNOWN": 45.0,
        "DISTRIBUTING": 12.0,
    }.get(behavior)
    if base is None:
        return None
    signals = {item.lower() for item in _as_text_list(operator_behavior.get("active_signals"))}
    if {"washout_reclaim", "sharp_drop_recovery", "main_inflow_trend"} & signals:
        base += 6.0
    if {"volume_price_divergence", "high_turnover_cost_elevation"} & signals and behavior == "DISTRIBUTING":
        base -= 8.0
    return _clamp(base)


def _cost_score(turnover_cost: Mapping[str, Any]) -> float | None:
    direction = str(turnover_cost.get("migration_direction") or "").strip().lower()
    elevation = _safe_float(turnover_cost.get("elevation_rate"))
    hold = _safe_bool(turnover_cost.get("high_turnover_with_hold"))
    direction_score = {"up": 78.0, "flat": 54.0, "down": 22.0}.get(direction)
    elevation_score = None
    if elevation is not None:
        elevation_score = _clamp((elevation + 0.04) / 0.10 * 100.0)
    hold_score = 82.0 if hold is True else 42.0 if hold is False else None
    return _weighted_average(((direction_score, 0.42), (elevation_score, 0.30), (hold_score, 0.28)))


def _volume_score(volume_price: Mapping[str, Any]) -> float | None:
    confirmation = str(volume_price.get("daily_confirmation") or "").strip().lower()
    divergence = str(volume_price.get("divergence_type") or "").strip().lower()
    base = {"confirmed": 78.0, "neutral": 52.0, "divergent": 24.0}.get(confirmation)
    if base is None:
        return None
    if _safe_bool(volume_price.get("stopping_volume")):
        base += 8.0
    if _safe_bool(volume_price.get("low_volume_test")):
        base += 8.0
    if _safe_bool(volume_price.get("climax_volume")):
        base -= 18.0
    if divergence == "price_up_volume_down":
        base -= 12.0
    return _clamp(base)


def _distribution_health(distribution_warning: Mapping[str, Any]) -> float | None:
    risk = str(distribution_warning.get("risk_level") or "").strip().lower()
    base = {"safe": 86.0, "caution": 62.0, "warning": 28.0, "danger": 4.0}.get(risk)
    score = _safe_float(distribution_warning.get("distribution_score"))
    if base is None and score is None:
        return None
    if base is None:
        base = 100.0 - _clamp(float(score or 0.0) * 100.0)
    elif score is not None:
        base = min(base, 100.0 - _clamp(score * 100.0))
    return _clamp(base)


def _orderbook_score(orderbook_behavior: Mapping[str, Any]) -> tuple[float | None, dict[str, Any]]:
    pressure = _safe_float(orderbook_behavior.get("pressure_ratio"))
    pressure_score = None
    if pressure is not None:
        pressure_score = _clamp((pressure - 0.6) / 1.6 * 100.0)
    defense_score, defense_state = _key_defense_state(orderbook_behavior.get("key_level_defense"))
    sweep_score, sweep_direction = _active_sweep_state(orderbook_behavior.get("active_sweep"))
    session_score = _session_strength_score(orderbook_behavior.get("session_phase_strength"))
    score = _weighted_average(
        (
            (pressure_score, 0.28),
            (defense_score, 0.30),
            (sweep_score, 0.22),
            (session_score, 0.20),
        )
    )
    return score, {
        "pressure_score": pressure_score,
        "defense_score": defense_score,
        "defense_state": defense_state,
        "sweep_score": sweep_score,
        "sweep_direction": sweep_direction,
        "session_score": session_score,
    }


def _normalize_input_card(input_card: Mapping[str, Any], *, missing_fields: list[str]) -> dict[str, Any]:
    normalized = {
        "trade_date": str(input_card.get("trade_date") or "").strip() or None,
        "check_time": str(input_card.get("check_time") or "").strip() or None,
        "mainline": str(input_card.get("mainline") or "").strip() or None,
        "symbol": str(input_card.get("symbol") or input_card.get("code") or "").strip().upper() or None,
        "assigned_role": str(input_card.get("assigned_role") or "").strip() or None,
        "decision_4th_layer": str(input_card.get("decision_4th_layer") or input_card.get("fourth_layer_decision") or "").strip() or None,
        "operator_behavior": _as_dict(input_card.get("operator_behavior")),
        "turnover_cost": _as_dict(input_card.get("turnover_cost")),
        "volume_price": _as_dict(input_card.get("volume_price")),
        "distribution_warning": _as_dict(input_card.get("distribution_warning")),
        "relative_strength": _as_dict(input_card.get("relative_strength")),
        "orderbook_behavior": _as_dict(input_card.get("orderbook_behavior")),
        "intraday_reclaim_score": _normalize_score(input_card.get("intraday_reclaim_score")),
        "intraday_pullback_quality": _normalize_score(input_card.get("intraday_pullback_quality")),
        "intraday_breakout_hold": _normalize_score(input_card.get("intraday_breakout_hold")),
        "wyckoff_triggers": _as_text_list(input_card.get("wyckoff_triggers")),
        "pattern_id": str(input_card.get("pattern_id") or "").strip() or None,
        "direction": str(input_card.get("direction") or "").strip().lower() or None,
        "close_strength": _normalize_score(input_card.get("close_strength")),
        "breakout_pct": _safe_float(input_card.get("breakout_pct")),
        "news_verification": _news_verification_hook(input_card.get("news_verification")),
    }
    for field in ("trade_date", "mainline", "symbol", "assigned_role"):
        if normalized.get(field) in (None, "", []):
            missing_fields.append(field)
    for field in ("operator_behavior", "turnover_cost", "volume_price", "relative_strength"):
        if not normalized.get(field):
            missing_fields.append(field)
    return normalized


def _feature_view(normalized: Mapping[str, Any]) -> dict[str, Any]:
    orderbook_score, orderbook_parts = _orderbook_score(normalized.get("orderbook_behavior") or {})
    volume_price = normalized.get("volume_price") or {}
    distribution_warning = normalized.get("distribution_warning") or {}
    relative_strength = normalized.get("relative_strength") or {}
    triggers = {item.lower() for item in normalized.get("wyckoff_triggers") or []}
    pattern_id = str(normalized.get("pattern_id") or "").strip().lower()
    return {
        "operator_score": _operator_score(normalized.get("operator_behavior") or {}),
        "cost_score": _cost_score(normalized.get("turnover_cost") or {}),
        "volume_score": _volume_score(volume_price),
        "distribution_health": _distribution_health(distribution_warning),
        "rs_score": _rs_score(relative_strength),
        "orderbook_score": orderbook_score,
        "orderbook_parts": orderbook_parts,
        "intraday_reclaim_score": normalized.get("intraday_reclaim_score"),
        "intraday_pullback_quality": normalized.get("intraday_pullback_quality"),
        "intraday_breakout_hold": normalized.get("intraday_breakout_hold"),
        "close_strength": normalized.get("close_strength"),
        "breakout_pct": normalized.get("breakout_pct"),
        "stopping_volume": _safe_bool(volume_price.get("stopping_volume")),
        "climax_volume": _safe_bool(volume_price.get("climax_volume")),
        "low_volume_test": _safe_bool(volume_price.get("low_volume_test")),
        "daily_confirmation": str(volume_price.get("daily_confirmation") or "").strip().lower(),
        "divergence_type": str(volume_price.get("divergence_type") or "").strip().lower(),
        "distribution_risk_level": str(distribution_warning.get("risk_level") or "").strip().lower(),
        "distribution_score": _safe_float(distribution_warning.get("distribution_score")),
        "rs_trend": str(relative_strength.get("rs_trend") or "").strip().lower(),
        "against_market": _safe_bool(relative_strength.get("against_market")),
        "trigger_sos": "sos" in triggers or "sos_breakout" in triggers or pattern_id == "sos",
        "trigger_lps": "lps" in triggers or "lps_pullback" in triggers or pattern_id == "lps",
        "trigger_markup": "markup" in triggers or "markup_continuation" in triggers or pattern_id == "markup",
        "trigger_spring": "spring" in triggers or "spring_reclaim" in triggers or pattern_id == "spring",
    }


def _detect_hard_failure(normalized: Mapping[str, Any], view: Mapping[str, Any]) -> tuple[bool, str | None, list[str]]:
    reasons: list[str] = []
    decision_4th = str(normalized.get("decision_4th_layer") or "").strip()
    if decision_4th in {"cancel_attack", "observe_only"}:
        reasons.append(f"fourth_layer_{decision_4th}")
        return True, "no_trade", reasons

    risk_level = str(view.get("distribution_risk_level") or "")
    distribution_score = _safe_float(view.get("distribution_score"))
    if risk_level == "danger" or (distribution_score is not None and distribution_score >= 0.75):
        reasons.append("distribution_warning_too_high")
        return True, "distribution_risk", reasons

    breakout_pct = _safe_float(view.get("breakout_pct"))
    breakout_hold = _safe_float(view.get("intraday_breakout_hold"))
    defense_state = ((view.get("orderbook_parts") or {}).get("defense_state"))
    sweep_direction = ((view.get("orderbook_parts") or {}).get("sweep_direction"))
    if (
        view.get("daily_confirmation") == "divergent"
        and view.get("divergence_type") == "price_up_volume_down"
        and breakout_pct is not None
        and breakout_pct >= 2.0
        and (breakout_hold is None or breakout_hold < 48.0)
    ):
        reasons.append("price_up_volume_down_false_breakout")
        return True, "false_breakout", reasons
    if defense_state in {"failed", "weak"} and breakout_hold is not None and breakout_hold < 42.0:
        reasons.append("key_level_defense_failed")
        return True, "false_breakout", reasons
    if sweep_direction == "sell" and breakout_hold is not None and breakout_hold < 50.0:
        reasons.append("sell_sweep_breakout_failed")
        return True, "false_breakout", reasons
    if risk_level == "warning" and view.get("climax_volume") and (view.get("close_strength") or 50.0) < 45.0:
        reasons.append("distribution_warning_with_climax_volume")
        return True, "distribution_risk", reasons
    return False, None, []


def _role_score(role: str | None) -> float:
    return {
        "leader": 92.0,
        "co_leader": 82.0,
        "core_midcap": 76.0,
        "best_follower": 64.0,
        "old_leader_return": 62.0,
        "follower": 38.0,
        "noise": 12.0,
    }.get(str(role or ""), 45.0)


def _breakout_score(value: float | None) -> float | None:
    if value is None:
        return None
    return _clamp((value + 1.0) / 8.0 * 100.0)


def _structure_scores(normalized: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, float]:
    role_strength = _role_score(str(normalized.get("assigned_role") or ""))
    trigger_bonus = 12.0

    sos = _weighted_average(
        (
            (view.get("volume_score"), 0.20),
            (view.get("rs_score"), 0.18),
            (_breakout_score(view.get("breakout_pct")), 0.16),
            (view.get("intraday_breakout_hold"), 0.18),
            (view.get("orderbook_score"), 0.14),
            (view.get("close_strength"), 0.09),
            (role_strength, 0.05),
        )
    ) or 0.0
    if view.get("trigger_sos"):
        sos += trigger_bonus

    lps = _weighted_average(
        (
            (85.0 if view.get("low_volume_test") else 45.0, 0.16),
            (view.get("intraday_pullback_quality"), 0.22),
            ((view.get("orderbook_parts") or {}).get("defense_score"), 0.18),
            (view.get("cost_score"), 0.16),
            (view.get("rs_score"), 0.14),
            (role_strength, 0.08),
            (view.get("close_strength"), 0.06),
        )
    ) or 0.0
    if view.get("trigger_lps"):
        lps += trigger_bonus

    markup = _weighted_average(
        (
            (role_strength, 0.17),
            (view.get("close_strength"), 0.17),
            (view.get("rs_score"), 0.18),
            (view.get("volume_score"), 0.14),
            (view.get("intraday_breakout_hold"), 0.15),
            (view.get("orderbook_score"), 0.12),
            (view.get("cost_score"), 0.07),
        )
    ) or 0.0
    if view.get("trigger_markup"):
        markup += trigger_bonus

    spring = _weighted_average(
        (
            (85.0 if view.get("stopping_volume") else 42.0, 0.18),
            (85.0 if view.get("low_volume_test") else 42.0, 0.14),
            (view.get("intraday_reclaim_score"), 0.23),
            (view.get("operator_score"), 0.16),
            (view.get("rs_score"), 0.12),
            (view.get("orderbook_score"), 0.10),
            (role_strength, 0.07),
        )
    ) or 0.0
    if view.get("trigger_spring"):
        spring += trigger_bonus

    false_breakout = _weighted_average(
        (
            (82.0 if view.get("daily_confirmation") == "divergent" else 28.0, 0.22),
            (100.0 - (view.get("intraday_breakout_hold") or 55.0), 0.22),
            (100.0 - ((view.get("orderbook_parts") or {}).get("defense_score") or 55.0), 0.18),
            (84.0 if (view.get("orderbook_parts") or {}).get("sweep_direction") == "sell" else 28.0, 0.18),
            (82.0 if view.get("climax_volume") else 35.0, 0.12),
            (100.0 - (view.get("close_strength") or 55.0), 0.08),
        )
    ) or 0.0

    distribution_health = view.get("distribution_health")
    distribution_risk = 100.0 - float(distribution_health if distribution_health is not None else 70.0)
    positive_peak = max(sos, lps, markup, spring)
    no_trade = _clamp(92.0 - positive_peak * 0.55)
    if normalized.get("assigned_role") in {"follower", "noise"}:
        no_trade += 18.0

    return {
        "sos_breakout": round(_clamp(sos), 2),
        "lps_pullback": round(_clamp(lps), 2),
        "markup_continuation": round(_clamp(markup), 2),
        "spring_reclaim": round(_clamp(spring), 2),
        "false_breakout": round(_clamp(false_breakout), 2),
        "distribution_risk": round(_clamp(distribution_risk), 2),
        "no_trade": round(_clamp(no_trade), 2),
    }


def _select_structure(scores: Mapping[str, float], normalized: Mapping[str, Any]) -> tuple[str, list[tuple[str, float]]]:
    ranked = sorted(scores.items(), key=lambda item: (item[1], -STRUCTURE_LABELS.index(item[0])), reverse=True)
    role = str(normalized.get("assigned_role") or "")
    if role == "noise":
        return "no_trade", ranked
    if role == "follower" and max(scores.get(label, 0.0) for label in TRADEABLE_STRUCTURES) < 76.0:
        return "no_trade", ranked
    if scores.get("distribution_risk", 0.0) >= 68.0:
        return "distribution_risk", ranked
    if scores.get("false_breakout", 0.0) >= 72.0:
        return "false_breakout", ranked
    top_label, top_score = ranked[0]
    if top_label in TRADEABLE_STRUCTURES and top_score >= 58.0:
        return top_label, ranked
    return "no_trade", ranked


def _execution_mode(label: str, normalized: Mapping[str, Any], view: Mapping[str, Any]) -> str:
    if label not in TRADEABLE_STRUCTURES:
        return "observe_only"
    breakout_pct = _safe_float(view.get("breakout_pct"))
    role = str(normalized.get("assigned_role") or "")
    if label in {"lps_pullback", "spring_reclaim"}:
        return "pullback_buy"
    if breakout_pct is not None and breakout_pct >= 8.5 and role in {"leader", "co_leader"}:
        return "board_buy"
    return "breakout_buy"


def _invalidation(label: str) -> list[str]:
    mapping = {
        "sos_breakout": ["突破位跌回且无法快速收回", "intraday_breakout_hold 低于 45", "盘口出现主动卖扫并跌破关键位"],
        "lps_pullback": ["回踩低点被放量跌破", "关键承接位防守失败", "缩量测试变成放量下跌"],
        "markup_continuation": ["5日成本区失守", "主升放量滞涨并出现卖扫", "相对强弱转为 declining"],
        "spring_reclaim": ["收回位再次跌破", "reclaim_score 跌破 50", "分发风险升至 warning 以上"],
        "false_breakout": ["假突破未被修复前不交易"],
        "distribution_risk": ["分发风险降回 safe/caution 前不交易"],
        "no_trade": ["结构证据未重新转强前不交易"],
    }
    return list(mapping[label])


def _evidence(label: str, normalized: Mapping[str, Any], view: Mapping[str, Any], scores: Mapping[str, float]) -> list[str]:
    evidence: list[str] = []
    if normalized.get("assigned_role"):
        evidence.append(f"assigned_role={normalized.get('assigned_role')}")
    if view.get("volume_score") is not None and float(view["volume_score"]) >= 70.0:
        evidence.append(f"volume_price_score={round(float(view['volume_score']), 1)}")
    if view.get("rs_score") is not None and float(view["rs_score"]) >= 70.0:
        evidence.append(f"relative_strength_score={round(float(view['rs_score']), 1)}")
    if view.get("orderbook_score") is not None and float(view["orderbook_score"]) >= 70.0:
        evidence.append(f"orderbook_score={round(float(view['orderbook_score']), 1)}")
    if label == "lps_pullback" and view.get("low_volume_test"):
        evidence.append("low_volume_test=true")
    if label == "spring_reclaim" and view.get("stopping_volume"):
        evidence.append("stopping_volume=true")
    if label == "sos_breakout" and view.get("intraday_breakout_hold") is not None:
        evidence.append(f"intraday_breakout_hold={round(float(view['intraday_breakout_hold']), 1)}")
    if label == "false_breakout":
        evidence.append(f"false_breakout_score={round(float(scores.get('false_breakout') or 0.0), 1)}")
    if label == "distribution_risk":
        evidence.append(f"distribution_score={view.get('distribution_score')}")
    if not evidence:
        evidence.append(f"structure_score={round(float(scores.get(label) or 0.0), 1)}")
    return evidence[:5]


def _confidence(
    label: str,
    scores: Mapping[str, float],
    ranked: Sequence[tuple[str, float]],
    *,
    missing_fields: Sequence[str],
    hard_failure: bool,
) -> str:
    top_score = float(scores.get(label) or 0.0)
    margin = 100.0
    if len(ranked) >= 2:
        margin = abs(float(ranked[0][1]) - float(ranked[1][1]))
    if hard_failure:
        return "high"
    if len(missing_fields) >= 6 or top_score < 48.0:
        return "low"
    if margin <= 12.0 or len(missing_fields) >= 3 or 54.0 <= top_score <= 72.0:
        return "medium"
    return "high"


def _build_ai_referee(
    normalized: Mapping[str, Any],
    view: Mapping[str, Any],
    label: str,
    execution_mode: str,
    scores: Mapping[str, float],
    ranked: Sequence[tuple[str, float]],
    confidence: str,
    *,
    hard_failure: bool,
) -> dict[str, Any]:
    candidate_labels = [role for role, _score in ranked[:3]]
    required = False
    reason = None
    if not hard_failure:
        daily = _weighted_average(
            (
                (view.get("operator_score"), 0.18),
                (view.get("cost_score"), 0.20),
                (view.get("volume_score"), 0.24),
                (view.get("distribution_health"), 0.16),
                (view.get("rs_score"), 0.22),
            )
        )
        intraday = _weighted_average(
            (
                (view.get("orderbook_score"), 0.34),
                (view.get("intraday_reclaim_score"), 0.20),
                (view.get("intraday_pullback_quality"), 0.20),
                (view.get("intraday_breakout_hold"), 0.26),
            )
        )
        margin = abs(float(ranked[0][1]) - float(ranked[1][1])) if len(ranked) >= 2 else 100.0
        if margin <= 10.0:
            required = True
            reason = "low_structure_margin"
        elif daily is not None and intraday is not None and daily >= 70.0 and intraday < 56.0:
            required = True
            reason = "good_daily_weak_intraday"
        elif daily is not None and intraday is not None and intraday >= 72.0 and daily < 56.0:
            required = True
            reason = "good_orderbook_weak_daily"
        elif confidence != "high" and label in TRADEABLE_STRUCTURES:
            required = True
            reason = "tradeable_structure_medium_confidence"
        elif {"lps_pullback", "no_trade"} <= set(candidate_labels):
            required = True
            reason = "lps_pullback_vs_weak_rebound"
        elif {"sos_breakout", "false_breakout"} <= set(candidate_labels):
            required = True
            reason = "sos_breakout_vs_false_breakout"

    return {
        "required": required,
        "reason": reason,
        "candidate_structure_labels": candidate_labels,
        "candidate_execution_modes": [execution_mode, "observe_only"] if execution_mode != "observe_only" else ["observe_only"],
        "recommended_ai_profile": AI_REFEREE_POLICY["recommended_ai_profile"],
        "prompt_payload": {
            "symbol": normalized.get("symbol"),
            "assigned_role": normalized.get("assigned_role"),
            "structure_label_by_rules": label,
            "execution_mode_by_rules": execution_mode,
            "structure_scores": dict(scores),
            "features": {
                "daily_confirmation": view.get("daily_confirmation"),
                "divergence_type": view.get("divergence_type"),
                "distribution_risk_level": view.get("distribution_risk_level"),
                "rs_score": view.get("rs_score"),
                "orderbook_score": view.get("orderbook_score"),
                "intraday_reclaim_score": view.get("intraday_reclaim_score"),
                "intraday_pullback_quality": view.get("intraday_pullback_quality"),
                "intraday_breakout_hold": view.get("intraday_breakout_hold"),
                "breakout_pct": view.get("breakout_pct"),
                "close_strength": view.get("close_strength"),
            },
        },
    }


def generate_structure_entry_report(
    input_card: Mapping[str, Any],
    *,
    check_time: str | None = None,
) -> dict[str, Any]:
    missing_fields: list[str] = []
    normalized = _normalize_input_card(input_card, missing_fields=missing_fields)
    view = _feature_view(normalized)
    scores = _structure_scores(normalized, view)
    hard_failure, hard_failure_label, hard_failure_reasons = _detect_hard_failure(normalized, view)
    if hard_failure and hard_failure_label:
        label = hard_failure_label
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    else:
        label, ranked = _select_structure(scores, normalized)
    execution = _execution_mode(label, normalized, view)
    confidence = _confidence(
        label,
        scores,
        ranked,
        missing_fields=missing_fields,
        hard_failure=hard_failure,
    )
    risk_flags: list[str] = []
    if str(normalized.get("assigned_role") or "") in {"follower", "noise"}:
        risk_flags.append("role_not_preferred_for_entry")
    if normalized.get("decision_4th_layer") == "downgrade_to_light":
        risk_flags.append("fourth_layer_downgrade")
    risk_flags.extend(hard_failure_reasons)
    if label in {"false_breakout", "distribution_risk", "no_trade"}:
        risk_flags.append(label)
    if missing_fields:
        risk_flags.append("missing_structure_features")

    ai_referee = _build_ai_referee(
        normalized,
        view,
        label,
        execution,
        scores,
        ranked,
        confidence,
        hard_failure=hard_failure,
    )
    if ai_referee["required"]:
        risk_flags.append("ai_referee_recommended")
    news_verification = normalized.get("news_verification") or _news_verification_hook(None)

    return {
        "trade_date": normalized.get("trade_date"),
        "check_time": check_time or normalized.get("check_time") or _iso_now(),
        "symbol": normalized.get("symbol"),
        "mainline": normalized.get("mainline"),
        "assigned_role": normalized.get("assigned_role"),
        "decision_4th_layer": normalized.get("decision_4th_layer"),
        "structure_label": label,
        "structure_label_text": STRUCTURE_LABEL_TEXT[label],
        "execution_mode": execution,
        "execution_mode_text": EXECUTION_MODE_TEXT[execution],
        "confidence": confidence,
        "confidence_label": CONFIDENCE_LABELS[confidence],
        "evidence": _evidence(label, normalized, view, scores),
        "invalidation": _invalidation(label),
        "risk_flags": _dedup_texts(risk_flags),
        "news_verification": news_verification,
        "hard_failure": hard_failure,
        "hard_failure_reasons": _dedup_texts(hard_failure_reasons),
        "structure_scores": scores,
        "component_scores": {
            key: view.get(key)
            for key in (
                "operator_score",
                "cost_score",
                "volume_score",
                "distribution_health",
                "rs_score",
                "orderbook_score",
                "intraday_reclaim_score",
                "intraday_pullback_quality",
                "intraday_breakout_hold",
            )
        },
        "ai_referee": ai_referee,
        "input_card": normalized,
        "data_quality": {
            "missing_fields": _dedup_texts(missing_fields),
            "assumptions": _dedup_texts((input_card.get("data_quality") or {}).get("assumptions") if isinstance(input_card.get("data_quality"), Mapping) else []),
        },
    }


def generate_structure_entry_batch(
    input_cards: Sequence[Mapping[str, Any]],
    *,
    trade_date: str | None = None,
) -> dict[str, Any]:
    entries = [generate_structure_entry_report(card) for card in input_cards]
    summary = {label: [] for label in STRUCTURE_LABELS}
    execution_summary = {mode: [] for mode in EXECUTION_MODES}
    ai_referee_queue: list[dict[str, Any]] = []
    missing_fields: list[str] = []
    assumptions: list[str] = []
    for entry in entries:
        symbol = str(entry.get("symbol") or "")
        label = str(entry.get("structure_label") or "")
        mode = str(entry.get("execution_mode") or "")
        if label in summary and symbol:
            summary[label].append(symbol)
        if mode in execution_summary and symbol:
            execution_summary[mode].append(symbol)
        ai_referee = entry.get("ai_referee") or {}
        if ai_referee.get("required"):
            ai_referee_queue.append(
                {
                    "symbol": symbol,
                    "reason": ai_referee.get("reason"),
                    "candidate_structure_labels": ai_referee.get("candidate_structure_labels"),
                    "candidate_execution_modes": ai_referee.get("candidate_execution_modes"),
                    "prompt_payload": ai_referee.get("prompt_payload"),
                }
            )
        dq = entry.get("data_quality") or {}
        missing_fields.extend(str(item) for item in dq.get("missing_fields") or [])
        assumptions.extend(str(item) for item in dq.get("assumptions") or [])

    resolved_trade_date = trade_date or (entries[0].get("trade_date") if entries else None)
    return {
        "trade_date": resolved_trade_date,
        "check_time": _iso_now(),
        "entries": entries,
        "entry_summary": summary,
        "execution_summary": execution_summary,
        "ai_referee_policy": AI_REFEREE_POLICY,
        "ai_referee_queue": ai_referee_queue,
        "data_quality": {
            "missing_fields": _dedup_texts(missing_fields),
            "assumptions": _dedup_texts(assumptions),
        },
    }


__all__ = [
    "AI_REFEREE_POLICY",
    "CONFIDENCE_LABELS",
    "EXECUTION_MODES",
    "NEWS_VERIFICATION_CONTRACT_VERSION",
    "STRUCTURE_LABELS",
    "generate_structure_entry_batch",
    "generate_structure_entry_report",
]
