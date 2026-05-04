"""
给项目脚本、OpenClaw 和 Codex 使用的正式选股推荐流程。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from wyckoff_quant.data import TonghuashunScreenerProvider
from wyckoff_quant.interfaces.ai_stock_context import get_ai_stock_context

DEFAULT_BASE_QUERIES = (
    "今日涨停",
    "近20日涨幅大于10%",
    "价升量涨",
    "平台突破",
    "股价创60日新高",
    "均线多头排列",
)
DEFAULT_EXTRA_QUERIES = (
    "个股热度排名小于100",
    "近5日跑赢大盘5%",
    "主力净流入大于5000",
    "成交额大于10亿",
    "总市值大于100亿",
)
DEFAULT_SHAPE_IDS = (4,)


def _now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ensure_unique_strings(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _local_context_score(context: dict[str, Any] | None) -> tuple[float, dict[str, Any]]:
    if not context:
        return 0.0, {
            "score": 0.0,
            "bullish_tags": [],
            "watch_tags": [],
            "risk_tags": [],
            "latest_news_titles": [],
            "latest_notice_titles": [],
        }

    signals = context.get("signals", {})
    bullish = signals.get("bullish_tags", [])
    watch = signals.get("watch_tags", [])
    risk = signals.get("risk_tags", [])
    news = context.get("latest_news", [])
    notices = context.get("latest_notices", [])

    score = (
        len(bullish) * 3.0
        + len(watch) * 1.0
        - len(risk) * 4.0
        + min(len(news), 3) * 1.0
        + min(len(notices), 2) * 1.0
    )
    summary = {
        "score": round(score, 2),
        "bullish_tags": [item.get("name") for item in bullish if item.get("name")],
        "watch_tags": [item.get("name") for item in watch if item.get("name")],
        "risk_tags": [item.get("name") for item in risk if item.get("name")],
        "latest_news_titles": [item.get("title") for item in news[:2] if item.get("title")],
        "latest_notice_titles": [
            item.get("title") for item in notices[:2] if item.get("title")
        ],
    }
    return score, summary


def _selection_logic(entry: dict[str, Any]) -> str:
    parts = [
        f"主筛命中{entry['base_hit_count']}项: {', '.join(entry['base_hits'])}",
    ]
    if entry["extra_hits"]:
        parts.append(f"强化条件命中{entry['extra_hit_count']}项: {', '.join(entry['extra_hits'])}")
    local_summary = entry.get("local_context_summary") or {}
    bullish_tags = local_summary.get("bullish_tags") or []
    risk_tags = local_summary.get("risk_tags") or []
    if bullish_tags:
        parts.append(f"本地偏多标签: {', '.join(bullish_tags[:3])}")
    if risk_tags:
        parts.append(f"本地风险标签: {', '.join(risk_tags[:3])}")
    return "；".join(parts)


def _recommendation_prompt(result: dict[str, Any], *, max_candidates: int = 8) -> str:
    lines = [
        f"生成时间: {result['generated_at']}",
        f"推荐流程版本: {result['interface_version']}",
        f"主筛条件: {', '.join(result['pipeline']['base_queries'])}",
    ]
    if result["pipeline"]["shape_strategies"]:
        labels = []
        for item in result["pipeline"]["shape_strategies"]:
            labels.append(str(item.get("name") or item.get("strategy_id")))
        lines.append(f"形态策略: {', '.join(labels)}")
    lines.append(f"强化条件: {', '.join(result['pipeline']['extra_queries'])}")
    lines.append(f"入围阈值: 主筛至少命中 {result['pipeline']['min_base_hits']} 项")
    lines.append("")

    recommendations = result["recommendations"]
    if recommendations["main_pick"]:
        main_pick = recommendations["main_pick"]
        lines.append(f"主推: {main_pick['symbol']}")
        lines.append(f"主推理由: {main_pick['selection_logic']}")
    else:
        lines.append("主推: 无")

    backups = recommendations["backup_picks"]
    if backups:
        lines.append("备选:")
        for item in backups:
            lines.append(f"- {item['symbol']} | {item['selection_logic']}")
    else:
        lines.append("备选: 无")

    lines.append("")
    lines.append("候选池:")
    for item in result["candidates"][:max_candidates]:
        lines.append(
            f"- {item['rank']}. {item['symbol']} | 总分 {item['ranking_score']:.1f} | "
            f"主筛 {item['base_hit_count']} | 强化 {item['extra_hit_count']} | "
            f"本地 {item['local_context_score']:.1f}"
        )
    if not result["candidates"]:
        lines.append("- 无候选")
    return "\n".join(lines)


def generate_stock_recommendations(
    *,
    provider: TonghuashunScreenerProvider | None = None,
    base_queries: Iterable[str] | None = DEFAULT_BASE_QUERIES,
    extra_queries: Iterable[str] | None = DEFAULT_EXTRA_QUERIES,
    shape_ids: Iterable[int] | None = DEFAULT_SHAPE_IDS,
    limit_per_query: int = 120,
    min_base_hits: int = 3,
    top_n: int = 8,
    backup_count: int = 2,
    include_local_context: bool = True,
    refresh_ui: bool = False,
    local_context_limit: int = 8,
) -> dict[str, Any]:
    provider = provider or TonghuashunScreenerProvider()
    normalized_base_queries = _ensure_unique_strings(base_queries or DEFAULT_BASE_QUERIES)
    normalized_extra_queries = _ensure_unique_strings(extra_queries or DEFAULT_EXTRA_QUERIES)
    normalized_shape_ids = list(
        dict.fromkeys(int(value) for value in (shape_ids or DEFAULT_SHAPE_IDS))
    )

    candidates: dict[str, dict[str, Any]] = {}
    shape_meta_map: dict[int, dict[str, Any]] = {}

    for query in normalized_base_queries:
        result = provider.search_by_query(query, limit=limit_per_query)
        for item in result.get("candidates", []):
            symbol = item.get("symbol") or item.get("code")
            if not symbol:
                continue
            entry = candidates.setdefault(
                symbol,
                {
                    "symbol": symbol,
                    "code": item.get("code"),
                    "exchange": item.get("exchange"),
                    "market_label": item.get("market_label"),
                    "base_hits": [],
                    "extra_hits": [],
                    "shape_hits": [],
                    "local_context": None,
                    "local_context_score": 0.0,
                    "local_context_summary": None,
                },
            )
            entry["base_hits"].append(query)

    for strategy_id in normalized_shape_ids:
        result = provider.search_by_shape(strategy_id, limit=limit_per_query)
        strategy = result.get("strategy") or {"strategy_id": strategy_id}
        shape_meta_map[int(strategy_id)] = strategy
        shape_label = f"shape:{strategy.get('name') or strategy_id}"
        for item in result.get("candidates", []):
            symbol = item.get("symbol") or item.get("code")
            if not symbol:
                continue
            entry = candidates.setdefault(
                symbol,
                {
                    "symbol": symbol,
                    "code": item.get("code"),
                    "exchange": item.get("exchange"),
                    "market_label": item.get("market_label"),
                    "base_hits": [],
                    "extra_hits": [],
                    "shape_hits": [],
                    "local_context": None,
                    "local_context_score": 0.0,
                    "local_context_summary": None,
                },
            )
            entry["base_hits"].append(shape_label)
            entry["shape_hits"].append(shape_label)

    shortlist = [
        entry
        for entry in candidates.values()
        if len(entry["base_hits"]) >= min_base_hits
    ]

    for query in normalized_extra_queries:
        result = provider.search_by_query(query, limit=max(limit_per_query * 2, 200))
        matched = {
            item.get("symbol") or item.get("code")
            for item in result.get("candidates", [])
        }
        for entry in shortlist:
            if entry["symbol"] in matched:
                entry["extra_hits"].append(query)

    shortlist.sort(
        key=lambda item: (
            -len(item["base_hits"]),
            -len(item["extra_hits"]),
            item["symbol"],
        )
    )

    if include_local_context:
        for entry in shortlist[: max(top_n, local_context_limit)]:
            try:
                context = get_ai_stock_context(
                    entry["code"],
                    refresh_ui=refresh_ui,
                    include_probe_result=False,
                )
            except Exception as exc:
                entry["local_context"] = {"error": str(exc)}
                entry["local_context_score"] = 0.0
                entry["local_context_summary"] = {"error": str(exc)}
                continue

            score, summary = _local_context_score(context)
            entry["local_context"] = context
            entry["local_context_score"] = round(score, 2)
            entry["local_context_summary"] = summary

    for entry in shortlist:
        entry["base_hit_count"] = len(entry["base_hits"])
        entry["extra_hit_count"] = len(entry["extra_hits"])
        entry["ranking_score"] = round(
            entry["base_hit_count"] * 12.0
            + entry["extra_hit_count"] * 9.0
            + float(entry.get("local_context_score") or 0.0),
            2,
        )
        entry["technical_score"] = round(
            max(
                35.0,
                min(
                    98.0,
                    45.0
                    + entry["base_hit_count"] * 9.0
                    + entry["extra_hit_count"] * 5.0
                    + max(float(entry.get("local_context_score") or 0.0), 0.0),
                ),
            ),
            1,
        )
        entry["selection_logic"] = _selection_logic(entry)

    shortlist.sort(
        key=lambda item: (
            -item["ranking_score"],
            -item["base_hit_count"],
            -item["extra_hit_count"],
            item["symbol"],
        )
    )

    candidates_output: list[dict[str, Any]] = []
    for index, entry in enumerate(shortlist[:top_n], start=1):
        role = "watch"
        if index == 1:
            role = "main"
        elif index <= backup_count + 1:
            role = "backup"
        candidate = {
            "rank": index,
            "role": role,
            "symbol": entry["symbol"],
            "code": entry["code"],
            "exchange": entry.get("exchange"),
            "market_label": entry.get("market_label"),
            "ranking_score": entry["ranking_score"],
            "technical_score": entry["technical_score"],
            "base_hit_count": entry["base_hit_count"],
            "extra_hit_count": entry["extra_hit_count"],
            "base_hits": entry["base_hits"],
            "extra_hits": entry["extra_hits"],
            "shape_hits": entry["shape_hits"],
            "local_context_score": entry["local_context_score"],
            "local_context_summary": entry.get("local_context_summary"),
            "selection_logic": entry["selection_logic"],
        }
        candidates_output.append(candidate)

    project_candidates = [
        {
            "code": item["code"],
            "name": item["symbol"],
            "technical_score": item["technical_score"],
            "selection_logic": item["selection_logic"],
            "market_label": item["market_label"],
            "symbol": item["symbol"],
            "recommendation_role": item["role"],
        }
        for item in candidates_output
    ]

    result = {
        "interface_version": "ths-recommendation/v1",
        "generated_at": _now_local(),
        "pipeline": {
            "base_queries": normalized_base_queries,
            "extra_queries": normalized_extra_queries,
            "shape_strategies": [
                shape_meta_map.get(strategy_id, {"strategy_id": strategy_id})
                for strategy_id in normalized_shape_ids
            ],
            "limit_per_query": limit_per_query,
            "min_base_hits": min_base_hits,
            "include_local_context": include_local_context,
            "refresh_ui": refresh_ui,
        },
        "candidates": candidates_output,
        "recommendations": {
            "main_pick": candidates_output[0] if candidates_output else None,
            "backup_picks": candidates_output[1 : backup_count + 1],
        },
        "project_candidates": project_candidates,
    }
    result["prompt_context"] = _recommendation_prompt(result)
    return result


def build_ai_stock_recommendation_context(
    recommendation_result: dict[str, Any],
    *,
    max_candidates: int = 8,
) -> dict[str, Any]:
    context = {
        "interface_version": recommendation_result.get("interface_version"),
        "generated_at": recommendation_result.get("generated_at"),
        "pipeline": recommendation_result.get("pipeline"),
        "recommendations": recommendation_result.get("recommendations"),
        "candidates": recommendation_result.get("candidates", [])[:max_candidates],
    }
    context["prompt_context"] = _recommendation_prompt(
        {
            **recommendation_result,
            "candidates": recommendation_result.get("candidates", [])[:max_candidates],
        },
        max_candidates=max_candidates,
    )
    return context


def get_ai_stock_recommendation_context(**kwargs: Any) -> dict[str, Any]:
    result = generate_stock_recommendations(**kwargs)
    return build_ai_stock_recommendation_context(result)
