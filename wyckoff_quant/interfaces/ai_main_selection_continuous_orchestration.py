"""Stable interface for no-side-effect continuous execution orchestration."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
    ORCHESTRATION_MODE_DRY_RUN_ONLY,
    build_continuous_execution_orchestration_result,
)


CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION = (
    "main-selection-continuous-execution-orchestration-command/v1"
)
ORCHESTRATION_ACTION_BUILD = "orchestrate_continuous_execution"
ORCHESTRATION_ACTION_ALIASES = {
    ORCHESTRATION_ACTION_BUILD,
    "build_continuous_execution_orchestration",
    "build_continuous_execution_orchestration_result",
    "continuous_execution_orchestration",
}


def _normalize_action(value: Any) -> str:
    action = str(value or ORCHESTRATION_ACTION_BUILD).strip().lower()
    if action not in ORCHESTRATION_ACTION_ALIASES:
        raise ValueError(f"unsupported orchestration action: {action}")
    return ORCHESTRATION_ACTION_BUILD


def _json_value_from_file(path_value: Any, *, field_name: str) -> Any:
    path = Path(str(path_value)).expanduser()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"{field_name} 文件不存在或不可读取。") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} 文件内容必须是合法 JSON。") from exc


def _is_private_or_path_like(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    lowered = text.lower()
    private_markers = (
        "selection_agents/agents",
        "selection_agents\\agents",
        "/agents/",
        "\\agents\\",
        "private",
        "raw_",
        "raw-",
        "snapshot",
        "phase_payload",
        "runtime_root",
        "state_path",
        "event_id",
        ".json",
        ".jsonl",
    )
    path_markers = ("/", "\\", "~", "://")
    return any(marker in lowered for marker in private_markers) or any(
        marker in text for marker in path_markers
    )


def _public_text(value: Any, *, limit: int = 120, default: str = "") -> str:
    text = str(value or "").strip()
    fallback = str(default or "").strip()
    if not text or _is_private_or_path_like(text):
        return fallback[:limit]
    lowered = text.lower()
    private_markers = (
        "private_thesis",
        "private_notes",
        "raw_snapshot",
        "raw_live_snapshot",
        "raw_market_snapshot",
        "candidate metadata",
    )
    if any(marker in lowered for marker in private_markers):
        return fallback[:limit]
    return text[:limit]


def _public_label(value: Any, *, default: str = "") -> str:
    text = _public_text(value, limit=80, default=default)
    if not text:
        return str(default or "")[:80]
    safe = "".join(
        char
        for char in text
        if char.isalnum() or char in {"_", "-", "."}
    ).strip("._-")
    return (safe or str(default or ""))[:80]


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


def _optional_json_value_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> Any | None:
    return _json_value_from_command(
        command,
        inline_keys=inline_keys,
        file_keys=file_keys,
        field_name=field_name,
    )


def format_continuous_execution_orchestration_prompt(
    result: Mapping[str, Any],
) -> str:
    handoff = (
        result.get("execution_handoff")
        if isinstance(result.get("execution_handoff"), Mapping)
        else {}
    )
    rehearsal = (
        result.get("rehearsal_report")
        if isinstance(result.get("rehearsal_report"), Mapping)
        else {}
    )
    candidate_counts = (
        rehearsal.get("candidate_counts")
        if isinstance(rehearsal.get("candidate_counts"), Mapping)
        else {}
    )
    status_counts = (
        result.get("status_counts")
        if isinstance(result.get("status_counts"), Mapping)
        else {}
    )
    side_effect_policy = (
        result.get("side_effect_policy")
        if isinstance(result.get("side_effect_policy"), Mapping)
        else {}
    )
    side_effects_enabled = any(
        bool(value)
        for key, value in side_effect_policy.items()
        if key != "mode"
    )
    lines = [
        f"连续执行 orchestration {_public_text(result.get('trade_date'), limit=32)}",
        (
            f"模式: {_public_label(result.get('mode'), default=ORCHESTRATION_MODE_DRY_RUN_ONLY)} | "
            f"execution_authorized={bool(handoff.get('execution_authorized'))} | "
            f"side_effects={'enabled' if side_effects_enabled else 'none'}"
        ),
        (
            f"候选: {candidate_counts.get('total') or 0} | "
            f"executable: {status_counts.get('executable') or 0} | "
            f"queued: {status_counts.get('queued') or 0} | "
            f"blocked: {status_counts.get('blocked') or 0} | "
            f"skipped: {status_counts.get('skipped') or 0}"
        ),
        (
            f"handoff: authorized={bool(handoff.get('execution_authorized'))} | "
            f"reason={_public_label(handoff.get('reason_code'), default='-')}"
        ),
    ]
    refs = [
        ref
        for ref in handoff.get("candidate_refs") or []
        if isinstance(ref, Mapping)
    ][:10]
    if refs:
        lines.append("可执行候选预览:")
    for ref in refs:
        lines.append(
            "- "
            f"{_public_label(ref.get('agent_id'), default='-')} "
            f"{_public_label(ref.get('symbol'), default='-')} "
            f"{_public_label(ref.get('entry_plan'), default='-')} "
            f"status={_public_label(ref.get('status'), default='-')}"
        )
    return "\n".join(lines)


def run_ai_main_selection_continuous_orchestration_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path | None = None,
    **_: Any,
) -> dict[str, Any]:
    del runtime_root
    payload = dict(command or {})
    action = _normalize_action(payload.get("action"))
    phase_payloads = _optional_json_value_from_command(
        payload,
        inline_keys=("phase_payloads", "phase_payload", "public_phase_payload"),
        file_keys=(
            "phase_payloads_file",
            "phase_payload_file",
            "public_phase_payload_file",
        ),
        field_name="phase_payload",
    )
    execution_bridge_phase_results = _optional_json_value_from_command(
        payload,
        inline_keys=(
            "execution_bridge_phase_results",
            "execution_bridge_phase_result",
            "phase_results",
            "phase_result",
        ),
        file_keys=(
            "execution_bridge_phase_results_file",
            "execution_bridge_phase_result_file",
            "phase_results_file",
            "phase_result_file",
        ),
        field_name="execution_bridge_phase_result",
    )
    proposal_requests = _optional_json_value_from_command(
        payload,
        inline_keys=("proposal_requests", "proposal_request", "requests"),
        file_keys=(
            "proposal_requests_file",
            "proposal_request_file",
            "requests_file",
        ),
        field_name="proposal_requests",
    )
    actor_events = _optional_json_value_from_command(
        payload,
        inline_keys=("actor_events", "actor_event", "event_payload", "event"),
        file_keys=(
            "actor_events_file",
            "actor_event_file",
            "event_payload_file",
            "event_file",
        ),
        field_name="actor_events",
    )
    account_context = _optional_mapping_from_command(
        payload,
        inline_keys=("account_context", "public_account_context"),
        file_keys=("account_context_file", "public_account_context_file"),
        field_name="account_context",
    )

    result = build_continuous_execution_orchestration_result(
        mode=str(payload.get("mode") or ORCHESTRATION_MODE_DRY_RUN_ONLY),
        phase_payloads=phase_payloads,
        execution_bridge_phase_results=execution_bridge_phase_results,
        proposal_requests=proposal_requests,
        actor_events=actor_events,
        account_context=account_context,
        trade_date=str(payload.get("trade_date") or ""),
        generated_at=str(payload.get("generated_at") or ""),
        now=payload.get("now"),
        request_source=str(payload.get("request_source") or "orchestration"),
        proposal_status=str(payload.get("proposal_status") or "preview"),
        enable_continuous_execution=bool(payload.get("enable_continuous_execution")),
    )
    prompt_context = format_continuous_execution_orchestration_prompt(result)
    handoff = result.get("execution_handoff")
    if not isinstance(handoff, Mapping):
        handoff = {}
    rehearsal = result.get("rehearsal_report")
    if not isinstance(rehearsal, Mapping):
        rehearsal = {}
    return {
        "interface_version": (
            CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION
        ),
        "action": action,
        "orchestration_interface_version": (
            CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION
        ),
        "mode": result.get("mode") or ORCHESTRATION_MODE_DRY_RUN_ONLY,
        "trade_date": result.get("trade_date") or "",
        "generated_at": result.get("generated_at") or "",
        "execution_authorized": bool(handoff.get("execution_authorized")),
        "handoff_reason_code": handoff.get("reason_code") or "",
        "candidate_counts": rehearsal.get("candidate_counts") or {},
        "status_counts": result.get("status_counts") or {},
        "side_effect_policy": result.get("side_effect_policy") or {},
        "orchestration_result": result,
        "prompt_context": prompt_context,
    }


__all__ = [
    "CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION",
    "ORCHESTRATION_ACTION_ALIASES",
    "ORCHESTRATION_ACTION_BUILD",
    "format_continuous_execution_orchestration_prompt",
    "run_ai_main_selection_continuous_orchestration_command",
]
