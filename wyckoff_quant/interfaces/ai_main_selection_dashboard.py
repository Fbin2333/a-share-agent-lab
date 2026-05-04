"""Stable interface for read-only main-selection dashboard snapshots."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_dashboard import (
    DEFAULT_DASHBOARD_ACTIVITY_LIMIT,
    DEFAULT_DASHBOARD_POSITION_SCOPE,
    build_main_selection_dashboard_snapshot,
)
from wyckoff_quant.agents.main_selection_dashboard_bundle import (
    DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
    export_main_selection_dashboard_web_bundle,
)
from wyckoff_quant.agents.main_selection_events import (
    EVENT_STREAM,
    INTENT_STREAM,
    REJECTION_STREAM,
)
from wyckoff_quant.agents.main_selection_read_model import (
    READ_MODEL_INTERFACE_VERSION,
    MainSelectionStrategyActivityReadModel,
)
from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH
from wyckoff_quant.interfaces.ai_main_positions import (
    SCOPE_ALL,
    SCOPE_MAIN,
    SCOPE_REGISTERED,
)


DASHBOARD_COMMAND_INTERFACE_VERSION = "main-selection-dashboard-command/v1"
DASHBOARD_ACTION_BUILD = "build_dashboard_snapshot"
DASHBOARD_ACTION_GET = "get_dashboard_snapshot"
DASHBOARD_ACTION_EXPORT_BUNDLE = "export_dashboard_web_bundle"
DASHBOARD_ACTION_ALIASES = {
    DASHBOARD_ACTION_BUILD: DASHBOARD_ACTION_BUILD,
    DASHBOARD_ACTION_GET: DASHBOARD_ACTION_GET,
    "dashboard_snapshot": DASHBOARD_ACTION_BUILD,
    DASHBOARD_ACTION_EXPORT_BUNDLE: DASHBOARD_ACTION_EXPORT_BUNDLE,
    "build_dashboard_web_bundle": DASHBOARD_ACTION_EXPORT_BUNDLE,
    "dashboard_web_bundle": DASHBOARD_ACTION_EXPORT_BUNDLE,
    "export_web_bundle": DASHBOARD_ACTION_EXPORT_BUNDLE,
}
DASHBOARD_ACTIVITY_CACHE_BUILD = "build"
DASHBOARD_ACTIVITY_CACHE_CACHED = "cached"
DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE = "build_and_save"
VALID_DASHBOARD_ACTIVITY_CACHE_MODES = {
    DASHBOARD_ACTIVITY_CACHE_BUILD,
    DASHBOARD_ACTIVITY_CACHE_CACHED,
    DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
}
VALID_DASHBOARD_POSITION_SCOPES = {SCOPE_MAIN, SCOPE_REGISTERED, SCOPE_ALL}

SelectionAgentsGetter = Callable[..., dict[str, Any]]


def _normalize_action(value: Any) -> str:
    action = str(value or DASHBOARD_ACTION_BUILD).strip().lower()
    if action not in DASHBOARD_ACTION_ALIASES:
        raise ValueError(f"unsupported dashboard action: {action}")
    return DASHBOARD_ACTION_ALIASES[action]


def _normalize_activity_cache_mode(value: Any, *, action: str) -> str:
    default = (
        DASHBOARD_ACTIVITY_CACHE_CACHED
        if action == DASHBOARD_ACTION_GET
        else DASHBOARD_ACTIVITY_CACHE_BUILD
    )
    normalized = str(value or default).strip().lower().replace("-", "_")
    aliases = {
        "live": DASHBOARD_ACTIVITY_CACHE_BUILD,
        "rebuild": DASHBOARD_ACTIVITY_CACHE_BUILD,
        "cache": DASHBOARD_ACTIVITY_CACHE_CACHED,
        "latest": DASHBOARD_ACTIVITY_CACHE_CACHED,
        "save": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
        "build_save": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
        "build_and_cache": DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
    }
    normalized = aliases.get(normalized, normalized)
    if normalized not in VALID_DASHBOARD_ACTIVITY_CACHE_MODES:
        raise ValueError(f"unsupported dashboard activity_cache_mode: {value}")
    return normalized


def _normalize_limit(value: Any) -> int:
    try:
        limit = int(value or DEFAULT_DASHBOARD_ACTIVITY_LIMIT)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"dashboard limit must be an integer: {value}") from exc
    if limit <= 0:
        raise ValueError("dashboard limit must be positive")
    return limit


def _normalize_position_scope(value: Any) -> str:
    scope = str(value or DEFAULT_DASHBOARD_POSITION_SCOPE).strip().lower()
    if scope not in VALID_DASHBOARD_POSITION_SCOPES:
        raise ValueError(f"unsupported dashboard position_scope: {value}")
    return scope


def _path_from_command(
    command: Mapping[str, Any],
    *,
    keys: tuple[str, ...],
    default: str | Path,
) -> Path:
    for key in keys:
        value = command.get(key)
        if value not in ("", None):
            return Path(str(value)).expanduser()
    return Path(default)


def _optional_output_dir_from_command(command: Mapping[str, Any]) -> Path | None:
    for key in (
        "bundle_output_dir",
        "web_bundle_output_dir",
        "bundle_out",
        "output_dir",
    ):
        value = command.get(key)
        if value not in ("", None):
            return Path(str(value)).expanduser()
    return None


def _load_json_mapping_file(path_text: Any) -> dict[str, Any]:
    path = Path(str(path_text)).expanduser()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("dashboard input file is missing or unreadable") from exc
    if not isinstance(payload, Mapping):
        raise ValueError(f"dashboard JSON file must contain an object: {path.name}")
    return dict(payload)


def _load_json_value_file(path_text: Any) -> Any:
    path = Path(str(path_text)).expanduser()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("dashboard input file is missing or unreadable") from exc


def _optional_mapping(value: Any, *, field_name: str) -> dict[str, Any] | None:
    if value in ("", None):
        return None
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be an object")
    return dict(value)


def _resolve_direct_readiness_snapshot(command: Mapping[str, Any]) -> dict[str, Any] | None:
    direct = command.get("readiness_snapshot") or command.get(
        "continuous_execution_readiness"
    )
    direct_snapshot = _optional_mapping(direct, field_name="readiness_snapshot")
    if direct_snapshot is not None:
        return direct_snapshot
    snapshot_file = command.get("readiness_snapshot_file")
    if snapshot_file in ("", None):
        return None
    payload = _load_json_mapping_file(snapshot_file)
    nested = payload.get("readiness_snapshot")
    if isinstance(nested, Mapping):
        return dict(nested)
    return payload


def _resolve_rehearsal_snapshot(command: Mapping[str, Any]) -> dict[str, Any] | None:
    direct = command.get("rehearsal_snapshot") or command.get(
        "continuous_execution_rehearsal"
    )
    direct_snapshot = _optional_mapping(direct, field_name="rehearsal_snapshot")
    if direct_snapshot is not None:
        nested = direct_snapshot.get("rehearsal_snapshot")
        if isinstance(nested, Mapping):
            return dict(nested)
        report = direct_snapshot.get("report")
        if isinstance(report, Mapping):
            return dict(report)
        return direct_snapshot
    snapshot_file = command.get("rehearsal_snapshot_file")
    if snapshot_file in ("", None):
        return None
    payload = _load_json_mapping_file(snapshot_file)
    nested = payload.get("rehearsal_snapshot")
    if isinstance(nested, Mapping):
        return dict(nested)
    report = payload.get("report")
    if isinstance(report, Mapping):
        return dict(report)
    return payload


def _readiness_input_present(command: Mapping[str, Any]) -> bool:
    return any(
        command.get(key) not in ("", None)
        for key in (
            "readiness_phase_payload",
            "readiness_phase_payload_file",
            "readiness_proposal_requests",
            "readiness_proposal_requests_file",
        )
    )


def _resolve_readiness_snapshot(
    command: Mapping[str, Any],
    *,
    trade_date: str | None,
) -> dict[str, Any] | None:
    direct_snapshot = _resolve_direct_readiness_snapshot(command)
    if direct_snapshot is not None:
        return direct_snapshot
    if not _readiness_input_present(command):
        return None

    phase_payload = command.get("readiness_phase_payload")
    if (
        phase_payload in ("", None)
        and command.get("readiness_phase_payload_file") not in ("", None)
    ):
        phase_payload = _load_json_value_file(command.get("readiness_phase_payload_file"))
    proposal_requests = command.get("readiness_proposal_requests")
    if (
        proposal_requests in ("", None)
        and command.get("readiness_proposal_requests_file") not in ("", None)
    ):
        proposal_requests = _load_json_value_file(
            command.get("readiness_proposal_requests_file")
        )
    account_context = command.get("readiness_account_context")
    if (
        account_context in ("", None)
        and command.get("readiness_account_context_file") not in ("", None)
    ):
        account_context = _load_json_value_file(
            command.get("readiness_account_context_file")
        )

    if phase_payload not in ("", None) and not isinstance(phase_payload, Mapping):
        raise ValueError("readiness_phase_payload must be an object")
    if account_context not in ("", None) and not isinstance(account_context, Mapping):
        raise ValueError("readiness_account_context must be an object")

    from wyckoff_quant.agents.main_selection_readiness import (
        build_continuous_execution_readiness_snapshot,
    )

    return build_continuous_execution_readiness_snapshot(
        phase_payload=phase_payload if isinstance(phase_payload, Mapping) else None,
        proposal_requests=proposal_requests,
        account_context=account_context if isinstance(account_context, Mapping) else None,
        trade_date=str(command.get("readiness_trade_date") or trade_date or ""),
        generated_at=str(command.get("readiness_generated_at") or ""),
        now=command.get("readiness_now") or command.get("now"),
    )


def _empty_activity_payload(trade_date: str | None) -> dict[str, Any]:
    return {
        "interface_version": READ_MODEL_INTERFACE_VERSION,
        "trade_date": str(trade_date or ""),
        "stream_counts": {
            EVENT_STREAM: 0,
            INTENT_STREAM: 0,
            REJECTION_STREAM: 0,
        },
        "by_agent": {},
        "activity": [],
    }


def _resolve_activity_payload(
    *,
    read_model: MainSelectionStrategyActivityReadModel,
    trade_date: str | None,
    limit: int,
    activity_cache_mode: str,
    build_if_missing: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cache_info = {
        "mode": activity_cache_mode,
        "hit": False,
        "saved": False,
        "build_if_missing": bool(build_if_missing),
    }
    if activity_cache_mode == DASHBOARD_ACTIVITY_CACHE_BUILD:
        return None, cache_info
    if activity_cache_mode == DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE:
        cache_info["saved"] = True
        return read_model.save_latest_activity(trade_date, limit=limit), cache_info

    payload = read_model.load_latest_activity()
    if payload is not None:
        cache_info["hit"] = True
        return payload, cache_info
    if build_if_missing:
        return read_model.build_latest_activity(trade_date, limit=limit), cache_info
    return _empty_activity_payload(trade_date), cache_info


def format_main_selection_dashboard_prompt(snapshot: Mapping[str, Any]) -> str:
    health = snapshot.get("health") if isinstance(snapshot.get("health"), Mapping) else {}
    scheduler = snapshot.get("scheduler") if isinstance(snapshot.get("scheduler"), Mapping) else {}
    proposals = snapshot.get("proposals") if isinstance(snapshot.get("proposals"), Mapping) else {}
    readiness = snapshot.get("readiness") if isinstance(snapshot.get("readiness"), Mapping) else {}
    rehearsal = snapshot.get("rehearsal") if isinstance(snapshot.get("rehearsal"), Mapping) else {}
    positions = snapshot.get("positions") if isinstance(snapshot.get("positions"), Mapping) else {}
    pnl_totals = snapshot.get("pnl_totals") if isinstance(snapshot.get("pnl_totals"), Mapping) else {}
    counts = (
        snapshot.get("intent_rejection_counts")
        if isinstance(snapshot.get("intent_rejection_counts"), Mapping)
        else {}
    )
    lines = [
        f"主策 dashboard {snapshot.get('trade_date') or '-'}",
        (
            f"活动: {health.get('activity_count') or 0} | "
            f"scheduler: {scheduler.get('summary_count') or 0} | "
            f"proposal: {proposals.get('record_count') or 0}"
        ),
        (
            f"意图/拒绝: {counts.get('intent_count') or 0}/"
            f"{counts.get('rejection_count') or 0}"
        ),
        (
            f"持仓: {positions.get('count') or 0} | "
            f"总收益: {pnl_totals.get('total_pnl', 0)} | "
            f"收益率: {pnl_totals.get('total_return_pct', 0)}%"
        ),
    ]
    if readiness:
        status_counts = (
            readiness.get("status_counts")
            if isinstance(readiness.get("status_counts"), Mapping)
            else {}
        )
        lines.append(
            "readiness: "
            f"executable {status_counts.get('executable') or 0} | "
            f"queued {status_counts.get('queued') or 0} | "
            f"blocked {status_counts.get('blocked') or 0} | "
            f"skipped {status_counts.get('skipped') or 0}"
        )
        reason_items = [
            item
            for item in readiness.get("recent_reasons") or []
            if isinstance(item, Mapping)
        ][:5]
        if reason_items:
            lines.append("readiness reasons:")
        for item in reason_items:
            agent = item.get("agent_id") or "-"
            symbol = item.get("symbol") or "-"
            status = item.get("status") or "-"
            reason_code = item.get("reason_code") or "-"
            lines.append(f"- {status} {agent} {symbol} {reason_code}")
    if rehearsal:
        status_counts = (
            rehearsal.get("status_counts")
            if isinstance(rehearsal.get("status_counts"), Mapping)
            else {}
        )
        candidate_counts = (
            rehearsal.get("candidate_counts")
            if isinstance(rehearsal.get("candidate_counts"), Mapping)
            else {}
        )
        lines.append(
            "rehearsal: "
            f"{rehearsal.get('overall_status') or '-'} | "
            f"total {candidate_counts.get('total') or rehearsal.get('candidate_count') or 0} | "
            f"executable {status_counts.get('executable') or 0} | "
            f"queued {status_counts.get('queued') or 0} | "
            f"blocked {status_counts.get('blocked') or 0} | "
            f"skipped {status_counts.get('skipped') or 0}"
        )
        reason_items = [
            item
            for item in rehearsal.get("recent_reasons") or []
            if isinstance(item, Mapping)
        ][:5]
        if reason_items:
            lines.append("rehearsal reasons:")
        for item in reason_items:
            agent = item.get("agent_id") or "-"
            symbol = item.get("symbol") or "-"
            status = item.get("status") or "-"
            reason_code = item.get("reason_code") or "-"
            lines.append(f"- {status} {agent} {symbol} {reason_code}")
    activity_items = [
        item
        for item in snapshot.get("activity_timeline") or []
        if isinstance(item, Mapping)
    ][:10]
    if activity_items:
        lines.append("最新活动:")
    for item in activity_items:
        label = item.get("activity_kind") or item.get("type") or item.get("stream") or "-"
        agent = item.get("agent_id") or "-"
        phase = item.get("phase") or "-"
        status = item.get("status") or item.get("reason_code") or "-"
        symbol = item.get("symbol") or ""
        symbol_text = f" {symbol}" if symbol else ""
        lines.append(f"- {label} {agent} {phase} {status}{symbol_text}")
    return "\n".join(lines)


def build_ai_main_selection_dashboard_context(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    state_path: str | Path = DEFAULT_STATE_PATH,
    trade_date: str | None = None,
    limit: int = DEFAULT_DASHBOARD_ACTIVITY_LIMIT,
    activity_cache_mode: str = DASHBOARD_ACTIVITY_CACHE_BUILD,
    position_scope: str = DEFAULT_DASHBOARD_POSITION_SCOPE,
    build_if_missing: bool = False,
    quote_provider: Any | None = None,
    list_agents_fn: SelectionAgentsGetter | None = None,
    readiness_snapshot: Mapping[str, Any] | None = None,
    rehearsal_snapshot: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_limit = _normalize_limit(limit)
    normalized_scope = _normalize_position_scope(position_scope)
    normalized_cache_mode = _normalize_activity_cache_mode(
        activity_cache_mode,
        action=DASHBOARD_ACTION_BUILD,
    )
    read_model = MainSelectionStrategyActivityReadModel(root=runtime_root)
    activity_payload, cache_info = _resolve_activity_payload(
        read_model=read_model,
        trade_date=trade_date,
        limit=normalized_limit,
        activity_cache_mode=normalized_cache_mode,
        build_if_missing=build_if_missing,
    )
    snapshot = build_main_selection_dashboard_snapshot(
        runtime_root=runtime_root,
        state_path=state_path,
        trade_date=trade_date,
        activity_limit=normalized_limit,
        position_scope=normalized_scope,
        activity_payload=activity_payload,
        readiness_snapshot=readiness_snapshot,
        rehearsal_snapshot=rehearsal_snapshot,
        quote_provider=quote_provider,
        list_agents_fn=list_agents_fn,
    )
    return {
        "interface_version": DASHBOARD_COMMAND_INTERFACE_VERSION,
        "action": DASHBOARD_ACTION_BUILD,
        "trade_date": snapshot.get("trade_date") or "",
        "activity_limit": normalized_limit,
        "position_scope": normalized_scope,
        "activity_cache": cache_info,
        "dashboard_snapshot": snapshot,
        "snapshot": snapshot,
        "prompt_context": format_main_selection_dashboard_prompt(snapshot),
    }


def run_ai_main_selection_dashboard_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    state_path: str | Path = DEFAULT_STATE_PATH,
    quote_provider: Any | None = None,
    list_agents_fn: SelectionAgentsGetter | None = None,
) -> dict[str, Any]:
    payload = dict(command or {})
    action = _normalize_action(payload.get("action"))
    limit = _normalize_limit(payload.get("limit") or payload.get("activity_limit"))
    position_scope = _normalize_position_scope(
        payload.get("position_scope") or payload.get("scope")
    )
    activity_cache_mode = _normalize_activity_cache_mode(
        payload.get("activity_cache_mode"),
        action=action,
    )
    output_dir = None
    if action == DASHBOARD_ACTION_EXPORT_BUNDLE:
        output_dir = _optional_output_dir_from_command(payload)
        if output_dir is None:
            raise ValueError("dashboard web bundle output_dir is required")
        if activity_cache_mode == DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE:
            raise ValueError("dashboard web bundle export must not write activity cache")
    resolved_runtime_root = _path_from_command(
        payload,
        keys=("runtime_root", "state_root"),
        default=runtime_root,
    )
    resolved_state_path = _path_from_command(
        payload,
        keys=("state_path", "paper_state_path"),
        default=state_path,
    )
    trade_date = str(payload.get("trade_date") or "").strip() or None
    readiness_snapshot = _resolve_readiness_snapshot(payload, trade_date=trade_date)
    rehearsal_snapshot = _resolve_rehearsal_snapshot(payload)
    if (
        readiness_snapshot is not None
        and activity_cache_mode == DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE
    ):
        raise ValueError("dashboard readiness projection must not write activity cache")
    if (
        rehearsal_snapshot is not None
        and activity_cache_mode == DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE
    ):
        raise ValueError("dashboard rehearsal projection must not write activity cache")
    result = build_ai_main_selection_dashboard_context(
        runtime_root=resolved_runtime_root,
        state_path=resolved_state_path,
        trade_date=trade_date,
        limit=limit,
        activity_cache_mode=activity_cache_mode,
        position_scope=position_scope,
        build_if_missing=bool(payload.get("build_if_missing")),
        quote_provider=quote_provider,
        list_agents_fn=list_agents_fn,
        readiness_snapshot=readiness_snapshot,
        rehearsal_snapshot=rehearsal_snapshot,
    )
    result["action"] = action
    if action == DASHBOARD_ACTION_EXPORT_BUNDLE:
        manifest = export_main_selection_dashboard_web_bundle(
            result["dashboard_snapshot"],
            output_dir,
            generated_at=str(payload.get("bundle_generated_at") or ""),
        )
        result["web_bundle"] = {
            "interface_version": DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
            "manifest": manifest,
            "files": manifest.get("files") or [],
        }
    return result


__all__ = [
    "DASHBOARD_ACTION_BUILD",
    "DASHBOARD_ACTION_EXPORT_BUNDLE",
    "DASHBOARD_ACTION_GET",
    "DASHBOARD_ACTIVITY_CACHE_BUILD",
    "DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE",
    "DASHBOARD_ACTIVITY_CACHE_CACHED",
    "DASHBOARD_COMMAND_INTERFACE_VERSION",
    "DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION",
    "build_ai_main_selection_dashboard_context",
    "format_main_selection_dashboard_prompt",
    "run_ai_main_selection_dashboard_command",
]
