"""
给 OpenClaw / Codex / 其他 AI 使用的主选股黑箱接口。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_agents import (
    AgentRuntimeStore,
    DEFAULT_RUNTIME_ROOT,
    DEFAULT_SINGLE_STOCK_AGENT_IDS,
    MainSelectionOrchestrator,
    build_default_main_selection_registry,
    PHASE_ALIAS,
)
from wyckoff_quant.agents.main_selection_actor import (
    ContinuousExecutionProposalDispatcher,
    ContinuousExecutionProposalScheduler,
    PassiveStrategyActorAdapter,
    StrategyActorEvent,
    build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.interfaces.main_selection_supervisor import (
    summarize_main_selection_supervision,
)
from wyckoff_quant.interfaces.ai_main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION,
    READINESS_ACTION_ALIASES,
)
from wyckoff_quant.interfaces.ai_main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION,
    REHEARSAL_ACTION_ALIASES,
)
from wyckoff_quant.interfaces.ai_main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION,
    ORCHESTRATION_ACTION_ALIASES,
)
from wyckoff_quant.interfaces.ai_main_selection_continuous_paper import (
    CONTINUOUS_PAPER_ACTION_ALIASES,
    CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
)
from wyckoff_quant.interfaces.selection_agents import list_selection_agents


CONTINUOUS_EXECUTION_PROPOSAL_COMMAND_INTERFACE_VERSION = (
    "main-selection-continuous-execution-proposal-command/v1"
)
CONTINUOUS_EXECUTION_SCHEDULER_COMMAND_INTERFACE_VERSION = (
    "main-selection-continuous-execution-scheduler-command/v1"
)
CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT = (
    "continuous_execution_scheduler_activity_recorded"
)
CONTINUOUS_EXECUTION_READINESS_ACTIONS = set(READINESS_ACTION_ALIASES)
CONTINUOUS_EXECUTION_REHEARSAL_ACTIONS = set(REHEARSAL_ACTION_ALIASES)
CONTINUOUS_EXECUTION_ORCHESTRATION_ACTIONS = set(ORCHESTRATION_ACTION_ALIASES)
CONTINUOUS_PAPER_ACTIONS = set(CONTINUOUS_PAPER_ACTION_ALIASES)


def _normalize_phase(phase: str) -> str:
    normalized = PHASE_ALIAS.get(str(phase or "").strip().lower())
    if not normalized:
        raise ValueError(f"不支持的 phase: {phase}")
    return normalized


def _parse_now(value: Any) -> datetime | None:
    if value in ("", None):
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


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


def _public_trade_date(value: Any) -> str:
    text = str(value or "").strip()
    if not text or _is_private_or_path_like(text):
        return ""
    try:
        date.fromisoformat(text)
    except ValueError:
        return ""
    return text


def _public_generated_at(value: Any) -> str:
    text = str(value or "").strip()
    if not text or _is_private_or_path_like(text):
        return ""
    try:
        datetime.fromisoformat(text)
    except ValueError:
        try:
            date.fromisoformat(text)
        except ValueError:
            return ""
    return text


def _json_mapping_from_file(path_value: Any, *, field_name: str) -> dict[str, Any]:
    path = Path(str(path_value)).expanduser()
    try:
        raw_payload = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError("输入文件不存在或不可读取。") from exc
    try:
        payload = json.loads(raw_payload)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} 文件内容必须是有效 JSON。") from exc
    if not isinstance(payload, Mapping):
        raise ValueError(f"{field_name} 文件内容必须是 JSON object。")
    return dict(payload)


def _json_mapping_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> dict[str, Any]:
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
        return _json_mapping_from_file(file_values[0], field_name=field_name)
    if not inline_values:
        raise ValueError(f"{field_name} 需要 JSON payload 或 file。")
    payload = inline_values[0]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, Mapping):
        raise ValueError(f"{field_name} 必须是 JSON object。")
    return dict(payload)


def _optional_json_mapping_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> dict[str, Any] | None:
    has_inline = any(
        key in command and command[key] not in ("", None)
        for key in inline_keys
    )
    has_file = any(
        key in command and command[key] not in ("", None)
        for key in file_keys
    )
    if not has_inline and not has_file:
        return None
    return _json_mapping_from_command(
        command,
        inline_keys=inline_keys,
        file_keys=file_keys,
        field_name=field_name,
    )


def _string_tuple(value: Any) -> tuple[str, ...]:
    if value in ("", None):
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if str(item))
    return (str(value),)


def _actor_event_from_payload(
    payload: Mapping[str, Any],
    *,
    fallback_trade_date: str = "",
    fallback_generated_at: str = "",
) -> StrategyActorEvent:
    event_type = str(payload.get("event_type") or payload.get("type") or "").strip()
    if not event_type:
        raise ValueError("event_payload 需要 event_type。")
    trade_date = _public_trade_date(payload.get("trade_date")) or _public_trade_date(
        fallback_trade_date
    )
    if not trade_date:
        raise ValueError("event_payload 需要 trade_date。")
    generated_at = (
        _public_generated_at(payload.get("generated_at"))
        or _public_generated_at(fallback_generated_at)
        or _now_iso()
    )
    metadata = payload.get("metadata")
    if not isinstance(metadata, Mapping):
        metadata = {}
    return StrategyActorEvent(
        event_type=event_type,
        trade_date=trade_date,
        generated_at=generated_at,
        summary=str(payload.get("summary") or ""),
        event_id=str(payload.get("event_id") or ""),
        tick_name=str(payload.get("tick_name") or ""),
        phase_hint=str(payload.get("phase_hint") or payload.get("phase") or ""),
        symbols=_string_tuple(payload.get("symbols")),
        analysis_refs=_string_tuple(payload.get("analysis_refs")),
        source_event_ids=_string_tuple(payload.get("source_event_ids")),
        source=str(payload.get("source") or ""),
        analysis_kind=str(payload.get("analysis_kind") or ""),
        snapshot_ref=str(payload.get("snapshot_ref") or ""),
        breadth_ref=str(payload.get("breadth_ref") or ""),
        metadata=metadata,
    )


def _phase_payload_adapter_skips(phase_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    results = phase_payload.get("results")
    if not isinstance(results, list):
        return [
            {
                "index": None,
                "stage": "phase_payload_adapter",
                "reason_code": "invalid_results",
            }
        ]
    skipped: list[dict[str, Any]] = []
    for index, result in enumerate(results):
        if not isinstance(result, Mapping):
            skipped.append(
                {
                    "index": index,
                    "stage": "phase_payload_adapter",
                    "reason_code": "invalid_result",
                }
            )
            continue
        agent_id = str(result.get("agent_id") or "")
        if not agent_id:
            skipped.append(
                {
                    "index": index,
                    "stage": "phase_payload_adapter",
                    "reason_code": "missing_agent_id",
                }
            )
            continue
        candidates = result.get("candidates") or []
        if not isinstance(candidates, (list, tuple)):
            skipped.append(
                {
                    "index": index,
                    "stage": "phase_payload_adapter",
                    "agent_id": agent_id,
                    "reason_code": "invalid_candidates",
                }
            )
    return skipped


def _first_mapping_trade_date(*payloads: Mapping[str, Any] | None) -> str:
    for payload in payloads:
        if isinstance(payload, Mapping):
            trade_date = _public_trade_date(payload.get("trade_date"))
            if trade_date:
                return trade_date
    return ""


def _first_mapping_generated_at(*payloads: Mapping[str, Any] | None) -> str:
    for payload in payloads:
        if isinstance(payload, Mapping):
            generated_at = _public_generated_at(payload.get("generated_at"))
            if generated_at:
                return generated_at
    return ""


def _public_scheduler_event_refs(records: Any) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for record in records or []:
        if not isinstance(record, Mapping):
            continue
        payload = record.get("payload")
        if not isinstance(payload, Mapping):
            payload = record
        ref: dict[str, Any] = {
            "trade_date": _public_trade_date(
                record.get("trade_date") or payload.get("trade_date")
            ),
            "generated_at": _public_generated_at(
                record.get("generated_at") or payload.get("generated_at")
            ),
            "stream": record.get("stream"),
            "type": record.get("type"),
            "agent_id": payload.get("agent_id"),
            "phase": payload.get("phase"),
            "status": payload.get("status"),
            "symbol": _scheduler_record_symbol(payload),
            "request_source": _public_scheduler_source_label(
                payload.get("request_source"),
                default="scheduler_source",
            ),
            "candidate_count": payload.get("candidate_count") or 0,
            "actionable_candidate_count": payload.get("actionable_candidate_count") or 0,
        }
        refs.append({key: value for key, value in ref.items() if value not in ("", None)})
    return refs


def _public_dispatch_records(records: Any) -> list[dict[str, Any]]:
    public_records: list[dict[str, Any]] = []
    for record in records or []:
        if not isinstance(record, Mapping):
            continue
        payload = record.get("payload")
        if not isinstance(payload, Mapping):
            payload = record
        public_record: dict[str, Any] = {
            "trade_date": _public_trade_date(
                record.get("trade_date") or payload.get("trade_date")
            ),
            "generated_at": _public_generated_at(
                record.get("generated_at") or payload.get("generated_at")
            ),
            "stream": record.get("stream"),
            "type": record.get("type"),
            "agent_id": payload.get("agent_id"),
            "phase": payload.get("phase"),
            "status": payload.get("status"),
            "symbol": _scheduler_record_symbol(payload),
            "request_source": _public_scheduler_source_label(
                payload.get("request_source"),
                default="public_phase_payload",
            ),
            "candidate_count": payload.get("candidate_count") or 0,
            "actionable_candidate_count": payload.get("actionable_candidate_count") or 0,
        }
        public_records.append(
            {key: value for key, value in public_record.items() if value not in ("", None)}
        )
    return public_records


def _public_scheduler_source_label(value: Any, *, default: str = "") -> str:
    text = str(value or "").strip()
    fallback = str(default or "").strip()
    if not text:
        return fallback
    lowered = text.lower()
    private_markers = (
        "selection_agents/agents",
        "selection_agents\\agents",
        "/agents/",
        "\\agents\\",
        "private",
        "raw",
        "snapshot",
        ".json",
        ".jsonl",
    )
    path_markers = ("/", "\\", "~", "://")
    if any(marker in lowered for marker in private_markers) or any(
        marker in text for marker in path_markers
    ):
        return fallback
    safe = "".join(
        char
        for char in text
        if char.isalnum() or char in {"_", "-", "."}
    ).strip("._-")
    if not safe:
        return fallback
    return safe[:80]


def _scheduler_record_symbol(payload: Mapping[str, Any]) -> str:
    symbol = str(payload.get("symbol") or "").strip()
    if symbol:
        return symbol
    phase_payload = payload.get("phase_payload")
    results = phase_payload.get("results") if isinstance(phase_payload, Mapping) else []
    if not isinstance(results, list):
        return ""
    for result in results:
        if not isinstance(result, Mapping):
            continue
        candidates = result.get("candidates")
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if isinstance(candidate, Mapping) and candidate.get("symbol"):
                return str(candidate.get("symbol") or "")
    return ""


def _public_scheduler_skip_summary(skipped: Any) -> list[dict[str, Any]]:
    public_keys = (
        "stage",
        "reason_code",
        "source",
        "event_index",
        "payload_index",
        "result_index",
        "index",
        "agent_id",
    )
    summary: list[dict[str, Any]] = []
    for item in skipped or []:
        if not isinstance(item, Mapping):
            continue
        public_item: dict[str, Any] = {}
        for key in public_keys:
            value = item.get(key)
            if value in ("", None):
                continue
            if key == "source":
                value = _public_scheduler_source_label(value, default="scheduler_source")
            public_item[key] = value
        if public_item:
            summary.append(public_item)
    return summary


def _reason_counts(skipped: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in skipped:
        reason = str(item.get("reason_code") or "").strip()
        if reason:
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def _unique_strings(values: Any) -> list[str]:
    return sorted({str(value) for value in values if str(value or "").strip()})


def _scheduler_command_request_source(
    *,
    shared_request_source: str,
    has_phase_payload: bool,
    phase_payload_source: str,
    has_phase_result: bool,
    execution_bridge_source: str,
) -> str:
    if shared_request_source:
        return shared_request_source
    sources: list[str] = []
    if has_phase_payload:
        sources.append(phase_payload_source)
    if has_phase_result:
        sources.append(execution_bridge_source)
    unique_sources = _unique_strings(sources)
    if len(unique_sources) == 1:
        return unique_sources[0]
    if len(unique_sources) > 1:
        return "scheduler_mixed_sources"
    return ""


def _append_scheduler_activity_event(
    event_repo: MainSelectionRuntimeEventRepository,
    *,
    schedule_result: Mapping[str, Any],
    command_request_source: str,
    phase_payload_source: str,
    execution_bridge_source: str,
    proposal_status: str,
    event_refs: list[dict[str, Any]],
) -> dict[str, Any] | None:
    trade_date = str(schedule_result.get("trade_date") or "").strip()
    if not trade_date:
        return None
    skip_summary = _public_scheduler_skip_summary(schedule_result.get("skipped"))
    payload = {
        "observation_type": CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
        "scheduler_interface_version": schedule_result.get("interface_version"),
        "command_interface_version": (
            CONTINUOUS_EXECUTION_SCHEDULER_COMMAND_INTERFACE_VERSION
        ),
        "trade_date": trade_date,
        "generated_at": str(schedule_result.get("generated_at") or ""),
        "phase": "continuous_execution",
        "status": proposal_status,
        "mode": schedule_result.get("mode") or "observation_only",
        "source": "continuous_execution_scheduler",
        "request_source": command_request_source,
        "phase_payload_source": phase_payload_source,
        "execution_bridge_source": execution_bridge_source,
        "event_count": schedule_result.get("event_count") or 0,
        "scheduled_count": schedule_result.get("request_count") or 0,
        "request_count": schedule_result.get("request_count") or 0,
        "dispatch_count": schedule_result.get("dispatch_count") or 0,
        "proposal_count": schedule_result.get("proposal_count") or 0,
        "skipped_count": len(skip_summary),
        "event_refs": event_refs,
        "agent_ids": _unique_strings(ref.get("agent_id") for ref in event_refs),
        "symbols": _unique_strings(ref.get("symbol") for ref in event_refs),
        "skip_summary": skip_summary,
        "skip_reason_counts": _reason_counts(skip_summary),
    }
    return event_repo.append_event(
        trade_date=trade_date,
        event_type=CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
        generated_at=str(payload.get("generated_at") or "") or None,
        payload=payload,
    )


def _format_continuous_proposal_dispatch_prompt(payload: Mapping[str, Any]) -> str:
    lines = [
        f"连续执行 proposal dispatch {payload.get('trade_date') or ''}",
        f"模式: {payload.get('mode') or 'observation_only'}",
        f"记录: {payload.get('proposal_count') or 0} | 跳过: {payload.get('skipped_count') or 0}",
    ]
    for record in list(payload.get("records") or [])[-10:]:
        record_payload = record.get("payload") if isinstance(record, Mapping) else {}
        if not isinstance(record_payload, Mapping):
            record_payload = record if isinstance(record, Mapping) else {}
        lines.append(
            "- "
            f"{record_payload.get('agent_id') or '-'} "
            f"{record_payload.get('status') or '-'} "
            f"candidates={record_payload.get('candidate_count') or 0} "
            f"source={record_payload.get('request_source') or '-'}"
        )
    for item in list(payload.get("skipped") or [])[-10:]:
        if not isinstance(item, Mapping):
            continue
        agent = f" agent={item.get('agent_id')}" if item.get("agent_id") else ""
        lines.append(
            f"- skipped index={item.get('index')} reason={item.get('reason_code')}{agent}"
        )
    return "\n".join(lines)


def _format_continuous_scheduler_prompt(payload: Mapping[str, Any]) -> str:
    lines = [
        f"连续执行 proposal scheduler {payload.get('trade_date') or ''}",
        f"模式: {payload.get('mode') or 'observation_only'}",
        (
            f"请求: {payload.get('scheduled_count') or 0} | "
            f"dispatch: {payload.get('dispatch_count') or 0} | "
            f"事件: {payload.get('proposal_count') or 0} | "
            f"跳过: {payload.get('skipped_count') or 0}"
        ),
    ]
    for ref in list(payload.get("event_refs") or [])[-10:]:
        if not isinstance(ref, Mapping):
            continue
        lines.append(
            "- "
            f"{ref.get('agent_id') or '-'} "
            f"{ref.get('status') or '-'} "
            f"candidates={ref.get('candidate_count') or 0} "
            f"source={ref.get('request_source') or '-'}"
        )
    for item in list(payload.get("skipped") or [])[-10:]:
        if not isinstance(item, Mapping):
            continue
        source = f" source={item.get('source')}" if item.get("source") else ""
        agent = f" agent={item.get('agent_id')}" if item.get("agent_id") else ""
        lines.append(
            f"- skipped stage={item.get('stage')} reason={item.get('reason_code')}{source}{agent}"
        )
    return "\n".join(lines)


def _make_league(runtime_root: Path) -> Any:
    """实例化 AgentLeague；任何异常都静默返回 None。"""
    try:
        from wyckoff_quant.core.agent_league import AgentLeague
        return AgentLeague(runtime_root)
    except Exception:
        return None


def _maybe_notify_league_settlement(bridge_result: dict[str, Any], bridge: Any) -> None:
    """
    如果 bridge_result 含 league_settlement 且 bridge 有 notifier，
    调用 notifier.notify_league_settlement；异常静默忽略。
    """
    settlement = bridge_result.get("league_settlement")
    if not settlement:
        return
    notifier = getattr(bridge, "notifier", None)
    if notifier is None:
        return
    try:
        notifier.notify_league_settlement(settlement)
    except Exception:
        pass


def _maybe_notify_exploration_graduations(bridge_result: dict[str, Any], bridge: Any) -> None:
    """
    如果 bridge_result 含 exploration_graduations 且 bridge 有 notifier，
    对每条毕业记录调用 notifier.notify_exploration_graduation；异常静默忽略。
    """
    graduations = bridge_result.get("exploration_graduations")
    if not graduations:
        return
    notifier = getattr(bridge, "notifier", None)
    if notifier is None:
        return
    for grad in graduations or []:
        try:
            notifier.notify_exploration_graduation(grad)
        except Exception:
            pass


def run_ai_main_selection_command(
    command: dict[str, Any],
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    orchestrator: MainSelectionOrchestrator | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    action = str(command.get("action") or "get_summary").strip().lower()
    runtime_root = Path(runtime_root)

    if action in {
        "build_dashboard_snapshot",
        "get_dashboard_snapshot",
        "dashboard_snapshot",
        "export_dashboard_web_bundle",
        "build_dashboard_web_bundle",
        "dashboard_web_bundle",
        "export_web_bundle",
    }:
        from wyckoff_quant.interfaces.ai_main_selection_dashboard import (
            run_ai_main_selection_dashboard_command,
        )

        dashboard_kwargs = {
            "command": command,
            "runtime_root": runtime_root,
            "quote_provider": kwargs.get("quote_provider"),
            "list_agents_fn": kwargs.get("list_agents_fn"),
        }
        if kwargs.get("state_path") is not None:
            dashboard_kwargs["state_path"] = kwargs["state_path"]
        return run_ai_main_selection_dashboard_command(
            **dashboard_kwargs,
        )

    if action in CONTINUOUS_EXECUTION_READINESS_ACTIONS:
        from wyckoff_quant.interfaces.ai_main_selection_readiness import (
            run_ai_main_selection_readiness_command,
        )

        return run_ai_main_selection_readiness_command(
            command,
            runtime_root=runtime_root,
            **kwargs,
        )

    if action in CONTINUOUS_EXECUTION_REHEARSAL_ACTIONS:
        from wyckoff_quant.interfaces.ai_main_selection_rehearsal import (
            run_ai_main_selection_rehearsal_command,
        )

        return run_ai_main_selection_rehearsal_command(
            command,
            runtime_root=runtime_root,
            **kwargs,
        )

    if action in CONTINUOUS_EXECUTION_ORCHESTRATION_ACTIONS:
        from wyckoff_quant.interfaces.ai_main_selection_continuous_orchestration import (
            run_ai_main_selection_continuous_orchestration_command,
        )

        return run_ai_main_selection_continuous_orchestration_command(
            command,
            runtime_root=runtime_root,
            **kwargs,
        )

    if action in CONTINUOUS_PAPER_ACTIONS:
        from wyckoff_quant.interfaces.ai_main_selection_continuous_paper import (
            run_ai_main_selection_continuous_paper_command,
        )

        return run_ai_main_selection_continuous_paper_command(
            command,
            runtime_root=runtime_root,
            **kwargs,
        )

    store = AgentRuntimeStore(runtime_root)

    if action == "list_agents":
        result = list_selection_agents(
            runtime_root=runtime_root,
            include_shadow=bool(command.get("include_shadow", True)),
            **kwargs,
        )
        result["action"] = action
        return result

    if action == "get_supervision":
        trade_date = str(command.get("trade_date") or (_parse_now(command.get("now")) or datetime.now().astimezone()).date().isoformat())
        summary_path = runtime_root / "supervisor" / trade_date / "summary.json"
        latest_path = runtime_root / "supervisor" / "latest_summary.json"
        path = summary_path if summary_path.exists() else latest_path
        if path.exists():
            result = json.loads(path.read_text(encoding="utf-8"))
        else:
            result = {
                "interface_version": "selection-supervisor/v1",
                "trade_date": trade_date,
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "severity": "info",
                "headline": "主选股监督尚无结果",
                "finding_count": 0,
                "findings": [],
                "prompt_context": "当前还没有监督摘要。",
            }
        result["action"] = action
        return result

    if action == "get_summary":
        phase = command.get("phase")
        if phase:
            payload = store.load_public_summary(
                _normalize_phase(str(phase)),
                trade_date=command.get("trade_date"),
            )
            result = payload or {
                "interface_version": "selection-agents/v1",
                "phase": _normalize_phase(str(phase)),
                "trade_date": command.get("trade_date"),
                "results": [],
                "prompt_context": "当前还没有该阶段的公共结果。",
            }
        else:
            result = {
                "interface_version": "selection-agents/v1",
                "trade_date": command.get("trade_date"),
                "latest_selection": store.load_public_summary(
                    "selection",
                    trade_date=command.get("trade_date"),
                ),
                "latest_review": store.load_public_summary(
                    "review",
                    trade_date=command.get("trade_date"),
                ),
                "latest_close_review_prep": store.load_public_summary(
                    "close_review_prep",
                    trade_date=command.get("trade_date"),
                ),
                "latest_close_review": store.load_public_summary(
                    "close_review",
                    trade_date=command.get("trade_date"),
                ),
                "latest_reflection": store.load_public_summary(
                    "reflection",
                    trade_date=command.get("trade_date"),
                ),
            }
            phases = []
            if result["latest_selection"]:
                phases.append("selection")
            if result["latest_review"]:
                phases.append("review")
            if result["latest_close_review_prep"]:
                phases.append("close_review_prep")
            if result["latest_close_review"]:
                phases.append("close_review")
            if result["latest_reflection"]:
                phases.append("reflection")
            result["prompt_context"] = (
                f"已存在公共阶段结果: {', '.join(phases)}"
                if phases
                else "当前还没有任何主选股公共结果。"
            )
        result["action"] = action
        return result

    if action == "dispatch_continuous_execution_proposals":
        phase_payload = _json_mapping_from_command(
            command,
            inline_keys=("phase_payload", "public_phase_payload"),
            file_keys=("phase_payload_file", "public_phase_payload_file"),
            field_name="phase_payload",
        )
        event_payload = _json_mapping_from_command(
            command,
            inline_keys=("event_payload", "event"),
            file_keys=("event_payload_file", "event_file"),
            field_name="event_payload",
        )
        event = _actor_event_from_payload(
            event_payload,
            fallback_trade_date=str(phase_payload.get("trade_date") or ""),
            fallback_generated_at=str(phase_payload.get("generated_at") or ""),
        )
        request_source = _public_scheduler_source_label(
            command.get("request_source"),
            default="public_phase_payload",
        )
        proposal_status = str(command.get("proposal_status") or "preview")
        proposal_requests = build_continuous_execution_proposal_requests_from_phase_payload(
            phase_payload,
            source=request_source,
            status=proposal_status,
        )
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        dispatcher = ContinuousExecutionProposalDispatcher(
            PassiveStrategyActorAdapter(event_repo)
        )
        dispatch_result = dispatcher.dispatch_event(
            event=event,
            proposals=proposal_requests,
            default_status=proposal_status,
        )
        adapter_skips = _phase_payload_adapter_skips(phase_payload)
        if adapter_skips:
            skipped = adapter_skips + list(dispatch_result.get("skipped") or [])
            dispatch_result = {
                **dispatch_result,
                "skipped": skipped,
                "skipped_count": len(skipped),
            }
        public_records = _public_dispatch_records(dispatch_result.get("records"))
        public_skips = _public_scheduler_skip_summary(dispatch_result.get("skipped"))
        result = {
            "interface_version": dispatch_result.get("interface_version"),
            "mode": dispatch_result.get("mode") or "observation_only",
            "trade_date": dispatch_result.get("trade_date"),
            "generated_at": dispatch_result.get("generated_at"),
            "proposal_count": len(public_records),
            "skipped_count": len(public_skips),
            "records": public_records,
            "skipped": public_skips,
            "action": action,
            "command_interface_version": (
                CONTINUOUS_EXECUTION_PROPOSAL_COMMAND_INTERFACE_VERSION
            ),
            "request_count": len(proposal_requests),
        }
        result["prompt_context"] = _format_continuous_proposal_dispatch_prompt(result)
        return result

    if action == "schedule_continuous_execution_proposals":
        phase_payload = _optional_json_mapping_from_command(
            command,
            inline_keys=("phase_payload", "public_phase_payload"),
            file_keys=("phase_payload_file", "public_phase_payload_file"),
            field_name="phase_payload",
        )
        phase_result = _optional_json_mapping_from_command(
            command,
            inline_keys=("phase_result", "execution_bridge_phase_result"),
            file_keys=("phase_result_file", "execution_bridge_phase_result_file"),
            field_name="phase_result",
        )
        event_payload = _optional_json_mapping_from_command(
            command,
            inline_keys=("event_payload", "event"),
            file_keys=("event_payload_file", "event_file"),
            field_name="event_payload",
        )
        trade_date = _public_trade_date(command.get("trade_date")) or _first_mapping_trade_date(
            event_payload,
            phase_payload,
            phase_result,
        )
        generated_at = (
            _public_generated_at(command.get("generated_at"))
            or _public_generated_at(command.get("now"))
            or _first_mapping_generated_at(event_payload, phase_payload, phase_result)
            or ""
        )
        raw_shared_request_source = command.get("request_source")
        shared_request_source = _public_scheduler_source_label(
            raw_shared_request_source,
            default="",
        )
        phase_payload_source = _public_scheduler_source_label(
            command.get("phase_payload_source") or raw_shared_request_source,
            default="scheduler_phase_payload",
        )
        execution_bridge_source = _public_scheduler_source_label(
            command.get("execution_bridge_source")
            or command.get("phase_result_source")
            or raw_shared_request_source,
            default="scheduler_execution_bridge_phase_result",
        )
        proposal_status = str(command.get("proposal_status") or "preview")
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        scheduler = ContinuousExecutionProposalScheduler(event_repo=event_repo)
        schedule_result = scheduler.schedule(
            trade_date=trade_date,
            actor_events=event_payload,
            phase_payloads=phase_payload,
            execution_bridge_phase_results=phase_result,
            generated_at=generated_at,
            proposal_status=proposal_status,
            phase_payload_source=phase_payload_source,
            execution_bridge_source=execution_bridge_source,
        )
        event_refs = _public_scheduler_event_refs(schedule_result.get("records"))
        public_skips = _public_scheduler_skip_summary(schedule_result.get("skipped"))
        command_request_source = _scheduler_command_request_source(
            shared_request_source=shared_request_source,
            has_phase_payload=phase_payload is not None,
            phase_payload_source=phase_payload_source,
            has_phase_result=phase_result is not None,
            execution_bridge_source=execution_bridge_source,
        )
        activity_record = _append_scheduler_activity_event(
            event_repo,
            schedule_result=schedule_result,
            command_request_source=command_request_source,
            phase_payload_source=phase_payload_source,
            execution_bridge_source=execution_bridge_source,
            proposal_status=proposal_status,
            event_refs=event_refs,
        )
        result = {
            "interface_version": schedule_result.get("interface_version"),
            "action": action,
            "command_interface_version": (
                CONTINUOUS_EXECUTION_SCHEDULER_COMMAND_INTERFACE_VERSION
            ),
            "mode": schedule_result.get("mode") or "observation_only",
            "trade_date": schedule_result.get("trade_date") or trade_date,
            "generated_at": schedule_result.get("generated_at"),
            "request_source": command_request_source,
            "phase_payload_source": phase_payload_source,
            "execution_bridge_source": execution_bridge_source,
            "event_count": schedule_result.get("event_count") or 0,
            "scheduled_count": schedule_result.get("request_count") or 0,
            "request_count": schedule_result.get("request_count") or 0,
            "dispatch_count": schedule_result.get("dispatch_count") or 0,
            "proposal_count": schedule_result.get("proposal_count") or 0,
            "skipped_count": len(public_skips),
            "event_refs": event_refs,
            "skipped": public_skips,
        }
        if activity_record:
            result["activity_recorded"] = True
            result["activity_event_ref"] = {
                "trade_date": activity_record.get("trade_date"),
                "stream": activity_record.get("stream"),
                "type": activity_record.get("type"),
            }
        result["prompt_context"] = _format_continuous_scheduler_prompt(result)
        return result

    if orchestrator is None:
        registry = build_default_main_selection_registry(
            runtime_root=runtime_root,
            include_shadow=bool(command.get("include_shadow", True)),
            agent_ids=command.get("agent_ids"),
            **kwargs,
        )
        orchestrator = MainSelectionOrchestrator(
            registry=registry,
            store=store,
        )

    if action == "run_phase":
        phase = str(command.get("phase") or "").strip()
        if not phase:
            raise ValueError("run_phase 需要 phase")
        result = orchestrator.run_phase(
            _normalize_phase(phase),
            trade_date=command.get("trade_date"),
            agent_ids=command.get("agent_ids"),
            as_of=_parse_now(command.get("now")),
        )
        result["action"] = action
        if command.get("enable_bridge", False):
            from wyckoff_quant.interfaces.agent_trading_bridge import AgentTradingBridge
            # 联赛实例（enable_bridge 且 runtime_root 存在时启用）
            league = _make_league(runtime_root)
            bridge = AgentTradingBridge(
                performance_root=Path(runtime_root).parent / "performance",
                runtime_root=runtime_root,
                now_provider=(lambda value=_parse_now(command.get("now")): value or datetime.now().astimezone()),
                enforce_phase_windows=not bool(command.get("allow_off_window_execution", False)),
                league=league,
                enable_continuous_execution=bool(command.get("enable_continuous_execution", False)),
            )
            bridge_result = bridge.execute(result)
            result["bridge"] = bridge_result
            # 如果 reflection 阶段触发了联赛结算，通知飞书群
            _maybe_notify_league_settlement(bridge_result, bridge)
            # 如果 reflection 阶段触发了探索池毕业，通知飞书群
            _maybe_notify_exploration_graduations(bridge_result, bridge)
        return result

    if action == "run_auto":
        auto_now = _parse_now(command.get("now"))
        result = orchestrator.run_auto(
            agent_ids=command.get("agent_ids"),
            now=auto_now,
        )
        result["action"] = action
        if command.get("enable_supervisor", True):
            result["supervisor"] = summarize_main_selection_supervision(
                result,
                runtime_root=runtime_root,
                now=auto_now,
            )
        if command.get("enable_bridge", False):
            from wyckoff_quant.interfaces.agent_trading_bridge import AgentTradingBridge
            bridge_now = _parse_now(command.get("now"))
            league = _make_league(runtime_root)
            bridge = AgentTradingBridge(
                performance_root=Path(runtime_root).parent / "performance",
                runtime_root=runtime_root,
                now_provider=(lambda value=bridge_now: value or datetime.now().astimezone()),
                enforce_phase_windows=not bool(command.get("allow_off_window_execution", False)),
                league=league,
                enable_continuous_execution=bool(command.get("enable_continuous_execution", False)),
            )
            bridge_results: list[dict[str, Any]] = []
            for phase_payload in result.get("results", []) or []:
                bridge_summary = bridge.execute(phase_payload)
                phase_payload["bridge"] = bridge_summary
                bridge_results.append(bridge_summary)
                # 如果 reflection 阶段触发了联赛结算，通知飞书群
                _maybe_notify_league_settlement(bridge_summary, bridge)
                # 如果 reflection 阶段触发了探索池毕业，通知飞书群
                _maybe_notify_exploration_graduations(bridge_summary, bridge)
            result["bridge_results"] = bridge_results
        return result

    if action == "analyze_single_stock":
        stock_input: Any = command.get("stock")
        if stock_input in ("", None):
            raw_code = str(command.get("code") or command.get("symbol") or "").strip()
            if not raw_code:
                raise ValueError("analyze_single_stock 需要 stock/code/symbol。")
            stock_input = {
                "code": raw_code,
                "name": str(command.get("name") or command.get("stock_name") or "").strip(),
            }
        elif isinstance(stock_input, Mapping):
            stock_input = dict(stock_input)
            if command.get("name") and not stock_input.get("name"):
                stock_input["name"] = str(command.get("name") or "").strip()
        result = orchestrator.analyze_single_stock(
            stock=stock_input,
            trade_date=command.get("trade_date"),
            agent_ids=command.get("agent_ids") or DEFAULT_SINGLE_STOCK_AGENT_IDS,
            as_of=_parse_now(command.get("now")),
        )
        result["action"] = action
        return result

    if action == "get_trade_plan":
        trade_date = command.get("trade_date")
        phase_priority = [
            _normalize_phase(item)
            for item in (command.get("phase_priority") or ["close_review", "review", "selection"])
        ]
        results: list[dict[str, Any]] = []
        for agent in orchestrator.registry.resolve(command.get("agent_ids")):
            active_payload = None
            active_phase = None
            for phase_name in phase_priority:
                payload = orchestrator.store.load_public_summary(
                    phase_name,
                    trade_date=trade_date,
                )
                if not payload:
                    continue
                agent_payload = next(
                    (item for item in payload.get("results", []) or [] if item.get("agent_id") == agent.agent_id),
                    None,
                )
                if agent_payload:
                    active_payload = agent_payload
                    active_phase = phase_name
                    break
            if active_payload is None:
                results.append(
                    {
                        "agent_id": agent.agent_id,
                        "agent_name": agent.agent_name,
                        "active_phase": None,
                        "status": "missing",
                        "strategy_summary": "当前没有可用阶段结果。",
                        "buy_direction": "error",
                        "intel_posture": None,
                        "actionable_candidates": [],
                    }
                )
                continue
            candidates = list(active_payload.get("candidates", []) or [])
            actionable_candidates = [
                item
                for item in candidates
                if item.get("entry_plan") not in {"watchlist", "no_action"}
            ][:2]
            buy_direction = "no_action"
            entry_plans = {str(item.get("entry_plan") or "") for item in candidates}
            if active_payload.get("status") == "error":
                buy_direction = "error"
            elif "buy_before_close" in entry_plans:
                buy_direction = "buy_before_close"
            elif "buy_now" in entry_plans:
                buy_direction = "buy_now"
            elif "buy_at_open" in entry_plans:
                buy_direction = "buy_at_open"
            results.append(
                {
                    "agent_id": active_payload.get("agent_id"),
                    "agent_name": active_payload.get("agent_name"),
                    "active_phase": active_phase,
                    "status": active_payload.get("status"),
                    "strategy_summary": active_payload.get("public_summary"),
                    "buy_direction": buy_direction,
                    "intel_posture": (active_payload.get("metadata") or {}).get("intel_posture"),
                    "actionable_candidates": actionable_candidates,
                }
            )
        result = {
            "interface_version": "selection-agents/v1",
            "action": action,
            "trade_date": trade_date,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "phase_priority": phase_priority,
            "results": results,
        }
        lines = [f"{item['agent_name']} | {item['active_phase']} | {item['buy_direction']} | {item['strategy_summary']}" for item in results]
        result["prompt_context"] = "\n".join(lines) if lines else "当前没有可用交易计划。"
        return result

    raise ValueError(f"不支持的主选股黑箱 action: {action}")


def get_ai_main_selection_context(
    *,
    phase: str | None = None,
    trade_date: str | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    **kwargs: Any,
) -> dict[str, Any]:
    command: dict[str, Any] = {"action": "get_summary"}
    if phase:
        command["phase"] = phase
    if trade_date:
        command["trade_date"] = trade_date
    return run_ai_main_selection_command(
        command,
        runtime_root=runtime_root,
        **kwargs,
    )


__all__ = [
    "CONTINUOUS_EXECUTION_PROPOSAL_COMMAND_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_READINESS_ACTIONS",
    "CONTINUOUS_EXECUTION_READINESS_COMMAND_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_REHEARSAL_ACTIONS",
    "CONTINUOUS_EXECUTION_REHEARSAL_COMMAND_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_ORCHESTRATION_ACTIONS",
    "CONTINUOUS_EXECUTION_ORCHESTRATION_COMMAND_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_ACTIONS",
    "CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT",
    "CONTINUOUS_EXECUTION_SCHEDULER_COMMAND_INTERFACE_VERSION",
    "get_ai_main_selection_context",
    "run_ai_main_selection_command",
]
