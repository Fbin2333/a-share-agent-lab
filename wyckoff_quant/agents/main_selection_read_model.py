"""Read models built only from main-selection append-only streams."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_events import (
    EVENT_STREAM,
    INTENT_STREAM,
    REJECTION_STREAM,
    MainSelectionRuntimeEventRepository,
)


READ_MODEL_INTERFACE_VERSION = "main-selection-read-model/v1"
LATEST_STRATEGY_ACTIVITY_FILE = "latest_strategy_activity.json"
STRATEGY_ACTIVITY_FILE = "strategy_activity.json"
ACTIVITY_STREAMS = (EVENT_STREAM, INTENT_STREAM, REJECTION_STREAM)
CONTINUOUS_EXECUTION_PROPOSAL_EVENT = "continuous_execution_proposal_recorded"
CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT = (
    "continuous_execution_scheduler_activity_recorded"
)
ACTIONABLE_ENTRY_PLANS = {"buy_now", "buy_on_pullback", "buy_breakout", "accumulate"}
PROPOSAL_CANDIDATE_SUMMARY_FIELDS = (
    "rank",
    "symbol",
    "code",
    "name",
    "score",
    "confidence",
    "entry_plan",
    "suggested_position_pct",
    "risk_level",
    "public_summary",
    "experimental",
    "review_required",
)
SCHEDULER_EVENT_REF_FIELDS = (
    "trade_date",
    "stream",
    "type",
    "agent_id",
    "phase",
    "status",
    "symbol",
    "request_source",
    "candidate_count",
    "actionable_candidate_count",
)
SCHEDULER_SKIP_SUMMARY_FIELDS = (
    "stage",
    "reason_code",
    "source",
    "event_index",
    "payload_index",
    "result_index",
    "index",
    "agent_id",
)


def _public_source_label(value: Any, *, default: str = "") -> str:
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


def _contains_private_text(value: Any) -> bool:
    text = str(value or "")
    lowered = text.lower()
    private_markers = (
        "selection_agents/agents",
        "selection_agents\\agents",
        "/users/",
        "\\users\\",
        "runtime/",
        "runtime\\",
        "private",
        "raw_",
        "raw ",
        "snapshot",
        ".json",
        ".jsonl",
        "state_path",
        "runtime_root",
        "event_id",
        "source_event_id",
    )
    path_markers = ("/", "\\", "~", "://")
    return any(marker in lowered for marker in private_markers) or any(
        marker in text for marker in path_markers
    )


def _public_text(value: Any, *, limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text or _contains_private_text(text):
        return ""
    return text[:limit]


def _public_number(value: Any) -> int | float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 6)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number.is_integer():
        return int(number)
    return round(number, 6)


def _public_count_mapping(value: Any) -> dict[str, int | float]:
    counts: dict[str, int | float] = {}
    if not isinstance(value, Mapping):
        return counts
    for raw_key, raw_value in value.items():
        key = _public_source_label(raw_key, default="")
        count = _public_number(raw_value)
        if key and count is not None:
            counts[key] = count
    return counts


def _public_mapping_list(value: Any, fields: tuple[str, ...]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not isinstance(value, list):
        return records
    for item in value:
        if not isinstance(item, Mapping):
            continue
        public_item: dict[str, Any] = {}
        for field in fields:
            field_value = item.get(field)
            if field_value in ("", None):
                continue
            if field in {"source", "request_source", "phase_payload_source", "execution_bridge_source"}:
                field_value = _public_source_label(field_value, default="")
                if not field_value:
                    continue
            elif field in {
                "candidate_count",
                "actionable_candidate_count",
                "event_index",
                "payload_index",
                "result_index",
                "index",
            }:
                field_value = _public_number(field_value)
                if field_value is None:
                    continue
            else:
                field_value = _public_text(field_value, limit=120)
                if not field_value:
                    continue
            public_item[field] = field_value
        if public_item:
            records.append(public_item)
    return records


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted(
        {
            public_item
            for item in value
            if (public_item := _public_text(item, limit=80))
        }
    )


def _payload_agent_id(payload: Mapping[str, Any]) -> str:
    intent = payload.get("intent")
    if isinstance(intent, Mapping):
        value = intent.get("agent_id") or payload.get("agent_id")
    else:
        value = payload.get("agent_id")
    return _public_text(value, limit=80)


def _payload_event(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    metadata = payload.get("metadata")
    if not isinstance(metadata, Mapping):
        return {}
    event = metadata.get("event")
    if not isinstance(event, Mapping):
        return {}
    return event


def _activity_symbol(payload: Mapping[str, Any]) -> str:
    intent = payload.get("intent")
    if isinstance(intent, Mapping):
        value = intent.get("symbol") or payload.get("symbol")
    else:
        value = payload.get("symbol")
    if not value:
        event = _payload_event(payload)
        symbols = event.get("symbols")
        if isinstance(symbols, (list, tuple)) and symbols:
            value = symbols[0]
    if not value:
        phase_payload = payload.get("phase_payload")
        results = phase_payload.get("results") if isinstance(phase_payload, Mapping) else []
        if isinstance(results, list):
            for result in results:
                if not isinstance(result, Mapping):
                    continue
                candidates = result.get("candidates")
                if not isinstance(candidates, list):
                    continue
                for candidate in candidates:
                    if isinstance(candidate, Mapping) and candidate.get("symbol"):
                        value = candidate.get("symbol")
                        break
                if value:
                    break
    return _public_text(value, limit=80)


def _proposal_candidate_summary(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    phase_payload = payload.get("phase_payload")
    results = phase_payload.get("results") if isinstance(phase_payload, Mapping) else []
    if not isinstance(results, list):
        return []
    summaries: list[dict[str, Any]] = []
    for result in results:
        if not isinstance(result, Mapping):
            continue
        candidates = result.get("candidates")
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            summary = {
                field: (
                    _public_number(candidate[field])
                    if field in {"rank", "score", "confidence", "suggested_position_pct"}
                    else (
                        bool(candidate[field])
                        if field in {"experimental", "review_required"}
                        else _public_text(candidate[field], limit=160)
                    )
                )
                for field in PROPOSAL_CANDIDATE_SUMMARY_FIELDS
                if field in candidate and candidate[field] not in (None, "")
            }
            summary = {
                field: value
                for field, value in summary.items()
                if value not in (None, "")
            }
            if summary:
                summaries.append(summary)
    return summaries


def _proposal_actionable_candidate_count(
    payload: Mapping[str, Any],
    candidate_summary: list[dict[str, Any]],
) -> Any:
    if payload.get("actionable_candidate_count") is not None:
        return _public_number(payload.get("actionable_candidate_count"))
    if not candidate_summary:
        return None
    return sum(
        1
        for candidate in candidate_summary
        if str(candidate.get("entry_plan") or "") in ACTIONABLE_ENTRY_PLANS
    )


def _activity_side(payload: Mapping[str, Any]) -> str:
    intent = payload.get("intent")
    if isinstance(intent, Mapping):
        value = intent.get("side") or payload.get("side")
    else:
        value = payload.get("side")
    return _public_text(value, limit=80)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def format_strategy_activity_prompt(payload: Mapping[str, Any]) -> str:
    lines = [
        f"主策活动流 {payload.get('trade_date') or ''}",
        f"活动数: {payload.get('activity_count') or 0}",
    ]
    for item in list(payload.get("activity") or [])[-20:]:
        agent = item.get("agent_id") or "-"
        stream = item.get("stream") or "-"
        event_type = item.get("observation_type") or item.get("type") or "-"
        if item.get("type") == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT:
            request_source = item.get("scheduler_request_source") or item.get("request_source") or "-"
            lines.append(
                f"- {item.get('generated_at') or ''} [{stream}] "
                f"{agent} {event_type} source={request_source} "
                f"requests={item.get('scheduled_count') or item.get('request_count') or 0} "
                f"proposals={item.get('proposal_count') or 0} "
                f"skipped={item.get('skipped_count') or 0}"
            )
            continue
        symbol = f" {item.get('symbol')}" if item.get("symbol") else ""
        reason = f" reason={item.get('reason_code')}" if item.get("reason_code") else ""
        proposal = ""
        if item.get("type") == CONTINUOUS_EXECUTION_PROPOSAL_EVENT:
            request_source = item.get("request_source") or "-"
            candidate_count = item.get("proposal_candidate_count")
            actionable_count = item.get("proposal_actionable_candidate_count")
            proposal = (
                f" source={request_source}"
                f" candidates={candidate_count if candidate_count is not None else 0}"
                f" actionable={actionable_count if actionable_count is not None else 0}"
            )
        lines.append(
            f"- {item.get('generated_at') or ''} [{stream}] "
            f"{agent} {event_type}{symbol}{reason}{proposal}"
        )
    return "\n".join(lines)


class MainSelectionStrategyActivityReadModel:
    def __init__(
        self,
        event_repo: MainSelectionRuntimeEventRepository | None = None,
        *,
        root: str | Path = DEFAULT_RUNTIME_ROOT,
    ) -> None:
        self.event_repo = event_repo or MainSelectionRuntimeEventRepository(root)
        self.root = self.event_repo.root
        self.read_model_root = self.root / "read_models"

    def _activity_record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(record.get("payload") or {})
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), Mapping) else {}
        event = _payload_event(payload)
        source = payload.get("source") or metadata.get("source") or event.get("source") or ""
        record_type = str(record.get("type") or "")
        is_proposal = (
            record_type == CONTINUOUS_EXECUTION_PROPOSAL_EVENT
            or payload.get("observation_type") == CONTINUOUS_EXECUTION_PROPOSAL_EVENT
        )
        is_scheduler_activity = (
            record_type == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
            or payload.get("observation_type") == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
        )
        proposal_summary = _proposal_candidate_summary(payload) if is_proposal else []
        proposal_candidate_count = (
            _public_number(payload.get("candidate_count"))
            if payload.get("candidate_count") is not None
            else (len(proposal_summary) if is_proposal else None)
        )
        proposal_actionable_count = (
            _proposal_actionable_candidate_count(payload, proposal_summary)
            if is_proposal
            else None
        )
        scheduler_event_refs = (
            _public_mapping_list(payload.get("event_refs"), SCHEDULER_EVENT_REF_FIELDS)
            if is_scheduler_activity
            else []
        )
        scheduler_skip_summary = (
            _public_mapping_list(payload.get("skip_summary"), SCHEDULER_SKIP_SUMMARY_FIELDS)
            if is_scheduler_activity
            else []
        )
        scheduler_agent_ids = _string_list(payload.get("agent_ids")) if is_scheduler_activity else []
        if not scheduler_agent_ids and scheduler_event_refs:
            scheduler_agent_ids = _string_list(
                [item.get("agent_id") for item in scheduler_event_refs]
            )
        scheduler_symbols = _string_list(payload.get("symbols")) if is_scheduler_activity else []
        if not scheduler_symbols and scheduler_event_refs:
            scheduler_symbols = _string_list(
                [item.get("symbol") for item in scheduler_event_refs]
            )
        return {
            "_sort_event_id": str(record.get("event_id") or ""),
            "stream": _public_text(record.get("stream"), limit=80),
            "type": record_type,
            "activity_kind": (
                "continuous_execution_scheduler"
                if is_scheduler_activity
                else (
                    "continuous_execution_proposal"
                    if is_proposal
                    else _public_text(record.get("stream"), limit=80)
                )
            ),
            "observation_type": _public_text(
                payload.get("observation_type") or event.get("event_type"),
                limit=120,
            ),
            "trade_date": _public_text(record.get("trade_date"), limit=32),
            "generated_at": _public_text(
                record.get("generated_at") or payload.get("generated_at"),
                limit=64,
            ),
            "agent_id": _payload_agent_id(payload),
            "agent_name": _public_text(payload.get("agent_name"), limit=120),
            "phase": _public_text(payload.get("phase"), limit=80),
            "status": _public_text(payload.get("status"), limit=80),
            "symbol": _activity_symbol(payload),
            "side": _activity_side(payload),
            "entry_plan": _public_text(payload.get("entry_plan"), limit=80),
            "summary": _public_text(
                payload.get("summary") or payload.get("public_summary"),
                limit=240,
            ),
            "reason_code": _public_text(payload.get("reason_code"), limit=120),
            "reason": _public_text(
                payload.get("reason") or payload.get("blocking_reason"),
                limit=240,
            ),
            "candidate_count": _public_number(payload.get("candidate_count")),
            "actionable_candidate_count": _public_number(payload.get("actionable_candidate_count")),
            "source": _public_source_label(source, default=""),
            "request_source": _public_source_label(payload.get("request_source"), default=""),
            "proposal_candidate_count": proposal_candidate_count,
            "proposal_actionable_candidate_count": proposal_actionable_count,
            "proposal_candidate_summary": proposal_summary,
            "scheduler_mode": _public_text(payload.get("mode"), limit=80) if is_scheduler_activity else "",
            "scheduler_request_source": (
                _public_source_label(payload.get("request_source"), default="")
                if is_scheduler_activity
                else ""
            ),
            "phase_payload_source": (
                _public_source_label(payload.get("phase_payload_source"), default="")
                if is_scheduler_activity
                else ""
            ),
            "execution_bridge_source": (
                _public_source_label(payload.get("execution_bridge_source"), default="")
                if is_scheduler_activity
                else ""
            ),
            "scheduled_count": _public_number(payload.get("scheduled_count")) if is_scheduler_activity else None,
            "request_count": _public_number(payload.get("request_count")) if is_scheduler_activity else None,
            "dispatch_count": _public_number(payload.get("dispatch_count")) if is_scheduler_activity else None,
            "proposal_count": _public_number(payload.get("proposal_count")) if is_scheduler_activity else None,
            "skipped_count": _public_number(payload.get("skipped_count")) if is_scheduler_activity else None,
            "scheduler_event_refs": scheduler_event_refs,
            "scheduler_skip_summary": scheduler_skip_summary,
            "scheduler_skip_reason_counts": (
                _public_count_mapping(payload.get("skip_reason_counts"))
                if is_scheduler_activity and isinstance(payload.get("skip_reason_counts"), Mapping)
                else {}
            ),
            "scheduler_agent_ids": scheduler_agent_ids,
            "scheduler_symbols": scheduler_symbols,
        }

    def _resolve_trade_date(self, trade_date: str | None) -> str:
        if trade_date:
            return str(trade_date)
        dates = self.event_repo.list_trade_dates()
        if not dates:
            return ""
        return dates[-1]

    def build_latest_activity(
        self,
        trade_date: str | None = None,
        *,
        limit: int = 100,
    ) -> dict[str, Any]:
        resolved_trade_date = self._resolve_trade_date(trade_date)
        records: list[dict[str, Any]] = []
        stream_counts: dict[str, int] = {}
        all_streams = self.event_repo.load_all_streams(resolved_trade_date) if resolved_trade_date else {}
        for stream in ACTIVITY_STREAMS:
            stream_records = all_streams.get(stream, [])
            stream_counts[stream] = len(stream_records)
            records.extend(self._activity_record(item) for item in stream_records)
        records.sort(
            key=lambda item: (
                item.get("generated_at") or "",
                item.get("_sort_event_id") or "",
            )
        )
        if limit > 0:
            records = records[-limit:]
        for record in records:
            record.pop("_sort_event_id", None)

        agents: dict[str, dict[str, Any]] = {}
        for record in records:
            agent_id = str(record.get("agent_id") or "")
            if not agent_id:
                continue
            agent = agents.setdefault(
                agent_id,
                {
                    "agent_id": agent_id,
                    "agent_name": str(record.get("agent_name") or agent_id),
                    "event_count": 0,
                    "intent_count": 0,
                    "rejection_count": 0,
                    "last_event_at": "",
                    "last_phase": "",
                    "last_status": "",
                },
            )
            agent["event_count"] += 1
            stream = str(record.get("stream") or "")
            if stream == INTENT_STREAM:
                agent["intent_count"] += 1
            elif stream == REJECTION_STREAM:
                agent["rejection_count"] += 1
            if str(record.get("generated_at") or "") >= str(agent.get("last_event_at") or ""):
                agent["last_event_at"] = record.get("generated_at") or ""
                agent["last_phase"] = record.get("phase") or ""
                agent["last_status"] = record.get("status") or ""

        payload = {
            "interface_version": READ_MODEL_INTERFACE_VERSION,
            "trade_date": resolved_trade_date,
            "generated_at": _now_iso(),
            "source_streams": list(ACTIVITY_STREAMS),
            "stream_counts": stream_counts,
            "activity_count": len(records),
            "agents": sorted(agents.values(), key=lambda item: item["agent_id"]),
            "by_agent": {
                agent["agent_id"]: agent
                for agent in sorted(agents.values(), key=lambda item: item["agent_id"])
            },
            "activity": records,
            "items": records,
        }
        payload["prompt_context"] = format_strategy_activity_prompt(payload)
        return payload

    def save_latest_activity(
        self,
        trade_date: str | None = None,
        *,
        limit: int = 100,
    ) -> dict[str, Any]:
        payload = self.build_latest_activity(trade_date, limit=limit)
        dated_path = self.read_model_root / str(payload["trade_date"]) / STRATEGY_ACTIVITY_FILE
        latest_path = self.read_model_root / LATEST_STRATEGY_ACTIVITY_FILE
        dated_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
        dated_path.write_text(text + "\n", encoding="utf-8")
        latest_path.write_text(text + "\n", encoding="utf-8")
        return payload

    def load_latest_activity(self) -> dict[str, Any] | None:
        path = self.read_model_root / LATEST_STRATEGY_ACTIVITY_FILE
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


__all__ = [
    "ACTIVITY_STREAMS",
    "CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT",
    "LATEST_STRATEGY_ACTIVITY_FILE",
    "MainSelectionStrategyActivityReadModel",
    "READ_MODEL_INTERFACE_VERSION",
    "STRATEGY_ACTIVITY_FILE",
    "format_strategy_activity_prompt",
]
