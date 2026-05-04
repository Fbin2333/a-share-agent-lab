"""Typed trading intent contracts for main-selection execution audit."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


TRADING_INTENT_INTERFACE_VERSION = "main-selection-trading-intent/v1"
TRADING_REJECTION_INTERFACE_VERSION = "main-selection-trading-rejection/v1"
BUY_INTENT_ENTRY_PLANS = frozenset({"buy_at_open", "buy_now", "buy_before_close"})
SELL_INTENT_ENTRY_PLANS = frozenset({"cancel"})


def _safe_float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class TradingIntent:
    trade_date: str
    phase: str
    agent_id: str
    symbol: str
    side: str
    entry_plan: str
    generated_at: str
    source: str = "agent_trading_bridge"
    agent_name: str | None = None
    suggested_position_pct: float | None = None
    budget: float | None = None
    sell_percentage: float | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    candidate: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_candidate(
        cls,
        *,
        trade_date: str,
        phase: str,
        agent_id: str,
        agent_name: str | None,
        candidate: Mapping[str, Any],
        side: str,
        generated_at: str,
        budget: float | None = None,
        sell_percentage: float | None = None,
        source: str = "agent_trading_bridge",
    ) -> "TradingIntent":
        metadata = dict(candidate.get("metadata") or {})
        return cls(
            trade_date=str(trade_date),
            phase=str(phase),
            agent_id=str(agent_id),
            agent_name=str(agent_name or agent_id),
            symbol=str(candidate.get("symbol") or ""),
            side=str(side),
            entry_plan=str(candidate.get("entry_plan") or ""),
            suggested_position_pct=_safe_float_or_none(candidate.get("suggested_position_pct")),
            budget=budget,
            sell_percentage=sell_percentage,
            generated_at=generated_at,
            source=source,
            metadata=metadata,
            candidate=dict(candidate),
        )

    def to_event_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "intent_interface_version": TRADING_INTENT_INTERFACE_VERSION,
            "trade_date": self.trade_date,
            "phase": self.phase,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "symbol": self.symbol,
            "side": self.side,
            "entry_plan": self.entry_plan,
            "generated_at": self.generated_at,
            "source": self.source,
            "metadata": dict(self.metadata),
            "candidate": dict(self.candidate),
        }
        if self.suggested_position_pct is not None:
            payload["suggested_position_pct"] = self.suggested_position_pct
        if self.budget is not None:
            payload["budget"] = self.budget
        if self.sell_percentage is not None:
            payload["sell_percentage"] = self.sell_percentage
        return payload


@dataclass(frozen=True)
class TradingIntentRejection:
    trade_date: str
    phase: str
    agent_id: str
    reason_code: str
    reason: str
    generated_at: str
    intent: TradingIntent | None = None
    symbol: str | None = None
    side: str | None = None
    source: str = "agent_trading_bridge"

    def to_event_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "rejection_interface_version": TRADING_REJECTION_INTERFACE_VERSION,
            "trade_date": self.trade_date,
            "phase": self.phase,
            "agent_id": self.agent_id,
            "symbol": self.symbol,
            "side": self.side,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "generated_at": self.generated_at,
            "source": self.source,
        }
        if self.intent is not None:
            intent_payload = self.intent.to_event_payload()
            payload["intent"] = intent_payload
            payload["symbol"] = intent_payload.get("symbol")
            payload["side"] = intent_payload.get("side")
        return payload


class TradingIntentAuditGate:
    """Append-only audit gate; it records current bridge decisions but never authorizes trades."""

    def __init__(self, event_repo: Any | None = None) -> None:
        self.event_repo = event_repo

    def record_intent(self, intent: TradingIntent) -> dict[str, Any] | None:
        if self.event_repo is None:
            return None
        return self.event_repo.append_intent(
            trade_date=intent.trade_date,
            intent_type="trading_intent_proposed",
            generated_at=intent.generated_at,
            payload=intent.to_event_payload(),
        )

    def record_rejection(self, rejection: TradingIntentRejection) -> dict[str, Any] | None:
        if self.event_repo is None:
            return None
        return self.event_repo.append_rejection(
            trade_date=rejection.trade_date,
            rejection_type="trading_intent_rejected",
            generated_at=rejection.generated_at,
            payload=rejection.to_event_payload(),
        )


__all__ = [
    "BUY_INTENT_ENTRY_PLANS",
    "SELL_INTENT_ENTRY_PLANS",
    "TRADING_INTENT_INTERFACE_VERSION",
    "TRADING_REJECTION_INTERFACE_VERSION",
    "TradingIntent",
    "TradingIntentAuditGate",
    "TradingIntentRejection",
]
