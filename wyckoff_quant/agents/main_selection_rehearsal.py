"""Public dry-run rehearsal report for continuous-execution proposals."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_actor import ContinuousExecutionProposalInput
from wyckoff_quant.agents.main_selection_contracts import CONTINUOUS_EXECUTION_PHASE
from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
    READINESS_STATUS_BLOCKED,
    READINESS_STATUS_EXECUTABLE,
    READINESS_STATUS_QUEUED,
    READINESS_STATUS_SKIPPED,
    READINESS_STATUSES,
    build_continuous_execution_readiness_snapshot,
)


CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION = (
    "main-selection-continuous-execution-rehearsal/v1"
)

REHEARSAL_ITEM_FIELDS = (
    "request_index",
    "candidate_index",
    "agent_id",
    "agent_name",
    "request_source",
    "source_status",
    "rank",
    "symbol",
    "code",
    "name",
    "entry_plan",
    "status",
    "reason_code",
    "reason",
    "score",
    "confidence",
    "suggested_position_pct",
    "risk_level",
    "public_summary",
    "experimental",
    "review_required",
    "estimated_budget",
    "minimum_budget",
    "has_position",
    "account_context_evaluated",
)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _count_values(values: Sequence[Any]) -> dict[str, int]:
    counter: Counter[str] = Counter()
    for value in values:
        text = str(value or "").strip()
        if text:
            counter[text] += 1
    return dict(counter)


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


def _public_text(value: Any, *, limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text or _is_private_or_path_like(text):
        return ""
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
        return ""
    return text[:limit]


def _public_number(value: Any) -> int | float | bool | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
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


def _public_count(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number < 0:
        return None
    return number


def _session_state(market: Mapping[str, Any]) -> str:
    if not bool(market.get("trade_day")):
        return "non_trade_day"
    if not bool(market.get("trading_session")):
        return "outside_continuous_trading_session"
    return "continuous_trading_session"


def _compact_item(item: Mapping[str, Any]) -> dict[str, Any]:
    numeric_fields = {
        "request_index",
        "candidate_index",
        "rank",
        "score",
        "confidence",
        "suggested_position_pct",
        "estimated_budget",
        "minimum_budget",
    }
    bool_fields = {
        "experimental",
        "review_required",
        "has_position",
        "account_context_evaluated",
    }
    compact: dict[str, Any] = {}
    for field in REHEARSAL_ITEM_FIELDS:
        if field in item and item.get(field) not in (None, ""):
            value = item.get(field)
            if field in numeric_fields:
                public_number = _public_number(value)
                if public_number is not None:
                    compact[field] = public_number
                continue
            if field in bool_fields:
                compact[field] = bool(value)
                continue
            public_text = _public_text(value)
            if public_text:
                compact[field] = public_text
    return compact


def _candidate_counts(items: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    total = len(items)
    with_symbol = sum(1 for item in items if item.get("symbol"))
    account_checked = sum(
        1 for item in items if bool(item.get("account_context_evaluated"))
    )
    buy_now = sum(1 for item in items if item.get("entry_plan") == "buy_now")
    sell_cancel = sum(1 for item in items if item.get("entry_plan") == "cancel")
    actionable = buy_now + sell_cancel
    return {
        "total": total,
        "with_symbol": with_symbol,
        "actionable": actionable,
        "buy_now": buy_now,
        "cancel": sell_cancel,
        "account_context_evaluated": account_checked,
    }


def _overall_status(status_counts: Mapping[str, Any]) -> str:
    executable = int(status_counts.get(READINESS_STATUS_EXECUTABLE) or 0)
    queued = int(status_counts.get(READINESS_STATUS_QUEUED) or 0)
    blocked = int(status_counts.get(READINESS_STATUS_BLOCKED) or 0)
    skipped = int(status_counts.get(READINESS_STATUS_SKIPPED) or 0)
    if executable:
        return "would_execute_if_authorized"
    if queued:
        return "would_queue"
    if blocked:
        return "would_block"
    if skipped:
        return "would_skip"
    return "empty"


class ContinuousExecutionRehearsalReporter:
    """Builds an operator-facing public report from dry-run inputs."""

    def build_report(
        self,
        *,
        phase_payload: Mapping[str, Any] | None = None,
        proposal_requests: Sequence[ContinuousExecutionProposalInput]
        | ContinuousExecutionProposalInput
        | None = None,
        readiness_snapshot: Mapping[str, Any] | None = None,
        account_context: Mapping[str, Any] | None = None,
        trade_date: str = "",
        generated_at: str = "",
        now: datetime | str | None = None,
    ) -> dict[str, Any]:
        if readiness_snapshot is None:
            readiness_snapshot = build_continuous_execution_readiness_snapshot(
                phase_payload=phase_payload,
                proposal_requests=proposal_requests,
                account_context=account_context,
                trade_date=trade_date,
                generated_at=generated_at,
                now=now,
            )
        else:
            readiness_snapshot = dict(readiness_snapshot)
        raw_items = readiness_snapshot.get("items")
        items = [
            _compact_item(item)
            for item in raw_items
            if isinstance(item, Mapping)
        ] if isinstance(raw_items, (list, tuple)) else []
        market = _as_mapping(readiness_snapshot.get("market"))
        raw_status_counts = _as_mapping(readiness_snapshot.get("status_counts"))
        status_counts = {
            status: _public_count(raw_status_counts.get(status)) or 0
            for status in READINESS_STATUSES
        }
        reason_counts: dict[str, int] = {}
        for key, value in _as_mapping(readiness_snapshot.get("reason_counts")).items():
            public_key = _public_text(key, limit=80)
            public_value = _public_count(value)
            if public_key and public_value is not None:
                reason_counts[public_key] = public_value
        action_counts = _count_values(
            [item.get("entry_plan") or "unknown" for item in items]
        )
        candidate_counts = _candidate_counts(items)

        return {
            "interface_version": CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
            "mode": "dry_run_rehearsal",
            "phase": CONTINUOUS_EXECUTION_PHASE,
            "trade_date": _public_text(readiness_snapshot.get("trade_date"), limit=32),
            "generated_at": _public_text(
                readiness_snapshot.get("generated_at"),
                limit=40,
            ),
            "contract": {
                "readiness_interface_version": (
                    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION
                ),
                "derived_from": "public_continuous_execution_readiness",
                "public_only": True,
                "dry_run_only": True,
                "execution_authorized": False,
            },
            "market": {
                "trade_day": bool(market.get("trade_day")),
                "trading_session": bool(market.get("trading_session")),
                "session_state": _session_state(market),
            },
            "overall_status": _overall_status(status_counts),
            "account_context_evaluated": bool(
                readiness_snapshot.get("account_context_evaluated")
            ),
            "candidate_counts": candidate_counts,
            "action_counts": action_counts,
            "status_counts": status_counts,
            "reason_counts": reason_counts,
            "item_summaries": items,
        }


def build_continuous_execution_rehearsal_report(
    *,
    phase_payload: Mapping[str, Any] | None = None,
    proposal_requests: Sequence[ContinuousExecutionProposalInput]
    | ContinuousExecutionProposalInput
    | None = None,
    readiness_snapshot: Mapping[str, Any] | None = None,
    account_context: Mapping[str, Any] | None = None,
    trade_date: str = "",
    generated_at: str = "",
    now: datetime | str | None = None,
) -> dict[str, Any]:
    return ContinuousExecutionRehearsalReporter().build_report(
        phase_payload=phase_payload,
        proposal_requests=proposal_requests,
        readiness_snapshot=readiness_snapshot,
        account_context=account_context,
        trade_date=trade_date,
        generated_at=generated_at,
        now=now,
    )


__all__ = [
    "CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION",
    "ContinuousExecutionRehearsalReporter",
    "build_continuous_execution_rehearsal_report",
]
