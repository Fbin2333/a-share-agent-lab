"""
模拟盘展示层共用的报告口径。

职责：
- 基于策略 status 快照补齐「相对 10 万本金盈利率」
- 读取 reflection 落下来的 daily_returns.jsonl，推导当日盈亏
- 生成群总览图和 AI 黑箱文本都能复用的稳定字段
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


DEFAULT_FIXED_PRINCIPAL = 100_000.0


def safe_float(value: Any, default: Any = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def load_previous_equity(
    performance_root: str | Path,
    agent_id: str,
    trade_date: str,
) -> float | None:
    path = Path(performance_root) / agent_id / "daily_returns.jsonl"
    if not path.exists():
        return None

    latest_record: dict[str, Any] | None = None
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            row_trade_date = str(record.get("trade_date") or "").strip()
            if not row_trade_date or row_trade_date >= trade_date:
                continue
            if record.get("equity") in ("", None):
                continue
            latest_record = record
    if latest_record is None:
        return None
    try:
        return float(latest_record.get("equity"))
    except (TypeError, ValueError):
        return None


def build_strategy_reporting(
    strategy: Mapping[str, Any],
    *,
    trade_date: str,
    performance_root: str | Path,
    fixed_principal: float = DEFAULT_FIXED_PRINCIPAL,
) -> dict[str, Any]:
    totals = dict(strategy.get("totals") or {})
    equity = safe_float(totals.get("equity"))
    total_pnl = safe_float(totals.get("total_pnl"))
    market_value = safe_float(totals.get("market_value"))
    cash = safe_float(totals.get("cash"))
    realized_pnl = safe_float(totals.get("realized_pnl"))
    unrealized_pnl = safe_float(totals.get("unrealized_pnl"))
    positions = list(strategy.get("positions") or [])

    previous_equity = load_previous_equity(
        performance_root,
        str(strategy.get("strategy_id") or ""),
        trade_date,
    )
    has_previous_equity = previous_equity is not None
    daily_pnl = equity - previous_equity if previous_equity is not None else total_pnl
    daily_pnl_note = "" if previous_equity is not None else "首日/无昨收基线"
    daily_return_pct = (
        (daily_pnl / previous_equity * 100.0)
        if previous_equity not in (None, 0)
        else None
    )
    principal_return_pct = (
        (equity / fixed_principal - 1.0) * 100.0 if fixed_principal else 0.0
    )

    position_rows: list[dict[str, Any]] = []
    for item in positions:
        quantity = int(item.get("quantity") or 0)
        sellable_quantity = int(item.get("sellable_quantity") or 0)
        blocked_quantity = int(item.get("t1_blocked_quantity") or 0)
        avg_cost = safe_float(item.get("avg_cost"))
        latest_price = safe_float(item.get("latest_price"), avg_cost)
        unrealized = safe_float(item.get("unrealized_pnl"))
        unrealized_pct = safe_float(item.get("unrealized_return_pct"))
        position_rows.append(
            {
                "symbol": str(item.get("symbol") or ""),
                "name": str(item.get("name") or ""),
                "quantity": quantity,
                "sellable_quantity": sellable_quantity,
                "t1_blocked_quantity": blocked_quantity,
                "avg_cost": avg_cost,
                "latest_price": latest_price,
                "unrealized_pnl": unrealized,
                "unrealized_return_pct": unrealized_pct,
            }
        )

    return {
        "strategy_id": str(strategy.get("strategy_id") or ""),
        "display_name": str(strategy.get("display_name") or ""),
        "mechanism": str(strategy.get("mechanism") or ""),
        "equity": equity,
        "cash": cash,
        "market_value": market_value,
        "realized_pnl": realized_pnl,
        "unrealized_pnl": unrealized_pnl,
        "total_pnl": total_pnl,
        "principal_return_pct": principal_return_pct,
        "daily_pnl": daily_pnl,
        "daily_return_pct": daily_return_pct,
        "daily_pnl_note": daily_pnl_note,
        "has_previous_equity": has_previous_equity,
        "previous_equity": previous_equity,
        "positions_count": len(position_rows),
        "positions": position_rows,
    }


def build_book_reporting(
    strategies: list[Mapping[str, Any]],
    *,
    fixed_principal: float = DEFAULT_FIXED_PRINCIPAL,
) -> dict[str, Any]:
    strategy_count = len(strategies)
    total_cash = sum(safe_float(item.get("cash")) for item in strategies)
    total_market_value = sum(safe_float(item.get("market_value")) for item in strategies)
    total_equity = sum(safe_float(item.get("equity")) for item in strategies)
    total_pnl = sum(safe_float(item.get("total_pnl")) for item in strategies)
    total_daily_pnl = sum(safe_float(item.get("daily_pnl")) for item in strategies)
    total_principal = fixed_principal * strategy_count
    total_principal_return_pct = (
        (total_equity / total_principal - 1.0) * 100.0 if total_principal else 0.0
    )

    return {
        "strategy_count": strategy_count,
        "cash": round(total_cash, 2),
        "market_value": round(total_market_value, 2),
        "equity": round(total_equity, 2),
        "total_pnl": round(total_pnl, 2),
        "daily_pnl": round(total_daily_pnl, 2),
        "principal_total": round(total_principal, 2),
        "principal_return_pct": round(total_principal_return_pct, 4),
    }


__all__ = [
    "DEFAULT_FIXED_PRINCIPAL",
    "build_book_reporting",
    "build_strategy_reporting",
    "load_previous_equity",
    "safe_float",
]
