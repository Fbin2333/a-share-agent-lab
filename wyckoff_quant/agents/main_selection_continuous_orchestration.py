"""No-side-effect orchestration contract for continuous execution."""

from __future__ import annotations

from hashlib import sha256
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_actor import (
    ContinuousExecutionProposalInput,
    ContinuousExecutionProposalRequest,
    build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
    build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_contracts import CONTINUOUS_EXECUTION_PHASE
from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
    READINESS_STATUS_EXECUTABLE,
    build_continuous_execution_readiness_snapshot,
)
from wyckoff_quant.agents.main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
    build_continuous_execution_rehearsal_report,
)


CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION = (
    "main-selection-continuous-execution-orchestration/v1"
)
CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION = (
    "main-selection-continuous-execution-handoff/v1"
)

ORCHESTRATION_MODE_DRY_RUN_ONLY = "dry_run_only"
ORCHESTRATION_MODE_AUDIT_ONLY = "audit_only"
ORCHESTRATION_MODE_SHADOW = "shadow"
ORCHESTRATION_MODE_REPLAY = "replay"
ORCHESTRATION_MODE_PAPER_EXECUTE = "paper_execute"
ORCHESTRATION_MODE_LIVE_EXECUTE = "live_execute"
ORCHESTRATION_MODES = (
    ORCHESTRATION_MODE_DRY_RUN_ONLY,
    ORCHESTRATION_MODE_AUDIT_ONLY,
    ORCHESTRATION_MODE_SHADOW,
    ORCHESTRATION_MODE_REPLAY,
    ORCHESTRATION_MODE_PAPER_EXECUTE,
    ORCHESTRATION_MODE_LIVE_EXECUTE,
)
EXECUTION_ORCHESTRATION_MODES = frozenset(
    {ORCHESTRATION_MODE_PAPER_EXECUTE, ORCHESTRATION_MODE_LIVE_EXECUTE}
)
NO_WRITE_ORCHESTRATION_MODES = frozenset(
    {
        ORCHESTRATION_MODE_DRY_RUN_ONLY,
        ORCHESTRATION_MODE_AUDIT_ONLY,
        ORCHESTRATION_MODE_SHADOW,
        ORCHESTRATION_MODE_REPLAY,
    }
)

ORCHESTRATION_REASON_MODE_NOT_EXECUTION_AUTHORIZED = (
    "mode_not_execution_authorized"
)
ORCHESTRATION_REASON_CONTINUOUS_EXECUTION_DISABLED = (
    "continuous_execution_disabled"
)
ORCHESTRATION_REASON_EXECUTION_EXECUTOR_NOT_CONFIGURED = (
    "execution_executor_not_configured"
)
ORCHESTRATION_REASON_UNSUPPORTED_MODE = "unsupported_orchestration_mode"

PENDING_ORDER_REVIEW_DECISIONS = ("keep", "replace", "cancel", "suppress_duplicate")
KILL_SWITCH_LEVELS = ("global", "mode", "account_agent", "symbol_order")
IDEMPOTENCY_SCOPE_FIELDS = (
    "mode",
    "account_id",
    "agent_id",
    "symbol",
    "side",
    "entry_plan",
    "source_decision_ref",
    "decision_revision",
    "trade_date",
    "time_bucket",
)
IDEMPOTENCY_PREVIEW_MISSING_SCOPE_FIELDS = (
    "account_id",
    "source_decision_ref",
    "decision_revision",
    "time_bucket",
)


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


def _public_text(value: Any, *, limit: int = 160, default: str = "") -> str:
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
    text = _public_text(value, limit=96, default=default)
    if not text:
        return str(default or "")[:96]
    safe = "".join(
        char
        for char in text
        if char.isalnum() or char in {"_", "-", "."}
    ).strip("._-")
    return (safe or str(default or ""))[:96]


def _normalize_mode(value: Any) -> str:
    mode = _public_label(value, default=ORCHESTRATION_MODE_DRY_RUN_ONLY).lower()
    return mode if mode in ORCHESTRATION_MODES else ORCHESTRATION_MODE_DRY_RUN_ONLY


def _as_sequence(value: Any) -> list[Any]:
    if value in ("", None):
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _first_public_value(key: str, *payloads: Any) -> str:
    for payload in payloads:
        for item in _as_sequence(payload):
            if isinstance(item, Mapping):
                value = _public_text(item.get(key), limit=40)
                if value:
                    return value
    return ""


