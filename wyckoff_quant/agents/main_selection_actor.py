"""Passive StrategyActor adapter for the main-selection migration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_contracts import (
    CONTINUOUS_EXECUTION_PHASE,
    PRIVATE_CANDIDATE_METADATA_KEYS,
    PRIVATE_RESULT_METADATA_KEYS,
    AgentCandidate,
    AgentPhaseResult,
)
from wyckoff_quant.agents.main_selection_intents import TradingIntent


STRATEGY_ACTOR_INTERFACE_VERSION = "main-selection-strategy-actor/v1"
STRATEGY_ACTOR_EVENT_INTERFACE_VERSION = "main-selection-strategy-actor-event/v1"
CONTINUOUS_EXECUTION_INTERFACE_VERSION = "main-selection-continuous-execution/v1"
CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION = (
    "main-selection-continuous-execution-proposal/v1"
)
CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION = (
    "main-selection-continuous-execution-proposal-request/v1"
)
CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION = (
    "main-selection-continuous-execution-dispatch/v1"
)
CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION = (
    "main-selection-continuous-execution-scheduler/v1"
)
STRATEGY_ACTOR_OBSERVATION_EVENT = "strategy_actor_observation_recorded"
STRATEGY_ACTOR_INTENT_EVENT = "strategy_actor_intent_observed"
CONTINUOUS_EXECUTION_PROPOSAL_EVENT = "continuous_execution_proposal_recorded"
TIMER_TICK_EVENT = "timer_tick"
ANALYSIS_UPDATE_EVENT = "analysis_update"
MARKET_SNAPSHOT_EVENT = "market_snapshot"
BUY_ENTRY_PLANS = frozenset({"buy_at_open", "buy_now", "buy_before_close"})
SELL_ENTRY_PLANS = frozenset({"cancel"})
ACTIONABLE_ENTRY_PLANS = BUY_ENTRY_PLANS | SELL_ENTRY_PLANS
PRIVATE_ACTOR_EVENT_METADATA_KEYS = frozenset(
    PRIVATE_RESULT_METADATA_KEYS
    | PRIVATE_CANDIDATE_METADATA_KEYS
    | {
        "candidate",
        "candidates",
        "chain_analysis",
        "intel_decisions",
        "payload",
        "private_notes",
        "private_thesis",
        "raw_live_snapshot",
        "raw_market_snapshot",
    }
)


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


def _string_tuple(values: Any) -> tuple[str, ...]:
    if values in ("", None):
        return ()
    if isinstance(values, str):
        return (values,)
    if isinstance(values, (list, tuple)):
        return tuple(str(item) for item in values if str(item))
    return (str(values),)


def _is_public_actor_event_metadata_key(key: Any) -> bool:
    text = str(key or "")
    lowered = text.lower()
    if lowered in PRIVATE_ACTOR_EVENT_METADATA_KEYS:
        return False
    private_markers = ("private", "raw_", "_raw", "payload", "candidate")
    return not any(marker in lowered for marker in private_markers)


def _public_actor_event_metadata_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _public_actor_event_metadata_value(item)
            for key, item in value.items()
            if _is_public_actor_event_metadata_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [_public_actor_event_metadata_value(item) for item in value]
    if isinstance(value, str):
        return _public_reference(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _public_actor_event_metadata(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    return {
        str(key): _public_actor_event_metadata_value(value)
        for key, value in dict(payload or {}).items()
        if _is_public_actor_event_metadata_key(key)
    }


def _public_reference(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    lowered = text.lower()
    private_markers = (
        "/agents/",
        "\\agents\\",
        "selection_agents/agents/",
        "selection_agents\\agents\\",
        "private",
    )
    if any(marker in lowered for marker in private_markers):
        return ""
    if text.startswith(("/", "\\", "~")) or "://" in lowered:
        return ""
    if len(text) > 1 and text[1] == ":":
        return ""
    return text


def _public_proposal_record(record: Mapping[str, Any]) -> dict[str, Any]:
    payload = record.get("payload")
    if not isinstance(payload, Mapping):
        payload = record

    symbol = str(payload.get("symbol") or "").strip()
    if not symbol:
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
                        symbol = str(candidate.get("symbol") or "")
                        break
                if symbol:
                    break

    public_record: dict[str, Any] = {
        "trade_date": _public_trade_date(record.get("trade_date") or payload.get("trade_date")),
        "generated_at": _public_generated_at(
            record.get("generated_at") or payload.get("generated_at")
        ),
        "stream": record.get("stream"),
        "type": record.get("type"),
        "agent_id": _public_source_label(payload.get("agent_id"), default=""),
        "phase": _public_source_label(payload.get("phase"), default=""),
        "status": _public_source_label(payload.get("status"), default=""),
        "symbol": _public_reference(symbol),
        "request_source": _public_source_label(payload.get("request_source"), default="explicit"),
        "candidate_count": payload.get("candidate_count") or 0,
        "actionable_candidate_count": payload.get("actionable_candidate_count") or 0,
    }
    return {key: value for key, value in public_record.items() if value not in ("", None)}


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


def _public_reference_tuple(values: tuple[str, ...] | list[str] | None) -> tuple[str, ...]:
    return tuple(ref for ref in (_public_reference(item) for item in values or ()) if ref)


@dataclass(frozen=True)
class StrategyActorEvent:
    event_type: str
    trade_date: str
    generated_at: str
    summary: str = ""
    event_id: str = ""
    tick_name: str = ""
    phase_hint: str = ""
    symbols: tuple[str, ...] = ()
    analysis_refs: tuple[str, ...] = ()
    source_event_ids: tuple[str, ...] = ()
    source: str = ""
    analysis_kind: str = ""
    snapshot_ref: str = ""
    breadth_ref: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def timer_tick(
        cls,
        *,
        trade_date: str,
        generated_at: str,
        tick_name: str,
        phase_hint: str = "",
        summary: str = "",
        source_event_ids: tuple[str, ...] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> "StrategyActorEvent":
        return TimerTick(
            trade_date=trade_date,
            generated_at=generated_at,
            tick_name=tick_name,
            phase_hint=phase_hint,
            summary=summary,
            source_event_ids=source_event_ids,
            metadata=metadata or {},
        ).to_actor_event()

    @classmethod
    def analysis_update(
        cls,
        *,
        trade_date: str,
        generated_at: str,
        summary: str,
        symbols: tuple[str, ...] = (),
        analysis_refs: tuple[str, ...] = (),
        analysis_kind: str = "",
        phase_hint: str = "",
        source_event_ids: tuple[str, ...] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> "StrategyActorEvent":
        return AnalysisUpdateEvent(
            trade_date=trade_date,
            generated_at=generated_at,
            summary=summary,
            symbols=symbols,
            analysis_refs=analysis_refs,
            analysis_kind=analysis_kind,
            phase_hint=phase_hint,
            source_event_ids=source_event_ids,
            metadata=metadata or {},
        ).to_actor_event()

    @classmethod
    def market_snapshot(
        cls,
        *,
        trade_date: str,
        generated_at: str,
        summary: str,
        symbols: tuple[str, ...] = (),
        snapshot_ref: str = "",
        breadth_ref: str = "",
        phase_hint: str = "",
        source_event_ids: tuple[str, ...] = (),
        metadata: Mapping[str, Any] | None = None,
    ) -> "StrategyActorEvent":
        return MarketSnapshotEvent(
            trade_date=trade_date,
            generated_at=generated_at,
            summary=summary,
            symbols=symbols,
            snapshot_ref=snapshot_ref,
            breadth_ref=breadth_ref,
            phase_hint=phase_hint,
            source_event_ids=source_event_ids,
            metadata=metadata or {},
        ).to_actor_event()

    def to_event_payload(self) -> dict[str, Any]:
        return {
            "actor_event_interface_version": STRATEGY_ACTOR_EVENT_INTERFACE_VERSION,
            "event_type": self.event_type,
            "event_id": _public_source_label(self.event_id, default=""),
            "trade_date": self.trade_date,
            "generated_at": self.generated_at,
            "summary": self.summary,
            "tick_name": self.tick_name,
            "phase_hint": self.phase_hint,
            "symbols": list(_string_tuple(list(self.symbols))),
            "analysis_refs": list(_public_reference_tuple(list(self.analysis_refs))),
            "source_event_ids": list(_public_reference_tuple(list(self.source_event_ids))),
            "source": _public_source_label(self.source, default=""),
            "analysis_kind": self.analysis_kind,
            "snapshot_ref": _public_reference(self.snapshot_ref),
            "breadth_ref": _public_reference(self.breadth_ref),
            "metadata": _public_actor_event_metadata(self.metadata),
        }


@dataclass(frozen=True)
class TimerTick:
    trade_date: str
    generated_at: str
    tick_name: str
    phase_hint: str = ""
    summary: str = ""
    source_event_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    event_id: str = ""
    source: str = "timer"

    def to_actor_event(self) -> StrategyActorEvent:
        return StrategyActorEvent(
            event_type=TIMER_TICK_EVENT,
            event_id=self.event_id,
            trade_date=self.trade_date,
            generated_at=self.generated_at,
            tick_name=self.tick_name,
            phase_hint=self.phase_hint,
            summary=self.summary,
            source_event_ids=_string_tuple(self.source_event_ids),
            source=self.source,
            metadata=self.metadata,
        )

    def to_event_payload(self) -> dict[str, Any]:
        return self.to_actor_event().to_event_payload()


@dataclass(frozen=True)
class AnalysisUpdateEvent:
    trade_date: str
    generated_at: str
    summary: str
    symbols: tuple[str, ...] = ()
    analysis_refs: tuple[str, ...] = ()
    analysis_kind: str = ""
    phase_hint: str = ""
    source_event_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    event_id: str = ""
    source: str = "analysis"

    def to_actor_event(self) -> StrategyActorEvent:
        return StrategyActorEvent(
            event_type=ANALYSIS_UPDATE_EVENT,
            event_id=self.event_id,
            trade_date=self.trade_date,
            generated_at=self.generated_at,
            summary=self.summary,
            phase_hint=self.phase_hint,
            symbols=_string_tuple(self.symbols),
            analysis_refs=_string_tuple(self.analysis_refs),
            source_event_ids=_string_tuple(self.source_event_ids),
            source=self.source,
            analysis_kind=self.analysis_kind,
            metadata=self.metadata,
        )

    def to_event_payload(self) -> dict[str, Any]:
        return self.to_actor_event().to_event_payload()


@dataclass(frozen=True)
class MarketSnapshotEvent:
    trade_date: str
    generated_at: str
    summary: str
    symbols: tuple[str, ...] = ()
    snapshot_ref: str = ""
    breadth_ref: str = ""
    phase_hint: str = ""
    source_event_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    event_id: str = ""
    source: str = "market_snapshot"

    def to_actor_event(self) -> StrategyActorEvent:
        return StrategyActorEvent(
            event_type=MARKET_SNAPSHOT_EVENT,
            event_id=self.event_id,
            trade_date=self.trade_date,
            generated_at=self.generated_at,
            summary=self.summary,
            phase_hint=self.phase_hint,
            symbols=_string_tuple(self.symbols),
            source_event_ids=_string_tuple(self.source_event_ids),
            source=self.source,
            snapshot_ref=self.snapshot_ref,
            breadth_ref=self.breadth_ref,
            metadata=self.metadata,
        )

    def to_event_payload(self) -> dict[str, Any]:
        return self.to_actor_event().to_event_payload()


StrategyActorInputEvent = StrategyActorEvent | TimerTick | AnalysisUpdateEvent | MarketSnapshotEvent
StrategyActorCandidateInput = AgentCandidate | Mapping[str, Any]


def _coerce_strategy_actor_event(event: StrategyActorInputEvent) -> StrategyActorEvent:
    if isinstance(event, StrategyActorEvent):
        return event
    return event.to_actor_event()


def _public_actor_event(event: StrategyActorEvent) -> StrategyActorEvent:
    trade_date = _public_trade_date(event.trade_date)
    if not trade_date:
        raise ValueError("missing_trade_date")
    return StrategyActorEvent(
        event_type=event.event_type,
        event_id=event.event_id,
        trade_date=trade_date,
        generated_at=_public_generated_at(event.generated_at) or _now_iso(),
        summary=event.summary,
        tick_name=event.tick_name,
        phase_hint=event.phase_hint,
        symbols=event.symbols,
        analysis_refs=event.analysis_refs,
        source_event_ids=event.source_event_ids,
        source=event.source,
        analysis_kind=event.analysis_kind,
        snapshot_ref=event.snapshot_ref,
        breadth_ref=event.breadth_ref,
        metadata=event.metadata,
    )


def _public_agent_candidate(candidate: AgentCandidate | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(candidate, AgentCandidate):
        return candidate.to_public_dict()
    return AgentCandidate.from_dict(candidate).to_public_dict()


def build_continuous_execution_phase_payload(
    *,
    trade_date: str,
    generated_at: str,
    agent_id: str,
    agent_name: str,
    candidates: tuple[StrategyActorCandidateInput, ...] | list[StrategyActorCandidateInput],
    public_summary: str = "",
    source_event: StrategyActorInputEvent | None = None,
    status: str = "ok",
) -> dict[str, Any]:
    event_payload = (
        _public_actor_event(_coerce_strategy_actor_event(source_event)).to_event_payload()
        if source_event is not None
        else None
    )
    public_candidates = [_public_agent_candidate(item) for item in candidates]
    public_trade_date = _public_trade_date(trade_date)
    if not public_trade_date:
        raise ValueError("missing_trade_date")
    public_generated_at = _public_generated_at(generated_at) or _now_iso()
    agent_payload: dict[str, Any] = {
        "agent_id": str(agent_id),
        "agent_name": str(agent_name),
        "status": str(status),
        "public_summary": str(public_summary),
        "candidates": public_candidates,
        "metadata": {
            "source": "continuous_execution_phase_builder",
            "actor_mode": "paper_only_feature_flag",
        },
    }
    if event_payload is not None:
        agent_payload["metadata"]["source_event"] = event_payload
    payload = {
        "interface_version": CONTINUOUS_EXECUTION_INTERFACE_VERSION,
        "mode": CONTINUOUS_EXECUTION_PHASE,
        "phase": CONTINUOUS_EXECUTION_PHASE,
        "trade_date": public_trade_date,
        "generated_at": public_generated_at,
        "agent_count": 1,
        "results": [agent_payload],
    }
    symbols = ", ".join(
        str(item.get("symbol") or "")
        for item in public_candidates
        if item.get("symbol")
    )
    payload["prompt_context"] = (
        f"{agent_name} continuous_execution 候选: {symbols or '无'}"
    )
    return payload


@dataclass(frozen=True)
class ContinuousExecutionProposal:
    trade_date: str
    generated_at: str
    agent_id: str
    agent_name: str
    public_summary: str
    phase_payload: Mapping[str, Any]
    status: str = "preview"
    request_source: str = "explicit"

    @classmethod
    def from_actor_event(
        cls,
        *,
        agent_id: str,
        agent_name: str,
        event: StrategyActorInputEvent,
        candidates: tuple[StrategyActorCandidateInput, ...] | list[StrategyActorCandidateInput],
        public_summary: str = "",
        status: str = "preview",
        request_source: str = "explicit",
    ) -> "ContinuousExecutionProposal":
        actor_event = _public_actor_event(_coerce_strategy_actor_event(event))
        summary = str(public_summary or actor_event.summary)
        phase_payload = build_continuous_execution_phase_payload(
            trade_date=actor_event.trade_date,
            generated_at=actor_event.generated_at,
            agent_id=agent_id,
            agent_name=agent_name,
            candidates=candidates,
            public_summary=summary,
            source_event=actor_event,
            status=status,
        )
        return cls(
            trade_date=actor_event.trade_date,
            generated_at=actor_event.generated_at,
            agent_id=str(agent_id),
            agent_name=str(agent_name),
            public_summary=summary,
            phase_payload=phase_payload,
            status=str(status),
            request_source=_public_source_label(request_source, default="explicit"),
        )

    def _public_candidates(self) -> list[Mapping[str, Any]]:
        results = self.phase_payload.get("results") if isinstance(self.phase_payload, Mapping) else []
        if not isinstance(results, list) or not results:
            return []
        first_result = results[0]
        if not isinstance(first_result, Mapping):
            return []
        candidates = first_result.get("candidates")
        if not isinstance(candidates, list):
            return []
        return [item for item in candidates if isinstance(item, Mapping)]

    def to_event_payload(self) -> dict[str, Any]:
        candidates = self._public_candidates()
        actionable_count = sum(
            1
            for candidate in candidates
            if str(candidate.get("entry_plan") or "") in ACTIONABLE_ENTRY_PLANS
        )
        return {
            "proposal_interface_version": CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION,
            "observation_type": CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
            "trade_date": self.trade_date,
            "generated_at": self.generated_at,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "phase": CONTINUOUS_EXECUTION_PHASE,
            "status": self.status,
            "summary": self.public_summary,
            "public_summary": self.public_summary,
            "candidate_count": len(candidates),
            "actionable_candidate_count": actionable_count,
            "source": "continuous_execution_preview",
            "request_source": self.request_source,
            "phase_payload": dict(self.phase_payload),
        }


@dataclass(frozen=True)
class ContinuousExecutionProposalRequest:
    agent_id: str
    agent_name: str
    candidates: tuple[StrategyActorCandidateInput, ...] = ()
    public_summary: str = ""
    status: str = "preview"
    source: str = "explicit"

    @classmethod
    def from_phase_result(
        cls,
        result: AgentPhaseResult,
        *,
        public_summary: str = "",
        status: str = "preview",
        source: str = "phase_result",
    ) -> "ContinuousExecutionProposalRequest":
        return cls(
            agent_id=result.agent_id,
            agent_name=result.agent_name,
            candidates=tuple(result.candidates),
            public_summary=str(public_summary or result.public_summary),
            status=status,
            source=_public_source_label(source, default="phase_result"),
        )

    def to_dispatch_payload(self) -> dict[str, Any]:
        public_candidates = [_public_agent_candidate(item) for item in self.candidates]
        return {
            "proposal_request_interface_version": (
                CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION
            ),
            "agent_id": str(self.agent_id),
            "agent_name": str(self.agent_name),
            "public_summary": str(self.public_summary),
            "status": str(self.status),
            "source": _public_source_label(self.source, default="explicit"),
            "candidate_count": len(public_candidates),
            "candidates": public_candidates,
        }


ContinuousExecutionProposalInput = ContinuousExecutionProposalRequest | Mapping[str, Any]


def build_continuous_execution_proposal_requests_from_phase_payload(
    phase_payload: Mapping[str, Any],
    *,
    source: str = "phase_payload",
    status: str = "preview",
) -> list[ContinuousExecutionProposalRequest]:
    results = phase_payload.get("results") if isinstance(phase_payload, Mapping) else []
    if not isinstance(results, list):
        return []
    public_source = _public_source_label(source, default="phase_payload")
    requests: list[ContinuousExecutionProposalRequest] = []
    for result in results:
        if not isinstance(result, Mapping):
            continue
        agent_id = str(result.get("agent_id") or "")
        if not agent_id:
            continue
        candidates = result.get("candidates") or []
        if not isinstance(candidates, (list, tuple)):
            continue
        requests.append(
            ContinuousExecutionProposalRequest(
                agent_id=agent_id,
                agent_name=str(result.get("agent_name") or agent_id),
                candidates=tuple(candidates),
                public_summary=str(result.get("public_summary") or result.get("summary") or ""),
                status=str(result.get("status") or status),
                source=public_source,
            )
        )
    return requests


def build_continuous_execution_proposal_requests_from_execution_bridge_phase_result(
    phase_result: Mapping[str, Any],
    *,
    source: str = "execution_bridge_phase_result",
    status: str = "preview",
) -> list[ContinuousExecutionProposalRequest]:
    """Adapt execution_bridge phase_result output into observation-only requests."""

    return build_continuous_execution_proposal_requests_from_phase_payload(
        phase_result,
        source=source,
        status=status,
    )


class ContinuousExecutionProposalDispatcher:
    """Turns explicit event-driven candidate batches into observation-only proposals."""

    def __init__(self, adapter: PassiveStrategyActorAdapter | None = None) -> None:
        self.adapter = adapter or PassiveStrategyActorAdapter()

    def dispatch_event(
        self,
        *,
        event: StrategyActorInputEvent,
        proposals: Sequence[ContinuousExecutionProposalInput],
        default_status: str = "preview",
    ) -> dict[str, Any]:
        actor_event = _public_actor_event(_coerce_strategy_actor_event(event))
        records: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        for index, proposal_input in enumerate(proposals):
            try:
                payload = (
                    proposal_input.to_dispatch_payload()
                    if isinstance(proposal_input, ContinuousExecutionProposalRequest)
                    else proposal_input
                )
            except Exception as exc:
                del exc
                skipped.append(
                    {
                        "index": index,
                        "reason_code": "invalid_proposal",
                        "reason": "proposal could not be normalized",
                    }
                )
                continue
            if not isinstance(payload, Mapping):
                skipped.append({"index": index, "reason_code": "invalid_proposal"})
                continue
            agent_id = str(payload.get("agent_id") or "")
            if not agent_id:
                skipped.append({"index": index, "reason_code": "missing_agent_id"})
                continue
            candidates = payload.get("candidates", [])
            if not isinstance(candidates, (list, tuple)):
                skipped.append(
                    {
                        "index": index,
                        "agent_id": agent_id,
                        "reason_code": "invalid_candidates",
                    }
                )
                continue
            try:
                proposal = ContinuousExecutionProposal.from_actor_event(
                    agent_id=agent_id,
                    agent_name=str(payload.get("agent_name") or agent_id),
                    event=actor_event,
                    candidates=list(candidates),
                    public_summary=str(payload.get("public_summary") or actor_event.summary),
                    status=str(payload.get("status") or default_status),
                    request_source=_public_source_label(
                        payload.get("source"),
                        default="explicit",
                    ),
                )
                record = self.adapter.record_continuous_execution_proposal(proposal)
            except Exception as exc:
                del exc
                skipped.append(
                    {
                        "index": index,
                        "agent_id": agent_id,
                        "reason_code": "invalid_candidates",
                        "reason": "candidate batch could not be normalized",
                    }
                )
                continue
            records.append(_public_proposal_record(record or proposal.to_event_payload()))

        return {
            "interface_version": CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION,
            "mode": "observation_only",
            "trade_date": actor_event.trade_date,
            "generated_at": actor_event.generated_at,
            "proposal_count": len(records),
            "skipped_count": len(skipped),
            "records": records,
            "skipped": skipped,
        }


StrategyActorSchedulerEventInput = StrategyActorInputEvent | Mapping[str, Any]
ContinuousExecutionSchedulerPayloadInput = Mapping[str, Any] | None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _scheduler_skip(
    *,
    stage: str,
    reason_code: str,
    reason: str = "",
    index: int | None = None,
    event_index: int | None = None,
    payload_index: int | None = None,
    result_index: int | None = None,
    source: str = "",
    agent_id: str = "",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "stage": stage,
        "reason_code": reason_code,
    }
    if reason:
        payload["reason"] = reason
    if index is not None:
        payload["index"] = index
    if event_index is not None:
        payload["event_index"] = event_index
    if payload_index is not None:
        payload["payload_index"] = payload_index
    if result_index is not None:
        payload["result_index"] = result_index
    if source:
        payload["source"] = source
    if agent_id:
        payload["agent_id"] = agent_id
    return payload


def _actor_event_from_mapping(
    payload: Mapping[str, Any],
    *,
    fallback_trade_date: str = "",
    fallback_generated_at: str = "",
) -> StrategyActorEvent:
    event_type = str(payload.get("event_type") or payload.get("type") or "").strip()
    if not event_type:
        raise ValueError("missing_event_type")
    trade_date = _public_trade_date(payload.get("trade_date")) or _public_trade_date(
        fallback_trade_date
    )
    if not trade_date:
        raise ValueError("missing_trade_date")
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


def _coerce_scheduler_actor_event(
    event: StrategyActorSchedulerEventInput,
    *,
    fallback_trade_date: str = "",
    fallback_generated_at: str = "",
) -> StrategyActorEvent:
    if isinstance(event, Mapping):
        return _actor_event_from_mapping(
            event,
            fallback_trade_date=fallback_trade_date,
            fallback_generated_at=fallback_generated_at,
        )
    return _public_actor_event(_coerce_strategy_actor_event(event))


def _scheduler_requests_from_phase_payload(
    payload: ContinuousExecutionSchedulerPayloadInput,
    *,
    trade_date: str,
    payload_index: int,
    source: str,
    default_status: str,
) -> tuple[list[ContinuousExecutionProposalRequest], list[dict[str, Any]]]:
    public_source = _public_source_label(source, default="scheduler_source")
    if payload is None:
        return [], [
            _scheduler_skip(
                stage="payload_adapter",
                reason_code="missing_payload",
                payload_index=payload_index,
                source=public_source,
            )
        ]
    if not isinstance(payload, Mapping):
        return [], [
            _scheduler_skip(
                stage="payload_adapter",
                reason_code="malformed_payload",
                payload_index=payload_index,
                source=public_source,
            )
        ]

    payload_trade_date = _public_trade_date(payload.get("trade_date"))
    if trade_date and payload_trade_date and payload_trade_date != trade_date:
        return [], [
            _scheduler_skip(
                stage="payload_adapter",
                reason_code="stale_payload_trade_date",
                payload_index=payload_index,
                source=public_source,
            )
        ]

    results = payload.get("results")
    if results is None:
        return [], [
            _scheduler_skip(
                stage="payload_adapter",
                reason_code="missing_results",
                payload_index=payload_index,
                source=public_source,
            )
        ]
    if not isinstance(results, list):
        return [], [
            _scheduler_skip(
                stage="payload_adapter",
                reason_code="malformed_results",
                payload_index=payload_index,
                source=public_source,
            )
        ]
    if not results:
        return [], [
            _scheduler_skip(
                stage="payload_adapter",
                reason_code="empty_results",
                payload_index=payload_index,
                source=public_source,
            )
        ]

    requests: list[ContinuousExecutionProposalRequest] = []
    skipped: list[dict[str, Any]] = []
    for result_index, result in enumerate(results):
        if not isinstance(result, Mapping):
            skipped.append(
                _scheduler_skip(
                    stage="payload_adapter",
                    reason_code="malformed_result",
                    payload_index=payload_index,
                    result_index=result_index,
                    source=public_source,
                )
            )
            continue
        agent_id = str(result.get("agent_id") or "")
        if not agent_id:
            skipped.append(
                _scheduler_skip(
                    stage="payload_adapter",
                    reason_code="missing_agent_id",
                    payload_index=payload_index,
                    result_index=result_index,
                    source=public_source,
                )
            )
            continue
        candidates = result.get("candidates")
        if candidates is None or (
            isinstance(candidates, (list, tuple)) and len(candidates) == 0
        ):
            skipped.append(
                _scheduler_skip(
                    stage="payload_adapter",
                    reason_code="empty_candidates",
                    payload_index=payload_index,
                    result_index=result_index,
                    source=public_source,
                    agent_id=agent_id,
                )
            )
            continue
        if not isinstance(candidates, (list, tuple)):
            skipped.append(
                _scheduler_skip(
                    stage="payload_adapter",
                    reason_code="invalid_candidates",
                    payload_index=payload_index,
                    result_index=result_index,
                    source=public_source,
                    agent_id=agent_id,
                )
            )
            continue
        requests.append(
            ContinuousExecutionProposalRequest(
                agent_id=agent_id,
                agent_name=str(result.get("agent_name") or agent_id),
                candidates=tuple(candidates),
                public_summary=str(result.get("public_summary") or result.get("summary") or ""),
                status=str(result.get("status") or default_status),
                source=public_source,
            )
        )
    return requests, skipped


class ContinuousExecutionProposalScheduler:
    """Observation-only service that batches public payloads into proposal events."""

    def __init__(
        self,
        dispatcher: ContinuousExecutionProposalDispatcher | None = None,
        *,
        event_repo: Any | None = None,
    ) -> None:
        self.dispatcher = dispatcher or ContinuousExecutionProposalDispatcher(
            PassiveStrategyActorAdapter(event_repo)
        )

    def _normalize_events(
        self,
        actor_events: Any,
        *,
        trade_date: str,
        generated_at: str,
    ) -> tuple[list[tuple[int, StrategyActorEvent]], list[dict[str, Any]]]:
        events: list[tuple[int, StrategyActorEvent]] = []
        skipped: list[dict[str, Any]] = []
        raw_events = _as_list(actor_events)
        if not raw_events:
            return [], [
                _scheduler_skip(
                    stage="event_adapter",
                    reason_code="missing_actor_event",
                )
            ]
        for index, raw_event in enumerate(raw_events):
            if raw_event is None:
                skipped.append(
                    _scheduler_skip(
                        stage="event_adapter",
                        reason_code="missing_actor_event",
                        event_index=index,
                    )
                )
                continue
            try:
                event = _coerce_scheduler_actor_event(
                    raw_event,
                    fallback_trade_date=trade_date,
                    fallback_generated_at=generated_at,
                )
            except ValueError as exc:
                skipped.append(
                    _scheduler_skip(
                        stage="event_adapter",
                        reason_code=str(exc),
                        event_index=index,
                    )
                )
                continue
            except Exception:
                skipped.append(
                    _scheduler_skip(
                        stage="event_adapter",
                        reason_code="malformed_actor_event",
                        event_index=index,
                    )
                )
                continue
            if trade_date and event.trade_date != trade_date:
                skipped.append(
                    _scheduler_skip(
                        stage="event_adapter",
                        reason_code="stale_event_trade_date",
                        event_index=index,
                    )
                )
                continue
            events.append((index, event))
        return events, skipped

    def _normalize_payload_requests(
        self,
        payloads: Any,
        *,
        trade_date: str,
        source: str,
        default_status: str,
    ) -> tuple[list[ContinuousExecutionProposalRequest], list[dict[str, Any]]]:
        requests: list[ContinuousExecutionProposalRequest] = []
        skipped: list[dict[str, Any]] = []
        raw_payloads = _as_list(payloads)
        if not raw_payloads:
            return [], [
                _scheduler_skip(
                    stage="payload_adapter",
                    reason_code="missing_payload",
                    source=source,
                )
            ]
        for payload_index, payload in enumerate(raw_payloads):
            payload_requests, payload_skips = _scheduler_requests_from_phase_payload(
                payload,
                trade_date=trade_date,
                payload_index=payload_index,
                source=source,
                default_status=default_status,
            )
            requests.extend(payload_requests)
            skipped.extend(payload_skips)
        return requests, skipped

    def schedule(
        self,
        *,
        trade_date: str,
        actor_events: Sequence[StrategyActorSchedulerEventInput]
        | StrategyActorSchedulerEventInput
        | None,
        phase_payloads: Sequence[ContinuousExecutionSchedulerPayloadInput]
        | ContinuousExecutionSchedulerPayloadInput
        | None = None,
        execution_bridge_phase_results: Sequence[ContinuousExecutionSchedulerPayloadInput]
        | ContinuousExecutionSchedulerPayloadInput
        | None = None,
        generated_at: str = "",
        proposal_status: str = "scheduled",
        phase_payload_source: str = "scheduler_phase_payload",
        execution_bridge_source: str = "scheduler_execution_bridge_phase_result",
    ) -> dict[str, Any]:
        normalized_trade_date = _public_trade_date(trade_date)
        normalized_generated_at = _public_generated_at(generated_at) or _now_iso()
        normalized_phase_payload_source = _public_source_label(
            phase_payload_source,
            default="scheduler_phase_payload",
        )
        normalized_execution_bridge_source = _public_source_label(
            execution_bridge_source,
            default="scheduler_execution_bridge_phase_result",
        )
        events, skipped = self._normalize_events(
            actor_events,
            trade_date=normalized_trade_date,
            generated_at=normalized_generated_at,
        )

        phase_requests: list[ContinuousExecutionProposalRequest] = []
        phase_skips: list[dict[str, Any]] = []
        bridge_requests: list[ContinuousExecutionProposalRequest] = []
        bridge_skips: list[dict[str, Any]] = []
        if phase_payloads is not None:
            phase_requests, phase_skips = self._normalize_payload_requests(
                phase_payloads,
                trade_date=normalized_trade_date,
                source=normalized_phase_payload_source,
                default_status=proposal_status,
            )
        if execution_bridge_phase_results is not None:
            bridge_requests, bridge_skips = self._normalize_payload_requests(
                execution_bridge_phase_results,
                trade_date=normalized_trade_date,
                source=normalized_execution_bridge_source,
                default_status=proposal_status,
            )
        if phase_payloads is None and execution_bridge_phase_results is None:
            skipped.append(
                _scheduler_skip(
                    stage="payload_adapter",
                    reason_code="missing_payload",
                )
            )
        skipped.extend(phase_skips)
        skipped.extend(bridge_skips)
        requests = phase_requests + bridge_requests

        if not requests:
            skipped.append(
                _scheduler_skip(
                    stage="scheduler",
                    reason_code="no_schedulable_requests",
                )
            )
        if not events:
            skipped.append(
                _scheduler_skip(
                    stage="scheduler",
                    reason_code="no_schedulable_events",
                )
            )

        dispatch_count = 0
        records: list[dict[str, Any]] = []
        if requests and events:
            for event_index, event in events:
                dispatch_result = self.dispatcher.dispatch_event(
                    event=event,
                    proposals=requests,
                    default_status=proposal_status,
                )
                dispatch_count += 1
                records.extend(
                    record
                    for record in dispatch_result.get("records", [])
                    if isinstance(record, Mapping)
                )
                for skip in dispatch_result.get("skipped", []) or []:
                    if not isinstance(skip, Mapping):
                        continue
                    skipped.append(
                        {
                            **dict(skip),
                            "stage": "dispatcher",
                            "event_index": event_index,
                        }
                    )

        return {
            "interface_version": CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION,
            "mode": "observation_only",
            "trade_date": normalized_trade_date,
            "generated_at": normalized_generated_at,
            "event_count": len(events),
            "request_count": len(requests),
            "dispatch_count": dispatch_count,
            "proposal_count": len(records),
            "skipped_count": len(skipped),
            "records": records,
            "skipped": skipped,
        }


@dataclass(frozen=True)
class StrategyActorObservation:
    trade_date: str
    agent_id: str
    agent_name: str
    phase: str
    status: str
    generated_at: str
    observation_type: str = "phase_result"
    summary: str = ""
    candidate_count: int = 0
    actionable_candidate_count: int = 0
    data_request_count: int = 0
    current_phase: str | None = None
    next_phase: str | None = None
    next_run_at: str | None = None
    blocking_reason: str | None = None
    required_inputs: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_phase_result(cls, result: AgentPhaseResult) -> "StrategyActorObservation":
        actionable_count = sum(
            1
            for candidate in result.candidates
            if str(candidate.entry_plan or "") in ACTIONABLE_ENTRY_PLANS
        )
        return cls(
            trade_date=result.trade_date,
            agent_id=result.agent_id,
            agent_name=result.agent_name,
            phase=result.phase,
            status=result.status,
            generated_at=result.generated_at,
            summary=result.public_summary,
            candidate_count=len(result.candidates),
            actionable_candidate_count=actionable_count,
            data_request_count=len(result.data_requests),
            current_phase=result.current_phase or result.phase,
            next_phase=result.next_phase,
            next_run_at=result.next_run_at,
            blocking_reason=result.blocking_reason,
            required_inputs=tuple(str(item) for item in result.required_inputs),
            metadata={
                "source": "legacy_phase_result",
                "actor_mode": "passive",
            },
        )

    @classmethod
    def from_actor_event(
        cls,
        *,
        event: StrategyActorEvent,
        agent_id: str,
        agent_name: str,
    ) -> "StrategyActorObservation":
        public_event_id = _public_source_label(event.event_id, default="")
        return cls(
            trade_date=event.trade_date,
            agent_id=agent_id,
            agent_name=agent_name,
            phase=event.phase_hint,
            status="observed",
            generated_at=event.generated_at,
            observation_type=event.event_type,
            summary=event.summary,
            metadata={
                "source": "strategy_actor_event",
                "actor_mode": "passive",
                "source_event_id": public_event_id,
                "event": event.to_event_payload(),
            },
        )

    def to_event_payload(self) -> dict[str, Any]:
        return {
            "actor_interface_version": STRATEGY_ACTOR_INTERFACE_VERSION,
            "observation_type": self.observation_type,
            "trade_date": self.trade_date,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "phase": self.phase,
            "status": self.status,
            "generated_at": self.generated_at,
            "summary": self.summary,
            "candidate_count": self.candidate_count,
            "actionable_candidate_count": self.actionable_candidate_count,
            "data_request_count": self.data_request_count,
            "current_phase": self.current_phase,
            "next_phase": self.next_phase,
            "next_run_at": self.next_run_at,
            "blocking_reason": self.blocking_reason,
            "required_inputs": list(self.required_inputs),
            "metadata": dict(self.metadata),
        }


class PassiveStrategyActorAdapter:
    """Records legacy phase outputs as actor observations without executing anything."""

    def __init__(self, event_repo: Any | None = None) -> None:
        self.event_repo = event_repo

    def observe_phase_result(self, result: AgentPhaseResult) -> dict[str, Any] | None:
        observation = StrategyActorObservation.from_phase_result(result)
        event = self.record_observation(observation)
        self.record_intents_from_phase_result(result)
        return event

    def observe_event(
        self,
        *,
        agent_id: str,
        agent_name: str,
        event: StrategyActorInputEvent,
    ) -> dict[str, Any] | None:
        actor_event = _coerce_strategy_actor_event(event)
        observation = StrategyActorObservation.from_actor_event(
            event=actor_event,
            agent_id=agent_id,
            agent_name=agent_name,
        )
        return self.record_observation(observation)

    def preview_continuous_execution(
        self,
        *,
        agent_id: str,
        agent_name: str,
        event: StrategyActorInputEvent,
        candidates: tuple[StrategyActorCandidateInput, ...] | list[StrategyActorCandidateInput],
        public_summary: str = "",
        status: str = "preview",
        request_source: str = "explicit",
    ) -> dict[str, Any] | None:
        proposal = ContinuousExecutionProposal.from_actor_event(
            agent_id=agent_id,
            agent_name=agent_name,
            event=event,
            candidates=candidates,
            public_summary=public_summary,
            status=status,
            request_source=request_source,
        )
        return self.record_continuous_execution_proposal(proposal)

    def record_observation(self, observation: StrategyActorObservation) -> dict[str, Any] | None:
        if self.event_repo is None:
            return None
        return self.event_repo.append_event(
            trade_date=observation.trade_date,
            event_type=STRATEGY_ACTOR_OBSERVATION_EVENT,
            generated_at=observation.generated_at,
            payload=observation.to_event_payload(),
        )

    def record_continuous_execution_proposal(
        self,
        proposal: ContinuousExecutionProposal,
    ) -> dict[str, Any] | None:
        if self.event_repo is None:
            return None
        return self.event_repo.append_event(
            trade_date=proposal.trade_date,
            event_type=CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
            generated_at=proposal.generated_at,
            payload=proposal.to_event_payload(),
        )

    def record_intents_from_phase_result(self, result: AgentPhaseResult) -> list[dict[str, Any]]:
        if self.event_repo is None:
            return []
        records: list[dict[str, Any]] = []
        for candidate in result.candidates:
            entry_plan = str(candidate.entry_plan or "")
            if entry_plan not in ACTIONABLE_ENTRY_PLANS:
                continue
            side = "buy" if entry_plan in BUY_ENTRY_PLANS else "sell"
            intent = TradingIntent.from_candidate(
                trade_date=result.trade_date,
                phase=result.phase,
                agent_id=result.agent_id,
                agent_name=result.agent_name,
                candidate=candidate.to_public_dict(),
                side=side,
                generated_at=result.generated_at,
                source="passive_strategy_actor",
            )
            records.append(
                self.event_repo.append_intent(
                    trade_date=result.trade_date,
                    intent_type=STRATEGY_ACTOR_INTENT_EVENT,
                    generated_at=result.generated_at,
                    payload=intent.to_event_payload(),
                )
            )
        return records


__all__ = [
    "ACTIONABLE_ENTRY_PLANS",
    "AnalysisUpdateEvent",
    "ANALYSIS_UPDATE_EVENT",
    "BUY_ENTRY_PLANS",
    "CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_PROPOSAL_EVENT",
    "CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION",
    "ContinuousExecutionProposal",
    "ContinuousExecutionProposalDispatcher",
    "ContinuousExecutionProposalInput",
    "ContinuousExecutionProposalRequest",
    "ContinuousExecutionProposalScheduler",
    "ContinuousExecutionSchedulerPayloadInput",
    "MARKET_SNAPSHOT_EVENT",
    "MarketSnapshotEvent",
    "PassiveStrategyActorAdapter",
    "PRIVATE_ACTOR_EVENT_METADATA_KEYS",
    "SELL_ENTRY_PLANS",
    "STRATEGY_ACTOR_EVENT_INTERFACE_VERSION",
    "STRATEGY_ACTOR_INTERFACE_VERSION",
    "STRATEGY_ACTOR_INTENT_EVENT",
    "STRATEGY_ACTOR_OBSERVATION_EVENT",
    "StrategyActorEvent",
    "StrategyActorCandidateInput",
    "StrategyActorInputEvent",
    "StrategyActorObservation",
    "StrategyActorSchedulerEventInput",
    "TimerTick",
    "TIMER_TICK_EVENT",
    "build_continuous_execution_proposal_requests_from_execution_bridge_phase_result",
    "build_continuous_execution_phase_payload",
    "build_continuous_execution_proposal_requests_from_phase_payload",
]
