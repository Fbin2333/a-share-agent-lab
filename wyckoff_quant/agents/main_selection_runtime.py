"""Runtime persistence for main-selection agents."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_contracts import (
    AgentPhaseResult,
    DEFAULT_RUNTIME_ROOT,
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _trade_date() -> str:
    return datetime.now().astimezone().date().isoformat()


class AgentRuntimeStore:
    def __init__(self, root: str | Path = DEFAULT_RUNTIME_ROOT) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _agent_phase_path(self, agent_id: str, trade_date: str, phase: str) -> Path:
        return self.root / "agents" / agent_id / trade_date / f"{phase}.json"

    def _agent_latest_path(self, agent_id: str, phase: str) -> Path:
        return self.root / "agents" / agent_id / f"latest_{phase}.json"

    def _public_phase_path(self, trade_date: str, phase: str) -> Path:
        return self.root / "public" / trade_date / f"{phase}.json"

    def _public_latest_path(self, phase: str) -> Path:
        return self.root / "public" / f"latest_{phase}.json"

    def _active_experiments_path(self, agent_id: str) -> Path:
        return self.root / "agents" / agent_id / "active_experiments.json"

    def _agent_evolution_rejection_log_path(self, agent_id: str) -> Path:
        return self.root / "agents" / agent_id / "evolution_rejections.jsonl"

    def _agent_state_path(self, agent_id: str, state_name: str) -> Path:
        return self.root / "agents" / agent_id / f"{state_name}.json"

    def _agent_schedule_state_path(self, agent_id: str, trade_date: str) -> Path:
        return self.root / "agents" / agent_id / trade_date / "schedule_state.json"

    def _agent_latest_schedule_state_path(self, agent_id: str) -> Path:
        return self.root / "agents" / agent_id / "latest_schedule_state.json"

    def save_agent_result(self, result: AgentPhaseResult, *, update_schedule: bool = True) -> Path:
        phase_path = self._agent_phase_path(result.agent_id, result.trade_date, result.phase)
        latest_path = self._agent_latest_path(result.agent_id, result.phase)
        for path in (phase_path, latest_path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(result.to_private_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        if update_schedule:
            schedule_payload = {
                "agent_id": result.agent_id,
                "agent_name": result.agent_name,
                "trade_date": result.trade_date,
                "generated_at": result.generated_at,
                "status": result.status,
                "current_phase": result.current_phase or result.phase,
                "next_phase": result.next_phase,
                "next_run_at": result.next_run_at,
                "blocking_reason": result.blocking_reason,
                "required_inputs": list(result.required_inputs),
                "data_requests": [dict(item) for item in result.data_requests],
                "public_summary": result.public_summary,
            }
            for path in (
                self._agent_schedule_state_path(result.agent_id, result.trade_date),
                self._agent_latest_schedule_state_path(result.agent_id),
            ):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps(schedule_payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        if result.evolution.get("shadow_agents"):
            self._save_experiments_merged(
                result.agent_id,
                result.evolution.get("shadow_agents", []),
                started_at=result.trade_date,
            )
        return phase_path

    def _save_experiments_merged(
        self,
        agent_id: str,
        new_specs: Sequence[Mapping[str, Any]],
        *,
        started_at: str | None = None,
    ) -> Path:
        """
        将新的 shadow 规格与现有实验合并后保存。

        规则：
        - 首次出现的 shadow：自动添加 started_at = today, retired = False
        - 已有记录：保留 started_at 和 retired 状态，仅更新 config_overrides 等动态字段
        - agent 生成的 spec 无需包含 started_at / retired，由此方法统一管理
        - 只允许注册表里的 generation=0 且 can_branch=True 的主策写入安全参数 shadow；
          越权、未知参数、代码/Provider 类修改一律拒绝并写入 rejection log
        """
        started_at_value = started_at or _trade_date()
        existing = self.load_active_experiments(agent_id)
        from wyckoff_quant.core.agent_evolution_guard import merge_valid_shadow_specs

        merged, rejections = merge_valid_shadow_specs(
            agent_id,
            existing,
            new_specs,
            started_at=started_at_value,
        )
        if rejections:
            path = self._agent_evolution_rejection_log_path(agent_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                for item in rejections:
                    fh.write(
                        json.dumps(
                            {
                                "agent_id": agent_id,
                                "generated_at": _now_iso(),
                                "rejection": item,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
        return self.save_active_experiments(agent_id, merged)

    def load_agent_result(
        self,
        agent_id: str,
        trade_date: str,
        phase: str,
    ) -> AgentPhaseResult | None:
        path = self._agent_phase_path(agent_id, trade_date, phase)
        if not path.exists():
            return None
        return AgentPhaseResult.from_dict(
            json.loads(path.read_text(encoding="utf-8"))
        )

    def agent_phase_completed(self, agent_id: str, trade_date: str, phase: str) -> bool:
        return self._agent_phase_path(agent_id, trade_date, phase).exists()

    def save_public_summary(
        self,
        trade_date: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> Path:
        phase_path = self._public_phase_path(trade_date, phase)
        latest_path = self._public_latest_path(phase)
        for path in (phase_path, latest_path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(dict(payload), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return phase_path

    def load_public_summary(
        self,
        phase: str,
        trade_date: str | None = None,
    ) -> dict[str, Any] | None:
        path = (
            self._public_phase_path(trade_date, phase)
            if trade_date
            else self._public_latest_path(phase)
        )
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def load_agent_schedule_state(
        self,
        agent_id: str,
        trade_date: str | None = None,
    ) -> dict[str, Any] | None:
        path = (
            self._agent_schedule_state_path(agent_id, trade_date)
            if trade_date
            else self._agent_latest_schedule_state_path(agent_id)
        )
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def phase_completed(self, trade_date: str, phase: str) -> bool:
        return self._public_phase_path(trade_date, phase).exists()

    def save_active_experiments(
        self,
        agent_id: str,
        experiments: Sequence[Mapping[str, Any]],
    ) -> Path:
        path = self._active_experiments_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"experiments": list(experiments)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def load_active_experiments(self, agent_id: str) -> list[dict[str, Any]]:
        path = self._active_experiments_path(agent_id)
        if not path.exists():
            return []
        payload = json.loads(path.read_text(encoding="utf-8"))
        return [dict(item) for item in payload.get("experiments", []) or []]

    def save_agent_state(
        self,
        agent_id: str,
        state_name: str,
        payload: Mapping[str, Any],
    ) -> Path:
        path = self._agent_state_path(agent_id, state_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def load_agent_state(
        self,
        agent_id: str,
        state_name: str,
    ) -> dict[str, Any] | None:
        path = self._agent_state_path(agent_id, state_name)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


__all__ = ["AgentRuntimeStore"]
