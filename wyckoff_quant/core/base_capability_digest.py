from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from wyckoff_quant.core.time_utils import now_iso


CAPABILITY_DIGEST_VERSION = "base-capability-digest/v1"
CAPABILITY_DECISION_VERSION = "base-capability-decisions/v1"


CAPABILITY_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "capability_id": "market_regime",
        "display_name": "第一层市场许可",
        "cache_dir": "market_regime",
        "interface": "ai_market_regime",
        "stable_fields": ("attack_permission", "attack_level", "cycle_state", "risk_flags"),
        "suggested_use": "决定今天是否进攻、进攻级别和风险姿态。",
    },
    {
        "capability_id": "market_liquidity",
        "display_name": "第二层流动性",
        "cache_dir": "market_liquidity",
        "interface": "ai_market_liquidity",
        "stable_fields": (
            "capital_permission_hint",
            "liquidity_score",
            "sector_lead_gap",
            "core_turnover_concentration_ratio",
        ),
        "suggested_use": "判断资金是否支持扩大仓位或只保留轻仓试错。",
    },
    {
        "capability_id": "mainline_router",
        "display_name": "第三层主线识别",
        "cache_dir": "mainline_router",
        "interface": "ai_mainline_router",
        "stable_fields": ("mainline", "secondary_mainline", "clarity", "tradability", "mapping_status"),
        "suggested_use": "约束候选是否处于当前主线或可交易分支。",
    },
    {
        "capability_id": "intraday_confirmation",
        "display_name": "第四层盘中确认",
        "cache_dir": "intraday_confirmation_snapshots",
        "interface": "ai_intraday_confirmation",
        "stable_fields": ("decision", "hard_failure", "risk_flags", "checkpoint"),
        "suggested_use": "判断盘中兑现是否确认、降级、观察或取消进攻。",
    },
    {
        "capability_id": "symbol_role_classifier",
        "display_name": "第五层个股角色",
        "cache_dir": "symbol_role_snapshots",
        "interface": "ai_symbol_role_classifier",
        "stable_fields": ("assigned_role", "confidence", "risk_flags"),
        "suggested_use": "判断个股是龙头、跟随、噪音还是旧龙回流。",
    },
    {
        "capability_id": "structure_entry",
        "display_name": "第六层结构买点",
        "cache_dir": "structure_entry_snapshots",
        "interface": "ai_structure_entry",
        "stable_fields": ("structure_label", "execution_mode", "invalidation", "hard_failure"),
        "suggested_use": "给出结构标签、买点方式和失效条件。",
    },
    {
        "capability_id": "execution_bridge",
        "display_name": "第七层执行桥",
        "cache_dir": "execution_bridge_snapshots",
        "interface": "ai_execution_bridge",
        "stable_fields": ("buy_action", "sell_action", "downgrade_action", "max_position_size"),
        "suggested_use": "把前六层翻译成模拟盘买、卖、减仓或等待动作。",
    },
)


AGENT_CAPABILITY_FOCUS: dict[str, set[str]] = {
    "wyckoff": {
        "market_regime",
        "market_liquidity",
        "mainline_router",
        "symbol_role_classifier",
        "structure_entry",
        "execution_bridge",
    },
    "chan": {
        "market_regime",
        "market_liquidity",
        "mainline_router",
        "intraday_confirmation",
        "execution_bridge",
    },
    "wkfnew": {
        "market_regime",
        "mainline_router",
        "intraday_confirmation",
        "structure_entry",
        "execution_bridge",
    },
    "duanxian_king": {
        "market_regime",
        "intraday_confirmation",
        "symbol_role_classifier",
        "structure_entry",
        "execution_bridge",
    },
    "chain": {
        "market_regime",
        "market_liquidity",
        "mainline_router",
        "symbol_role_classifier",
        "execution_bridge",
    },
    "pankou": {
        "intraday_confirmation",
        "symbol_role_classifier",
        "structure_entry",
        "execution_bridge",
    },
    "zihan_reversal": {
        "market_regime",
        "market_liquidity",
        "structure_entry",
        "execution_bridge",
    },
}


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _payload_trade_date(payload: Mapping[str, Any]) -> str:
    for key in ("trade_date", "date"):
        value = payload.get(key)
        if value:
            return str(value)
    for nested_key in ("market_permission", "liquidity_assessment", "mainline_decision"):
        nested = payload.get(nested_key)
        if isinstance(nested, Mapping) and nested.get("trade_date"):
            return str(nested.get("trade_date"))
    entries = payload.get("entries")
    if isinstance(entries, Sequence) and not isinstance(entries, (str, bytes)):
        for item in entries:
            if isinstance(item, Mapping) and item.get("trade_date"):
                return str(item.get("trade_date"))
    return ""


