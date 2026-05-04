"""Stable public data contracts for main-selection agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Any, Mapping


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime" / "selection_agents"
DEFAULT_AGENT_RUNTIME_ROOT = DEFAULT_RUNTIME_ROOT

SELECTION_PHASE = "selection"
REVIEW_PHASE = "review"
CLOSE_REVIEW_PREP_PHASE = "close_review_prep"
CLOSE_REVIEW_PHASE = "close_review"
REFLECTION_PHASE = "reflection"
INTRADAY_CHECK_PHASE = "intraday_check"
CONTINUOUS_EXECUTION_PHASE = "continuous_execution"

PHASE_ORDER = (
    SELECTION_PHASE,
    REVIEW_PHASE,
    CLOSE_REVIEW_PREP_PHASE,
    CLOSE_REVIEW_PHASE,
    REFLECTION_PHASE,
)
PHASE_WINDOWS = {
    SELECTION_PHASE: (time(2, 45), time(4, 0)),
    REVIEW_PHASE: (time(9, 50), time(10, 30)),
    CLOSE_REVIEW_PREP_PHASE: (time(14, 0), time(14, 20)),
    CLOSE_REVIEW_PHASE: (time(14, 40), time(14, 57)),
    REFLECTION_PHASE: (time(20, 0), time(23, 59, 59)),
    INTRADAY_CHECK_PHASE: (time(9, 30), time(15, 0)),
    CONTINUOUS_EXECUTION_PHASE: (time(9, 30), time(15, 0)),
}
PHASE_ALIAS = {
    "selection": "selection",
    "review": "review",
    "close_review_prep": "close_review_prep",
    "pre_close_prep": "close_review_prep",
    "close_review": "close_review",
    "pre_close_review": "close_review",
    "reflection": "reflection",
    "ten_am_review": "review",
    "night_review": "reflection",
    "continuous": "continuous_execution",
    "continuous_execution": "continuous_execution",
}

PRIVATE_RESULT_METADATA_KEYS = {
    "base_capability_decisions",
    "base_capability_digest",
    "intel_observations",
    "intel_decisions",
    "intel_board",
    "macro_snapshot_raw",
    "etf_snapshot_raw",
    "strategy_impact_note",
    "reflection_note",
}
PRIVATE_CANDIDATE_METADATA_KEYS = {
    "intel_decisions",
    "intel_observations",
    "raw_live_snapshot",
    "chain_analysis",
}
SINGLE_STOCK_STANCE_LABELS = {
    "bullish": "偏多",
    "watch": "观察",
    "cautious": "谨慎",
    "bearish": "回避",
    "error": "异常",
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _strip_private_keys(
    payload: Mapping[str, Any] | None,
    private_keys: set[str],
) -> dict[str, Any]:
    return {
        key: value
        for key, value in dict(payload or {}).items()
        if key not in private_keys
    }


def _looks_private_metadata_key(key: Any) -> bool:
    text = str(key or "").lower()
    private_markers = (
        "private",
        "raw_",
        "_raw",
        "payload",
        "candidate",
        "snapshot",
        "chain_analysis",
        "intel_decisions",
        "intel_observations",
    )
    return any(marker in text for marker in private_markers)


def _public_metadata_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _public_metadata_value(item)
            for key, item in value.items()
            if not _looks_private_metadata_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [_public_metadata_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _public_metadata(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    return _strip_private_keys(payload, PRIVATE_RESULT_METADATA_KEYS)


def _public_candidate_metadata(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    return {
        key: _public_metadata_value(value)
        for key, value in _strip_private_keys(payload, PRIVATE_CANDIDATE_METADATA_KEYS).items()
        if not _looks_private_metadata_key(key)
    }


@dataclass
class AgentCandidate:
    rank: int
    symbol: str
    code: str
    name: str
    score: float
    confidence: float
    entry_plan: str
    suggested_position_pct: float
    risk_level: str
    public_summary: str
    private_thesis: str
    review_required: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_private_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "symbol": self.symbol,
            "code": self.code,
            "name": self.name,
            "score": round(self.score, 4),
            "confidence": round(self.confidence, 4),
            "entry_plan": self.entry_plan,
            "suggested_position_pct": round(self.suggested_position_pct, 4),
            "risk_level": self.risk_level,
            "public_summary": self.public_summary,
            "private_thesis": self.private_thesis,
            "experimental": bool(self.metadata.get("experimental")),
            "review_required": self.review_required,
            "metadata": dict(self.metadata),
        }

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "symbol": self.symbol,
            "code": self.code,
            "name": self.name,
            "score": round(self.score, 4),
            "confidence": round(self.confidence, 4),
            "entry_plan": self.entry_plan,
            "suggested_position_pct": round(self.suggested_position_pct, 4),
            "risk_level": self.risk_level,
            "public_summary": self.public_summary,
            "experimental": bool(self.metadata.get("experimental")),
            "review_required": self.review_required,
            "metadata": _public_candidate_metadata(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentCandidate":
        return cls(
            rank=int(payload.get("rank") or 0),
            symbol=str(payload.get("symbol") or ""),
            code=str(payload.get("code") or ""),
            name=str(payload.get("name") or ""),
            score=_safe_float(payload.get("score")),
            confidence=_safe_float(payload.get("confidence")),
            entry_plan=str(payload.get("entry_plan") or "watchlist"),
            suggested_position_pct=_safe_float(payload.get("suggested_position_pct")),
            risk_level=str(payload.get("risk_level") or "medium"),
            public_summary=str(payload.get("public_summary") or ""),
            private_thesis=str(payload.get("private_thesis") or ""),
            review_required=bool(payload.get("review_required")),
            metadata={
                **dict(payload.get("metadata") or {}),
                **({"experimental": True} if payload.get("experimental") else {}),
            },
        )


@dataclass
class AgentPhaseResult:
    agent_id: str
    agent_name: str
    phase: str
    trade_date: str
    generated_at: str
    status: str
    public_summary: str
    candidates: list[AgentCandidate] = field(default_factory=list)
    private_notes: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    evolution: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    current_phase: str = ""
    next_phase: str | None = None
    next_run_at: str | None = None
    blocking_reason: str | None = None
    data_requests: list[dict[str, Any]] = field(default_factory=list)
    required_inputs: list[str] = field(default_factory=list)

    def to_private_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "phase": self.phase,
            "trade_date": self.trade_date,
            "generated_at": self.generated_at,
            "status": self.status,
            "public_summary": self.public_summary,
            "candidates": [item.to_private_dict() for item in self.candidates],
            "private_notes": list(self.private_notes),
            "metrics": dict(self.metrics),
            "evolution": dict(self.evolution),
            "metadata": dict(self.metadata),
            "current_phase": self.current_phase or self.phase,
            "next_phase": self.next_phase,
            "next_run_at": self.next_run_at,
            "blocking_reason": self.blocking_reason,
            "data_requests": [dict(item) for item in self.data_requests],
            "required_inputs": list(self.required_inputs),
        }

    def to_public_dict(self) -> dict[str, Any]:
        evolution = {}
        if self.evolution:
            evolution = {
                "decision": self.evolution.get("decision"),
                "public_summary": self.evolution.get("public_summary"),
                "shadow_count": len(self.evolution.get("shadow_agents", []) or []),
            }
        return {
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "phase": self.phase,
            "trade_date": self.trade_date,
            "generated_at": self.generated_at,
            "status": self.status,
            "public_summary": self.public_summary,
            "candidates": [item.to_public_dict() for item in self.candidates],
            "metrics": dict(self.metrics),
            "evolution": evolution,
            "metadata": _public_metadata(self.metadata),
            "current_phase": self.current_phase or self.phase,
            "next_phase": self.next_phase,
            "next_run_at": self.next_run_at,
            "blocking_reason": self.blocking_reason,
            "data_requests": [dict(item) for item in self.data_requests],
            "required_inputs": list(self.required_inputs),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentPhaseResult":
        return cls(
            agent_id=str(payload.get("agent_id") or ""),
            agent_name=str(payload.get("agent_name") or ""),
            phase=str(payload.get("phase") or ""),
            trade_date=str(payload.get("trade_date") or ""),
            generated_at=str(payload.get("generated_at") or ""),
            status=str(payload.get("status") or "ok"),
            public_summary=str(payload.get("public_summary") or ""),
            candidates=[
                AgentCandidate.from_dict(item)
                for item in payload.get("candidates", []) or []
            ],
            private_notes=list(payload.get("private_notes", []) or []),
            metrics=dict(payload.get("metrics") or {}),
            evolution=dict(payload.get("evolution") or {}),
            metadata=dict(payload.get("metadata") or {}),
            current_phase=str(payload.get("current_phase") or payload.get("phase") or ""),
            next_phase=(
                str(payload.get("next_phase"))
                if payload.get("next_phase") not in ("", None)
                else None
            ),
            next_run_at=(
                str(payload.get("next_run_at"))
                if payload.get("next_run_at") not in ("", None)
                else None
            ),
            blocking_reason=(
                str(payload.get("blocking_reason"))
                if payload.get("blocking_reason") not in ("", None)
                else None
            ),
            data_requests=[
                dict(item)
                for item in payload.get("data_requests", []) or []
                if isinstance(item, Mapping)
            ],
            required_inputs=[
                str(item)
                for item in payload.get("required_inputs", []) or []
                if str(item or "").strip()
            ],
        )


@dataclass
class AgentSingleStockAnalysis:
    agent_id: str
    agent_name: str
    trade_date: str
    generated_at: str
    stock_code: str
    stock_symbol: str
    stock_name: str
    status: str
    stance: str
    conclusion: str
    brief_reason: str
    risk_warning: str
    confidence: float = 0.0
    score: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "trade_date": self.trade_date,
            "generated_at": self.generated_at,
            "stock": {
                "code": self.stock_code,
                "symbol": self.stock_symbol,
                "name": self.stock_name,
            },
            "status": self.status,
            "stance": self.stance,
            "stance_label": SINGLE_STOCK_STANCE_LABELS.get(self.stance, self.stance),
            "conclusion": self.conclusion,
            "brief_reason": self.brief_reason,
            "risk_warning": self.risk_warning,
            "confidence": round(self.confidence, 4),
            "score": round(self.score, 4),
            "metadata": dict(self.metadata),
        }


@dataclass
class SingleStockSnapshot:
    query: str
    code: str
    symbol: str
    name: str
    context: dict[str, Any]
    context_summary: dict[str, Any]
    quote: dict[str, Any]
    price: float | None
    percent_change: float


__all__ = [
    "AgentCandidate",
    "AgentPhaseResult",
    "AgentSingleStockAnalysis",
    "SingleStockSnapshot",
    "CLOSE_REVIEW_PHASE",
    "CLOSE_REVIEW_PREP_PHASE",
    "DEFAULT_AGENT_RUNTIME_ROOT",
    "DEFAULT_RUNTIME_ROOT",
    "INTRADAY_CHECK_PHASE",
    "PHASE_ALIAS",
    "PHASE_ORDER",
    "PHASE_WINDOWS",
    "PRIVATE_CANDIDATE_METADATA_KEYS",
    "PRIVATE_RESULT_METADATA_KEYS",
    "REFLECTION_PHASE",
    "REVIEW_PHASE",
    "SELECTION_PHASE",
    "SINGLE_STOCK_STANCE_LABELS",
]
