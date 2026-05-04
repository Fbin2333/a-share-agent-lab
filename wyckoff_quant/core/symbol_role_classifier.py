"""
第五层个股角色识别引擎。

职责：
- 消费第三层主线与第四层确认后的候选股结构化小卡片
- 先用稳定规则完成角色初判
- 只把边界样本放入小 AI 裁判队列
"""

from __future__ import annotations

from datetime import datetime
from math import log10
from typing import Any, Mapping, Sequence

ROLE_ORDER = (
    "leader",
    "co_leader",
    "core_midcap",
    "best_follower",
    "old_leader_return",
    "follower",
    "noise",
)

ROLE_LABELS = {
    "leader": "龙头",
    "co_leader": "准龙头",
    "core_midcap": "最强中军",
    "best_follower": "最强补涨",
    "old_leader_return": "老龙回流",
    "follower": "跟风",
    "noise": "杂毛",
}

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}

BOUNDARY_ROLE_PAIRS = {
    frozenset(("co_leader", "best_follower")),
    frozenset(("core_midcap", "follower")),
    frozenset(("old_leader_return", "follower")),
    frozenset(("old_leader_return", "best_follower")),
}

AI_REFEREE_POLICY = {
    "mode": "rules_first_boundary_only",
    "rules_weight": 0.7,
    "ai_weight": 0.3,
    "recommended_ai_profile": "small_structured_json_judge",
    "requirements": [
        "只吃单股结构化小卡片和候选角色",
        "低温度输出固定 JSON",
        "只裁判边界角色，不重做全市场发现",
    ],
    "boundary_cases": [
        "co_leader_vs_best_follower",
        "core_midcap_vs_follower",
        "old_leader_return_vs_strong_rebound",
    ],
}

