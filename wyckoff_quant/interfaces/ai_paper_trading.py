"""
给 OpenClaw / Codex / 其他 AI 使用的模拟盘黑箱接口。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from wyckoff_quant.core.paper_trading_engine import (
    DEFAULT_STATE_PATH,
    PaperTradingEngine,
)
from wyckoff_quant.core.paper_trading_reporting import (
    DEFAULT_FIXED_PRINCIPAL,
    build_strategy_reporting,
    safe_float,
)
from wyckoff_quant.data.a_share_quote_provider import QuoteProvider


def _money(value: Any) -> str:
    return f"{float(value or 0.0):,.2f}"


def _pct(value: Any) -> str:
    return f"{float(value or 0.0):.2f}%"


def _max_positions_text(value: Any) -> str:
    if value in (None, "", 0, "0"):
        return "不限制"
    return f"{int(value)} 只"


def _strategy_prompt(strategy: dict[str, Any]) -> str:
    totals = strategy["totals"]
    reporting = dict(strategy.get("reporting") or {})
    daily_note = str(reporting.get("daily_pnl_note") or "")
    lines = [
        f"策略: {strategy['display_name']} ({strategy['strategy_id']})",
        f"机制: {strategy['mechanism']}",
        (
            f"资金: 初始 {_money(totals['initial_cash'])} | "
            f"现金 {_money(totals['cash'])} | "
            f"持仓市值 {_money(totals['market_value'])} | "
            f"总资产 {_money(totals['equity'])}"
        ),
        (
            f"收益: 已实现 {_money(totals['realized_pnl'])} | "
            f"未实现 {_money(totals['unrealized_pnl'])} | "
            f"总收益 {_money(totals['total_pnl'])} ({_pct(totals['total_return_pct'])})"
        ),
        (
            f"对比 10 万本金: 盈利率 {_pct(reporting.get('principal_return_pct') or 0.0)} | "
            f"当日盈亏 {_money(reporting.get('daily_pnl') or 0.0)}"
            + (f" | {daily_note}" if daily_note else "")
        ),
        (
            f"风控: 最多持仓 {_max_positions_text(strategy['constraints'].get('max_positions'))} | "
            f"单票上限 {float(strategy['constraints'].get('max_single_position_pct', 0)) * 100:.0f}% | "
            f"每手 {strategy['constraints'].get('lot_size')} 股"
        ),
        "",
        "持仓:",
    ]

    if strategy["positions"]:
        for item in strategy["positions"]:
            lines.append(
                (
                    f"- {item['symbol']} {item.get('name') or ''} | "
                    f"{item['quantity']} 股 | 可卖 {int(item.get('sellable_quantity') or 0)} | "
                    f"T+1 冻结 {int(item.get('t1_blocked_quantity') or 0)} | "
                    f"成本 {_money(item['avg_cost'])} | "
                    f"现价 {_money(item['latest_price'])} | "
                    f"浮盈 {_money(item['unrealized_pnl'])} ({_pct(item['unrealized_return_pct'])})"
                ).strip()
            )
    else:
        lines.append("- 当前空仓")

    if strategy.get("quote_warnings"):
        lines.extend(["", "行情提醒:"])
        for item in strategy["quote_warnings"]:
            lines.append(f"- {item['symbol']} 使用回退估值 | {item['error']}")
    return "\n".join(lines)


def _leaderboard_prompt(summary: dict[str, Any], leaderboard: list[dict[str, Any]]) -> str:
    strategy_count = int(summary.get("strategy_count") or 0)
    principal_total = DEFAULT_FIXED_PRINCIPAL * strategy_count
    principal_return_pct = (
        (safe_float(summary.get("equity")) / principal_total - 1.0) * 100.0
        if principal_total
        else 0.0
    )
    lines = [
        (
            f"模拟盘总览: 策略 {summary['strategy_count']} 个 | "
            f"总资产 {_money(summary['equity'])} | "
            f"总收益 {_money(summary['total_pnl'])} ({_pct(summary['total_return_pct'])})"
        )
        + f" | 对比总本金 {_pct(principal_return_pct)}",
        "",
        "策略排行:",
    ]
    if leaderboard:
        for index, item in enumerate(leaderboard, start=1):
            lines.append(
                (
                    f"- {index}. {item['display_name']} ({item['strategy_id']}) | "
                    f"{item['mechanism']} | 资产 {_money(item['equity'])} | "
                    f"收益 {_money(item['total_pnl'])} ({_pct(item['total_return_pct'])}) | "
                    f"持仓 {item['positions_count']} 只"
                )
            )
    else:
        lines.append("- 还没有任何策略账户")
    return "\n".join(lines)


def _history_prompt(strategy: dict[str, Any], orders: list[dict[str, Any]]) -> str:
    lines = [
        _strategy_prompt(strategy),
        "",
        "最近成交:",
    ]
    if orders:
        for order in orders:
            lines.append(
                (
                    f"- {order['filled_at']} | {order['side'].upper()} {order['symbol']} | "
                    f"{order['quantity']} 股 @ {_money(order['fill_price'])} | "
                    f"现金变化 {_money(order['net_cash_flow'])}"
                )
            )
    else:
        lines.append("- 暂无成交记录")
    return "\n".join(lines)


def _order_prompt(order: dict[str, Any], strategy: dict[str, Any]) -> str:
    side = "买入" if order["side"] == "buy" else "卖出"
    lines = [
        (
            f"已{side}: {order['symbol']} {order.get('name') or ''} | "
            f"{order['quantity']} 股 @ {_money(order['fill_price'])}"
        ).strip(),
        (
            f"成交金额: {_money(order['gross_amount'])} | "
            f"费用: {_money(order['fees']['total'])} | "
            f"现金变化: {_money(order['net_cash_flow'])}"
        ),
    ]
    if order["side"] == "sell":
        lines.append(f"本次已实现收益: {_money(order['realized_pnl'])}")
    lines.extend(["", _strategy_prompt(strategy)])
    return "\n".join(lines)


def build_ai_paper_trading_context(
    result: dict[str, Any],
    *,
    performance_root: str | Path | None = None,
    trade_date: str | None = None,
) -> dict[str, Any]:
    context = dict(result)
    action = result["action"]
    if performance_root is None:
        performance_root = Path(result.get("store_path") or DEFAULT_STATE_PATH).parent.parent / "performance"
    if not trade_date:
        trade_date = str(result.get("executed_at") or "")[:10]

    if result.get("strategy"):
        strategy = dict(result["strategy"])
        strategy["reporting"] = build_strategy_reporting(
            strategy,
            trade_date=trade_date or "",
            performance_root=performance_root,
            fixed_principal=DEFAULT_FIXED_PRINCIPAL,
        )
        context["strategy"] = strategy

    if action in {"configure_strategy", "buy", "sell", "status"} and result.get("strategy"):
        if action in {"buy", "sell"} and result.get("order"):
            context["prompt_context"] = _order_prompt(result["order"], context["strategy"])
        else:
            context["prompt_context"] = _strategy_prompt(context["strategy"])
        return context

    if action == "status":
        context["prompt_context"] = _leaderboard_prompt(
            result["summary"],
            result.get("leaderboard", []),
        )
        return context

    if action == "history":
        context["prompt_context"] = _history_prompt(
            result["strategy"],
            result.get("orders", []),
        )
        return context

    context["prompt_context"] = ""
    return context


def run_ai_paper_trading_command(
    command: dict[str, Any],
    *,
    state_path: str | Path = DEFAULT_STATE_PATH,
    quote_provider: QuoteProvider | None = None,
) -> dict[str, Any]:
    engine = PaperTradingEngine(
        state_path=state_path,
        quote_provider=quote_provider,
    )
    result = engine.handle_command(command)
    performance_root = Path(state_path).parent.parent / "performance"
    return build_ai_paper_trading_context(
        result,
        performance_root=performance_root,
        trade_date=str(result.get("executed_at") or "")[:10],
    )


def get_ai_paper_trading_context(
    strategy_id: str | None = None,
    *,
    state_path: str | Path = DEFAULT_STATE_PATH,
    quote_provider: QuoteProvider | None = None,
) -> dict[str, Any]:
    command: dict[str, Any] = {"action": "status"}
    if strategy_id:
        command["strategy_id"] = strategy_id
    return run_ai_paper_trading_command(
        command,
        state_path=state_path,
        quote_provider=quote_provider,
    )


__all__ = [
    "build_ai_paper_trading_context",
    "get_ai_paper_trading_context",
    "run_ai_paper_trading_command",
]