def _load_cache_payload(cache_dir: Path, trade_date: str) -> tuple[dict[str, Any] | None, Path | None]:
    dated = cache_dir / f"{trade_date}.json"
    payload = _read_json(dated)
    if payload is not None:
        return payload, dated
    latest = cache_dir / "latest.json"
    payload = _read_json(latest)
    if payload is not None:
        return payload, latest
    return None, None


def _compact_market_regime(payload: Mapping[str, Any]) -> dict[str, Any]:
    permission = dict(payload.get("market_permission") or payload)
    return {
        key: permission.get(key)
        for key in ("attack_permission", "attack_level", "cycle_state", "confidence", "risk_flags")
        if permission.get(key) not in (None, "")
    }


def _compact_market_liquidity(payload: Mapping[str, Any]) -> dict[str, Any]:
    assessment = dict(payload.get("liquidity_assessment") or payload)
    return {
        key: assessment.get(key)
        for key in (
            "capital_permission_hint",
            "liquidity_score",
            "sector_lead_gap",
            "core_turnover_concentration_ratio",
            "confidence",
        )
        if assessment.get(key) not in (None, "")
    }


def _compact_mainline(payload: Mapping[str, Any]) -> dict[str, Any]:
    decision = dict(payload.get("mainline_decision") or payload)
    return {
        key: decision.get(key)
        for key in (
            "mainline",
            "secondary_mainline",
            "mainline_status",
            "clarity",
            "tradability",
            "mapping_status",
            "confidence",
        )
        if decision.get(key) not in (None, "")
    }


def _compact_intraday(payload: Mapping[str, Any]) -> dict[str, Any]:
    snapshots = payload.get("snapshots") or payload.get("checkpoints") or []
    checkpoint_count = len(snapshots) if isinstance(snapshots, Sequence) and not isinstance(snapshots, (str, bytes)) else 0
    return {
        key: value
        for key, value in {
            "decision": payload.get("decision"),
            "hard_failure": payload.get("hard_failure"),
            "confidence": payload.get("confidence"),
            "risk_flags": payload.get("risk_flags"),
            "checkpoint_count": checkpoint_count,
        }.items()
        if value not in (None, "", [])
    }


def _compact_symbol_roles(payload: Mapping[str, Any]) -> dict[str, Any]:
    roles = payload.get("symbol_roles") or payload.get("roles") or []
    role_counts: Counter[str] = Counter()
    if isinstance(roles, Sequence) and not isinstance(roles, (str, bytes)):
        for item in roles:
            if isinstance(item, Mapping):
                role_counts[str(item.get("assigned_role") or "missing")] += 1
    return {
        "mainline": payload.get("mainline"),
        "symbol_count": sum(role_counts.values()),
        "role_counts": dict(role_counts),
    }


def _compact_structure_entries(payload: Mapping[str, Any]) -> dict[str, Any]:
    entries = payload.get("entries") or []
    label_counts: Counter[str] = Counter()
    execution_counts: Counter[str] = Counter()
    hard_failure_count = 0
    if isinstance(entries, Sequence) and not isinstance(entries, (str, bytes)):
        for item in entries:
            if not isinstance(item, Mapping):
                continue
            label_counts[str(item.get("structure_label") or "missing")] += 1
            execution_counts[str(item.get("execution_mode") or "missing")] += 1
            if item.get("hard_failure"):
                hard_failure_count += 1
    return {
        "entry_count": sum(label_counts.values()),
        "structure_label_counts": dict(label_counts),
        "execution_mode_counts": dict(execution_counts),
        "hard_failure_count": hard_failure_count,
    }


def _compact_execution_bridge(payload: Mapping[str, Any]) -> dict[str, Any]:
    entries = payload.get("entries") or []
    buy_counts: Counter[str] = Counter()
    sell_counts: Counter[str] = Counter()
    if isinstance(entries, Sequence) and not isinstance(entries, (str, bytes)):
        for item in entries:
            if not isinstance(item, Mapping):
                continue
            buy_counts[str(item.get("buy_action") or "missing")] += 1
            sell_counts[str(item.get("sell_action") or "missing")] += 1
    return {
        "max_total_exposure": payload.get("max_total_exposure"),
        "entry_count": sum(buy_counts.values()),
        "buy_action_counts": dict(buy_counts),
        "sell_action_counts": dict(sell_counts),
    }


COMPACTORS = {
    "market_regime": _compact_market_regime,
    "market_liquidity": _compact_market_liquidity,
    "mainline_router": _compact_mainline,
    "intraday_confirmation": _compact_intraday,
    "symbol_role_classifier": _compact_symbol_roles,
    "structure_entry": _compact_structure_entries,
    "execution_bridge": _compact_execution_bridge,
}


