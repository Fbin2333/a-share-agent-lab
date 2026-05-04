"""
给 OpenClaw / Codex / 其他 AI 使用的主策持仓接口。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.paper_trading_engine import (
    DEFAULT_INITIAL_CASH,
    DEFAULT_STATE_PATH,
    PaperTradingEngine,
)
from wyckoff_quant.data.a_share_quote_provider import QuoteProvider
from wyckoff_quant.interfaces.selection_agents import list_selection_agents


ScopeLiteral = str
SelectionAgentsGetter = Callable[..., dict[str, Any]]

SCOPE_MAIN = "main"
SCOPE_REGISTERED = "registered"
SCOPE_ALL = "all"
VALID_SCOPES = {SCOPE_MAIN, SCOPE_REGISTERED, SCOPE_ALL}

STRATEGY_LABELS = {
    "wyckoff": "主策一号·维科夫",
    "chan": "主策二号·缠策",
    "wkfnew": "主策三号·新维科夫",
    "chain": "主策四号·产业链议价权",
    "duanxian-king": "主策五号·短线王",
    "pankou": "主策六号·盘口解密",
    "zihan": "主策七号·子涵反转",
    "oversold-hammer": "主策八号·超跌锤子",
    "oversold-engulf": "主策九号·超跌吞没",
    "stopping-volume-reversal": "主策十号·止跌放量",
    "ma5-reclaim-reversal": "主策十一号·五日线收复",
    "oversold-gap-reversal": "主策十二号·跳空反包",
    "nirvana": "主策十三号·涅槃",
    "douyin-elite-signal": "主策十四号·抖音高手",
}
SCOPE_LABELS = {
    SCOPE_MAIN: "主策（不含 shadow）",
    SCOPE_REGISTERED: "主策 + 活跃 shadow",
    SCOPE_ALL: "当前全部模拟盘账户",
}


def _now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _money(value: Any) -> str:
    return f"{float(value or 0.0):,.2f}"


def _pct(value: Any) -> str:
    return f"{float(value or 0.0):.2f}%"


def _normalize_scope(scope: Any) -> ScopeLiteral:
    normalized = str(scope or SCOPE_MAIN).strip().lower()
    if normalized not in VALID_SCOPES:
        raise ValueError(f"不支持的 scope: {scope}")
    return normalized


def _strategy_label(agent_id: str, display_name: str | None = None) -> str:
    if agent_id in STRATEGY_LABELS:
        return STRATEGY_LABELS[agent_id]
    if display_name:
        return str(display_name)
    return agent_id


def _normalize_agent_spec(item: dict[str, Any]) -> dict[str, Any]:
    agent_id = str(item.get("agent_id") or item.get("strategy_id") or "").strip()
    display_name = str(item.get("display_name") or item.get("label") or agent_id).strip()
    return {
        "agent_id": agent_id,
        "display_name": display_name or agent_id,
        "mechanism": str(item.get("mechanism") or agent_id).strip() or agent_id,
        "is_shadow": bool(item.get("is_shadow")),
        "label": _strategy_label(agent_id, display_name),
        "registration_status": str(item.get("registration_status") or "registered"),
    }


def _resolve_registered_agents(
    *,
    scope: ScopeLiteral,
    runtime_root: str | Path,
    list_agents_fn: SelectionAgentsGetter,
) -> list[dict[str, Any]]:
    include_shadow = scope != SCOPE_MAIN
    payload = list_agents_fn(
        runtime_root=runtime_root,
        include_shadow=include_shadow,
    )
    agents = [_normalize_agent_spec(dict(item)) for item in (payload.get("agents") or [])]
    if scope == SCOPE_MAIN:
        return [item for item in agents if not item["is_shadow"]]
    return agents


def _resolve_scoped_agents(
    *,
    scope: ScopeLiteral,
    state: dict[str, Any],
    registered_agents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if scope != SCOPE_ALL:
        return registered_agents

    known_map = {item["agent_id"]: item for item in registered_agents if item["agent_id"]}
    known_order = {item["agent_id"]: index for index, item in enumerate(registered_agents)}
    state_ids = list((state.get("strategies") or {}).keys())
    ordered_ids = sorted(
        state_ids,
        key=lambda agent_id: (
            0 if agent_id in known_order else 1,
            known_order.get(agent_id, 10_000),
            agent_id,
        ),
    )
    scoped_agents: list[dict[str, Any]] = []
    for agent_id in ordered_ids:
        known = dict(known_map.get(agent_id) or {})
        scoped_agents.append(
            _normalize_agent_spec(
                {
                    "agent_id": agent_id,
                    "display_name": known.get("display_name") or agent_id,
                    "mechanism": known.get("mechanism") or agent_id,
                    "is_shadow": known.get("is_shadow", False),
                    "registration_status": "registered" if agent_id in known_map else "state_only",
                }
            )
        )
    return scoped_agents


def _build_missing_strategy_entry(spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "strategy_id": spec["agent_id"],
        "display_name": spec["display_name"],
        "label": spec["label"],
        "mechanism": spec["mechanism"],
        "is_shadow": spec["is_shadow"],
        "registration_status": "registered",
        "exists": False,
        "status": "missing",
        "account_note": "未建模拟盘账户",
        "positions": [],
        "quote_warnings": [],
        "totals": None,
        "last_order": None,
        "expected_initial_cash": DEFAULT_INITIAL_CASH,
    }


def _build_strategy_entry(
    *,
    spec: dict[str, Any],
    strategy: dict[str, Any],
    engine: PaperTradingEngine,
    quote_map: dict[str, dict[str, Any]],
    quote_warnings: list[dict[str, str]],
) -> dict[str, Any]:
    strategy_symbols = set((strategy.get("positions") or {}).keys())
    strategy_quote_warnings = [
        item for item in quote_warnings if item.get("symbol") in strategy_symbols
    ]
    snapshot = engine._build_strategy_snapshot(  # noqa: SLF001 - project-internal interface
        strategy,
        quote_map=quote_map,
        quote_warnings=strategy_quote_warnings,
    )
    return {
        "strategy_id": snapshot["strategy_id"],
        "display_name": snapshot["display_name"],
        "label": spec["label"],
        "mechanism": snapshot["mechanism"],
        "is_shadow": spec["is_shadow"],
        "registration_status": spec.get("registration_status") or "registered",
        "exists": True,
        "status": "ok",
        "account_note": "",
        "positions": snapshot["positions"],
        "quote_warnings": strategy_quote_warnings,
        "totals": snapshot["totals"],
        "last_order": snapshot.get("last_order"),
        "metadata": snapshot.get("metadata", {}),
        "constraints": snapshot.get("constraints", {}),
        "created_at": snapshot.get("created_at"),
        "updated_at": snapshot.get("updated_at"),
    }


def _build_state_only_entry(
    *,
    strategy_id: str,
    strategy: dict[str, Any],
    engine: PaperTradingEngine,
    quote_map: dict[str, dict[str, Any]],
    quote_warnings: list[dict[str, str]],
) -> dict[str, Any]:
    spec = _normalize_agent_spec({"agent_id": strategy_id, "display_name": strategy_id})
    entry = _build_strategy_entry(
        spec=spec,
        strategy=strategy,
        engine=engine,
        quote_map=quote_map,
        quote_warnings=quote_warnings,
    )
    entry["registration_status"] = "state_only"
    return entry


def _build_summary(
    *,
    scope: ScopeLiteral,
    generated_at: str,
    strategies: list[dict[str, Any]],
) -> dict[str, Any]:
    existing = [item for item in strategies if item["exists"] and item.get("totals")]
    missing = [item for item in strategies if not item["exists"]]
    initial_cash = sum(float(item["totals"]["initial_cash"]) for item in existing)
    cash = sum(float(item["totals"]["cash"]) for item in existing)
    market_value = sum(float(item["totals"]["market_value"]) for item in existing)
    equity = sum(float(item["totals"]["equity"]) for item in existing)
    realized_pnl = sum(float(item["totals"]["realized_pnl"]) for item in existing)
    unrealized_pnl = sum(float(item["totals"]["unrealized_pnl"]) for item in existing)
    total_pnl = sum(float(item["totals"]["total_pnl"]) for item in existing)
    positions_count = sum(int(item["totals"]["positions_count"]) for item in existing)
    total_return_pct = (total_pnl / initial_cash * 100.0) if initial_cash else 0.0
    return {
        "scope": scope,
        "scope_label": SCOPE_LABELS[scope],
        "generated_at": generated_at,
        "requested_strategy_count": len(strategies),
        "configured_strategy_count": len(existing),
        "missing_strategy_count": len(missing),
        "missing_strategy_ids": [item["strategy_id"] for item in missing],
        "positions_count": positions_count,
        "initial_cash": round(initial_cash, 2),
        "cash": round(cash, 2),
        "market_value": round(market_value, 2),
        "equity": round(equity, 2),
        "realized_pnl": round(realized_pnl, 2),
        "unrealized_pnl": round(unrealized_pnl, 2),
        "total_pnl": round(total_pnl, 2),
        "total_return_pct": round(total_return_pct, 4),
    }


def _build_delivery_text(summary: dict[str, Any], strategies: list[dict[str, Any]]) -> str:
    lines = [
        f"范围：{summary['scope_label']}",
        (
            f"账户：已建 {summary['configured_strategy_count']}/{summary['requested_strategy_count']} 个"
            if summary["scope"] != SCOPE_ALL
            else f"账户：共 {summary['configured_strategy_count']} 个"
        ),
        (
            f"汇总：持仓 {summary['positions_count']} 只 | "
            f"总资产 {_money(summary['equity'])} | "
            f"总收益 {_money(summary['total_pnl'])} ({_pct(summary['total_return_pct'])})"
        ),
    ]
    if summary["missing_strategy_ids"]:
        missing_labels = [
            next(
                (item["label"] for item in strategies if item["strategy_id"] == strategy_id),
                strategy_id,
            )
            for strategy_id in summary["missing_strategy_ids"]
        ]
        lines.append("未建账户：" + "、".join(missing_labels))

    compact_rows: list[str] = []
    for item in strategies:
        if not item["exists"] or not item.get("totals"):
            compact_rows.append(f"{item['label']} 未建")
            continue
        totals = item["totals"]
        compact_rows.append(
            (
                f"{item['label']} {totals['positions_count']}只"
                f"/{_money(totals['total_pnl'])}"
                f"({_pct(totals['total_return_pct'])})"
            )
        )
    if compact_rows:
        lines.append("；".join(compact_rows))

    if summary["scope"] == SCOPE_MAIN:
        lines.append("如需含 shadow 或全部账户版本，我可以继续发。")
    elif summary["scope"] == SCOPE_REGISTERED:
        lines.append("如需展开单个策略明细，我可以继续发。")
    else:
        lines.append("如需完整逐仓明细，我可以继续展开。")
    return "\n".join(lines)


def _build_formatted_text(summary: dict[str, Any], strategies: list[dict[str, Any]]) -> str:
    lines = [
        f"范围：{summary['scope_label']}",
        f"统计时间：{summary['generated_at']}",
        (
            f"账户：已建 {summary['configured_strategy_count']}/{summary['requested_strategy_count']} 个"
            if summary["scope"] != SCOPE_ALL
            else f"账户：共 {summary['configured_strategy_count']} 个"
        ),
        (
            f"汇总：持仓 {summary['positions_count']} 只 | 现金 {_money(summary['cash'])} | "
            f"持仓市值 {_money(summary['market_value'])} | 总资产 {_money(summary['equity'])}"
        ),
        (
            f"收益：已实现 {_money(summary['realized_pnl'])} | "
            f"未实现 {_money(summary['unrealized_pnl'])} | "
            f"总收益 {_money(summary['total_pnl'])} ({_pct(summary['total_return_pct'])})"
        ),
    ]
    if summary["missing_strategy_ids"]:
        lines.append("未建账户：" + "、".join(summary["missing_strategy_ids"]))

    for item in strategies:
        lines.append("")
        if not item["exists"] or not item.get("totals"):
            lines.append(f"{item['label']} ({item['strategy_id']}) | 未建模拟盘账户")
            continue

        totals = item["totals"]
        lines.append(
            (
                f"{item['label']} ({item['strategy_id']}) | "
                f"持仓 {totals['positions_count']} 只 | "
                f"总资产 {_money(totals['equity'])} | "
                f"总收益 {_money(totals['total_pnl'])} ({_pct(totals['total_return_pct'])})"
            )
        )
        if item["registration_status"] == "state_only":
            lines.append("状态：当前账户存在，但不在主策注册表里。")

        if item["positions"]:
            for position in item["positions"]:
                name = str(position.get("name") or "").strip()
                name_part = f" {name}" if name else ""
                lines.append(
                    (
                        f"- {position['symbol']}{name_part} | "
                        f"持仓 {int(position['quantity'])}股 | "
                        f"可卖 {int(position['sellable_quantity'])}股 | "
                        f"成本 {_money(position['avg_cost'])} | "
                        f"现价 {_money(position['latest_price'])} | "
                        f"浮盈 {_money(position['unrealized_pnl'])} ({_pct(position['unrealized_return_pct'])})"
                    )
                )
        else:
            lines.append("- 当前空仓")

        for warning in item.get("quote_warnings") or []:
            symbol = warning.get("symbol") or "?"
            error = warning.get("error") or "行情异常"
            lines.append(f"- 行情提醒 {symbol} | {error}")
    return "\n".join(lines)


def build_ai_main_positions_context(
    *,
    scope: ScopeLiteral = SCOPE_MAIN,
    state_path: str | Path = DEFAULT_STATE_PATH,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    quote_provider: QuoteProvider | None = None,
    list_agents_fn: SelectionAgentsGetter = list_selection_agents,
) -> dict[str, Any]:
    normalized_scope = _normalize_scope(scope)
    generated_at = _now_local()
    state_path = Path(state_path)
    engine = PaperTradingEngine(
        state_path=state_path,
        quote_provider=quote_provider,
    )
    if state_path.exists():
        # Dashboard reads avoid the engine lock so missing state paths stay side-effect free;
        # paper trading writes state atomically via temp file + replace.
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {
                "store_version": "paper-trading-store/v1",
                "created_at": generated_at,
                "updated_at": generated_at,
                "strategies": {},
            }
    else:
        state = {
            "store_version": "paper-trading-store/v1",
            "created_at": generated_at,
            "updated_at": generated_at,
            "strategies": {},
        }
    registered_agents = _resolve_registered_agents(
        scope=SCOPE_REGISTERED if normalized_scope == SCOPE_ALL else normalized_scope,
        runtime_root=runtime_root,
        list_agents_fn=list_agents_fn,
    )
    scoped_agents = _resolve_scoped_agents(
        scope=normalized_scope,
        state=state,
        registered_agents=registered_agents,
    )

    strategies_state = dict(state.get("strategies") or {})
    quote_symbols = sorted(
        {
            symbol
            for item in scoped_agents
            for symbol in (strategies_state.get(item["agent_id"], {}).get("positions") or {}).keys()
        }
    )
    if quote_symbols:
        quote_map, quote_warnings = engine._get_quotes(  # noqa: SLF001 - project-internal interface
            quote_symbols,
            allow_partial=True,
        )
    else:
        quote_map, quote_warnings = {}, []

    strategies: list[dict[str, Any]] = []
    scoped_ids = {item["agent_id"] for item in scoped_agents if item["agent_id"]}
    for spec in scoped_agents:
        strategy = strategies_state.get(spec["agent_id"])
        if strategy is None:
            if normalized_scope == SCOPE_ALL:
                continue
            strategies.append(_build_missing_strategy_entry(spec))
            continue
        strategies.append(
            _build_strategy_entry(
                spec=spec,
                strategy=strategy,
                engine=engine,
                quote_map=quote_map,
                quote_warnings=quote_warnings,
            )
        )

    if normalized_scope == SCOPE_ALL:
        for strategy_id, strategy in strategies_state.items():
            if strategy_id in scoped_ids:
                continue
            strategies.append(
                _build_state_only_entry(
                    strategy_id=strategy_id,
                    strategy=strategy,
                    engine=engine,
                    quote_map=quote_map,
                    quote_warnings=quote_warnings,
                )
            )
        order_map = {item["agent_id"]: index for index, item in enumerate(registered_agents)}
        strategies.sort(
            key=lambda item: (
                0 if item["strategy_id"] in order_map else 1,
                order_map.get(item["strategy_id"], 10_000),
                item["strategy_id"],
            )
        )

    summary = _build_summary(
        scope=normalized_scope,
        generated_at=generated_at,
        strategies=strategies,
    )
    formatted_text = _build_formatted_text(summary, strategies)
    delivery_text = _build_delivery_text(summary, strategies)
    return {
        "interface_version": "main-positions/v1",
        "scope": normalized_scope,
        "generated_at": generated_at,
        "state_path": str(state_path),
        "runtime_root": str(runtime_root),
        "summary": summary,
        "strategies": strategies,
        "delivery_text": delivery_text,
        "formatted_text": formatted_text,
        "prompt_context": formatted_text,
    }


__all__ = [
    "SCOPE_ALL",
    "SCOPE_MAIN",
    "SCOPE_REGISTERED",
    "build_ai_main_positions_context",
]