def _proposal_request_count(requests: Sequence[Any]) -> int:
    count = 0
    for request in requests:
        payload = (
            request.to_dispatch_payload()
            if isinstance(request, ContinuousExecutionProposalRequest)
            else request
        )
        if not isinstance(payload, Mapping):
            continue
        candidates = payload.get("candidates")
        if isinstance(candidates, (list, tuple)):
            count += len(candidates)
    return count


def _actor_event_summary(actor_events: Any) -> dict[str, Any]:
    events = [item for item in _as_sequence(actor_events) if isinstance(item, Mapping)]
    event_types: list[str] = []
    sources: list[str] = []
    symbols: set[str] = set()
    for item in events:
        event_type = _public_label(item.get("event_type") or item.get("type"))
        if event_type and event_type not in event_types:
            event_types.append(event_type)
        source = _public_label(item.get("source"), default="")
        if source and source not in sources:
            sources.append(source)
        raw_symbols = item.get("symbols")
        for symbol in _as_sequence(raw_symbols):
            public_symbol = _public_label(symbol)
            if public_symbol:
                symbols.add(public_symbol)
    return {
        "actor_event_count": len(events),
        "actor_event_types": event_types[:10],
        "actor_event_sources": sources[:10],
        "actor_event_symbols": sorted(symbols)[:20],
    }


def _combine_proposal_requests(
    *,
    phase_payloads: Any = None,
    execution_bridge_phase_results: Any = None,
    proposal_requests: Any = None,
    proposal_status: str = "preview",
    phase_payload_source: str = "orchestration_phase_payload",
    execution_bridge_source: str = "orchestration_execution_bridge_phase_result",
) -> list[ContinuousExecutionProposalInput]:
    combined: list[ContinuousExecutionProposalInput] = []
    for request in _as_sequence(proposal_requests):
        if isinstance(request, (ContinuousExecutionProposalRequest, Mapping)):
            combined.append(request)
    for payload in _as_sequence(phase_payloads):
        if not isinstance(payload, Mapping):
            continue
        combined.extend(
            build_continuous_execution_proposal_requests_from_phase_payload(
                payload,
                source=phase_payload_source,
                status=proposal_status,
            )
        )
    for phase_result in _as_sequence(execution_bridge_phase_results):
        if not isinstance(phase_result, Mapping):
            continue
        combined.extend(
            build_continuous_execution_proposal_requests_from_execution_bridge_phase_result(
                phase_result,
                source=execution_bridge_source,
                status=proposal_status,
            )
        )
    return combined


def _entry_side(entry_plan: Any) -> str:
    text = str(entry_plan or "").strip().lower()
    if text == "buy_now":
        return "buy"
    if text == "cancel":
        return "sell"
    return "unknown"


def _candidate_ref(
    item: Mapping[str, Any],
    *,
    mode: str,
    trade_date: str,
) -> dict[str, Any]:
    ref = {
        "request_index": item.get("request_index"),
        "candidate_index": item.get("candidate_index"),
        "agent_id": _public_label(item.get("agent_id")),
        "request_source": _public_label(item.get("request_source"), default="orchestration"),
        "symbol": _public_label(item.get("symbol") or item.get("code")),
        "entry_plan": _public_label(item.get("entry_plan")),
        "side": _entry_side(item.get("entry_plan")),
        "status": _public_label(item.get("status")),
        "reason_code": _public_label(item.get("reason_code")),
    }
    digest_parts = [
        mode,
        trade_date,
        str(ref.get("agent_id") or ""),
        str(ref.get("symbol") or ""),
        str(ref.get("side") or ""),
        str(ref.get("entry_plan") or ""),
        str(ref.get("request_source") or ""),
        str(ref.get("request_index") or ""),
        str(ref.get("candidate_index") or ""),
    ]
    ref["idempotency_key_preview"] = sha256(
        "|".join(digest_parts).encode("utf-8")
    ).hexdigest()[:16]
    ref["idempotency_key_preview_status"] = "scope_incomplete_not_order_key"
    ref["idempotency_scope_complete"] = False
    return {key: value for key, value in ref.items() if value not in ("", None)}