def collect_base_capability_digest(
    runtime_root: str | Path,
    *,
    trade_date: str,
) -> dict[str, Any]:
    root = Path(runtime_root)
    capabilities: list[dict[str, Any]] = []
    for spec in CAPABILITY_DEFINITIONS:
        capability_id = str(spec["capability_id"])
        payload, source_path = _load_cache_payload(root / str(spec["cache_dir"]), trade_date)
        if payload is None:
            status = "missing"
            payload_date = ""
            snapshot: dict[str, Any] = {}
        else:
            payload_date = _payload_trade_date(payload)
            status = "available"
            if payload_date and payload_date != trade_date:
                status = "stale"
            snapshot = COMPACTORS[capability_id](payload)
        capabilities.append(
            {
                "capability_id": capability_id,
                "display_name": spec["display_name"],
                "interface": spec["interface"],
                "cache_dir": spec["cache_dir"],
                "status": status,
                "source_path": str(source_path) if source_path else None,
                "payload_trade_date": payload_date or None,
                "stable_fields": list(spec["stable_fields"]),
                "suggested_use": spec["suggested_use"],
                "snapshot": snapshot,
            }
        )
    counts = Counter(str(item["status"]) for item in capabilities)
    return {
        "interface_version": CAPABILITY_DIGEST_VERSION,
        "trade_date": trade_date,
        "generated_at": now_iso(),
        "runtime_root": str(root),
        "capabilities": capabilities,
        "summary": {
            "available": counts.get("available", 0),
            "stale": counts.get("stale", 0),
            "missing": counts.get("missing", 0),
            "total": len(capabilities),
        },
        "decision_contract": {
            "actions": ["adopt", "observe", "reject", "needs_data"],
            "meaning": "主策复盘/变体设计时自行决定是否把基座能力吸收到私有逻辑；本 digest 不直接改买卖规则。",
        },
    }


def _agent_focus(agent_id: str, mechanism: str) -> set[str]:
    normalized_id = str(agent_id or "").strip()
    normalized_mechanism = str(mechanism or "").strip()
    if normalized_mechanism in AGENT_CAPABILITY_FOCUS:
        return set(AGENT_CAPABILITY_FOCUS[normalized_mechanism])
    return set(AGENT_CAPABILITY_FOCUS.get(normalized_id, set()))


def evaluate_agent_base_capabilities(
    *,
    agent_id: str,
    mechanism: str,
    digest: Mapping[str, Any],
) -> dict[str, Any]:
    focus = _agent_focus(agent_id, mechanism)
    decisions: list[dict[str, Any]] = []
    for capability in digest.get("capabilities") or []:
        if not isinstance(capability, Mapping):
            continue
        capability_id = str(capability.get("capability_id") or "")
        status = str(capability.get("status") or "missing")
        in_focus = capability_id in focus
        if status != "available" and in_focus:
            action = "needs_data"
            reason = f"{capability.get('display_name')} 缓存 {status}，暂不能作为私有逻辑输入。"
        elif status != "available":
            action = "observe"
            reason = f"{capability.get('display_name')} 暂非当前主策重点，且缓存 {status}；先不提出接入需求。"
        elif in_focus:
            action = "adopt"
            reason = f"{capability.get('display_name')} 与 {mechanism or agent_id} 的判断边界相关，允许进入下一轮私有逻辑/变体实验。"
        else:
            action = "observe"
            reason = f"{capability.get('display_name')} 先作为旁路参照，不直接改变当前主策逻辑。"
        decisions.append(
            {
                "capability_id": capability_id,
                "display_name": capability.get("display_name"),
                "status": status,
                "decision": action,
                "reason": reason,
                "integration_target": "private_logic_or_shadow_experiment"
                if action == "adopt"
                else "watch_only",
                "source_path": capability.get("source_path"),
            }
        )
    counts = Counter(str(item["decision"]) for item in decisions)
    return {
        "interface_version": CAPABILITY_DECISION_VERSION,
        "agent_id": agent_id,
        "mechanism": mechanism,
        "trade_date": digest.get("trade_date"),
        "generated_at": now_iso(),
        "policy": "公共基座可见；是否接入由主策在 reflection/nudge/讨论后自行决定。",
        "decision_counts": {
            "adopt": counts.get("adopt", 0),
            "observe": counts.get("observe", 0),
            "reject": counts.get("reject", 0),
            "needs_data": counts.get("needs_data", 0),
        },
        "decisions": decisions,
    }


__all__ = [
    "CAPABILITY_DECISION_VERSION",
    "CAPABILITY_DIGEST_VERSION",
    "CAPABILITY_DEFINITIONS",
    "collect_base_capability_digest",
    "evaluate_agent_base_capabilities",
]
