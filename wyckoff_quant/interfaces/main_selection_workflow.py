"""
主选股 workflow 的兼容接口。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from wyckoff_quant.agents.main_selection_agents import (
    DEFAULT_RUNTIME_ROOT,
    MainSelectionOrchestrator,
    PHASE_ALIAS,
)


def _normalize_phase(phase: str) -> str:
    normalized = PHASE_ALIAS.get(str(phase or "").strip().lower())
    if not normalized:
        raise ValueError(f"不支持的 phase: {phase}")
    return normalized


def run_main_selection_workflow(
    phase: str,
    *,
    trade_date: str | None = None,
    agent_ids: Sequence[str] | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
) -> dict[str, Any]:
    orchestrator = MainSelectionOrchestrator(runtime_root=runtime_root)
    return orchestrator.run_phase(
        _normalize_phase(phase),
        trade_date=trade_date,
        agent_ids=agent_ids,
    )


def run_main_selection_workflow_auto(
    *,
    agent_ids: Sequence[str] | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
) -> dict[str, Any]:
    orchestrator = MainSelectionOrchestrator(runtime_root=runtime_root)
    return orchestrator.run_auto(agent_ids=agent_ids)


def get_main_selection_public_summary(
    phase: str,
    *,
    trade_date: str | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
) -> dict[str, Any] | None:
    normalized_phase = {
        "selection": "selection",
        "review": "review",
        "ten_am_review": "review",
        "close_review_prep": "close_review_prep",
        "pre_close_prep": "close_review_prep",
        "close_review": "close_review",
        "pre_close_review": "close_review",
        "reflection": "reflection",
        "night_review": "reflection",
    }.get(str(phase), str(phase))
    target = Path(runtime_root) / "public"
    candidates: list[Path] = []
    if trade_date:
        candidates.append(target / trade_date / f"{normalized_phase}.json")
        if normalized_phase == "review":
            candidates.append(target / trade_date / "ten_am_review.json")
        if normalized_phase == "close_review_prep":
            candidates.append(target / trade_date / "pre_close_prep.json")
        if normalized_phase == "close_review":
            candidates.append(target / trade_date / "pre_close_review.json")
        if normalized_phase == "reflection":
            candidates.append(target / trade_date / "night_review.json")
    else:
        candidates.append(target / f"latest_{normalized_phase}.json")
        if normalized_phase == "review":
            candidates.append(target / "latest_ten_am_review.json")
        if normalized_phase == "close_review_prep":
            candidates.append(target / "latest_pre_close_prep.json")
        if normalized_phase == "close_review":
            candidates.append(target / "latest_pre_close_review.json")
        if normalized_phase == "reflection":
            candidates.append(target / "latest_night_review.json")
    for path in candidates:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    return None


__all__ = [
    "get_main_selection_public_summary",
    "run_main_selection_workflow",
    "run_main_selection_workflow_auto",
]
