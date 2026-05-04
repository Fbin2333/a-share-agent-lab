"""Dry-run readiness evaluator for continuous-execution proposals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.main_selection_actor import (
    ContinuousExecutionProposalInput,
    ContinuousExecutionProposalRequest,
    build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_contracts import (
    CONTINUOUS_EXECUTION_PHASE,
    AgentCandidate,
    _safe_float,
)
from wyckoff_quant.core.time_utils import (
    A_SHARE_TIMEZONE,
    is_a_share_trade_day,
    is_a_share_trading_session,
    to_a_share_local,
)


CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION = (
    "main-selection-continuous-execution-readiness/v1"
)
READINESS_STATUS_EXECUTABLE = "executable"
READINESS_STATUS_QUEUED = "queued"
READINESS_STATUS_BLOCKED = "blocked"
READINESS_STATUS_SKIPPED = "skipped"
READINESS_STATUSES = (
    READINESS_STATUS_EXECUTABLE,
    READINESS_STATUS_QUEUED,
    READINESS_STATUS_BLOCKED,
    READINESS_STATUS_SKIPPED,
)
READINESS_REASON_READY = "ready"
READINESS_REASON_NON_TRADING_SESSION = "non_trading_session"
READINESS_REASON_NON_TRADE_DAY = "non_trade_day"
READINESS_REASON_UNSUPPORTED_ENTRY_PLAN = "unsupported_entry_plan"
READINESS_REASON_MISSING_SYMBOL = "missing_symbol"
READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN = (
    "existing_position_without_scale_in"
)
READINESS_REASON_NO_POSITION_TO_SELL = "no_position_to_sell"
READINESS_REASON_NO_SELLABLE_POSITION = "no_sellable_position"
READINESS_REASON_MISSING_ACCOUNT_CONTEXT = "missing_account_context"
READINESS_REASON_INVALID_STATUS = "invalid_status"
READINESS_REASON_BUDGET_BELOW_MINIMUM = "budget_below_minimum"
READINESS_REASON_INVALID_CANDIDATE = "invalid_candidate"

SUPPORTED_CONTINUOUS_ENTRY_PLANS = frozenset({"buy_now", "cancel"})
BUY_CONTINUOUS_ENTRY_PLANS = frozenset({"buy_now"})
SELL_CONTINUOUS_ENTRY_PLANS = frozenset({"cancel"})
INVALID_RESULT_STATUSES = frozenset({"blocked", "error", "failed", "rejected", "skipped"})
MINIMUM_CONTINUOUS_BUY_BUDGET = 2_000.0
READINESS_CANDIDATE_FIELDS = (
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


@dataclass(frozen=True)
class _PublicAccountState:
    known: bool
    cash: float | None
    positions: frozenset[str]
    sellable_positions: frozenset[str]


def _now_iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse_moment(value: Any, *, trade_date: str = "", generated_at: str = "") -> datetime:
    raw = value if value not in ("", None) else generated_at
    if isinstance(raw, datetime):
        return to_a_share_local(raw)
    if raw not in ("", None):
        text = str(raw).strip()
        try:
            return to_a_share_local(datetime.fromisoformat(text))
        except ValueError:
            try:
                return datetime.combine(
                    date.fromisoformat(text),
                    time(10, 0),
                    tzinfo=A_SHARE_TIMEZONE,
                )
            except ValueError:
                pass
    if trade_date:
        try:
            return datetime.combine(
                date.fromisoformat(str(trade_date)),
                time(10, 0),
                tzinfo=A_SHARE_TIMEZONE,
            )
        except ValueError:
            pass
    return to_a_share_local()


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


def _public_label(value: Any, *, default: str = "") -> str:
    text = str(value or "").strip()
    fallback = str(default or "").strip()
    if not text or _is_private_or_path_like(text):
        return fallback
    safe = "".join(
        char
        for char in text
        if char.isalnum() or char in {"_", "-", "."}
    ).strip("._-")
    if not safe:
        return fallback
    return safe[:80]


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


def _public_number(value: Any) -> Any:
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


def _public_symbol(value: Any) -> str:
    return _public_label(str(value or "").strip().upper())


def _as_sequence(value: Any) -> list[Any]:
    if value in ("", None):
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _status_is_invalid(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return bool(text and text in INVALID_RESULT_STATUSES)


def _normalize_position_sets(value: Any) -> tuple[frozenset[str], frozenset[str]]:
    symbols: set[str] = set()
    sellable_symbols: set[str] = set()

    def add_position(symbol: str, raw_position: Any) -> None:
        if not symbol:
            return
        sellable = True
        if isinstance(raw_position, Mapping):
            quantity = raw_position.get("quantity", raw_position.get("shares"))
            if quantity not in (None, "") and _safe_float(quantity) <= 0:
                return
            sellable_quantity = raw_position.get("sellable_quantity")
            if sellable_quantity not in (None, ""):
                sellable = _safe_float(sellable_quantity) > 0
            else:
                blocked_quantity = raw_position.get("t1_blocked_quantity")
                if blocked_quantity not in (None, "") and quantity not in (None, ""):
                    sellable = _safe_float(quantity) - _safe_float(blocked_quantity) > 0
        symbols.add(symbol)
        if sellable:
            sellable_symbols.add(symbol)

    if isinstance(value, Mapping):
        for raw_symbol, raw_position in value.items():
            symbol = _public_symbol(raw_symbol)
            add_position(symbol, raw_position)
        return frozenset(symbols), frozenset(sellable_symbols)
    if isinstance(value, (list, tuple)):
        for item in value:
            if not isinstance(item, Mapping):
                continue
            symbol = _public_symbol(item.get("symbol") or item.get("code"))
            add_position(symbol, item)
    return frozenset(symbols), frozenset(sellable_symbols)


def _cash_from_account_payload(payload: Mapping[str, Any]) -> float | None:
    for key in ("cash", "available_cash", "availableCash"):
        if payload.get(key) not in (None, ""):
            return _safe_float(payload.get(key))
    totals = payload.get("totals")
    if isinstance(totals, Mapping) and totals.get("cash") not in (None, ""):
        return _safe_float(totals.get("cash"))
    return None


def _account_from_payload(payload: Mapping[str, Any] | None) -> _PublicAccountState:
    if not isinstance(payload, Mapping):
        return _PublicAccountState(
            known=False,
            cash=None,
            positions=frozenset(),
            sellable_positions=frozenset(),
        )
    positions, sellable_positions = _normalize_position_sets(payload.get("positions"))
    return _PublicAccountState(
        known=True,
        cash=_cash_from_account_payload(payload),
        positions=positions,
        sellable_positions=sellable_positions,
    )


def _account_for_agent(
    account_context: Mapping[str, Any] | None,
    *,
    agent_id: str,
) -> _PublicAccountState:
    if not isinstance(account_context, Mapping):
        return _PublicAccountState(
            known=False,
            cash=None,
            positions=frozenset(),
            sellable_positions=frozenset(),
        )

    strategies = account_context.get("strategies")
    if isinstance(strategies, (list, tuple)):
        for strategy in strategies:
            if not isinstance(strategy, Mapping):
                continue
            strategy_id = str(strategy.get("strategy_id") or strategy.get("agent_id") or "")
            if strategy_id == agent_id:
                return _account_from_payload(strategy)

    agents = account_context.get("agents")
    if isinstance(agents, Mapping):
        agent_payload = agents.get(agent_id)
        if isinstance(agent_payload, Mapping):
            return _account_from_payload(agent_payload)
    elif isinstance(agents, (list, tuple)):
        for item in agents:
            if not isinstance(item, Mapping):
                continue
            item_id = str(item.get("agent_id") or item.get("strategy_id") or "")
            if item_id == agent_id:
                return _account_from_payload(item)

    direct_agent_payload = account_context.get(agent_id)
    if isinstance(direct_agent_payload, Mapping):
        return _account_from_payload(direct_agent_payload)

    if any(key in account_context for key in ("cash", "available_cash", "positions", "totals")):
        return _account_from_payload(account_context)

    return _PublicAccountState(
        known=False,
        cash=None,
        positions=frozenset(),
        sellable_positions=frozenset(),
    )


def _normalize_position_pct(candidate: Mapping[str, Any], metadata: Mapping[str, Any]) -> float:
    pct = _safe_float(candidate.get("suggested_position_pct"), 0.10)
    if pct > 1:
        pct = pct / 100.0
    if pct <= 0:
        pct = 0.10
    if metadata.get("scale_in_allowed"):
        scale_pct = metadata.get("scale_in_position_pct")
        if scale_pct not in (None, ""):
            pct = _safe_float(scale_pct, pct)
            if pct > 1:
                pct = pct / 100.0
        else:
            pct = pct * 0.5
    return max(0.0, pct)


def _public_candidate_payload(candidate: Mapping[str, Any]) -> dict[str, Any]:
    public_candidate = AgentCandidate.from_dict(candidate).to_public_dict()
    payload: dict[str, Any] = {}
    for field in READINESS_CANDIDATE_FIELDS:
        if field not in public_candidate:
            continue
        value = public_candidate.get(field)
        if field in {"symbol", "code", "entry_plan", "risk_level"}:
            payload[field] = _public_label(value)
        elif field in {"name", "public_summary"}:
            payload[field] = _public_text(value)
        elif field in {"score", "confidence", "suggested_position_pct", "rank"}:
            payload[field] = _public_number(value)
        elif field in {"experimental", "review_required"}:
            payload[field] = bool(value)
        else:
            payload[field] = value
    if not payload.get("symbol"):
        payload["symbol"] = _public_symbol(candidate.get("symbol"))
    if not payload.get("entry_plan"):
        payload["entry_plan"] = _public_label(candidate.get("entry_plan") or "watchlist")
    return payload


def _invalid_candidate_item(
    *,
    request_index: int,
    candidate_index: int | None,
    agent_id: str,
    agent_name: str,
    request_source: str,
    result_status: str,
    account_known: bool,
    reason: str = "candidate could not be normalized",
) -> dict[str, Any]:
    return {
        "request_index": request_index,
        "candidate_index": candidate_index,
        "agent_id": agent_id,
        "agent_name": agent_name,
        "request_source": request_source,
        "source_status": _public_label(result_status),
        "status": READINESS_STATUS_SKIPPED,
        "reason_code": READINESS_REASON_INVALID_CANDIDATE,
        "reason": reason,
        "account_context_evaluated": account_known,
    }


def _readiness_decision(
    *,
    candidate: Mapping[str, Any],
    result_status: str,
    account: _PublicAccountState,
    is_trade_day: bool,
    is_trading_session: bool,
) -> tuple[str, str, str, dict[str, Any]]:
    if _status_is_invalid(result_status) or _status_is_invalid(candidate.get("status")):
        return (
            READINESS_STATUS_SKIPPED,
            READINESS_REASON_INVALID_STATUS,
            "source status is not executable",
            {},
        )

    symbol = _public_symbol(candidate.get("symbol") or candidate.get("code"))
    if not symbol:
        return (
            READINESS_STATUS_SKIPPED,
            READINESS_REASON_MISSING_SYMBOL,
            "candidate does not include a public symbol",
            {},
        )

    entry_plan = _public_label(candidate.get("entry_plan") or "watchlist")
    if entry_plan not in SUPPORTED_CONTINUOUS_ENTRY_PLANS:
        return (
            READINESS_STATUS_SKIPPED,
            READINESS_REASON_UNSUPPORTED_ENTRY_PLAN,
            f"continuous readiness only supports {', '.join(sorted(SUPPORTED_CONTINUOUS_ENTRY_PLANS))}",
            {},
        )

    has_position = account.known and symbol in account.positions
    metadata = candidate.get("metadata") if isinstance(candidate.get("metadata"), Mapping) else {}
    if entry_plan in SELL_CONTINUOUS_ENTRY_PLANS and account.known and not has_position:
        return (
            READINESS_STATUS_BLOCKED,
            READINESS_REASON_NO_POSITION_TO_SELL,
            "sell candidate has no public current position",
            {"has_position": False},
        )
    if (
        entry_plan in SELL_CONTINUOUS_ENTRY_PLANS
        and account.known
        and has_position
        and symbol not in account.sellable_positions
    ):
        return (
            READINESS_STATUS_BLOCKED,
            READINESS_REASON_NO_SELLABLE_POSITION,
            "sell candidate has no public sellable position",
            {"has_position": True},
        )

    extra: dict[str, Any] = {}
    if entry_plan in BUY_CONTINUOUS_ENTRY_PLANS and account.known:
        scale_in_allowed = bool(metadata.get("scale_in_allowed"))
        if has_position and not scale_in_allowed:
            return (
                READINESS_STATUS_BLOCKED,
                READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN,
                "existing position requires explicit scale-in allowance",
                {"has_position": True},
            )
        if account.cash is not None:
            pct = _normalize_position_pct(candidate, metadata)
            budget = round(account.cash * pct, 2)
            extra["estimated_budget"] = budget
            extra["minimum_budget"] = MINIMUM_CONTINUOUS_BUY_BUDGET
            if budget < MINIMUM_CONTINUOUS_BUY_BUDGET:
                return (
                    READINESS_STATUS_BLOCKED,
                    READINESS_REASON_BUDGET_BELOW_MINIMUM,
                    "estimated buy budget is below the minimum threshold",
                    extra,
                )

    if not is_trade_day:
        return (
            READINESS_STATUS_QUEUED,
            READINESS_REASON_NON_TRADE_DAY,
            "A-share market is not on a trade day",
            extra,
        )
    if not is_trading_session:
        return (
            READINESS_STATUS_QUEUED,
            READINESS_REASON_NON_TRADING_SESSION,
            "A-share market is outside the continuous trading session",
            extra,
        )
    if not account.known:
        return (
            READINESS_STATUS_QUEUED,
            READINESS_REASON_MISSING_ACCOUNT_CONTEXT,
            "public account context is required before marking a candidate executable",
            extra,
        )

    extra["has_position"] = bool(has_position) if account.known else None
    return (
        READINESS_STATUS_EXECUTABLE,
        READINESS_REASON_READY,
        "public dry-run guardrails passed",
        extra,
    )


def _request_to_payload(request: ContinuousExecutionProposalInput) -> Mapping[str, Any] | None:
    if isinstance(request, ContinuousExecutionProposalRequest):
        try:
            return request.to_dispatch_payload()
        except (AttributeError, TypeError, ValueError):
            return None
    if isinstance(request, Mapping):
        return request
    return None


class ContinuousExecutionReadinessEvaluator:
    """Evaluates public continuous proposals without touching execution state."""

    def build_snapshot(
        self,
        *,
        phase_payload: Mapping[str, Any] | None = None,
        proposal_requests: Sequence[ContinuousExecutionProposalInput]
        | ContinuousExecutionProposalInput
        | None = None,
        account_context: Mapping[str, Any] | None = None,
        trade_date: str = "",
        generated_at: str = "",
        now: datetime | str | None = None,
    ) -> dict[str, Any]:
        raw_trade_date = str(
            trade_date
            or (phase_payload or {}).get("trade_date")
            or ""
        ).strip()
        raw_generated_at = str(
            generated_at
            or (phase_payload or {}).get("generated_at")
            or ""
        ).strip()
        source_trade_date = _public_trade_date(raw_trade_date)
        source_generated_at = _public_generated_at(raw_generated_at)
        moment = _parse_moment(
            now,
            trade_date=source_trade_date,
            generated_at=source_generated_at,
        )
        normalized_trade_date = source_trade_date or moment.date().isoformat()
        normalized_generated_at = source_generated_at or _now_iso(moment)
        is_trade_day = is_a_share_trade_day(moment)
        is_trading_session = is_a_share_trading_session(moment)

        requests: list[ContinuousExecutionProposalInput] = []
        if phase_payload is not None:
            requests.extend(
                build_continuous_execution_proposal_requests_from_phase_payload(
                    phase_payload,
                    source="readiness_phase_payload",
                    status="preview",
                )
            )
        requests.extend(_as_sequence(proposal_requests))

        items: list[dict[str, Any]] = []
        status_counts = {status: 0 for status in READINESS_STATUSES}
        reason_counts: dict[str, int] = {}
        account_evaluated = False

        for request_index, request in enumerate(requests):
            payload = _request_to_payload(request)
            if payload is None:
                item = {
                    "request_index": request_index,
                    "candidate_index": None,
                    "agent_id": "",
                    "agent_name": "",
                    "status": READINESS_STATUS_SKIPPED,
                    "reason_code": READINESS_REASON_INVALID_CANDIDATE,
                    "reason": "proposal request could not be normalized",
                    "account_context_evaluated": False,
                }
                items.append(item)
                status_counts[READINESS_STATUS_SKIPPED] += 1
                reason_counts[READINESS_REASON_INVALID_CANDIDATE] = (
                    reason_counts.get(READINESS_REASON_INVALID_CANDIDATE, 0) + 1
                )
                continue
            agent_id = _public_label(payload.get("agent_id"))
            agent_name = _public_text(payload.get("agent_name")) or agent_id
            result_status = str(payload.get("status") or "preview")
            request_source = _public_label(payload.get("source"))
            candidates = payload.get("candidates")
            if not isinstance(candidates, (list, tuple)):
                candidates = []
            account = _account_for_agent(account_context, agent_id=agent_id)
            account_evaluated = account_evaluated or account.known

            if not candidates:
                item = {
                    "request_index": request_index,
                    "candidate_index": None,
                    "agent_id": agent_id,
                    "agent_name": agent_name,
                    "request_source": request_source,
                    "source_status": _public_label(result_status),
                    "status": READINESS_STATUS_SKIPPED,
                    "reason_code": READINESS_REASON_INVALID_CANDIDATE,
                    "reason": "proposal request has no candidates",
                    "account_context_evaluated": account.known,
                }
                items.append(item)
                status_counts[READINESS_STATUS_SKIPPED] += 1
                reason_counts[READINESS_REASON_INVALID_CANDIDATE] = (
                    reason_counts.get(READINESS_REASON_INVALID_CANDIDATE, 0) + 1
                )
                continue

            for candidate_index, raw_candidate in enumerate(candidates):
                if not isinstance(raw_candidate, Mapping):
                    item = _invalid_candidate_item(
                        request_index=request_index,
                        candidate_index=candidate_index,
                        agent_id=agent_id,
                        agent_name=agent_name,
                        request_source=request_source,
                        result_status=result_status,
                        account_known=account.known,
                    )
                    items.append(item)
                    status_counts[READINESS_STATUS_SKIPPED] += 1
                    reason_counts[READINESS_REASON_INVALID_CANDIDATE] = (
                        reason_counts.get(READINESS_REASON_INVALID_CANDIDATE, 0) + 1
                    )
                    continue

                try:
                    candidate = _public_candidate_payload(raw_candidate)
                    status, reason_code, reason, extra = _readiness_decision(
                        candidate=raw_candidate,
                        result_status=result_status,
                        account=account,
                        is_trade_day=is_trade_day,
                        is_trading_session=is_trading_session,
                    )
                except (TypeError, ValueError, AttributeError):
                    item = _invalid_candidate_item(
                        request_index=request_index,
                        candidate_index=candidate_index,
                        agent_id=agent_id,
                        agent_name=agent_name,
                        request_source=request_source,
                        result_status=result_status,
                        account_known=account.known,
                    )
                    items.append(item)
                    status_counts[READINESS_STATUS_SKIPPED] += 1
                    reason_counts[READINESS_REASON_INVALID_CANDIDATE] = (
                        reason_counts.get(READINESS_REASON_INVALID_CANDIDATE, 0) + 1
                    )
                    continue
                item = {
                    "request_index": request_index,
                    "candidate_index": candidate_index,
                    "agent_id": agent_id,
                    "agent_name": agent_name,
                    "request_source": request_source,
                    "source_status": _public_label(result_status),
                    "status": status,
                    "reason_code": reason_code,
                    "reason": reason,
                    "account_context_evaluated": account.known,
                    **candidate,
                }
                for key, value in extra.items():
                    if value is not None:
                        item[key] = _public_number(value)
                items.append(item)
                status_counts[status] += 1
                reason_counts[reason_code] = reason_counts.get(reason_code, 0) + 1

        return {
            "interface_version": CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
            "mode": "dry_run_readiness",
            "phase": CONTINUOUS_EXECUTION_PHASE,
            "trade_date": normalized_trade_date,
            "generated_at": normalized_generated_at,
            "market": {
                "trade_day": is_trade_day,
                "trading_session": is_trading_session,
            },
            "account_context_evaluated": account_evaluated,
            "candidate_count": len(items),
            "status_counts": status_counts,
            "reason_counts": reason_counts,
            "items": items,
        }


def build_continuous_execution_readiness_snapshot(
    *,
    phase_payload: Mapping[str, Any] | None = None,
    proposal_requests: Sequence[ContinuousExecutionProposalInput]
    | ContinuousExecutionProposalInput
    | None = None,
    account_context: Mapping[str, Any] | None = None,
    trade_date: str = "",
    generated_at: str = "",
    now: datetime | str | None = None,
) -> dict[str, Any]:
    return ContinuousExecutionReadinessEvaluator().build_snapshot(
        phase_payload=phase_payload,
        proposal_requests=proposal_requests,
        account_context=account_context,
        trade_date=trade_date,
        generated_at=generated_at,
        now=now,
    )


__all__ = [
    "BUY_CONTINUOUS_ENTRY_PLANS",
    "CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION",
    "ContinuousExecutionReadinessEvaluator",
    "MINIMUM_CONTINUOUS_BUY_BUDGET",
    "READINESS_REASON_BUDGET_BELOW_MINIMUM",
    "READINESS_REASON_EXISTING_POSITION_WITHOUT_SCALE_IN",
    "READINESS_REASON_INVALID_CANDIDATE",
    "READINESS_REASON_INVALID_STATUS",
    "READINESS_REASON_MISSING_ACCOUNT_CONTEXT",
    "READINESS_REASON_MISSING_SYMBOL",
    "READINESS_REASON_NON_TRADE_DAY",
    "READINESS_REASON_NON_TRADING_SESSION",
    "READINESS_REASON_NO_POSITION_TO_SELL",
    "READINESS_REASON_NO_SELLABLE_POSITION",
    "READINESS_REASON_READY",
    "READINESS_REASON_UNSUPPORTED_ENTRY_PLAN",
    "READINESS_STATUS_BLOCKED",
    "READINESS_STATUS_EXECUTABLE",
    "READINESS_STATUS_QUEUED",
    "READINESS_STATUS_SKIPPED",
    "READINESS_STATUSES",
    "SELL_CONTINUOUS_ENTRY_PLANS",
    "SUPPORTED_CONTINUOUS_ENTRY_PLANS",
    "build_continuous_execution_readiness_snapshot",
]
