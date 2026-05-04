"""Stable interface for continuous-execution readiness dry runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
    build_continuous_execution_readiness_snapshot,
)


CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION = (
    "main-selection-continuous-execution-readiness-command/v1"
)
READINESS_ACTION_BUILD = "build_continuous_execution_readiness"
READINESS_ACTION_ALIASES = {
    READINESS_ACTION_BUILD,
    "build_continuous_execution_readiness_snapshot",
    "continuous_execution_readiness",
    "readiness_snapshot",
}


def _normalize_action(value: Any) -> str:
    action = str(value or READINESS_ACTION_BUILD).strip().lower()
    if action not in READINESS_ACTION_ALIASES:
        raise ValueError(f"unsupported readiness action: {action}")
    return READINESS_ACTION_BUILD


def _json_value_from_file(path_value: Any, *, field_name: str) -> Any:
    path = Path(str(path_value)).expanduser()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("输入文件不存在或不可读取。") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} 文件内容必须是合法 JSON。") from exc


def _json_value_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> Any | None:
    inline_values = [
        command[key]
        for key in inline_keys
        if key in command and command[key] not in ("", None)
    ]
    file_values = [
        command[key]
        for key in file_keys
        if key in command and command[key] not in ("", None)
    ]
    if inline_values and file_values:
        raise ValueError(f"{field_name} 只能传 JSON payload 或 file 其中一种。")
    if file_values:
        return _json_value_from_file(file_values[0], field_name=field_name)
    if not inline_values:
        return None
    payload = inline_values[0]
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{field_name} 必须是合法 JSON。") from exc
    return payload


def _optional_mapping_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> dict[str, Any] | None:
    payload = _json_value_from_command(
        command,
        inline_keys=inline_keys,
        file_keys=file_keys,
        field_name=field_name,
    )
    if payload is None:
        return None
    if not isinstance(payload, Mapping):
        raise ValueError(f"{field_name} 必须是 JSON object。")
    return dict(payload)


def _optional_proposal_requests_from_command(
    command: Mapping[str, Any],
) -> Any | None:
    return _json_value_from_command(
        command,
        inline_keys=("proposal_requests", "proposal_request", "requests"),
        file_keys=(
            "proposal_requests_file",
            "proposal_request_file",
            "requests_file",
        ),
        field_name="proposal_requests",
    )


def _readiness_input_present(command: Mapping[str, Any]) -> bool:
    keys = {
        "phase_payload",
        "public_phase_payload",
        "phase_payload_file",
        "public_phase_payload_file",
        "proposal_requests",
        "proposal_request",
        "requests",
        "proposal_requests_file",
        "proposal_request_file",
        "requests_file",
    }
    return any(command.get(key) not in ("", None) for key in keys)


def format_continuous_execution_readiness_prompt(snapshot: Mapping[str, Any]) -> str:
    status_counts = (
        snapshot.get("status_counts")
        if isinstance(snapshot.get("status_counts"), Mapping)
        else {}
    )
    reason_counts = (
        snapshot.get("reason_counts")
        if isinstance(snapshot.get("reason_counts"), Mapping)
        else {}
    )
    market = snapshot.get("market") if isinstance(snapshot.get("market"), Mapping) else {}
    lines = [
        f"连续执行 readiness {snapshot.get('trade_date') or ''}",
        f"模式: {snapshot.get('mode') or 'dry_run_readiness'}",
        (
            f"候选: {snapshot.get('candidate_count') or 0} | "
            f"executable: {status_counts.get('executable') or 0} | "
            f"queued: {status_counts.get('queued') or 0} | "
            f"blocked: {status_counts.get('blocked') or 0} | "
            f"skipped: {status_counts.get('skipped') or 0}"
        ),
        (
            f"市场: trade_day={bool(market.get('trade_day'))} | "
            f"trading_session={bool(market.get('trading_session'))}"
        ),
    ]
    if reason_counts:
        reason_text = ", ".join(
            f"{reason}={count}"
            for reason, count in sorted(reason_counts.items())
        )
        lines.append(f"原因: {reason_text}")

    items = [
        item
        for item in snapshot.get("items") or []
        if isinstance(item, Mapping)
    ][:10]
    if items:
        lines.append("候选明细:")
    for item in items:
        lines.append(
            "- "
            f"{item.get('agent_id') or '-'} "
            f"{item.get('symbol') or '-'} "
            f"{item.get('entry_plan') or '-'} "
            f"{item.get('status') or '-'} "
            f"reason={item.get('reason_code') or '-'}"
        )
    return "\n".join(lines)


def run_ai_main_selection_readiness_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path | None = None,
    **_: Any,
) -> dict[str, Any]:
    del runtime_root
    payload = dict(command or {})
    action = _normalize_action(payload.get("action"))
    if not _readiness_input_present(payload):
        raise ValueError("readiness 需要 phase_payload 或 proposal_requests。")

    phase_payload = _optional_mapping_from_command(
        payload,
        inline_keys=("phase_payload", "public_phase_payload"),
        file_keys=("phase_payload_file", "public_phase_payload_file"),
        field_name="phase_payload",
    )
    proposal_requests = _optional_proposal_requests_from_command(payload)
    account_context = _optional_mapping_from_command(
        payload,
        inline_keys=("account_context", "public_account_context"),
        file_keys=("account_context_file", "public_account_context_file"),
        field_name="account_context",
    )

    snapshot = build_continuous_execution_readiness_snapshot(
        phase_payload=phase_payload,
        proposal_requests=proposal_requests,
        account_context=account_context,
        trade_date=str(payload.get("trade_date") or ""),
        generated_at=str(payload.get("generated_at") or ""),
        now=payload.get("now"),
    )
    prompt_context = format_continuous_execution_readiness_prompt(snapshot)
    return {
        "interface_version": CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION,
        "action": action,
        "readiness_interface_version": CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
        "trade_date": snapshot.get("trade_date") or "",
        "generated_at": snapshot.get("generated_at") or "",
        "candidate_count": snapshot.get("candidate_count") or 0,
        "status_counts": snapshot.get("status_counts") or {},
        "reason_counts": snapshot.get("reason_counts") or {},
        "readiness_snapshot": snapshot,
        "snapshot": snapshot,
        "prompt_context": prompt_context,
    }


__all__ = [
    "CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION",
    "READINESS_ACTION_BUILD",
    "READINESS_ACTION_ALIASES",
    "format_continuous_execution_readiness_prompt",
    "run_ai_main_selection_readiness_command",
]
