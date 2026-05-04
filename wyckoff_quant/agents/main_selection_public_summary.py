"""Public summary and prompt rendering for main-selection agents."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_contracts import (
    CLOSE_REVIEW_PREP_PHASE,
    _safe_float,
)


def summarize_single_stock_analyses(
    results: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    counts = {key: 0 for key in ("bullish", "watch", "cautious", "bearish", "error")}
    top_agent_id: str | None = None
    top_score = float("-inf")
    for item in results:
        stance = str(item.get("stance") or "error")
        counts.setdefault(stance, 0)
        counts[stance] += 1
        if str(item.get("status") or "ok") != "ok":
            continue
        score = _safe_float(item.get("score"))
        confidence = _safe_float(item.get("confidence"))
        composite = score + confidence * 10.0
        if composite > top_score:
            top_score = composite
            top_agent_id = str(item.get("agent_id") or "")

    overall_stance = "cautious"
    overall_label = "整体谨慎"
    if counts["bullish"] >= 3 and counts["bearish"] == 0:
        overall_stance = "bullish"
        overall_label = "整体偏多"
    elif counts["bearish"] >= 2 and counts["bullish"] == 0:
        overall_stance = "bearish"
        overall_label = "整体回避"
    elif counts["bullish"] >= 1 and (counts["watch"] + counts["cautious"] + counts["bearish"]) >= 1:
        overall_stance = "mixed"
        overall_label = "观点分歧"
    elif counts["watch"] >= 2 and counts["bearish"] == 0:
        overall_stance = "watch"
        overall_label = "先观察"

    headline = (
        f"{len(results)} 个主策里，"
        f"{counts['bullish']} 个偏多、{counts['watch']} 个观察、"
        f"{counts['cautious']} 个谨慎、{counts['bearish']} 个回避。"
        f"综合判断：{overall_label}。"
    )
    return {
        "overall_stance": overall_stance,
        "overall_label": overall_label,
        "headline": headline,
        "stance_counts": counts,
        "top_agent_id": top_agent_id,
    }


def build_single_stock_analysis_prompt(payload: Mapping[str, Any]) -> str:
    stock = dict(payload.get("stock") or {})
    summary = dict(payload.get("summary") or {})
    name = str(stock.get("name") or stock.get("symbol") or stock.get("code") or "未知股票")
    lines = [
        f"股票: {name} {stock.get('code') or stock.get('symbol') or ''}".strip(),
        f"汇总: {summary.get('headline') or '暂无汇总'}",
        "",
    ]
    for item in payload.get("results", []) or []:
        lines.extend(
            [
                f"{item.get('agent_id')} | {item.get('agent_name')} | {item.get('stance_label')}",
                f"结论: {item.get('conclusion')}",
                f"理由: {item.get('brief_reason')}",
                f"风险: {item.get('risk_warning')}",
                "",
            ]
        )
    return "\n".join(lines).strip()


def build_main_selection_prompt_context(payload: Mapping[str, Any]) -> str:
    if payload.get("mode") == "auto":
        executed = payload.get("executed_phases", []) or []
        schedules = payload.get("agent_schedules", []) or []
        if not executed:
            if not schedules:
                return "当前没有到达需要自动执行的主选股阶段。"
            lines = ["当前没有到达需要自动执行的主选股阶段。"]
            for item in schedules:
                next_phase = item.get("next_phase") or "无"
                next_run_at = item.get("next_run_at") or "待定"
                reason = item.get("blocking_reason") or item.get("public_summary") or "无"
                lines.append(
                    f"- {item.get('agent_name')} | 当前 {item.get('current_phase') or '未启动'} | "
                    f"下一步 {next_phase} @ {next_run_at} | {reason}"
                )
            return "\n".join(lines)
        lines = [
            f"自动执行完成: {', '.join(executed)}",
            *(build_main_selection_prompt_context(item) for item in payload.get("results", []) or []),
        ]
        for item in schedules:
            if not item.get("next_phase") and not item.get("blocking_reason"):
                continue
            lines.append(
                f"- 调度 | {item.get('agent_name')} | 当前 {item.get('current_phase') or '未知'} | "
                f"下一步 {item.get('next_phase') or '无'} @ {item.get('next_run_at') or '无'}"
            )
        return "\n".join(lines)

    if payload.get("action") == "get_trade_plan":
        lines = [f"交易日: {payload.get('trade_date')}"]
        for item in payload.get("results", []) or []:
            lines.append(
                f"- {item.get('agent_name')} | {item.get('active_phase')} | "
                f"{item.get('buy_direction')} | {item.get('strategy_summary')}"
            )
        return "\n".join(lines)

    lines = [
        f"阶段: {payload.get('phase')}",
        f"交易日: {payload.get('trade_date')}",
    ]
    if payload.get("phase") == CLOSE_REVIEW_PREP_PHASE:
        lines.append("说明: 14:00 仅做资讯预取和候选整理，不执行买卖。")
    for agent_result in payload.get("results", []) or []:
        schedule_text = ""
        if agent_result.get("next_phase") or agent_result.get("blocking_reason"):
            schedule_text = (
                f" | next={agent_result.get('next_phase') or '无'}"
                f" @ {agent_result.get('next_run_at') or '待定'}"
            )
        lines.append(
            f"- {agent_result.get('agent_name')} | {agent_result.get('public_summary')}{schedule_text}"
        )
        for candidate in agent_result.get("candidates", [])[:3]:
            lines.append(
                "  "
                f"{candidate.get('rank')}. {candidate.get('symbol')} | "
                f"{candidate.get('entry_plan')} | 分数 {candidate.get('score')}"
            )
    return "\n".join(lines)


__all__ = [
    "build_main_selection_prompt_context",
    "build_single_stock_analysis_prompt",
    "summarize_single_stock_analyses",
]
