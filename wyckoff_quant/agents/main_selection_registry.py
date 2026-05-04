"""Runtime registry for instantiated main-selection agents."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.agent_class_registry import build_legacy_id_map
from wyckoff_quant.agents.main_selection_contracts import (
    AgentPhaseResult,
    INTRADAY_CHECK_PHASE,
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class MainSelectionAgentRegistry:
    def __init__(self, *, aliases: Mapping[str, str] | None = None) -> None:
        self._agents: dict[str, Any] = {}
        self._aliases = dict(aliases or build_legacy_id_map())

    def register(self, agent: Any) -> None:
        self._agents[agent.agent_id] = agent

    def list_agents(self) -> list[Any]:
        return list(self._agents.values())

    def resolve(self, agent_ids: Sequence[str] | None = None) -> list[Any]:
        if not agent_ids:
            return self.list_agents()
        resolved: list[Any] = []
        missing: list[str] = []
        seen: set[str] = set()
        for item in agent_ids:
            raw_agent_id = str(item or "").strip()
            normalized = self._aliases.get(raw_agent_id, raw_agent_id)
            agent = self._agents.get(normalized)
            if agent is None:
                missing.append(raw_agent_id)
                continue
            if normalized in seen:
                continue
            seen.add(normalized)
            resolved.append(agent)
        if missing:
            raise ValueError(f"未知 agent_id: {', '.join(missing)}")
        return resolved

    def run_intraday_phase(
        self,
        *,
        trade_date: str,
        store: Any,
        quota_root: str | Path | None = None,
    ) -> list[AgentPhaseResult]:
        """为所有已注册 agent 执行盘中检查阶段。"""
        from wyckoff_quant.core.intraday_quota import IntradayQuotaManager

        results: list[AgentPhaseResult] = []
        for agent in self._agents.values():
            quota = IntradayQuotaManager(
                agent.agent_id,
                runtime_root=quota_root or store.root.parent,
                trade_date=trade_date,
            )
            try:
                result = agent.run_intraday_check(
                    trade_date=trade_date,
                    store=store,
                    quota=quota,
                )
                results.append(result)
            except Exception as exc:
                results.append(
                    AgentPhaseResult(
                        agent_id=agent.agent_id,
                        agent_name=agent.agent_name,
                        phase=INTRADAY_CHECK_PHASE,
                        trade_date=trade_date,
                        generated_at=_now_iso(),
                        status="error",
                        public_summary="盘中检查执行失败",
                        candidates=[],
                        metadata={"error": str(exc)},
                    )
                )
        return results


__all__ = ["MainSelectionAgentRegistry"]
