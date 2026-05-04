"""
面向脚本和 AI 的主选股 agent 兼容接口。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from wyckoff_quant.agents.main_selection_agents import (
    DEFAULT_RUNTIME_ROOT,
    AgentRuntimeStore,
    MainSelectionOrchestrator,
    build_default_main_selection_registry,
    PHASE_ALIAS,
)


def _normalize_phase(phase: str) -> str:
    normalized = PHASE_ALIAS.get(str(phase or "").strip().lower())
    if not normalized:
        raise ValueError(f"不支持的 phase: {phase}")
    return normalized


def list_selection_agents(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    include_shadow: bool = True,
    registry=None,
    **kwargs: Any,
) -> dict[str, Any]:
    resolved_registry = registry or build_default_main_selection_registry(
        runtime_root=runtime_root,
        include_shadow=include_shadow,
        **kwargs,
    )
    agents = resolved_registry.list_agents()
    if not include_shadow:
        agents = [item for item in agents if not item.is_shadow]

    payload = {
        "interface_version": "selection-agents-registry/v1",
        "runtime_root": str(runtime_root),
        "agents": [item.describe() for item in agents],
    }
    payload["prompt_context"] = "\n".join(
        [
            f"- {item['display_name']} ({item['agent_id']}) | {item['mechanism']} | shadow={item['is_shadow']}"
            for item in payload["agents"]
        ]
    )
    return payload


def run_selection_agents_phase(
    phase: str,
    *,
    trade_date: str | None = None,
    agent_ids: Sequence[str] | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    include_shadow: bool = True,
    orchestrator: MainSelectionOrchestrator | None = None,
    registry=None,
    **kwargs: Any,
) -> dict[str, Any]:
    normalized_phase = _normalize_phase(phase)
    if orchestrator is None:
        store = AgentRuntimeStore(runtime_root)
        resolved_registry = registry or build_default_main_selection_registry(
            runtime_root=runtime_root,
            include_shadow=include_shadow,
            **kwargs,
        )
        if not include_shadow:
            from wyckoff_quant.agents.main_selection_agents import MainSelectionAgentRegistry

            filtered_registry = MainSelectionAgentRegistry()
            for agent in resolved_registry.list_agents():
                if not agent.is_shadow:
                    filtered_registry.register(agent)
            resolved_registry = filtered_registry
        orchestrator = MainSelectionOrchestrator(
            registry=resolved_registry,
            store=store,
        )
    return orchestrator.run_phase(
        normalized_phase,
        trade_date=trade_date,
        agent_ids=agent_ids,
    )
