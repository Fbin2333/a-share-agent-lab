"""
主选股轻量监督层。

职责：
- 读取 run_auto / run_phase 结果与 agent schedule_state
- 输出健康摘要，不参与实际交易决策
- 识别 error / blocked / 疑似错过窗口 / 等待重试 等状态
"""

from __future__ import annotations

import json
from datetime import datetime, time
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT

SEVERITY_ORDER = {"info": 0, "warn": 1, "critical": 2}
_DYNAMIC_AGENT_IDS = {"chain"}


def _parse_iso(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value))
    except Exception:
        return None


def _pick_severity(items: Sequence[Mapping[str, Any]]) -> str:
    level = "info"
    for item in items:
        current = str(item.get("severity") or "info")
        if SEVERITY_ORDER.get(current, 0) > SEVERITY_ORDER.get(level, 0):
            level = current
    return level


def _supervisor_paths(runtime_root: Path, trade_date: str) -> tuple[Path, Path]:
    daily = runtime_root / "supervisor" / trade_date / "summary.json"
    latest = runtime_root / "supervisor" / "latest_summary.json"
    return daily, latest


def _save_summary(runtime_root: Path, trade_date: str, payload: Mapping[str, Any]) -> None:
    daily, latest = _supervisor_paths(runtime_root, trade_date)
    for path in (daily, latest):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")


def _evaluate_agent_schedule(schedule: Mapping[str, Any], *, now: datetime) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    agent_id = str(schedule.get("agent_id") or "")
    status = str(schedule.get("status") or "")
    current_phase = str(schedule.get("current_phase") or schedule.get("phase") or "")
    next_phase = str(schedule.get("next_phase") or "")
    next_run_at = _parse_iso(schedule.get("next_run_at"))
    blocking_reason = str(schedule.get("blocking_reason") or schedule.get("public_summary") or "")

    if status == "error":
        findings.append(
            {
                "agent_id": agent_id,
                "severity": "critical",
                "kind": "agent_error",
                "summary": f"{agent_id} 当前 {current_phase} 异常：{blocking_reason or '未提供原因'}",
            }
        )
    elif status == "blocked":
        findings.append(
            {
                "agent_id": agent_id,
                "severity": "warn",
                "kind": "agent_blocked",
                "summary": f"{agent_id} 当前 {current_phase} 阻塞：{blocking_reason or '等待前置条件'}",
            }
        )

    if agent_id in _DYNAMIC_AGENT_IDS:
        if next_phase and not next_run_at and status not in {"ok", "missing"}:
            findings.append(
                {
                    "agent_id": agent_id,
                    "severity": "warn",
                    "kind": "missing_next_run_at",
                    "summary": f"{agent_id} 已给出下一步 {next_phase}，但缺少 next_run_at。",
                }
            )
        if next_run_at is not None and now > next_run_at:
            overdue_minutes = int((now - next_run_at).total_seconds() // 60)
            if overdue_minutes >= 5:
                findings.append(
                    {
                        "agent_id": agent_id,
                        "severity": "warn",
                        "kind": "schedule_overdue",
                        "summary": f"{agent_id} 下一步 {next_phase or '待定'} 已过期 {overdue_minutes} 分钟，疑似未按时续跑。",
                    }
                )
        local_now = now.timetz().replace(tzinfo=None)
        if status == "ok" and current_phase == "selection" and local_now >= time(14, 45) and next_phase in {"review", "close_review_prep"}:
            findings.append(
                {
                    "agent_id": agent_id,
                    "severity": "warn",
                    "kind": "late_progression",
                    "summary": f"{agent_id} 已到临近收盘仍停留在 {current_phase} -> {next_phase}，建议检查补跑是否及时。",
                }
            )
    return findings


def summarize_main_selection_supervision(
    payload: Mapping[str, Any],
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    now: datetime | None = None,
) -> dict[str, Any]:
    runtime_root = Path(runtime_root)
    current = now or datetime.now().astimezone()
    trade_date = str(payload.get("trade_date") or current.date().isoformat())
    schedules = list(payload.get("agent_schedules") or [])
    findings: list[dict[str, Any]] = []
    for schedule in schedules:
        findings.extend(_evaluate_agent_schedule(schedule, now=current))
    severity = _pick_severity(findings)
    headline = {
        "critical": "主选股监督发现关键异常",
        "warn": "主选股监督发现需关注信号",
        "info": "主选股监督正常",
    }[severity]
    schedule_lines = [
        f"{str(item.get('agent_name') or item.get('agent_id') or 'unknown')} | {str(item.get('status') or 'missing')} | 当前 {str(item.get('current_phase') or '无')} | 下一步 {str(item.get('next_phase') or '无')} @ {str(item.get('next_run_at') or '待定')}"
        for item in schedules
    ]
    if findings:
        prompt_context = headline + "\n- " + "\n- ".join(str(item.get("summary") or "") for item in findings)
        if schedule_lines:
            prompt_context += "\n当前调度:\n- " + "\n- ".join(schedule_lines)
    else:
        prompt_context = headline + "\n- 当前未发现调度卡死、异常或明显错过窗口。"
        if schedule_lines:
            prompt_context += "\n当前调度:\n- " + "\n- ".join(schedule_lines)
    result = {
        "interface_version": "selection-supervisor/v1",
        "trade_date": trade_date,
        "generated_at": current.isoformat(timespec="seconds"),
        "severity": severity,
        "headline": headline,
        "finding_count": len(findings),
        "findings": findings,
        "agent_schedules": schedules,
        "prompt_context": prompt_context,
    }
    _save_summary(runtime_root, trade_date, result)
    return result


__all__ = ["summarize_main_selection_supervision"]
