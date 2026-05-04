"""
Seventh-layer v0 bridge interface.

It reads first-six-layer snapshots, builds the minimal execution bridge card,
and can optionally adapt the result into the existing AgentTradingBridge
phase-result contract.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.core.execution_bridge_engine import (
    BUY_ACTIONS,
    SELL_ACTIONS,
    generate_execution_bridge_plan,
)
from wyckoff_quant.interfaces.ai_intraday_confirmation import load_cached_intraday_confirmation
from wyckoff_quant.interfaces.ai_mainline_router import load_cached_mainline_router
from wyckoff_quant.interfaces.ai_market_liquidity import load_cached_market_liquidity
from wyckoff_quant.interfaces.ai_market_regime import load_cached_market_regime
from wyckoff_quant.interfaces.ai_structure_entry import load_cached_structure_entries
from wyckoff_quant.interfaces.ai_symbol_role_classifier import load_cached_symbol_roles


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
EXECUTION_BRIDGE_CACHE_DIRNAME = "execution_bridge_snapshots"
EXECUTION_BRIDGE_CACHE_LATEST = "latest.json"


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_execution_bridge_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / EXECUTION_BRIDGE_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_execution_bridge_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_execution_bridge_cache_dir(runtime_root) / EXECUTION_BRIDGE_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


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


def _symbol_key(value: Any) -> str:
    return str(value or "").strip().upper()


def _role_map(symbol_role_context: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    mapped: dict[str, dict[str, Any]] = {}
    for item in (symbol_role_context or {}).get("symbol_roles") or []:
        if not isinstance(item, Mapping):
            continue
        symbol = _symbol_key(item.get("symbol") or item.get("code"))
        if symbol:
            mapped[symbol] = dict(item)
    return mapped


def _symbol_payload_map(payload: Mapping[str, Any] | Sequence[Any] | None) -> dict[str, dict[str, Any]]:
    mapped: dict[str, dict[str, Any]] = {}
    if not payload:
        return mapped
    if isinstance(payload, Mapping):
        raw_items = payload.get("items") or payload.get("entries") or payload.get("symbols")
        if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes)):
            for item in raw_items:
                if not isinstance(item, Mapping):
                    continue
                symbol = _symbol_key(item.get("symbol") or item.get("code"))
                if symbol:
                    mapped[symbol] = dict(item)
            return mapped
        for raw_symbol, raw_value in payload.items():
            if raw_symbol in {"interface_version", "provider", "checked_at", "status", "summary"}:
                continue
            symbol = _symbol_key(raw_symbol)
            if symbol and isinstance(raw_value, Mapping):
                mapped[symbol] = dict(raw_value)
    elif isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
        for item in payload:
            if not isinstance(item, Mapping):
                continue
            symbol = _symbol_key(item.get("symbol") or item.get("code"))
            if symbol:
                mapped[symbol] = dict(item)
    return mapped


def _news_verification_for_symbol(
    *,
    symbol: str,
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None,
) -> dict[str, Any]:
    mapped = _symbol_payload_map(news_verification_context)
    item = dict(mapped.get(symbol) or {})
    if not item:
        return {
            "enabled": False,
            "status": "reserved_not_connected",
            "provider": None,
            "notes": ["Reserved for future news verification provider."],
        }
    return {
        "enabled": True,
        "status": item.get("status") or item.get("verification_status") or "provided_not_applied",
        "provider": item.get("provider") or (
            news_verification_context.get("provider")
            if isinstance(news_verification_context, Mapping)
            else None
        ),
        "checked_at": item.get("checked_at") or (
            news_verification_context.get("checked_at")
            if isinstance(news_verification_context, Mapping)
            else None
        ),
        "summary": item.get("summary"),
        "evidence": item.get("evidence") or item.get("news_items") or [],
        "risk_flags": item.get("risk_flags") or [],
        "notes": item.get("notes") or ["Provided news verification is carried only; no execution impact in v0."],
    }


def _merge_news_verification_into_cards(
    input_cards: Sequence[Mapping[str, Any]],
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None,
) -> list[dict[str, Any]]:
    if not news_verification_context:
        return [dict(card) for card in input_cards]
    merged: list[dict[str, Any]] = []
    for card in input_cards:
        item = dict(card)
        symbol = _symbol_key(item.get("symbol") or item.get("code"))
        if symbol and not item.get("news_verification"):
            item["news_verification"] = _news_verification_for_symbol(
                symbol=symbol,
                news_verification_context=news_verification_context,
            )
        merged.append(item)
    return merged


def _risk_flags(*sources: Mapping[str, Any] | None) -> list[str]:
    values: list[Any] = []
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        values.extend(source.get("risk_flags") or [])
    return _dedup_texts(values)


def _confidence_bundle(
    *,
    market_permission: Mapping[str, Any],
    liquidity_assessment: Mapping[str, Any],
    mainline_decision: Mapping[str, Any],
    intraday_context: Mapping[str, Any],
    role_item: Mapping[str, Any],
    structure_entry: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "market": market_permission.get("confidence"),
        "liquidity": liquidity_assessment.get("confidence"),
        "mainline": mainline_decision.get("confidence"),
        "intraday": intraday_context.get("confidence"),
        "role": role_item.get("confidence"),
        "structure": structure_entry.get("confidence"),
    }


def build_execution_bridge_input_cards(
    *,
    trade_date: str,
    market_regime_context: Mapping[str, Any],
    liquidity_context: Mapping[str, Any] | None,
    mainline_context: Mapping[str, Any] | None,
    intraday_confirmation_context: Mapping[str, Any] | None,
    symbol_role_context: Mapping[str, Any] | None,
    structure_entry_context: Mapping[str, Any],
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None = None,
) -> list[dict[str, Any]]:
    market_permission = dict(market_regime_context.get("market_permission") or {})
    liquidity_assessment = dict((liquidity_context or {}).get("liquidity_assessment") or {})
    mainline_decision = dict((mainline_context or {}).get("mainline_decision") or {})
    intraday_context = dict(intraday_confirmation_context or {})
    roles = _role_map(symbol_role_context)
    cards: list[dict[str, Any]] = []

    for entry in structure_entry_context.get("entries") or []:
        if not isinstance(entry, Mapping):
            continue
        symbol = _symbol_key(entry.get("symbol"))
        if not symbol:
            continue
        role_item = roles.get(symbol, {})
        news_verification = dict(entry.get("news_verification") or {})
        if not news_verification:
            news_verification = _news_verification_for_symbol(
                symbol=symbol,
                news_verification_context=news_verification_context,
            )
        card = {
            "trade_date": trade_date,
            "symbol": symbol,
            "mainline": (
                entry.get("mainline")
                or (symbol_role_context or {}).get("mainline")
                or mainline_decision.get("mainline")
            ),
            "attack_permission": market_permission.get("attack_permission"),
            "attack_level": (
                market_permission.get("attack_level")
                or intraday_context.get("attack_level_preopen")
            ),
            "cycle_state": market_permission.get("cycle_state"),
            "capital_permission_hint": liquidity_assessment.get("capital_permission_hint"),
            "liquidity_score": liquidity_assessment.get("liquidity_score"),
            "sector_lead_gap": liquidity_assessment.get("sector_lead_gap"),
            "core_turnover_concentration_ratio": liquidity_assessment.get(
                "core_turnover_concentration_ratio"
            ),
            "clarity": mainline_decision.get("clarity"),
            "tradability": mainline_decision.get("tradability"),
            "fourth_layer_decision": intraday_context.get("decision")
            or entry.get("decision_4th_layer"),
            "assigned_role": entry.get("assigned_role") or role_item.get("assigned_role"),
            "role_confidence": role_item.get("confidence"),
            "structure_label": entry.get("structure_label"),
            "execution_mode": entry.get("execution_mode"),
            "confidence": entry.get("confidence"),
            "invalidation": entry.get("invalidation") or [],
            "hard_failure": bool(entry.get("hard_failure"))
            or bool(intraday_context.get("hard_failure")),
            "risk_flags": _risk_flags(
                market_permission,
                liquidity_assessment,
                mainline_decision,
                intraday_context,
                role_item,
                entry,
            ),
            "news_verification": news_verification,
            "confidence_bundle": _confidence_bundle(
                market_permission=market_permission,
                liquidity_assessment=liquidity_assessment,
                mainline_decision=mainline_decision,
                intraday_context=intraday_context,
                role_item=role_item,
                structure_entry=entry,
            ),
            "source_layers": {
                "market_regime": bool(market_permission),
                "market_liquidity": bool(liquidity_assessment),
                "mainline_router": bool(mainline_decision),
                "intraday_confirmation": bool(intraday_context),
                "symbol_role": bool(role_item),
                "structure_entry": True,
                "news_verification": bool(news_verification.get("enabled")),
            },
        }
        cards.append(card)
    return cards


def build_ai_execution_bridge_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        f"第七层v0总仓上限: {float(payload.get('max_total_exposure') or 0.0):.0%}",
        "买入动作摘要:",
    ]
    for action in BUY_ACTIONS:
        symbols = (payload.get("buy_action_summary") or {}).get(action) or []
        lines.append(f"- {action}: {', '.join(symbols) or 'N/A'}")
    lines.append("卖出/降级动作摘要:")
    for action in SELL_ACTIONS:
        symbols = (payload.get("sell_action_summary") or {}).get(action) or []
        lines.append(f"- {action}: {', '.join(symbols) or 'N/A'}")
    lines.append("执行卡明细:")
    for entry in payload.get("entries") or []:
        lines.append(
            (
                f"- {entry.get('symbol')}: allow={entry.get('allow_new_position')} | "
                f"{entry.get('buy_action')} / {entry.get('sell_action')} | "
                f"single={float(entry.get('max_position_size') or 0.0):.0%} | "
                f"total={float(entry.get('max_total_exposure') or 0.0):.0%}"
            )
        )
        invalidation = "; ".join(str(item) for item in entry.get("invalidation") or [])
        risk_flags = ", ".join(str(item) for item in entry.get("risk_flags") or [])
        notes = "; ".join(str(item) for item in entry.get("notes") or [])
        lines.append(f"  结构: {entry.get('structure_label')} / {entry.get('execution_mode')} / {entry.get('assigned_role')}")
        lines.append(f"  失效: {invalidation or 'N/A'}")
        lines.append(f"  风险: {risk_flags or 'N/A'}")
        if notes:
            lines.append(f"  注记: {notes}")
        news_verification = entry.get("news_verification") or {}
        if news_verification:
            lines.append(
                "  新闻认证预留: "
                f"{news_verification.get('status') or 'reserved_not_connected'} | "
                f"impact={news_verification.get('decision_impact') or 'none'}"
            )
    payload["interface_version"] = "execution-bridge/v0"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def write_cached_execution_bridge(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 execution bridge 缓存")
    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_execution_bridge_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / EXECUTION_BRIDGE_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def load_cached_execution_bridge(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_execution_bridge_context(payload)


def collect_execution_bridge(
    *,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    market_regime_context: Mapping[str, Any] | None = None,
    liquidity_context: Mapping[str, Any] | None = None,
    mainline_context: Mapping[str, Any] | None = None,
    intraday_confirmation_context: Mapping[str, Any] | None = None,
    symbol_role_context: Mapping[str, Any] | None = None,
    structure_entry_context: Mapping[str, Any] | None = None,
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None = None,
    input_cards: Sequence[Mapping[str, Any]] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    runtime_root = _resolve_runtime_root(runtime_root)
    if input_cards is None:
        market_regime_context = market_regime_context or load_cached_market_regime(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        liquidity_context = liquidity_context or load_cached_market_liquidity(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        mainline_context = mainline_context or load_cached_mainline_router(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        intraday_confirmation_context = (
            intraday_confirmation_context
            or load_cached_intraday_confirmation(
                runtime_root=runtime_root,
                trade_date=resolved_trade_date,
            )
        )
        symbol_role_context = symbol_role_context or load_cached_symbol_roles(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        structure_entry_context = structure_entry_context or load_cached_structure_entries(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        if not market_regime_context:
            raise ValueError("缺少第一层市场许可缓存，无法构建第七层 v0")
        if not structure_entry_context:
            raise ValueError("缺少第六层结构确认缓存，无法构建第七层 v0")
        input_cards = build_execution_bridge_input_cards(
            trade_date=resolved_trade_date,
            market_regime_context=market_regime_context,
            liquidity_context=liquidity_context,
            mainline_context=mainline_context,
            intraday_confirmation_context=intraday_confirmation_context,
            symbol_role_context=symbol_role_context,
            structure_entry_context=structure_entry_context,
            news_verification_context=news_verification_context,
        )
    else:
        input_cards = _merge_news_verification_into_cards(
            input_cards,
            news_verification_context,
        )
    report = generate_execution_bridge_plan(input_cards, trade_date=resolved_trade_date)
    context = build_ai_execution_bridge_context(report)
    if persist:
        write_cached_execution_bridge(context, runtime_root=runtime_root)
    return context


def _confidence_to_score(value: Any) -> float:
    text = str(value or "").strip().lower()
    if text == "high":
        return 0.85
    if text == "medium":
        return 0.62
    if text == "low":
        return 0.35
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return 0.50
    return max(0.0, min(1.0, numeric))


def _entry_risk_level(entry: Mapping[str, Any]) -> str:
    if entry.get("sell_action") == "exit" or "hard_failure" in (entry.get("risk_flags") or []):
        return "high"
    if entry.get("sell_action") == "reduce" or entry.get("buy_action") in {"wait_pullback", "queue_board"}:
        return "medium"
    return "low"


def _candidate_base(entry: Mapping[str, Any], *, rank: int, entry_plan: str) -> dict[str, Any]:
    symbol = _symbol_key(entry.get("symbol"))
    code = symbol.split(".", 1)[0] if symbol else ""
    metadata = {
        "execution_bridge_v0": True,
        "buy_action": entry.get("buy_action"),
        "sell_action": entry.get("sell_action"),
        "downgrade_action": entry.get("downgrade_action"),
        "structure_label": entry.get("structure_label"),
        "execution_mode": entry.get("execution_mode"),
        "assigned_role": entry.get("assigned_role"),
        "max_total_exposure": entry.get("max_total_exposure"),
        "invalidation": entry.get("invalidation") or [],
        "risk_flags": entry.get("risk_flags") or [],
        "news_verification": entry.get("news_verification"),
    }
    confidence_bundle = dict(entry.get("confidence_bundle") or {})
    confidence = _confidence_to_score(
        confidence_bundle.get("structure") or confidence_bundle.get("role")
    )
    return {
        "rank": rank,
        "symbol": symbol,
        "code": code,
        "name": str(entry.get("name") or ""),
        "score": round(float(entry.get("max_position_size") or 0.0) * 100, 4),
        "confidence": confidence,
        "entry_plan": entry_plan,
        "suggested_position_pct": round(float(entry.get("max_position_size") or 0.0), 4),
        "risk_level": _entry_risk_level(entry),
        "public_summary": (
            f"第七层v0: {entry.get('buy_action')} / {entry.get('sell_action')} | "
            f"{entry.get('structure_label')} | 单票上限 {float(entry.get('max_position_size') or 0.0):.0%}"
        ),
        "experimental": False,
        "review_required": entry_plan in {"keep_waiting", "watchlist"},
        "metadata": metadata,
    }


def build_agent_phase_result_from_execution_bridge(
    execution_bridge_context: Mapping[str, Any],
    *,
    agent_id: str = "wyckoff",
    phase: str = "review",
    execute_queue_board_proxy: bool = False,
) -> dict[str, Any]:
    if phase not in {"review", "close_review"}:
        raise ValueError("第七层 v0 目前只翻译到 review 或 close_review")
    buy_entry_plan = "buy_now" if phase == "review" else "buy_before_close"
    passive_entry_plan = "keep_waiting" if phase == "review" else "no_action"
    candidates: list[dict[str, Any]] = []
    rank = 1
    for entry in execution_bridge_context.get("entries") or []:
        if not isinstance(entry, Mapping):
            continue
        sell_action = str(entry.get("sell_action") or "")
        if sell_action in {"exit", "reduce"}:
            candidate = _candidate_base(entry, rank=rank, entry_plan="cancel")
            if sell_action == "reduce":
                candidate["metadata"]["sell_percentage"] = 50
                candidate["public_summary"] = f"{candidate['public_summary']} | 降级减半"
            candidates.append(candidate)
            rank += 1

        buy_action = str(entry.get("buy_action") or "")
        if buy_action == "buy_now":
            candidates.append(_candidate_base(entry, rank=rank, entry_plan=buy_entry_plan))
            rank += 1
        elif buy_action == "queue_board":
            candidate = _candidate_base(
                entry,
                rank=rank,
                entry_plan=buy_entry_plan if execute_queue_board_proxy else "watchlist",
            )
            candidate["metadata"]["queue_board_proxy"] = bool(execute_queue_board_proxy)
            candidates.append(candidate)
            rank += 1
        elif buy_action == "wait_pullback":
            candidates.append(_candidate_base(entry, rank=rank, entry_plan=passive_entry_plan))
            rank += 1
        elif buy_action == "skip" and sell_action == "hold":
            candidates.append(_candidate_base(entry, rank=rank, entry_plan="watchlist"))
            rank += 1

    return {
        "interface_version": "execution-bridge-phase-result/v0",
        "phase": phase,
        "trade_date": execution_bridge_context.get("trade_date"),
        "results": [
            {
                "agent_id": agent_id,
                "agent_name": f"{agent_id} execution bridge v0",
                "status": "ok",
                "candidates": candidates,
                "metadata": {
                    "source": "execution_bridge_v0",
                    "execute_queue_board_proxy": bool(execute_queue_board_proxy),
                },
            }
        ],
    }


def execute_execution_bridge_with_agent_bridge(
    execution_bridge_context: Mapping[str, Any],
    *,
    agent_id: str = "wyckoff",
    phase: str = "review",
    runtime_root: str | Path | None = None,
    performance_root: str | Path | None = None,
    enforce_phase_windows: bool = True,
    execute_queue_board_proxy: bool = False,
) -> dict[str, Any]:
    from wyckoff_quant.interfaces.agent_trading_bridge import AgentTradingBridge

    phase_result = build_agent_phase_result_from_execution_bridge(
        execution_bridge_context,
        agent_id=agent_id,
        phase=phase,
        execute_queue_board_proxy=execute_queue_board_proxy,
    )
    resolved_runtime_root = Path(runtime_root) if runtime_root is not None else None
    if performance_root is not None:
        resolved_performance_root = Path(performance_root)
    elif resolved_runtime_root is not None:
        resolved_performance_root = resolved_runtime_root.parent / "performance"
    else:
        resolved_performance_root = REPO_ROOT / "runtime" / "performance"
    bridge = AgentTradingBridge(
        runtime_root=resolved_runtime_root,
        performance_root=resolved_performance_root,
        enforce_phase_windows=enforce_phase_windows,
    )
    return {
        "phase_result": phase_result,
        "bridge": bridge.execute(phase_result),
    }


__all__ = [
    "EXECUTION_BRIDGE_CACHE_DIRNAME",
    "EXECUTION_BRIDGE_CACHE_LATEST",
    "build_agent_phase_result_from_execution_bridge",
    "build_ai_execution_bridge_context",
    "build_execution_bridge_input_cards",
    "collect_execution_bridge",
    "execute_execution_bridge_with_agent_bridge",
    "get_execution_bridge_cache_dir",
    "load_cached_execution_bridge",
    "write_cached_execution_bridge",
]
