"""
Seventh-layer v0 execution bridge.

This module does not rediscover market regime, mainline, symbol role, or
Wyckoff structure. It only translates the first six layers into a minimal
paper-trading intent contract.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence


BUY_ACTIONS = ("buy_now", "queue_board", "wait_pullback", "skip")
SELL_ACTIONS = ("hold", "reduce", "exit")
DOWNGRADE_ACTIONS = ("none", "halve", "freeze_new", "exit_all_candidates")

GOOD_STRUCTURES = {
    "sos_breakout",
    "lps_pullback",
    "markup_continuation",
    "spring_reclaim",
}
BAD_STRUCTURES = {"false_breakout", "distribution_risk", "no_trade"}
NO_TRADE_ROLES = {"follower", "noise", ""}

ATTACK_LEVEL_BASE_EXPOSURE = {
    "forbid": 0.0,
    "light": 0.20,
    "normal": 0.45,
    "focused": 0.65,
}
CAPITAL_PERMISSION_ADJUSTMENT = {
    "focused": 0.05,
    "supportive": 0.0,
    "patchy": -0.10,
    "thin": -0.25,
}
CLARITY_ADJUSTMENT = {
    "high": 0.0,
    "medium": -0.08,
    "low": -0.18,
}
TRADABILITY_ADJUSTMENT = {
    "tradable": 0.0,
    "watchlist": -0.08,
    "not_tradable": -0.18,
    "untradable": -0.18,
}
ROLE_POSITION_LIMITS = {
    "leader": 0.22,
    "co_leader": 0.18,
    "core_midcap": 0.16,
    "best_follower": 0.10,
    "old_leader_return": 0.08,
    "follower": 0.0,
    "noise": 0.0,
}
STRUCTURE_POSITION_MULTIPLIER = {
    "sos_breakout": 1.00,
    "markup_continuation": 0.90,
    "lps_pullback": 0.85,
    "spring_reclaim": 0.75,
    "false_breakout": 0.0,
    "distribution_risk": 0.0,
    "no_trade": 0.0,
}
EXECUTION_POSITION_MULTIPLIER = {
    "breakout_buy": 1.00,
    "board_buy": 0.80,
    "pullback_buy": 0.80,
    "observe_only": 0.0,
}
CONFIDENCE_POSITION_MULTIPLIER = {
    "high": 1.00,
    "medium": 0.90,
    "low": 0.65,
}
EXECUTION_TO_BUY_ACTION = {
    "breakout_buy": "buy_now",
    "board_buy": "queue_board",
    "pullback_buy": "wait_pullback",
    "observe_only": "skip",
}
NEWS_VERIFICATION_CONTRACT_VERSION = "news-verification-hook/v0"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value in (None, ""):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in (None, ""):
        return None
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y"}:
        return True
    if text in {"0", "false", "no", "n"}:
        return False
    return None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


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


def _confidence_rank(value: Any) -> int:
    return {"low": 1, "medium": 2, "high": 3}.get(str(value or "").strip().lower(), 0)


def _weakest_confidence(bundle: Mapping[str, Any]) -> str:
    values = [
        str(value).strip().lower()
        for value in bundle.values()
        if str(value or "").strip().lower() in {"high", "medium", "low"}
    ]
    if not values:
        return "low"
    return min(values, key=_confidence_rank)


def _news_verification_hook(value: Any) -> dict[str, Any]:
    """
    Reserved hook for a future news verification provider.

    The hook is intentionally non-operative in v0: it is carried through the
    bridge contract for auditability but never changes buy/sell/position logic.
    """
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
            or ["Reserved hook only; not connected to execution decisions in v0."]
        ),
    }


def _max_total_exposure(card: Mapping[str, Any], risk_flags: list[str]) -> float:
    attack_permission = _safe_bool(card.get("attack_permission"))
    if attack_permission is not True:
        risk_flags.append("attack_permission_blocked_or_missing")
        return 0.0

    attack_level = str(card.get("attack_level") or "").strip()
    base = ATTACK_LEVEL_BASE_EXPOSURE.get(attack_level, 0.0)
    if not attack_level:
        risk_flags.append("attack_level_missing")

    capital_hint = str(card.get("capital_permission_hint") or "").strip()
    base += CAPITAL_PERMISSION_ADJUSTMENT.get(capital_hint, 0.0)
    liquidity_score = _safe_float(card.get("liquidity_score"), default=-1.0)
    if 0 <= liquidity_score < 35:
        base -= 0.10
        risk_flags.append("liquidity_score_weak")

    clarity = str(card.get("clarity") or "").strip()
    base += CLARITY_ADJUSTMENT.get(clarity, -0.08 if clarity else 0.0)
    if not clarity:
        risk_flags.append("mainline_clarity_missing")

    tradability = str(card.get("tradability") or "").strip()
    base += TRADABILITY_ADJUSTMENT.get(tradability, -0.08 if tradability else 0.0)

    fourth = str(card.get("fourth_layer_decision") or "").strip()
    if fourth == "downgrade_to_light":
        base = min(base, 0.20)
    elif fourth in {"observe_only", "cancel_attack"}:
        base = 0.0

    return round(_clamp(base, 0.0, 0.75), 4)


def _sell_and_downgrade_actions(
    *,
    fourth_layer_decision: str,
    structure_label: str,
    hard_failure: bool,
) -> tuple[str, str]:
    if fourth_layer_decision == "cancel_attack":
        return "exit", "exit_all_candidates"
    if hard_failure or structure_label in {"false_breakout", "distribution_risk"}:
        return "exit", "exit_all_candidates"
    if fourth_layer_decision == "downgrade_to_light":
        return "reduce", "halve"
    if fourth_layer_decision == "observe_only":
        return "hold", "freeze_new"
    return "hold", "none"


def _max_position_size(
    card: Mapping[str, Any],
    *,
    max_total_exposure: float,
    blocked: bool,
) -> float:
    if blocked or max_total_exposure <= 0:
        return 0.0

    role = str(card.get("assigned_role") or "").strip()
    structure = str(card.get("structure_label") or "").strip()
    execution = str(card.get("execution_mode") or "").strip()
    confidence = str(card.get("confidence") or "").strip().lower()
    confidence_bundle = dict(card.get("confidence_bundle") or {})
    weakest = _weakest_confidence(
        {
            **confidence_bundle,
            "structure": confidence,
            "role": card.get("role_confidence"),
        }
    )
    size = ROLE_POSITION_LIMITS.get(role, 0.0)
    size *= STRUCTURE_POSITION_MULTIPLIER.get(structure, 0.0)
    size *= EXECUTION_POSITION_MULTIPLIER.get(execution, 0.0)
    size *= CONFIDENCE_POSITION_MULTIPLIER.get(weakest, 0.65)

    if str(card.get("fourth_layer_decision") or "").strip() == "downgrade_to_light":
        size = min(size, 0.08)
    return round(_clamp(size, 0.0, min(0.25, max_total_exposure)), 4)


def generate_execution_bridge_entry(input_card: Mapping[str, Any]) -> dict[str, Any]:
    """Translate one first-six-layer card into a seventh-layer v0 action."""
    card = dict(input_card or {})
    risk_flags = _dedup_texts(card.get("risk_flags") or [])
    notes: list[str] = []

    symbol = str(card.get("symbol") or card.get("code") or "").strip().upper()
    structure_label = str(card.get("structure_label") or "").strip()
    execution_mode = str(card.get("execution_mode") or "").strip()
    assigned_role = str(card.get("assigned_role") or "").strip()
    fourth = str(card.get("fourth_layer_decision") or "").strip()
    hard_failure = bool(card.get("hard_failure"))

    max_total = _max_total_exposure(card, risk_flags)
    sell_action, downgrade_action = _sell_and_downgrade_actions(
        fourth_layer_decision=fourth,
        structure_label=structure_label,
        hard_failure=hard_failure,
    )

    blocked_reasons: list[str] = []
    if max_total <= 0:
        blocked_reasons.append("market_or_intraday_block")
    if assigned_role in NO_TRADE_ROLES:
        blocked_reasons.append(f"role_not_tradable:{assigned_role or 'missing'}")
    if structure_label in BAD_STRUCTURES or structure_label not in GOOD_STRUCTURES:
        blocked_reasons.append(f"structure_not_tradable:{structure_label or 'missing'}")
    if execution_mode == "observe_only" or execution_mode not in EXECUTION_TO_BUY_ACTION:
        blocked_reasons.append(f"execution_not_buyable:{execution_mode or 'missing'}")
    if hard_failure:
        blocked_reasons.append("hard_failure")

    blocked = bool(blocked_reasons)
    max_position = _max_position_size(
        card,
        max_total_exposure=max_total,
        blocked=blocked,
    )
    buy_action = "skip" if blocked or max_position <= 0 else EXECUTION_TO_BUY_ACTION[execution_mode]
    allow_new_position = buy_action != "skip"

    if blocked_reasons:
        risk_flags.extend(blocked_reasons)
        notes.append("blocked: " + ", ".join(blocked_reasons))
    if buy_action == "wait_pullback":
        notes.append("wait for LPS/pullback condition; no immediate paper buy")
    if buy_action == "queue_board":
        notes.append("board queue intent; paper bridge may require explicit proxy execution")
    if sell_action == "reduce":
        notes.append("downgrade action: reduce existing position by half if held")
    if sell_action == "exit":
        notes.append("exit action: close existing position if held")

    confidence_bundle = {
        **dict(card.get("confidence_bundle") or {}),
        "structure": card.get("confidence"),
        "role": card.get("role_confidence"),
    }
    news_verification = _news_verification_hook(card.get("news_verification"))
    if news_verification["enabled"]:
        notes.append("news_verification provided but not applied in v0")
    return {
        "trade_date": card.get("trade_date"),
        "generated_at": _now_iso(),
        "symbol": symbol,
        "mainline": card.get("mainline"),
        "attack_permission": _safe_bool(card.get("attack_permission")),
        "attack_level": card.get("attack_level"),
        "clarity": card.get("clarity"),
        "fourth_layer_decision": fourth,
        "assigned_role": assigned_role,
        "structure_label": structure_label,
        "execution_mode": execution_mode,
        "allow_new_position": allow_new_position,
        "max_total_exposure": max_total,
        "max_position_size": max_position,
        "buy_action": buy_action,
        "sell_action": sell_action,
        "invalidation": _dedup_texts(card.get("invalidation") or []),
        "downgrade_action": downgrade_action,
        "notes": _dedup_texts(notes),
        "risk_flags": _dedup_texts(risk_flags),
        "news_verification": news_verification,
        "confidence_bundle": {
            key: value
            for key, value in confidence_bundle.items()
            if value not in (None, "")
        },
        "source_card": card,
    }


def generate_execution_bridge_plan(
    input_cards: Sequence[Mapping[str, Any]],
    *,
    trade_date: str | None = None,
) -> dict[str, Any]:
    entries = [generate_execution_bridge_entry(card) for card in input_cards]
    resolved_trade_date = trade_date or (entries[0].get("trade_date") if entries else None)
    buy_summary = {action: [] for action in BUY_ACTIONS}
    sell_summary = {action: [] for action in SELL_ACTIONS}
    max_total_exposure = 0.0
    for entry in entries:
        symbol = str(entry.get("symbol") or "")
        buy_action = str(entry.get("buy_action") or "")
        sell_action = str(entry.get("sell_action") or "")
        if symbol and buy_action in buy_summary:
            buy_summary[buy_action].append(symbol)
        if symbol and sell_action in sell_summary:
            sell_summary[sell_action].append(symbol)
        max_total_exposure = max(max_total_exposure, _safe_float(entry.get("max_total_exposure")))

    return {
        "interface_version": "execution-bridge/v0",
        "trade_date": resolved_trade_date,
        "generated_at": _now_iso(),
        "max_total_exposure": round(max_total_exposure, 4),
        "entries": entries,
        "buy_action_summary": buy_summary,
        "sell_action_summary": sell_summary,
    }


__all__ = [
    "BUY_ACTIONS",
    "DOWNGRADE_ACTIONS",
    "NEWS_VERIFICATION_CONTRACT_VERSION",
    "SELL_ACTIONS",
    "generate_execution_bridge_entry",
    "generate_execution_bridge_plan",
]