FEATURE_FIELDS = (
    "board_height",
    "is_limit_up",
    "recent_consecutive_boards",
    "period_return",
    "relative_strength_within_line",
    "leader_score",
    "leader_rank_within_line",
    "cumulative_turnover",
    "turnover_rate",
    "main_inflow",
    "volume_ratio",
    "orderbook_support_score",
    "line_following_strength",
    "line_drive_strength",
    "cross_time_alive_score",
    "is_first_mover_today",
    "is_continuation_from_yesterday",
    "historical_leader_flag",
    "historical_mainline_tags",
    "historical_recognition_score",
    "return_from_old_leader_flag",
)


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        if value in ("", None):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_bool(value: Any) -> bool | None:
    if value in ("", None):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "是"}:
            return True
        if normalized in {"0", "false", "no", "n", "否"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return bool(value)


def _clamp(value: float, minimum: float = 0.0, maximum: float = 100.0) -> float:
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


def _rank_score(value: Any) -> float | None:
    rank = _safe_int(value)
    if rank is None or rank <= 0:
        return None
    if rank == 1:
        return 100.0
    if rank == 2:
        return 86.0
    if rank == 3:
        return 74.0
    if rank <= 5:
        return 58.0
    if rank <= 8:
        return 42.0
    return 28.0


def _board_score(card: Mapping[str, Any]) -> float:
    board_height = _safe_int(card.get("board_height")) or 0
    consecutive = _safe_int(card.get("recent_consecutive_boards")) or 0
    limit_up = _safe_bool(card.get("is_limit_up"))
    base = {
        0: 18.0,
        1: 46.0,
        2: 62.0,
        3: 76.0,
        4: 88.0,
    }.get(min(board_height, 4), 18.0)
    if limit_up is True:
        base += 8.0
    if consecutive >= 2:
        base += min(10.0, consecutive * 2.5)
    return _clamp(base)


def _return_score(value: Any) -> float | None:
    raw = _safe_float(value)
    if raw is None:
        return None
    pct = raw * 100.0 if -1.0 <= raw <= 1.0 else raw
    return _clamp((pct + 5.0) / 15.0 * 100.0)


def _money_score(value: Any) -> float | None:
    raw = _safe_float(value)
    if raw is None:
        return None
    if 0.0 <= raw <= 100.0:
        return _clamp(raw)
    absolute = abs(raw)
    if absolute <= 0.0:
        return 0.0
    return _clamp(20.0 + log10(absolute + 1.0) * 10.0)


def _volume_ratio_score(value: Any) -> float | None:
    raw = _safe_float(value)
    if raw is None:
        return None
    if 0.0 <= raw <= 1.0:
        return _clamp(raw * 100.0)
    if raw <= 10.0:
        return _clamp((raw - 0.8) / 2.4 * 100.0)
    return _clamp(raw)


def _weighted_average(parts: Sequence[tuple[float | None, float]]) -> float | None:
    available = [(float(score), weight) for score, weight in parts if score is not None]
    if not available:
        return None
    total_weight = sum(weight for _, weight in available)
    return round(sum(score * weight for score, weight in available) / max(total_weight, 0.0001), 2)


def _line_key(value: Any) -> str:
    return str(value or "").strip().lower()


def _is_mainline_member(membership: Any, mainline: str | None) -> bool:
    key = _line_key(membership)
    mainline_key = _line_key(mainline)
    return bool(key and (key in {"mainline", "primary", "主线"} or key == mainline_key))


def _is_runner_up_member(membership: Any, runner_up: str | None) -> bool:
    key = _line_key(membership)
    runner_key = _line_key(runner_up)
    return bool(key and (key in {"runner_up", "secondary", "次主线"} or key == runner_key))


def _extract_feature_cards(input_card: Mapping[str, Any], candidate_symbols: Sequence[str]) -> dict[str, dict[str, Any]]:
    feature_cards: dict[str, dict[str, Any]] = {symbol: {} for symbol in candidate_symbols}

    candidates = input_card.get("candidates")
    if isinstance(candidates, Sequence) and not isinstance(candidates, (str, bytes)):
        for item in candidates:
            if not isinstance(item, Mapping):
                continue
            symbol = str(item.get("symbol") or item.get("code") or "").strip().upper()
            if not symbol:
                continue
            feature_cards.setdefault(symbol, {}).update(dict(item))

    candidate_features = input_card.get("candidate_features")
    if isinstance(candidate_features, Mapping):
        for raw_symbol, raw_features in candidate_features.items():
            symbol = str(raw_symbol or "").strip().upper()
            if not symbol or not isinstance(raw_features, Mapping):
                continue
            feature_cards.setdefault(symbol, {}).update(dict(raw_features))

    for field in FEATURE_FIELDS:
        raw = input_card.get(field)
        if not isinstance(raw, Mapping):
            continue
        for raw_symbol, value in raw.items():
            symbol = str(raw_symbol or "").strip().upper()
            if not symbol:
                continue
            feature_cards.setdefault(symbol, {})[field] = value

    return feature_cards


def _normalize_input_card(input_card: Mapping[str, Any], *, missing_fields: list[str]) -> dict[str, Any]:
    trade_date = str(input_card.get("trade_date") or "").strip()
    mainline = str(input_card.get("mainline") or "").strip()
    runner_up = str(input_card.get("runner_up") or "").strip()

    candidate_symbols = _dedup_symbols(input_card.get("candidate_symbols"))
    if not candidate_symbols and isinstance(input_card.get("candidate_features"), Mapping):
        candidate_symbols = _dedup_symbols(list((input_card.get("candidate_features") or {}).keys()))
    if not candidate_symbols and isinstance(input_card.get("candidates"), Sequence):
        candidate_symbols = _dedup_symbols(
            [
                item.get("symbol") or item.get("code")
                for item in input_card.get("candidates") or []
                if isinstance(item, Mapping)
            ]
        )

    if not trade_date:
        missing_fields.append("trade_date")
    if not mainline:
        missing_fields.append("mainline")
    if not candidate_symbols:
        missing_fields.append("candidate_symbols")

    feature_cards = _extract_feature_cards(input_card, candidate_symbols)
    membership_map: dict[str, Any] = {}
    raw_membership = input_card.get("candidate_line_membership")
    if isinstance(raw_membership, Mapping):
        membership_map = {
            str(symbol or "").strip().upper(): membership
            for symbol, membership in raw_membership.items()
            if str(symbol or "").strip()
        }
    elif raw_membership not in (None, ""):
        membership_map = {symbol: raw_membership for symbol in candidate_symbols}

    candidates: list[dict[str, Any]] = []
    for symbol in candidate_symbols:
        raw = dict(feature_cards.get(symbol) or {})
        membership = (
            raw.get("candidate_line_membership")
            or raw.get("line_membership")
            or membership_map.get(symbol)
            or mainline
        )
        raw["symbol"] = symbol
        raw["candidate_line_membership"] = membership
        candidates.append(raw)

    return {
        "trade_date": trade_date or None,
        "check_time": str(input_card.get("check_time") or "").strip() or None,
        "mainline": mainline or None,
        "runner_up": runner_up or None,
        "candidate_symbols": candidate_symbols,
        "candidates": candidates,
        "mapping_status": str(input_card.get("mapping_status") or "").strip() or None,
        "fourth_layer_decision": str(input_card.get("fourth_layer_decision") or "").strip() or None,
        "data_quality": dict(input_card.get("data_quality") or {}),
    }


def _feature_view(card: Mapping[str, Any]) -> dict[str, Any]:
    turnover_score = _money_score(card.get("cumulative_turnover"))
    main_inflow_score = _money_score(card.get("main_inflow"))
    turnover_rate_score = _normalize_score(card.get("turnover_rate"))
    volume_score = _volume_ratio_score(card.get("volume_ratio"))
    capacity_score = _weighted_average(
        (
            (turnover_score, 0.35),
            (main_inflow_score, 0.28),
            (turnover_rate_score, 0.22),
            (volume_score, 0.15),
        )
    )

    historical_tags = card.get("historical_mainline_tags")
    if isinstance(historical_tags, Sequence) and not isinstance(historical_tags, (str, bytes)):
        normalized_tags = _dedup_texts(historical_tags)
    elif historical_tags in (None, ""):
        normalized_tags = []
    else:
        normalized_tags = [str(historical_tags)]

    return {
        "leader_score": _normalize_score(card.get("leader_score")),
        "leader_rank_score": _rank_score(card.get("leader_rank_within_line")),
        "leader_rank_within_line": _safe_int(card.get("leader_rank_within_line")),
        "relative_strength": _normalize_score(card.get("relative_strength_within_line")),
        "board_position": _board_score(card),
        "period_return": _return_score(card.get("period_return")),
        "capacity_score": capacity_score,
        "turnover_score": turnover_score,
        "main_inflow_score": main_inflow_score,
        "turnover_rate_score": turnover_rate_score,
        "volume_ratio_score": volume_score,
        "orderbook_support": _normalize_score(card.get("orderbook_support_score")),
        "line_following": _normalize_score(card.get("line_following_strength")),
        "line_drive": _normalize_score(card.get("line_drive_strength")),
        "cross_time_alive": _normalize_score(card.get("cross_time_alive_score")),
        "first_mover": 100.0 if _safe_bool(card.get("is_first_mover_today")) else 0.0,
        "continuation": 100.0 if _safe_bool(card.get("is_continuation_from_yesterday")) else 0.0,
        "historical_leader": 100.0 if _safe_bool(card.get("historical_leader_flag")) else 0.0,
        "historical_recognition": _normalize_score(card.get("historical_recognition_score")),
        "old_leader_return_flag": 100.0 if _safe_bool(card.get("return_from_old_leader_flag")) else 0.0,
        "historical_mainline_tags": normalized_tags,
    }


def _missing_feature_fields(card: Mapping[str, Any]) -> list[str]:
    required_for_stable_role = (
        "relative_strength_within_line",
        "leader_score",
        "leader_rank_within_line",
        "cumulative_turnover",
        "main_inflow",
        "line_following_strength",
        "line_drive_strength",
    )
    return [field for field in required_for_stable_role if card.get(field) in (None, "")]


def _role_scores(view: Mapping[str, Any], *, mainline_member: bool, runner_up_member: bool) -> dict[str, float]:
    leader_score = _weighted_average(
        (
            (view.get("leader_score"), 0.26),
            (view.get("leader_rank_score"), 0.21),
            (view.get("relative_strength"), 0.18),
            (view.get("line_drive"), 0.16),
            (view.get("board_position"), 0.10),
            (view.get("first_mover"), 0.06),
            (view.get("continuation"), 0.03),
        )
    ) or 0.0

    co_leader_score = _weighted_average(
        (
            (view.get("leader_score"), 0.22),
            (view.get("leader_rank_score"), 0.17),
            (view.get("relative_strength"), 0.17),
            (view.get("line_drive"), 0.15),
            (view.get("line_following"), 0.12),
            (view.get("board_position"), 0.09),
            (view.get("continuation"), 0.08),
        )
    ) or 0.0

    if view.get("leader_rank_within_line") == 1:
        co_leader_score -= 9.0

    core_midcap_score = _weighted_average(
        (
            (view.get("capacity_score"), 0.31),
            (view.get("main_inflow_score"), 0.18),
            (view.get("orderbook_support"), 0.17),
            (view.get("cross_time_alive"), 0.15),
            (view.get("relative_strength"), 0.11),
            (view.get("line_following"), 0.08),
        )
    ) or 0.0

    if (view.get("board_position") or 0.0) >= 88.0 and (view.get("leader_rank_within_line") or 99) <= 2:
        core_midcap_score -= 5.0

    board_lag = 100.0 - abs((view.get("board_position") or 45.0) - 62.0)
    if view.get("leader_rank_within_line") == 1:
        board_lag -= 18.0

    best_follower_score = _weighted_average(
        (
            (view.get("period_return"), 0.20),
            (view.get("relative_strength"), 0.18),
            (view.get("line_following"), 0.17),
            (_clamp(board_lag), 0.15),
            (view.get("leader_score"), 0.12),
            (view.get("orderbook_support"), 0.10),
            (view.get("continuation"), 0.08),
        )
    ) or 0.0

    historical_signal = max(
        float(view.get("historical_leader") or 0.0),
        float(view.get("old_leader_return_flag") or 0.0),
        float(view.get("historical_recognition") or 0.0),
    )
    old_leader_return_score = _weighted_average(
        (
            (view.get("historical_recognition"), 0.30),
            (view.get("old_leader_return_flag"), 0.25),
            (view.get("historical_leader"), 0.18),
            (view.get("relative_strength"), 0.12),
            (view.get("cross_time_alive"), 0.10),
            (view.get("line_following"), 0.05),
        )
    ) or 0.0
    if historical_signal < 55.0:
        old_leader_return_score = min(old_leader_return_score, 48.0)

    follower_score = _weighted_average(
        (
            (view.get("relative_strength"), 0.28),
            (view.get("line_following"), 0.27),
            (view.get("cross_time_alive"), 0.18),
            (view.get("orderbook_support"), 0.12),
            (view.get("leader_score"), 0.10),
            (view.get("continuation"), 0.05),
        )
    ) or 35.0

    max_signal = max(
        leader_score,
        co_leader_score,
        core_midcap_score,
        best_follower_score,
        old_leader_return_score,
        follower_score,
    )
    noise_score = 90.0 - max_signal * 0.45
    if not mainline_member:
        noise_score += 26.0
    if runner_up_member:
        noise_score += 10.0

    if not mainline_member:
        leader_score *= 0.35
        co_leader_score *= 0.42
        core_midcap_score *= 0.52
        best_follower_score *= 0.55
        follower_score *= 0.60
        if historical_signal >= 70.0:
            old_leader_return_score *= 0.92
        else:
            old_leader_return_score *= 0.45

    return {
        "leader": round(_clamp(leader_score), 2),
        "co_leader": round(_clamp(co_leader_score), 2),
        "core_midcap": round(_clamp(core_midcap_score), 2),
        "best_follower": round(_clamp(best_follower_score), 2),
        "old_leader_return": round(_clamp(old_leader_return_score), 2),
        "follower": round(_clamp(follower_score), 2),
        "noise": round(_clamp(noise_score), 2),
    }


def _select_role(scores: Mapping[str, float], view: Mapping[str, Any], *, mainline_member: bool) -> tuple[str, list[tuple[str, float]]]:
    ranked = sorted(scores.items(), key=lambda item: (item[1], -ROLE_ORDER.index(item[0])), reverse=True)
    if not mainline_member and scores.get("old_leader_return", 0.0) < 70.0:
        return "noise", ranked

    old_score = scores.get("old_leader_return", 0.0)
    if old_score >= 74.0 and ranked[0][0] not in {"leader", "co_leader"}:
        return "old_leader_return", ranked

    top_role, top_score = ranked[0]
    if top_role == "leader":
        if (
            top_score >= 72.0
            and view.get("leader_rank_within_line") == 1
            and (view.get("line_drive") or 0.0) >= 58.0
        ):
            return "leader", ranked
        if top_score >= 67.0 and view.get("leader_rank_within_line") in {1, 2}:
            return "co_leader", ranked
        return "follower", ranked

    if top_role == "co_leader" and top_score < 64.0:
        return "best_follower" if scores.get("best_follower", 0.0) >= 58.0 else "follower", ranked
    if top_role == "core_midcap" and top_score < 62.0:
        return "follower", ranked
    if top_role == "best_follower" and top_score < 58.0:
        return "follower", ranked
    if top_role == "old_leader_return" and top_score < 68.0:
        return "follower", ranked
    if top_role == "noise" and mainline_member and scores.get("follower", 0.0) >= 42.0:
        return "follower", ranked
    return top_role, ranked


def _build_evidence(
    card: Mapping[str, Any],
    view: Mapping[str, Any],
    role: str,
    scores: Mapping[str, float],
) -> list[str]:
    evidence: list[str] = []
    rank = view.get("leader_rank_within_line")
    if rank is not None and rank <= 3:
        evidence.append(f"leader_rank_within_line={rank}")
    if (view.get("leader_score") or 0.0) >= 70.0:
        evidence.append(f"leader_score={round(float(view['leader_score']), 1)}")
    if (view.get("relative_strength") or 0.0) >= 70.0:
        evidence.append(f"relative_strength_within_line={round(float(view['relative_strength']), 1)}")
    if role == "core_midcap" and (view.get("capacity_score") or 0.0) >= 70.0:
        evidence.append(f"capacity_score={round(float(view['capacity_score']), 1)}")
    if role == "best_follower" and (view.get("period_return") or 0.0) >= 70.0:
        evidence.append("身位落后但弹性强")
    if role == "old_leader_return":
        if _safe_bool(card.get("historical_leader_flag")):
            evidence.append("historical_leader_flag=true")
        if _safe_bool(card.get("return_from_old_leader_flag")):
            evidence.append("return_from_old_leader_flag=true")
        if (view.get("historical_recognition") or 0.0) >= 70.0:
            evidence.append(f"historical_recognition_score={round(float(view['historical_recognition']), 1)}")
    if (view.get("line_drive") or 0.0) >= 70.0:
        evidence.append(f"line_drive_strength={round(float(view['line_drive']), 1)}")
    if (view.get("line_following") or 0.0) >= 70.0 and len(evidence) < 4:
        evidence.append(f"line_following_strength={round(float(view['line_following']), 1)}")
    if not evidence:
        evidence.append(f"rule_score={round(float(scores.get(role, 0.0)), 1)}")
    return evidence[:4]


def _build_ai_referee(
    symbol: str,
    card: Mapping[str, Any],
    view: Mapping[str, Any],
    assigned_role: str,
    ranked_roles: Sequence[tuple[str, float]],
    missing_fields: Sequence[str],
) -> dict[str, Any]:
    top_two = list(ranked_roles[:2])
    candidate_roles = [role for role, _ in top_two]
    margin = round(abs(top_two[0][1] - top_two[1][1]), 2) if len(top_two) >= 2 else 100.0
    pair = frozenset(candidate_roles)

    required = False
    reason = None
    if pair in BOUNDARY_ROLE_PAIRS and margin <= 12.0:
        required = True
        reason = f"boundary_{candidate_roles[0]}_vs_{candidate_roles[1]}"
    if assigned_role == "old_leader_return" and margin <= 15.0:
        required = True
        reason = reason or "old_leader_return_needs_memory_check"
    if "historical_leader_flag" in missing_fields and "return_from_old_leader_flag" in missing_fields:
        if "old_leader_return" in candidate_roles:
            required = True
            reason = reason or "old_leader_history_missing"

    return {
        "required": required,
        "reason": reason,
        "candidate_roles": candidate_roles,
        "role_margin": margin,
        "recommended_ai_profile": AI_REFEREE_POLICY["recommended_ai_profile"],
        "prompt_payload": {
            "symbol": symbol,
            "candidate_roles": candidate_roles,
            "assigned_role_by_rules": assigned_role,
            "role_scores": {role: score for role, score in top_two},
            "features": {
                "leader_rank_within_line": view.get("leader_rank_within_line"),
                "leader_score": view.get("leader_score"),
                "relative_strength_within_line": view.get("relative_strength"),
                "capacity_score": view.get("capacity_score"),
                "line_drive_strength": view.get("line_drive"),
                "line_following_strength": view.get("line_following"),
                "historical_recognition_score": view.get("historical_recognition"),
                "historical_leader_flag": _safe_bool(card.get("historical_leader_flag")),
                "return_from_old_leader_flag": _safe_bool(card.get("return_from_old_leader_flag")),
            },
        },
    }


def _confidence(
    assigned_role: str,
    scores: Mapping[str, float],
    ranked_roles: Sequence[tuple[str, float]],
    *,
    missing_fields: Sequence[str],
    ai_referee_required: bool,
) -> str:
    top_score = float(scores.get(assigned_role, 0.0))
    margin = 100.0
    if len(ranked_roles) >= 2:
        margin = abs(float(ranked_roles[0][1]) - float(ranked_roles[1][1]))
    if assigned_role == "noise" and top_score >= 70.0 and not ai_referee_required:
        return "high"
    if len(missing_fields) >= 6 or top_score < 45.0:
        return "low"
    if ai_referee_required or margin <= 12.0 or len(missing_fields) >= 3:
        return "medium"
    if top_score >= 72.0 and margin >= 14.0:
        return "high"
    return "medium"


def _derive_mapping_status(
    raw_status: str | None,
    *,
    candidate_count: int,
    missing_feature_cards: int,
) -> str:
    normalized = str(raw_status or "").strip().lower()
    if normalized in {"ok", "full"}:
        base = "ok"
    elif normalized in {"partial"}:
        base = "partial"
    elif normalized in {"missing"}:
        base = "missing"
    else:
        base = "ok" if candidate_count else "missing"
    if candidate_count <= 0:
        return "missing"
    if missing_feature_cards >= candidate_count:
        return "missing"
    if missing_feature_cards > 0 and base == "ok":
        return "partial"
    return base


def classify_symbol_roles(
    input_card: Mapping[str, Any],
    *,
    check_time: str | None = None,
) -> dict[str, Any]:
    missing_fields: list[str] = []
    normalized = _normalize_input_card(input_card, missing_fields=missing_fields)
    mainline = normalized.get("mainline")
    runner_up = normalized.get("runner_up")
    symbol_roles: list[dict[str, Any]] = []
    ai_referee_queue: list[dict[str, Any]] = []
    role_summary = {role: [] for role in ROLE_ORDER}
    missing_feature_cards = 0

    for candidate in normalized["candidates"]:
        symbol = str(candidate.get("symbol") or "").strip().upper()
        feature_missing = _missing_feature_fields(candidate)
        if len(feature_missing) >= 5:
            missing_feature_cards += 1

        membership = candidate.get("candidate_line_membership")
        mainline_member = _is_mainline_member(membership, str(mainline or ""))
        runner_up_member = _is_runner_up_member(membership, str(runner_up or ""))
        view = _feature_view(candidate)
        scores = _role_scores(view, mainline_member=mainline_member, runner_up_member=runner_up_member)
        assigned_role, ranked_roles = _select_role(scores, view, mainline_member=mainline_member)
        ai_referee = _build_ai_referee(
            symbol,
            candidate,
            view,
            assigned_role,
            ranked_roles,
            feature_missing,
        )

        risk_flags: list[str] = []
        if not mainline_member:
            risk_flags.append("off_mainline_candidate")
        if runner_up_member:
            risk_flags.append("runner_up_member")
        if feature_missing:
            risk_flags.append("missing_role_features")
        if len(ranked_roles) >= 2 and abs(ranked_roles[0][1] - ranked_roles[1][1]) <= 12.0:
            risk_flags.append("low_role_margin")
        if ai_referee["required"]:
            risk_flags.append("ai_referee_recommended")
            ai_referee_queue.append(
                {
                    "symbol": symbol,
                    "reason": ai_referee["reason"],
                    "candidate_roles": ai_referee["candidate_roles"],
                    "prompt_payload": ai_referee["prompt_payload"],
                }
            )

        confidence = _confidence(
            assigned_role,
            scores,
            ranked_roles,
            missing_fields=feature_missing,
            ai_referee_required=bool(ai_referee["required"]),
        )
        evidence = _build_evidence(candidate, view, assigned_role, scores)
        item = {
            "symbol": symbol,
            "assigned_role": assigned_role,
            "assigned_role_label": ROLE_LABELS[assigned_role],
            "confidence": confidence,
            "confidence_label": CONFIDENCE_LABELS[confidence],
            "evidence": evidence,
            "risk_flags": _dedup_texts(risk_flags),
            "candidate_line_membership": membership,
            "role_scores": scores,
            "ai_referee": ai_referee,
        }
        symbol_roles.append(item)
        role_summary[assigned_role].append(symbol)

    mapping_status = _derive_mapping_status(
        normalized.get("mapping_status"),
        candidate_count=len(normalized.get("candidate_symbols") or []),
        missing_feature_cards=missing_feature_cards,
    )
    data_quality = dict(normalized.get("data_quality") or {})
    data_quality["missing_fields"] = _dedup_texts(
        list(data_quality.get("missing_fields") or [])
        + missing_fields
        + ([f"candidate_feature_cards:{missing_feature_cards}"] if missing_feature_cards else [])
    )
    data_quality["assumptions"] = _dedup_texts(data_quality.get("assumptions") or [])

    return {
        "trade_date": normalized.get("trade_date"),
        "check_time": check_time or normalized.get("check_time") or _iso_now(),
        "mainline": mainline,
        "runner_up": runner_up,
        "symbol_roles": symbol_roles,
        "role_summary": role_summary,
        "mapping_status": mapping_status,
        "ai_referee_policy": AI_REFEREE_POLICY,
        "ai_referee_queue": ai_referee_queue,
        "fourth_layer_decision": normalized.get("fourth_layer_decision"),
        "input_card": normalized,
        "data_quality": data_quality,
    }


generate_symbol_role_report = classify_symbol_roles


__all__ = [
    "AI_REFEREE_POLICY",
    "CONFIDENCE_LABELS",
    "ROLE_LABELS",
    "ROLE_ORDER",
    "classify_symbol_roles",
    "generate_symbol_role_report",
]
