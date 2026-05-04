"""
给 OpenClaw / Codex / 其他 AI 使用的同花顺选股上下文接口。
"""

from __future__ import annotations

from typing import Any

from wyckoff_quant.data.tonghuashun_screener_provider import (
    TonghuashunScreenerProvider,
)


def _candidate_line(item: dict[str, Any]) -> str:
    market = item.get("market_label") or "未知市场"
    return f"- #{item['rank']} {item['symbol']} ({market})"


def build_ai_screener_context(
    screener_result: dict[str, Any],
    *,
    max_candidates: int = 20,
) -> dict[str, Any]:
    candidates = screener_result.get("candidates", [])[:max_candidates]
    context = {
        "interface_version": "ai-screener-context/v1",
        "source": screener_result.get("source"),
        "query": screener_result.get("query"),
        "strategy": screener_result.get("strategy"),
        "total": screener_result.get("total", len(candidates)),
        "candidates": candidates,
    }

    lines = []
    if context["query"]:
        lines.append(f"条件选股: {context['query']}")
    if context["strategy"]:
        strategy = context["strategy"]
        lines.append(
            f"形态选股: {strategy.get('name') or strategy.get('strategy_id')} "
            f"({strategy.get('label') or '未知分类'})"
        )
        if strategy.get("summary"):
            lines.append(f"策略说明: {strategy['summary']}")
    lines.append(f"候选数量: {context['total']}")
    lines.append("Top candidates:")
    if candidates:
        lines.extend(_candidate_line(item) for item in candidates)
    else:
        lines.append("- 无候选结果")

    context["prompt_context"] = "\n".join(lines)
    return context


def get_ai_screener_context_by_query(
    query: str,
    *,
    provider: TonghuashunScreenerProvider | None = None,
    limit: int = 50,
    max_candidates: int = 20,
) -> dict[str, Any]:
    provider = provider or TonghuashunScreenerProvider()
    result = provider.search_by_query(query, limit=limit)
    return build_ai_screener_context(result, max_candidates=max_candidates)


def get_ai_screener_context_by_shape(
    *,
    strategy_id: int | None = None,
    strategy_name: str | None = None,
    provider: TonghuashunScreenerProvider | None = None,
    limit: int = 50,
    max_candidates: int = 20,
) -> dict[str, Any]:
    provider = provider or TonghuashunScreenerProvider()
    if strategy_id is not None:
        result = provider.search_by_shape(strategy_id, limit=limit)
    elif strategy_name:
        result = provider.search_by_shape_name(strategy_name, limit=limit)
    else:
        raise ValueError("strategy_id 和 strategy_name 至少提供一个")
    return build_ai_screener_context(result, max_candidates=max_candidates)