def _build_execution_handoff(
    *,
    mode: str,
    enable_continuous_execution: bool,
    readiness_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    trade_date = _public_text(readiness_snapshot.get("trade_date"), limit=32)
    items = [
        item
        for item in readiness_snapshot.get("items") or []
        if isinstance(item, Mapping)
    ]
    executable_items = [
        item
        for item in items
        if item.get("status") == READINESS_STATUS_EXECUTABLE
    ]
    if mode not in ORCHESTRATION_MODES:
        reason_code = ORCHESTRATION_REASON_UNSUPPORTED_MODE
        reason = "orchestration mode is not supported"
    elif mode not in EXECUTION_ORCHESTRATION_MODES:
        reason_code = ORCHESTRATION_REASON_MODE_NOT_EXECUTION_AUTHORIZED
        reason = "orchestration mode is dry-run or non-execution"
    elif not enable_continuous_execution:
        reason_code = ORCHESTRATION_REASON_CONTINUOUS_EXECUTION_DISABLED
        reason = "continuous execution flag is disabled"
    else:
        reason_code = ORCHESTRATION_REASON_EXECUTION_EXECUTOR_NOT_CONFIGURED
        reason = "no paper/live execution executor is configured in this phase"

    return {
        "interface_version": CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
        "phase": CONTINUOUS_EXECUTION_PHASE,
        "mode": mode,
        "target_mode": mode,
        "execution_authorized": False,
        "reason_code": reason_code,
        "reason": reason,
        "candidate_count": len(items),
        "executable_candidate_count": len(executable_items),
        "candidate_refs": [
            _candidate_ref(item, mode=mode, trade_date=trade_date)
            for item in executable_items[:20]
        ],
        "idempotency": {
            "required_before_order_submission": True,
            "scope_fields": list(IDEMPOTENCY_SCOPE_FIELDS),
            "preview_scope_complete": False,
            "preview_missing_scope_fields": list(IDEMPOTENCY_PREVIEW_MISSING_SCOPE_FIELDS),
            "time_bucket": "not_assigned",
        },
        "pending_order_review": {
            "status": "contract_only",
            "active_order_scope": "account_id+agent_id+symbol+side",
            "decisions": list(PENDING_ORDER_REVIEW_DECISIONS),
            "max_review_count": 3,
        },
        "entry_isolation": {
            "paper_entry": {
                "status": "not_configured",
                "adapter": "paper_executor",
                "shares_live_broker_state": False,
            },
            "live_entry": {
                "status": "not_configured",
                "adapter": "live_venue_executor",
                "shares_paper_ledger_state": False,
            },
            "shared_state": False,
        },
        "kill_switch": {
            "status": "not_evaluated",
            "levels": list(KILL_SWITCH_LEVELS),
        },
    }


def _side_effect_policy(mode: str) -> dict[str, Any]:
    return {
        "mode": mode,
        "writes_events": False,
        "writes_intents": False,
        "writes_rejections": False,
        "writes_read_models": False,
        "writes_dashboard_cache": False,
        "calls_agent_trading_bridge": False,
        "instantiates_paper_engine": False,
        "writes_paper_ledger": False,
        "calls_live_broker": False,
        "writes_agent_runtime_files": False,
    }


class ContinuousExecutionOrchestrator:
    """Composes public continuous-execution preflight surfaces."""

    def orchestrate(
        self,
        *,
        mode: str = ORCHESTRATION_MODE_DRY_RUN_ONLY,
        phase_payloads: Any = None,
        execution_bridge_phase_results: Any = None,
        proposal_requests: Any = None,
        actor_events: Any = None,
        account_context: Mapping[str, Any] | None = None,
        trade_date: str = "",
        generated_at: str = "",
        now: Any = None,
        request_source: str = "orchestration",
        proposal_status: str = "preview",
        enable_continuous_execution: bool = False,
    ) -> dict[str, Any]:
        normalized_mode = _normalize_mode(mode)
        actor_event_summary = _actor_event_summary(actor_events)
        public_request_source = _public_label(request_source, default="orchestration")
        public_proposal_status = _public_label(proposal_status, default="preview")
        combined_requests = _combine_proposal_requests(
            phase_payloads=phase_payloads,
            execution_bridge_phase_results=execution_bridge_phase_results,
            proposal_requests=proposal_requests,
            proposal_status=public_proposal_status,
            phase_payload_source=public_request_source or "orchestration_phase_payload",
            execution_bridge_source=public_request_source
            or "orchestration_execution_bridge_phase_result",
        )
        public_trade_date = (
            _public_text(trade_date, limit=32)
            or _first_public_value("trade_date", phase_payloads, execution_bridge_phase_results)
        )
        public_generated_at = (
            _public_text(generated_at, limit=40)
            or _first_public_value("generated_at", phase_payloads, execution_bridge_phase_results)
        )
        readiness_snapshot = build_continuous_execution_readiness_snapshot(
            proposal_requests=combined_requests,
            account_context=account_context,
            trade_date=public_trade_date,
            generated_at=public_generated_at,
            now=now,
        )
        rehearsal_report = build_continuous_execution_rehearsal_report(
            readiness_snapshot=readiness_snapshot,
        )
        execution_handoff = _build_execution_handoff(
            mode=normalized_mode,
            enable_continuous_execution=bool(enable_continuous_execution),
            readiness_snapshot=readiness_snapshot,
        )
        status_counts = (
            rehearsal_report.get("status_counts")
            if isinstance(rehearsal_report.get("status_counts"), Mapping)
            else {}
        )
        return {
            "interface_version": CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
            "mode": normalized_mode,
            "phase": CONTINUOUS_EXECUTION_PHASE,
            "trade_date": readiness_snapshot.get("trade_date") or "",
            "generated_at": readiness_snapshot.get("generated_at") or "",
            "contract": {
                "readiness_interface_version": (
                    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION
                ),
                "rehearsal_interface_version": (
                    CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION
                ),
                "handoff_interface_version": (
                    CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION
                ),
                "public_only": True,
                "dry_run_default": True,
                "execution_authorized": False,
                "paper_live_isolated": True,
            },
            "side_effect_policy": _side_effect_policy(normalized_mode),
            "source_summary": {
                "request_source": public_request_source,
                "proposal_status": public_proposal_status,
                **actor_event_summary,
                "proposal_request_count": len(combined_requests),
                "proposal_candidate_count": _proposal_request_count(combined_requests),
            },
            "readiness_snapshot": readiness_snapshot,
            "rehearsal_report": rehearsal_report,
            "execution_handoff": execution_handoff,
            "status_counts": dict(status_counts),
            "execution_authorized": False,
        }


def build_continuous_execution_orchestration_result(
    *,
    mode: str = ORCHESTRATION_MODE_DRY_RUN_ONLY,
    phase_payloads: Any = None,
    execution_bridge_phase_results: Any = None,
    proposal_requests: Any = None,
    actor_events: Any = None,
    account_context: Mapping[str, Any] | None = None,
    trade_date: str = "",
    generated_at: str = "",
    now: Any = None,
    request_source: str = "orchestration",
    proposal_status: str = "preview",
    enable_continuous_execution: bool = False,
) -> dict[str, Any]:
    return ContinuousExecutionOrchestrator().orchestrate(
        mode=mode,
        phase_payloads=phase_payloads,
        execution_bridge_phase_results=execution_bridge_phase_results,
        proposal_requests=proposal_requests,
        actor_events=actor_events,
        account_context=account_context,
        trade_date=trade_date,
        generated_at=generated_at,
        now=now,
        request_source=request_source,
        proposal_status=proposal_status,
        enable_continuous_execution=enable_continuous_execution,
    )


__all__ = [
    "CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION",
    "EXECUTION_ORCHESTRATION_MODES",
    "IDEMPOTENCY_SCOPE_FIELDS",
    "IDEMPOTENCY_PREVIEW_MISSING_SCOPE_FIELDS",
    "KILL_SWITCH_LEVELS",
    "NO_WRITE_ORCHESTRATION_MODES",
    "ORCHESTRATION_MODE_AUDIT_ONLY",
    "ORCHESTRATION_MODE_DRY_RUN_ONLY",
    "ORCHESTRATION_MODE_LIVE_EXECUTE",
    "ORCHESTRATION_MODE_PAPER_EXECUTE",
    "ORCHESTRATION_MODE_REPLAY",
    "ORCHESTRATION_MODE_SHADOW",
    "ORCHESTRATION_MODES",
    "PENDING_ORDER_REVIEW_DECISIONS",
    "ContinuousExecutionOrchestrator",
    "build_continuous_execution_orchestration_result",
]
