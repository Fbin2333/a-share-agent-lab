"""Stable interface for continuous-execution rehearsal dry runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
    build_continuous_execution_rehearsal_report,
)


CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION = (
    "main-selection-continuous-execution-rehearsal-command/v1"
)
REHEARSAL_ACTION_BUILD = "build_continuous_execution_rehearsal"
REHEARSAL_ACTION_ALIASES = {
    REHEARSAL_ACTION_BUILD,
    "build_continuous_execution_rehearsal_report",
    "continuous_execution_rehearsal",
    "rehearsal_report",
}


def _normalize_action(value: Any) -> str:
    action = str(value or REHEARSAL_ACTION_BUILD).strip().lower()
    if action not in REHEARSAL_ACTION_ALIASES:
        raise ValueError(f"unsupported rehearsal action: {action}")
    return REHEARSAL_ACTION_BUILD


def _json_value_from_file(path_value: Any, *, field_name: str) -> Any:
    path = Path(str(path_value)).expanduser()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"{field_name} 文件不存在或不可读取。") from exc
    except PermissionError as exc:
        raise ValueError(f"{field_name} 文件不存在或不可读取。") from exc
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


def _rehearsal_raw_input_present(command: Mapping[str, Any]) -> bool:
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
        "account_context",
        "public_account_context",
        "account_context_file",
        "public_account_context_file",
    }
    return any(command.get(key) not in ("", None) for key in keys)


def _rehearsal_snapshot_input_present(command: Mapping[str, Any]) -> bool:
    keys = {
        "readiness_snapshot",
        "public_readiness_snapshot",
        "readiness_snapshot_file",
        "public_readiness_snapshot_file",
    }
    return any(command.get(key) not in ("", None) for key in keys)


def format_continuous_execution_rehearsal_prompt(report: Mapping[str, Any]) -> str:
    status_counts = (
        report.get("status_counts")
        if isinstance(report.get("status_counts"), Mapping)
        else {}
    )
    reason_counts = (
        report.get("reason_counts")
        if isinstance(report.get("reason_counts"), Mapping)
        else {}
    )
    candidate_counts = (
        report.get("candidate_counts")
        if isinstance(report.get("candidate_counts"), Mapping)
        else {}
    )
    market = report.get("market") if isinstance(report.get("market"), Mapping) else {}
    lines = [
        f"连续执行 rehearsal {report.get('trade_date') or ''}",
        (
            f"模式: {report.get('mode') or 'dry_run_rehearsal'} | "
            f"overall_status={report.get('overall_status') or 'empty'}"
        ),
        (
            f"候选: {candidate_counts.get('total') or 0} | "
            f"would_execute: {status_counts.get('executable') or 0} | "
            f"queued: {status_counts.get('queued') or 0} | "
            f"blocked: {status_counts.get('blocked') or 0} | "
            f"skipped: {status_counts.get('skipped') or 0}"
        ),
        (
            f"市场: trade_day={bool(market.get('trade_day'))} | "
            f"trading_session={bool(market.get('trading_session'))} | "
            f"session={market.get('session_state') or '-'}"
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
        for item in report.get("item_summaries") or []
        if isinstance(item, Mapping)
    ][:10]
    if items:
        lines.append("候选演练:")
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


def run_ai_main_selection_rehearsal_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path | None = None,
    **_: Any,
) -> dict[str, Any]:
    del runtime_root
    payload = dict(command or {})
    action = _normalize_action(payload.get("action"))
    has_readiness_snapshot = _rehearsal_snapshot_input_present(payload)
    has_raw_input = _rehearsal_raw_input_present(payload)
    if not has_readiness_snapshot and not has_raw_input:
        raise ValueError("rehearsal 需要 readiness_snapshot、phase_payload 或 proposal_requests。")
    if has_readiness_snapshot and has_raw_input:
        raise ValueError(
            "readiness_snapshot 不能和 phase_payload/proposal_requests/account_context 同时传。"
        )

    readiness_snapshot = _optional_mapping_from_command(
        payload,
        inline_keys=("readiness_snapshot", "public_readiness_snapshot"),
        file_keys=("readiness_snapshot_file", "public_readiness_snapshot_file"),
        field_name="readiness_snapshot",
    )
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

    report = build_continuous_execution_rehearsal_report(
        phase_payload=phase_payload,
        proposal_requests=proposal_requests,
        readiness_snapshot=readiness_snapshot,
        account_context=account_context,
        trade_date=str(payload.get("trade_date") or ""),
        generated_at=str(payload.get("generated_at") or ""),
        now=payload.get("now"),
    )
    prompt_context = format_continuous_execution_rehearsal_prompt(report)
    return {
        "interface_version": CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
        "action": action,
        "rehearsal_interface_version": (
            CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION
        ),
        "trade_date": report.get("trade_date") or "",
        "generated_at": report.get("generated_at") or "",
        "overall_status": report.get("overall_status") or "",
        "candidate_counts": report.get("candidate_counts") or {},
        "status_counts": report.get("status_counts") or {},
        "reason_counts": report.get("reason_counts") or {},
        "rehearsal_report": report,
        "report": report,
        "prompt_context": prompt_context,
    }


__all__ = [
    "CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION",
    "REHEARSAL_ACTION_BUILD",
    "REHEARSAL_ACTION_ALIASES",
    "format_continuous_execution_rehearsal_prompt",
    "run_ai_main_selection_rehearsal_command",
]
