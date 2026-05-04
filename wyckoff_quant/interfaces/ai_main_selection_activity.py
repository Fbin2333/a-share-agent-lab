"""Stable interface for main-selection strategy activity read models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_read_model import (
    MainSelectionStrategyActivityReadModel,
    format_strategy_activity_prompt,
)


ACTIVITY_COMMAND_INTERFACE_VERSION = "main-selection-activity-command/v1"


def build_latest_strategy_activity(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    trade_date: str | None = None,
    limit: int = 100,
    save: bool = False,
) -> dict[str, Any]:
    read_model = MainSelectionStrategyActivityReadModel(root=runtime_root)
    if save:
        return read_model.save_latest_activity(trade_date, limit=limit)
    return read_model.build_latest_activity(trade_date, limit=limit)


def get_latest_strategy_activity(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
) -> dict[str, Any] | None:
    return MainSelectionStrategyActivityReadModel(root=runtime_root).load_latest_activity()


def format_latest_strategy_activity_prompt(payload: dict[str, Any]) -> str:
    return format_strategy_activity_prompt(payload)


def run_ai_main_selection_activity_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
) -> dict[str, Any]:
    payload = dict(command or {})
    action = str(payload.get("action") or "build_latest_activity")
    trade_date = payload.get("trade_date")
    limit = int(payload.get("limit") or 100)
    save = bool(payload.get("save"))

    if action == "build_latest_activity":
        activity = build_latest_strategy_activity(
            runtime_root=runtime_root,
            trade_date=str(trade_date) if trade_date else None,
            limit=limit,
            save=save,
        )
    elif action == "get_latest_activity":
        activity = get_latest_strategy_activity(runtime_root=runtime_root)
        if activity is None and bool(payload.get("build_if_missing")):
            activity = build_latest_strategy_activity(
                runtime_root=runtime_root,
                trade_date=str(trade_date) if trade_date else None,
                limit=limit,
                save=save,
            )
    else:
        raise ValueError(f"unsupported main selection activity action: {action}")

    prompt_context = (
        format_latest_strategy_activity_prompt(activity)
        if activity
        else "当前没有主策活动流。"
    )
    return {
        "interface_version": ACTIVITY_COMMAND_INTERFACE_VERSION,
        "action": action,
        "trade_date": str((activity or {}).get("trade_date") or trade_date or ""),
        "latest_strategy_activity": activity,
        "activity": activity,
        "prompt_context": prompt_context,
    }


__all__ = [
    "ACTIVITY_COMMAND_INTERFACE_VERSION",
    "build_latest_strategy_activity",
    "format_latest_strategy_activity_prompt",
    "get_latest_strategy_activity",
    "run_ai_main_selection_activity_command",
]
