"""
多主选股 Agent 编排层。

目标：
- 把现有和新增的选股逻辑封装成长期存在的主 Agent
- 每个 Agent 私有保存详细理由，对外只暴露公共执行信号
- 提供 03:00 选股、10:00 复看、14:00 预取、14:45 再决策、20:00 复盘 五阶段编排
"""

from __future__ import annotations

import functools
import io
import json
import uuid
from abc import ABC, abstractmethod
from contextlib import redirect_stdout, suppress
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from wyckoff_quant.data import (
    TonghuashunScreenerProvider,
    build_default_intraday_quote_provider,
    build_default_quote_provider,
    normalize_a_share_symbol,
)
from wyckoff_quant.core.agent_data_requests import create_data_request
from wyckoff_quant.core.base_capability_digest import (
    collect_base_capability_digest,
    evaluate_agent_base_capabilities,
)
from wyckoff_quant.core.agent_skill_store import AgentPattern, AgentSkillStore
from wyckoff_quant.core.chain_analyst import ChainAnalyst
from wyckoff_quant.core.chain_data_requests import ChainDataRequestStore
from wyckoff_quant.core.creative_strategy_store import CreativeStrategyStore
from wyckoff_quant.core.oversold_reversal_engine import (
    OversoldReversalConfig,
    OversoldReversalEngine,
)
from wyckoff_quant.core.time_utils import a_share_market_guard_reason, is_a_share_trade_day
from wyckoff_quant.core.tencent_news_cli import TencentNewsCLI
try:
    from wyckoff_quant.core.news_sentiment_analyzer import NewsSentimentAnalyzer
except Exception:  # pragma: no cover - optional runtime dependency
    NewsSentimentAnalyzer = None
from wyckoff_quant.interfaces.ai_stock_context import get_ai_stock_context
from wyckoff_quant.interfaces.stock_recommendation import (
    DEFAULT_BASE_QUERIES,
    DEFAULT_SHAPE_IDS,
    generate_stock_recommendations,
)
from wyckoff_quant.agents.duanxian_pattern_engine import (
    DEFAULT_MOMENTUM_QUERIES as DUANXIAN_DEFAULT_MOMENTUM_QUERIES,
    DEFAULT_PULLBACK_QUERIES as DUANXIAN_DEFAULT_PULLBACK_QUERIES,
    DEFAULT_SHAPE_IDS as DUANXIAN_DEFAULT_SHAPE_IDS,
    DEFAULT_SUPPORT_QUERIES as DUANXIAN_DEFAULT_SUPPORT_QUERIES,
    DuanxianPatternEngine,
)
from wyckoff_quant.agents.intel_helpers import (
    board_observations as _board_observations,
    board_write_note as _board_write_note,
    build_intel_metadata_payload as _build_intel_metadata_payload,
    etf_observation as _etf_observation,
    extract_context_signal_summary as _extract_context_signal_summary,
    intel_posture_from_bias as _intel_posture_from_bias,
    intel_used_sources as _intel_used_sources,
    lazy_get_board as _lazy_get_board,
    lazy_get_etf_snapshot as _lazy_get_etf_snapshot,
    lazy_get_macro_snapshot as _lazy_get_macro_snapshot,
    lazy_get_news_briefing as _lazy_get_news_briefing,
    macro_score as _macro_score,
    market_condition_label as _market_condition_label,
    news_observations as _news_observations,
    read_context_signal_summary as _read_context_signal_summary,
)
from wyckoff_quant.agents.main_selection_contracts import (
    AgentCandidate,
    AgentPhaseResult,
    AgentSingleStockAnalysis,
    CLOSE_REVIEW_PHASE,
    CLOSE_REVIEW_PREP_PHASE,
    CONTINUOUS_EXECUTION_PHASE,
    DEFAULT_AGENT_RUNTIME_ROOT,
    DEFAULT_RUNTIME_ROOT,
    INTRADAY_CHECK_PHASE,
    PHASE_ALIAS,
    PHASE_ORDER,
    PHASE_WINDOWS,
    REFLECTION_PHASE,
    REVIEW_PHASE,
    SELECTION_PHASE,
    SingleStockSnapshot,
    _safe_float,
)
from wyckoff_quant.agents.main_selection_actor import (
    AnalysisUpdateEvent,
    CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION,
    ContinuousExecutionProposal,
    ContinuousExecutionProposalDispatcher,
    ContinuousExecutionProposalRequest,
    ContinuousExecutionProposalScheduler,
    MarketSnapshotEvent,
    PassiveStrategyActorAdapter,
    StrategyActorEvent,
    StrategyActorObservation,
    TimerTick,
    build_continuous_execution_proposal_requests_from_execution_bridge_phase_result,
    build_continuous_execution_phase_payload,
    build_continuous_execution_proposal_requests_from_phase_payload,
)
from wyckoff_quant.agents.main_selection_public_summary import (
    build_main_selection_prompt_context,
    build_single_stock_analysis_prompt as _build_single_stock_analysis_prompt,
    summarize_single_stock_analyses as _summarize_single_stock_analyses,
)
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.agents.main_selection_intents import (
    TradingIntent,
    TradingIntentAuditGate,
    TradingIntentRejection,
)
from wyckoff_quant.agents.main_selection_read_model import MainSelectionStrategyActivityReadModel
from wyckoff_quant.agents.main_selection_dashboard import (
    DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
    MainSelectionDashboardSnapshotBuilder,
    build_main_selection_dashboard_snapshot,
)
from wyckoff_quant.agents.main_selection_dashboard_html import (
    DASHBOARD_HTML_INTERFACE_VERSION,
    render_main_selection_dashboard_html,
)
from wyckoff_quant.agents.main_selection_dashboard_bundle import (
    DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
    export_main_selection_dashboard_web_bundle,
)
from wyckoff_quant.agents.main_selection_dashboard_server import (
    DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
    create_main_selection_dashboard_http_server,
    serve_main_selection_dashboard_console,
)
from wyckoff_quant.agents.main_selection_readiness import (
    CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION,
    ContinuousExecutionReadinessEvaluator,
    build_continuous_execution_readiness_snapshot,
)
from wyckoff_quant.agents.main_selection_rehearsal import (
    CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION,
    ContinuousExecutionRehearsalReporter,
    build_continuous_execution_rehearsal_report,
)
from wyckoff_quant.agents.main_selection_continuous_orchestration import (
    CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION,
    CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION,
    ContinuousExecutionOrchestrator,
    build_continuous_execution_orchestration_result,
)
from wyckoff_quant.agents.main_selection_continuous_paper import (
    CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION,
    CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
    CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION,
    CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION,
    CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION,
    CONTINUOUS_PAPER_STATE_VERSION,
    ContinuousPaperExecutionEntry,
    build_continuous_paper_migration_plan,
    build_continuous_paper_state_from_legacy,
    build_deferred_live_execution_record,
    build_historical_data_manifest,
    build_main_strategy_actor_manifest,
    create_legacy_project_archive,
    write_continuous_paper_state,
)
from wyckoff_quant.agents.main_selection_registry import MainSelectionAgentRegistry
from wyckoff_quant.agents.main_selection_runtime import AgentRuntimeStore

from wyckoff_quant.agents.agent_class_registry import build_legacy_id_map as _build_legacy_id_map, AGENT_REGISTRY as _AGENT_REGISTRY

LEGACY_AGENT_IDS: dict[str, tuple[str, ...]] = {
    spec.agent_id: spec.legacy_ids
    for spec in _AGENT_REGISTRY
    if spec.legacy_ids
}
AGENT_ID_ALIASES: dict[str, str] = _build_legacy_id_map()
INTEL_BIAS_LIMITS = {
    SELECTION_PHASE: 4.0,
    REVIEW_PHASE: 3.0,
    CLOSE_REVIEW_PREP_PHASE: 6.0,
    CLOSE_REVIEW_PHASE: 6.0,
    REFLECTION_PHASE: 0.0,
}
INTEL_POSTURE_MULTIPLIERS = {
    "aggressive": {"position_multiplier": 1.12, "risk_tolerance_shift": 1},
    "defensive": {"position_multiplier": 0.82, "risk_tolerance_shift": -1},
    "balanced": {"position_multiplier": 1.0, "risk_tolerance_shift": 0},
}
NUDGE_EVERY_N_SESSIONS = 5
NUDGE_WINDOW_DAYS = 14
DEFAULT_SINGLE_STOCK_AGENT_IDS = (
    "wyckoff",
    "chan",
    "wkfnew",
    "chain",
)


def _now_local() -> datetime:
    return datetime.now().astimezone()


def _now_iso() -> str:
    return _now_local().isoformat(timespec="seconds")


def _trade_date(now: datetime | None = None) -> str:
    return (now or _now_local()).astimezone().date().isoformat()


def _parse_iso_datetime(value: Any) -> datetime | None:
    if value in ("", None):
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _iso_from_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone().isoformat(timespec="seconds")


def _trade_datetime(
    trade_date: str,
    at_time: time,
    *,
    reference: datetime | None = None,
) -> datetime:
    anchor = (reference or _now_local()).astimezone()
    return datetime.combine(
        date.fromisoformat(trade_date),
        at_time,
        tzinfo=anchor.tzinfo,
    )


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _price_text(value: Any) -> str:
    return f"{_safe_float(value):.2f}"


def _percent_text(value: Any) -> str:
    return f"{_safe_float(value):+.2f}%"


def _symbol_with_market(code_or_symbol: Any) -> str:
    text = str(code_or_symbol or "").strip().upper()
    if not text:
        return ""
    if "." in text:
        return text
    if text.startswith(("SH", "SZ", "BJ")) and len(text) > 2:
        market = text[:2]
        code = text[2:]
        if market == "BJ":
            return f"{code}.BJ"
        return f"{code}.{market}"
    if text.startswith(("6", "5", "9")):
        return f"{text}.SH"
    if text.startswith(("8", "4")):
        return f"{text}.BJ"
    return f"{text}.SZ"


def _dedup_strings(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        normalized = str(value or "").strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(normalized)
    return ordered


def _is_a_share_equity_code(value: Any) -> bool:
    code = str(value or "").strip().upper()
    if "." in code:
        code = code.split(".", 1)[0]
    if len(code) != 6 or not code.isdigit():
        return False
    return code.startswith(
        (
            "000",
            "001",
            "002",
            "003",
            "300",
            "301",
            "600",
            "601",
            "603",
            "605",
            "688",
            "689",
            "430",
            "830",
            "831",
            "832",
            "833",
            "834",
            "835",
            "836",
            "837",
            "838",
            "839",
            "920",
        )
    )


class BaseMainSelectionAgent(ABC):
    def __init__(
        self,
        *,
        agent_id: str,
        agent_name: str,
        mechanism: str,
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.mechanism = mechanism
        self.parent_agent_id = parent_agent_id
        self.performance_tracker = performance_tracker
        self.macro_intel_getter = macro_intel_getter
        self.etf_snapshot_getter = etf_snapshot_getter
        self.board_factory = board_factory

    @property
    def is_shadow(self) -> bool:
        return self.parent_agent_id is not None

    def _get_win_rate(self) -> float | None:
        """
        从 performance_tracker 读取近30天胜率。
        数据不足（< MIN_DATA_DAYS）或无 tracker 时返回 None。
        """
        if self.performance_tracker is None:
            return None
        try:
            summary = self.performance_tracker.get_summary(self.agent_id)
            if summary.get("insufficient_data", True):
                return None
            return summary.get("win_rate_30d")
        except Exception:
            return None

    def describe(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "display_name": self.agent_name,
            "parent_agent_id": self.parent_agent_id,
            "is_shadow": self.is_shadow,
            "mechanism": self.mechanism,
        }

    def _creative_strategy_store(self, store: "AgentRuntimeStore") -> CreativeStrategyStore:
        return CreativeStrategyStore(store.root)

    def _ensure_creative_strategy(self, store: "AgentRuntimeStore") -> dict[str, Any] | None:
        if self.is_shadow:
            return None
        try:
            strategy = self._creative_strategy_store(store).ensure_strategy(
                self.agent_id,
                agent_name=self.agent_name,
                mechanism=self.mechanism,
            )
            self._record_creative_strategy_claim_if_needed(
                store=store,
                strategy=strategy,
            )
            return strategy
        except Exception:
            return None

    def _record_creative_strategy_claim_if_needed(
        self,
        *,
        store: "AgentRuntimeStore",
        strategy: Mapping[str, Any],
    ) -> None:
        method_id = str(strategy.get("method_id") or "").strip()
        if not method_id:
            return
        try:
            from wyckoff_quant.core.agent_league import AgentLeague

            league = AgentLeague(store.root)
            ledger = league.get_exploration_ledger(self.agent_id)
            if str(ledger.get("last_claim_method_id") or "") == method_id:
                return
            league.record_exploration_claim(
                self.agent_id,
                method_id=method_id,
                description=str(strategy.get("difference_from_main") or ""),
                hypothesis=str(strategy.get("hypothesis") or ""),
            )
        except Exception:
            pass

    def _select_creative_source_candidate(
        self,
        candidates: Sequence[AgentCandidate],
        *,
        target_entry_plan: str,
    ) -> AgentCandidate | None:
        if not candidates:
            return None
        already_buyable = {
            item.symbol
            for item in candidates
            if item.entry_plan == target_entry_plan
        }
        pool = [
            item
            for item in candidates
            if item.symbol
            and item.symbol not in already_buyable
            and not bool(item.metadata.get("experimental"))
        ]
        if not pool:
            return None
        if self.agent_id == "wkfnew":
            return sorted(pool, key=lambda item: item.rank or 9999)[-1]
        return sorted(
            pool,
            key=lambda item: (item.score, item.confidence, -float(item.rank or 9999)),
            reverse=True,
        )[0]

    def _apply_creative_strategy_to_selection(
        self,
        result: AgentPhaseResult,
        *,
        store: "AgentRuntimeStore",
    ) -> AgentPhaseResult:
        if self.is_shadow or result.phase != SELECTION_PHASE or result.status != "ok":
            return result
        strategy = self._ensure_creative_strategy(store)
        if not strategy:
            return result
        target_entry_plan = str(strategy.get("entry_plan") or "buy_at_open")
        source = self._select_creative_source_candidate(
            result.candidates,
            target_entry_plan=target_entry_plan,
        )
        result.metadata["creative_strategy"] = {
            "method_id": strategy.get("method_id"),
            "subagent_id": strategy.get("subagent_id"),
            "style": strategy.get("style"),
            "status": strategy.get("status"),
        }
        result.private_notes.append(
            "[创意资金] "
            f"{strategy.get('display_name') or strategy.get('subagent_id')} 已接入；"
            f"目标是与主策不同的激进试错，策略可每日 reflection 后替换。"
        )
        if source is None:
            result.private_notes.append("[创意资金] 今日没有找到非主策立即买入的可试错候选。")
            return result

        creative_metadata = {
            **dict(source.metadata),
            "experimental": True,
            "creative_strategy": {
                "method_id": strategy.get("method_id"),
                "subagent_id": strategy.get("subagent_id"),
                "style": strategy.get("style"),
                "difference_from_main": strategy.get("difference_from_main"),
                "candidate_policy": strategy.get("candidate_policy"),
                "can_replace_anytime": True,
            },
            "scale_in_allowed": True,
            "scale_in_position_pct": min(
                _safe_float(strategy.get("position_pct"), 0.06),
                0.05,
            ),
        }
        creative = AgentCandidate(
            rank=max((item.rank for item in result.candidates), default=0) + 1,
            symbol=source.symbol,
            code=source.code,
            name=source.name,
            score=source.score + 0.01,
            confidence=min(source.confidence, 0.62),
            entry_plan=target_entry_plan,
            suggested_position_pct=_clamp(
                _safe_float(strategy.get("position_pct"), 0.06),
                0.03,
                0.10,
            ),
            risk_level=str(strategy.get("risk_level") or "high"),
            public_summary=(
                f"创意资金 {strategy.get('display_name') or strategy.get('subagent_id')}: "
                f"{source.symbol} 进入激进试错。"
            ),
            private_thesis=(
                f"创意子代理 {strategy.get('subagent_id')} 与主策不同："
                f"{strategy.get('difference_from_main')} 假设：{strategy.get('hypothesis')}"
            ),
            review_required=True,
            metadata=creative_metadata,
        )
        result.candidates.append(creative)
        result.metrics["creative_candidate_count"] = int(result.metrics.get("creative_candidate_count") or 0) + 1
        result.private_notes.append(
            "[创意资金] "
            f"{creative.symbol} 从 {source.entry_plan} 改为 {creative.entry_plan}，"
            f"仓位 {creative.suggested_position_pct:.0%}，标记 experimental=true。"
        )
        return result

    def _review_creative_strategy_after_reflection(
        self,
        result: AgentPhaseResult,
        *,
        store: "AgentRuntimeStore",
    ) -> AgentPhaseResult:
        if self.is_shadow or result.phase != REFLECTION_PHASE:
            return result
        strategy = self._ensure_creative_strategy(store)
        if not strategy:
            return result
        try:
            review = self._creative_strategy_store(store).review_strategy(
                self.agent_id,
                trade_date=result.trade_date,
                phase_status=result.status,
                performance={
                    "average_session_return_pct": result.metrics.get("average_session_return_pct"),
                },
                strategy=strategy,
                source="agent_reflection",
            )
            result.metadata["creative_strategy_review"] = {
                "method_id": review.get("method_id"),
                "decision": review.get("decision"),
                "can_replace_anytime": True,
            }
            result.private_notes.append(
                "[创意资金复盘] "
                f"{review.get('method_id')} decision={review.get('decision')}；"
                f"{review.get('reason')}"
            )
        except Exception as exc:
            result.private_notes.append(f"[创意资金复盘] silent_error: {exc}")
        return result

    def _review_base_capabilities_after_reflection(
        self,
        result: AgentPhaseResult,
        *,
        store: "AgentRuntimeStore",
    ) -> AgentPhaseResult:
        if result.phase != REFLECTION_PHASE:
            return result
        try:
            digest = collect_base_capability_digest(
                store.root.parent,
                trade_date=result.trade_date,
            )
            decisions = evaluate_agent_base_capabilities(
                agent_id=self.agent_id,
                mechanism=self.mechanism,
                digest=digest,
            )
            skill_store = self._skill_store(store.root.parent)
            skill_store.save_base_capability_decisions(self.agent_id, decisions)
            skill_store.append_base_capability_decision_log(
                self.agent_id,
                {
                    "trade_date": result.trade_date,
                    "generated_at": decisions.get("generated_at"),
                    "decision_counts": decisions.get("decision_counts") or {},
                    "decisions": decisions.get("decisions") or [],
                },
            )
            result.metadata["base_capability_digest"] = {
                "interface_version": digest.get("interface_version"),
                "summary": dict(digest.get("summary") or {}),
                "capability_ids": [
                    item.get("capability_id")
                    for item in digest.get("capabilities") or []
                    if isinstance(item, Mapping)
                ],
            }
            result.metadata["base_capability_decisions"] = decisions
            counts = dict(decisions.get("decision_counts") or {})
            result.private_notes.append(
                "[基座能力自评] "
                f"adopt={counts.get('adopt', 0)} | "
                f"observe={counts.get('observe', 0)} | "
                f"needs_data={counts.get('needs_data', 0)}；"
                "仅作为主策私有逻辑/影子实验候选，不直接改当前买卖规则。"
            )
        except Exception as exc:
            result.private_notes.append(f"[基座能力自评] silent_error: {exc}")
        return result

    def uses_dynamic_schedule(self) -> bool:
        return False

    def dynamic_auto_max_steps(self) -> int:
        return 1 if self.uses_dynamic_schedule() else 0

    def dynamic_schedule_grace(
        self,
        *,
        trade_date: str,
        next_phase: str,
        now: datetime,
        next_run_at: datetime,
        store: AgentRuntimeStore,
    ) -> timedelta:
        del trade_date, next_phase, now, next_run_at, store
        return timedelta(0)

    def resolve_dynamic_phase(
        self,
        *,
        trade_date: str,
        now: datetime,
        store: AgentRuntimeStore,
    ) -> str | None:
        del trade_date, now, store
        return None

    def _skip_result(self, *, trade_date: str, phase: str, summary: str) -> AgentPhaseResult:
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=phase,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="skipped",
            public_summary=summary,
            private_notes=[summary],
            metadata={"mechanism": self.mechanism},
            current_phase=phase,
        )

    def _blocked_result(
        self,
        *,
        trade_date: str,
        phase: str,
        summary: str,
        next_phase: str | None = None,
        next_run_at: str | None = None,
        blocking_reason: str | None = None,
        data_requests: Sequence[Mapping[str, Any]] | None = None,
        required_inputs: Sequence[str] | None = None,
    ) -> AgentPhaseResult:
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=phase,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="blocked",
            public_summary=summary,
            private_notes=[summary],
            metadata={"mechanism": self.mechanism},
            current_phase=phase,
            next_phase=next_phase,
            next_run_at=next_run_at,
            blocking_reason=blocking_reason or summary,
            data_requests=[dict(item) for item in data_requests or []],
            required_inputs=_dedup_strings(required_inputs or []),
        )

    def _error_result(
        self,
        *,
        trade_date: str,
        phase: str,
        error: Exception,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        summary = f"{phase} 执行失败，已降级保留其他 Agent 结果。"
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=phase,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="error",
            public_summary=summary,
            private_notes=[str(error)],
            metadata={"mechanism": self.mechanism, "error": str(error)},
            current_phase=phase,
        )

    def _load_intel_context(
        self,
        *,
        trade_date: str,
        phase: str,
        store: AgentRuntimeStore,
        refresh_macro: bool = False,
    ) -> dict[str, Any]:
        macro_snapshot: dict[str, Any] | None = None
        macro_status: dict[str, Any]
        if self.macro_intel_getter is not None:
            try:
                macro_snapshot = self.macro_intel_getter(0 if refresh_macro else 15)
                macro_status = {
                    "state": "ok" if macro_snapshot else "unavailable",
                    "source": "macro_intel",
                    "used": [],
                }
            except Exception as exc:
                macro_snapshot = None
                macro_status = {
                    "state": "unavailable",
                    "source": "macro_intel",
                    "error": str(exc),
                    "used": [],
                    "sources": {},
                }
        else:
            macro_snapshot, macro_status = _lazy_get_macro_snapshot(0 if refresh_macro else 15)
        etf_snapshot, etf_status = _lazy_get_etf_snapshot(
            trade_date=trade_date,
            getter=self.etf_snapshot_getter,
        )
        board_payload, board_text, board_status = _lazy_get_board(
            self.agent_id,
            runtime_root=store.root / "agents",
            factory=self.board_factory,
        )
        news_payload, news_status = _lazy_get_news_briefing()
        macro_bias, macro_observations = _macro_score(macro_snapshot)
        etf_bias, etf_observation = _etf_observation(etf_snapshot)
        notes = dict(board_payload.get("notes") or {})
        board_bias, board_observations = _board_observations(notes, board_text)
        news_bias, shared_news_observations = _news_observations(news_payload)
        observations = list(macro_observations)
        if etf_observation is not None:
            observations.append(etf_observation)
        observations.extend(shared_news_observations)
        observations.extend(board_observations)
        intel_used = _intel_used_sources(
            macro_status,
            etf_status,
            board_status,
            news_status,
            has_board_notes=bool(notes),
        )
        return {
            "macro_snapshot": macro_snapshot,
            "macro_status": macro_status,
            "etf_snapshot": etf_snapshot,
            "etf_status": etf_status,
            "board_payload": board_payload,
            "board_text": board_text,
            "board_status": board_status,
            "news_payload": news_payload,
            "news_status": news_status,
            "observations": observations,
            "macro_bias": macro_bias,
            "etf_bias": etf_bias,
            "board_bias": board_bias + news_bias,
            "news_bias": news_bias,
            "intel_used": intel_used,
            "status": {
                "macro": macro_status,
                "etf": etf_status,
                "news": news_status,
                "board": board_status,
            },
            "etf_stale": bool(
                etf_snapshot
                and phase == REFLECTION_PHASE
                and str(etf_snapshot.get("stat_date") or "") != str(trade_date)
            ),
        }

    def _write_board_note(
        self,
        *,
        store: AgentRuntimeStore,
        key: str,
        content: str,
    ) -> None:
        _board_write_note(
            self.agent_id,
            runtime_root=store.root / "agents",
            key=key,
            content=content,
            factory=self.board_factory,
        )

    def _intel_profile(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
        macro_weight: float,
        etf_weight: float,
        board_weight: float,
    ) -> dict[str, Any]:
        raw_bias = (
            float(intel_context.get("macro_bias") or 0.0) * macro_weight
            + float(intel_context.get("etf_bias") or 0.0) * etf_weight
            + float(intel_context.get("board_bias") or 0.0) * board_weight
        )
        return _intel_posture_from_bias(
            phase,
            raw_bias,
            reflection_phase=REFLECTION_PHASE,
            bias_limits=INTEL_BIAS_LIMITS,
            posture_multipliers=INTEL_POSTURE_MULTIPLIERS,
        )

    def _build_intel_metadata(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
        profile: Mapping[str, Any],
        decisions: Sequence[Mapping[str, Any]],
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return _build_intel_metadata_payload(
            mechanism=self.mechanism,
            intel_context=intel_context,
            profile=profile,
            decisions=decisions,
            extra=extra,
        )

    def _skill_store(self, runtime_root: str | Path | None = None) -> AgentSkillStore:
        base = Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT.parent
        return AgentSkillStore(base / "agent_skills")

    def _load_confirmed_patterns(self) -> list[AgentPattern]:
        try:
            return [
                item
                for item in self._skill_store().load_patterns(self.agent_id)
                if item.status == "confirmed"
            ]
        except Exception:
            return []

    _behavior_engine: Any = None

    def _get_behavior_adjustment(
        self,
        posture: str,
        market_condition: str,
        store: "AgentRuntimeStore",
    ) -> Any:
        try:
            from wyckoff_quant.core.pattern_threshold_engine import PatternAwareThresholdEngine
            if self._behavior_engine is None:
                self._behavior_engine = PatternAwareThresholdEngine(
                    self._skill_store(store.root.parent), self.agent_id
                )
            return self._behavior_engine.get_adjustment(posture, market_condition)
        except Exception:
            from wyckoff_quant.core.pattern_threshold_engine import BehaviorAdjustment
            return BehaviorAdjustment()

    def _load_absorbed_insights(self, store: "AgentRuntimeStore") -> list[str]:
        try:
            path = store.root.parent / "agent_skills" / self.agent_id / "absorbed_insights.json"
            if not path.exists():
                return []
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, list):
                return [str(item) for item in payload]
            return []
        except Exception:
            return []

    def _enrich_result_with_behavior(
        self,
        result: "AgentPhaseResult",
        store: "AgentRuntimeStore",
    ) -> "AgentPhaseResult":
        try:
            posture = str(result.metadata.get("intel_posture") or "balanced")
            macro_raw = dict(result.metadata.get("macro_snapshot_raw") or {})
            market_condition = _market_condition_label(macro_raw)
            adj = self._get_behavior_adjustment(posture, market_condition, store)
            for note in adj.notes:
                result.private_notes.append(note)
        except Exception:
            pass
        try:
            insights = self._load_absorbed_insights(store)
            if insights:
                for item in insights[-3:]:
                    result.private_notes.insert(0, f"[吸收洞察] {item}")
        except Exception:
            pass
        return result

    def _write_shared_notebook_entry(
        self,
        *,
        trade_date: str,
        grouped: dict[tuple[str, str], list[float]],
        runtime_root: Path,
        base_capability_decisions: Mapping[str, Any] | None = None,
    ) -> None:
        try:
            pattern_evidence: list[dict[str, Any]] = []
            worst_condition: str = ""
            worst_avg: float = 0.0
            for (posture, market), values in grouped.items():
                if not values:
                    continue
                avg = round(sum(values) / len(values), 4)
                cond = f"{posture}|{market}"
                pattern_evidence.append({"condition": cond, "sample_count": len(values), "avg_pct": avg})
                if not worst_condition or avg < worst_avg:
                    worst_condition = cond
                    worst_avg = avg
            what_i_noticed = (
                f"最弱条件 {worst_condition} 平均收益 {worst_avg:+.2f}%"
                if worst_condition
                else ""
            )
            entry = {
                "agent_id": self.agent_id,
                "trade_date": trade_date,
                "entry_type": "observation",
                "observation": {
                    "what_i_noticed": what_i_noticed,
                    "what_puzzles_me": "",
                    "what_im_trying": (
                        "阈值上调 +0.5" if worst_avg < -2.0 else ""
                    ),
                },
                "pattern_evidence": pattern_evidence,
                "wants_early_discussion": False,
            }
            if base_capability_decisions:
                decisions = [
                    dict(item)
                    for item in base_capability_decisions.get("decisions", []) or []
                    if isinstance(item, Mapping)
                ]
                entry["base_capability_self_review"] = {
                    "trade_date": base_capability_decisions.get("trade_date"),
                    "decision_counts": dict(
                        base_capability_decisions.get("decision_counts") or {}
                    ),
                    "adopt": [
                        item.get("capability_id")
                        for item in decisions
                        if item.get("decision") == "adopt"
                    ],
                    "needs_data": [
                        item.get("capability_id")
                        for item in decisions
                        if item.get("decision") == "needs_data"
                    ],
                    "policy": base_capability_decisions.get("policy"),
                }
            nb_dir = runtime_root / "shared_notebook" / "entries" / trade_date
            nb_dir.mkdir(parents=True, exist_ok=True)
            nb_path = nb_dir / f"{self.agent_id}.json"
            nb_path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _maybe_write_branch_proposal(
        self,
        *,
        trade_date: str,
        grouped: dict[tuple[str, str], list[float]],
        runtime_root: Path,
        store: "AgentRuntimeStore",
    ) -> None:
        try:
            from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY
            spec = next((s for s in AGENT_REGISTRY if s.agent_id == self.agent_id), None)
            if spec is None or not spec.can_branch or spec.generation != 0:
                return
            active_branches = [
                exp for exp in store.load_active_experiments(self.agent_id)
                if not exp.get("retired")
            ]
            if len(active_branches) >= 3:
                return
            worst_condition: str = ""
            worst_avg: float = 0.0
            for (posture, market), values in grouped.items():
                if not values:
                    continue
                avg = round(sum(values) / len(values), 4)
                if not worst_condition or avg < worst_avg:
                    worst_condition = f"{posture}|{market}"
                    worst_avg = avg
            if worst_avg >= -2.0:
                return
            slug = worst_condition.replace("|", "-").replace("=", "")[:32]
            branch_id = f"{self.agent_id}_branch_{trade_date.replace('-', '')}_{slug}"
            proposal = {
                "parent_agent_id": self.agent_id,
                "proposed_branch_id": branch_id,
                "display_name": f"{self.agent_name}-branch-{slug}",
                "rationale": f"在 {worst_condition} 条件下平均收益 {worst_avg:+.2f}%，低于 -2% 阈值",
                "weak_condition": worst_condition,
                "config_overrides": {},
                "trial_days_required": 20,
                "retire_if_win_rate_below": 0.38,
                "status": "pending",
                "requires_approval": False,
                "created_at": _now_iso(),
            }
            proposals_dir = runtime_root / "branch_proposals" / self.agent_id
            proposals_dir.mkdir(parents=True, exist_ok=True)
            proposal_path = proposals_dir / f"{trade_date}-{slug}.json"
            proposal_path.write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _request_data(
        self,
        *,
        data_type: str,
        params: dict[str, Any],
        notes: str,
        priority: str = "medium",
        runtime_root: str | Path | None = None,
    ) -> None:
        try:
            create_data_request(
                runtime_root=Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT.parent,
                requested_by=self.agent_id,
                data_type=data_type,
                params=params,
                notes=notes,
                priority=priority,
            )
        except Exception:
            pass

    def _post_reflection_nudge(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        reflection_result: AgentPhaseResult,
    ) -> None:
        try:
            skill_store = self._skill_store(store.root.parent)
            skill_store.increment_session_counter(self.agent_id)
            sessions_since = skill_store.get_sessions_since_nudge(self.agent_id)
            if sessions_since >= NUDGE_EVERY_N_SESSIONS:
                self._run_periodic_nudge(
                    trade_date=trade_date,
                    store=store,
                    skill_store=skill_store,
                )
                skill_store.reset_session_counter(self.agent_id)
        except Exception as exc:
            with suppress(Exception):
                reflection_result.private_notes.append(f"nudge_silent_error: {exc}")

    def _run_periodic_nudge(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        skill_store: AgentSkillStore,
    ) -> None:
        recent_results = self._load_recent_reflections(
            trade_date=trade_date,
            store=store,
            window_days=NUDGE_WINDOW_DAYS,
        )
        grouped: dict[tuple[str, str], list[float]] = {}
        macro_empty_streak = 0
        etf_stale_streak = 0
        for result in recent_results:
            metadata = dict(result.metadata or {})
            posture = str(metadata.get("intel_posture") or "balanced")
            market_condition = _market_condition_label(
                metadata.get("macro_snapshot_raw") or {}
            )
            metric = _safe_float(result.metrics.get("average_session_return_pct"))
            grouped.setdefault((posture, market_condition), []).append(metric)

            macro_raw = metadata.get("macro_snapshot_raw") or {}
            if not macro_raw or macro_raw.get("error"):
                macro_empty_streak += 1
            else:
                macro_empty_streak = 0

            etf_raw = metadata.get("etf_snapshot_raw") or {}
            if (
                not etf_raw
                or etf_raw.get("error")
                or str(etf_raw.get("stat_date") or "") != str(result.trade_date)
            ):
                etf_stale_streak += 1
            else:
                etf_stale_streak = 0

        patterns = self._upsert_patterns_from_grouped(skill_store, grouped)
        if macro_empty_streak >= 3:
            self._request_data(
                data_type="macro_snapshot",
                params={"trade_date": trade_date},
                notes="最近 3 次 reflection 缺少可用 macro_snapshot_raw。",
                priority="high",
                runtime_root=store.root.parent,
            )
        if etf_stale_streak >= 3:
            self._request_data(
                data_type="etf_snapshot_freshness",
                params={"trade_date": trade_date},
                notes="最近 3 次 reflection 的 etf_snapshot_raw 日期与 trade_date 不匹配。",
                priority="medium",
                runtime_root=store.root.parent,
            )

        skill_store.append_nudge_log(
            self.agent_id,
            {
                "agent_id": self.agent_id,
                "trade_date": trade_date,
                "generated_at": _now_iso(),
                "window_days": NUDGE_WINDOW_DAYS,
                "pattern_count": len(patterns),
                "grouped_conditions": {
                    f"{posture}|{market}": {
                        "sample_count": len(values),
                        "avg_outcome_pct": round(sum(values) / len(values), 4),
                    }
                    for (posture, market), values in grouped.items()
                    if values
                },
                "macro_empty_streak": macro_empty_streak,
                "etf_stale_streak": etf_stale_streak,
            },
        )
        self._write_shared_notebook_entry(
            trade_date=trade_date,
            grouped=grouped,
            runtime_root=store.root.parent,
            base_capability_decisions=skill_store.load_base_capability_decisions(
                self.agent_id
            ),
        )
        self._maybe_write_branch_proposal(
            trade_date=trade_date,
            grouped=grouped,
            runtime_root=store.root.parent,
            store=store,
        )

    def _load_recent_reflections(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        window_days: int,
    ) -> list[AgentPhaseResult]:
        end_date = date.fromisoformat(trade_date)
        results: list[AgentPhaseResult] = []
        for offset in range(window_days):
            current = (end_date - timedelta(days=offset)).isoformat()
            result = store.load_agent_result(self.agent_id, current, REFLECTION_PHASE)
            if result is None or result.status != "ok":
                continue
            results.append(result)
        return results

    def _upsert_patterns_from_grouped(
        self,
        skill_store: AgentSkillStore,
        grouped: Mapping[tuple[str, str], list[float]],
    ) -> list[AgentPattern]:
        existing = skill_store.load_patterns(self.agent_id)
        by_condition = {item.condition: item for item in existing}
        for (posture, market_condition), values in grouped.items():
            if len(values) < 3:
                continue
            average = round(sum(values) / len(values), 4)
            if average > 1.5:
                outcome = "profit"
                status = "confirmed"
            elif average < -1.5:
                outcome = "loss"
                status = "rejected"
            else:
                continue
            condition = f"intel_posture={posture};market_condition={market_condition}"
            confidence = max(0.35, min(0.95, round(min(len(values), 6) / 6.0, 2)))
            pattern = by_condition.get(condition)
            if pattern is None:
                pattern = AgentPattern(
                    pattern_id=str(uuid.uuid4()),
                    agent_id=self.agent_id,
                    created_at=_now_iso(),
                    signal_type="posture_market_combo",
                    condition=condition,
                    outcome=outcome,
                    outcome_pct=average,
                    sample_count=len(values),
                    confidence=confidence,
                    status=status,
                    notes="Periodic Nudge 自动统计生成",
                )
                existing.append(pattern)
            else:
                pattern.outcome = outcome
                pattern.outcome_pct = average
                pattern.sample_count = len(values)
                pattern.confidence = confidence
                pattern.status = status
                pattern.notes = "Periodic Nudge 自动刷新"
        skill_store.save_patterns(self.agent_id, existing)
        return existing

    def _normalize_single_stock_input(
        self,
        stock: str | Mapping[str, Any],
    ) -> dict[str, str]:
        if isinstance(stock, Mapping):
            raw_query = str(
                stock.get("query")
                or stock.get("code")
                or stock.get("symbol")
                or stock.get("stock")
                or ""
            ).strip()
            name_hint = str(
                stock.get("name")
                or stock.get("stock_name")
                or ""
            ).strip()
        else:
            raw_query = str(stock or "").strip()
            name_hint = ""
        if not raw_query:
            raise ValueError("缺少股票代码，请提供 6 位代码或标准证券代码。")
        try:
            code, _exchange, symbol = normalize_a_share_symbol(raw_query)
        except Exception as exc:
            raise ValueError(
                f"无法识别股票: {raw_query}。请提供 6 位代码或标准证券代码。"
            ) from exc
        return {
            "query": raw_query,
            "code": code,
            "symbol": symbol,
            "name": name_hint,
        }

    def _load_single_stock_context(self, code: str) -> dict[str, Any]:
        getter = getattr(self, "stock_context_getter", None)
        if getter is None:
            return {}
        attempts = (
            {
                "refresh_ui": False,
                "include_probe_result": False,
                "include_realtime_quote": False,
                "include_intraday_quote": False,
            },
            {
                "refresh_ui": False,
                "include_probe_result": False,
            },
            {
                "refresh_ui": False,
            },
            {},
        )
        for kwargs in attempts:
            try:
                payload = getter(code, **kwargs)
            except TypeError:
                continue
            if isinstance(payload, Mapping):
                return dict(payload)
            return {}
        payload = getter(code)
        if isinstance(payload, Mapping):
            return dict(payload)
        return {}

    def _load_single_stock_snapshot(
        self,
        stock: str | Mapping[str, Any],
    ) -> SingleStockSnapshot:
        target = self._normalize_single_stock_input(stock)
        context = self._load_single_stock_context(target["code"])
        context_summary = _extract_context_signal_summary(context)
        quote_provider = getattr(self, "quote_provider", None)
        quote: dict[str, Any] = {}
        if quote_provider is not None:
            try:
                quote = quote_provider.get_quotes([target["symbol"]]).get(target["symbol"], {})
            except Exception as exc:
                quote = {"error": str(exc), "price": None, "percent_change": 0.0}
        stock_block = dict(context.get("stock") or {}) if isinstance(context, Mapping) else {}
        stock_name = (
            target["name"]
            or str(stock_block.get("name") or "").strip()
            or str(quote.get("name") or "").strip()
            or target["symbol"]
        )
        return SingleStockSnapshot(
            query=target["query"],
            code=target["code"],
            symbol=target["symbol"],
            name=stock_name,
            context=context,
            context_summary=context_summary,
            quote=dict(quote),
            price=_safe_float(quote.get("price"), default=None),
            percent_change=_safe_float(quote.get("percent_change")),
        )

    def _common_single_stock_risk_warning(
        self,
        snapshot: SingleStockSnapshot,
        *,
        extra: Sequence[str] | None = None,
    ) -> str:
        parts: list[str] = []
        risk_tags = [str(item) for item in snapshot.context_summary.get("risk_tags", []) or []]
        if risk_tags:
            parts.append(f"风险标签 {', '.join(risk_tags[:2])}")
        pct = _safe_float(snapshot.percent_change)
        if pct <= -5.0:
            parts.append(f"当日跌幅已到 {_percent_text(pct)}")
        elif pct >= 7.0:
            parts.append(f"当日涨幅 {_percent_text(pct)}，追高风险上升")
        for item in extra or []:
            text = str(item or "").strip()
            if text:
                parts.append(text)
        if not parts:
            parts.append("暂无显性风险标签，但仍需结合盘中量价继续确认")
        return "；".join(_dedup_strings(parts))

    def _build_single_stock_analysis(
        self,
        *,
        snapshot: SingleStockSnapshot,
        trade_date: str,
        stance: str,
        conclusion: str,
        brief_reason: str,
        risk_warning: str,
        confidence: float,
        score: float,
        metadata: Mapping[str, Any] | None = None,
        status: str = "ok",
    ) -> AgentSingleStockAnalysis:
        return AgentSingleStockAnalysis(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            trade_date=trade_date,
            generated_at=_now_iso(),
            stock_code=snapshot.code,
            stock_symbol=snapshot.symbol,
            stock_name=snapshot.name,
            status=status,
            stance=stance,
            conclusion=conclusion,
            brief_reason=brief_reason,
            risk_warning=risk_warning,
            confidence=_clamp(confidence, 0.0, 0.99),
            score=score,
            metadata=dict(metadata or {}),
        )

    def _single_stock_error_analysis(
        self,
        *,
        snapshot: SingleStockSnapshot,
        trade_date: str,
        error: Exception,
    ) -> AgentSingleStockAnalysis:
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance="error",
            conclusion="本主策本次未能完成单股分析。",
            brief_reason=str(error),
            risk_warning="请检查输入代码、行情源和本地主策依赖是否可用。",
            confidence=0.0,
            score=0.0,
            metadata={"error": str(error)},
            status="error",
        )

    @abstractmethod
    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        raise NotImplementedError

    @abstractmethod
    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        raise NotImplementedError

    @abstractmethod
    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        raise NotImplementedError

    @abstractmethod
    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        raise NotImplementedError

    @abstractmethod
    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        raise NotImplementedError

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del stock, trade_date, store, as_of
        raise NotImplementedError("该 agent 尚未实现单股分析能力。")

    def _intraday_paper_engine(self) -> Any:
        from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine

        return PaperTradingEngine()

    def _intraday_reference_candidates(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
    ) -> tuple[str, list[AgentCandidate]]:
        for phase in (
            CLOSE_REVIEW_PHASE,
            CLOSE_REVIEW_PREP_PHASE,
            REVIEW_PHASE,
            SELECTION_PHASE,
        ):
            result = store.load_agent_result(self.agent_id, trade_date, phase)
            if result and result.candidates:
                return phase, list(result.candidates)
        return "", []

    def _intraday_confirmation_context(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
    ) -> dict[str, Any]:
        try:
            from wyckoff_quant.interfaces.ai_intraday_confirmation import (
                load_cached_intraday_confirmation,
            )

            return dict(
                load_cached_intraday_confirmation(
                    runtime_root=store.root.parent,
                    trade_date=trade_date,
                )
                or {}
            )
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _intraday_candidate_quote(
        self,
        symbol: str,
        *,
        quota: Any | None,
    ) -> tuple[dict[str, Any], str | None]:
        if quota is not None and not quota.can_fetch(symbol):
            return {}, "quota_exhausted"
        quote_provider = getattr(self, "quote_provider", None) or build_default_quote_provider()
        try:
            normalized = normalize_a_share_symbol(symbol)[2]
            quote = dict(quote_provider.get_quotes([normalized]).get(normalized) or {})
            if quota is not None:
                quota.consume(symbol)
            return quote, None
        except Exception as exc:
            return {}, str(exc)

    def _intraday_position_candidate(
        self,
        *,
        position: Mapping[str, Any],
        reference: AgentCandidate | None,
        confirmation: Mapping[str, Any],
        rank: int,
    ) -> AgentCandidate | None:
        symbol = str(position.get("symbol") or (reference.symbol if reference else "")).strip()
        if not symbol:
            return None
        code, _exchange, normalized = normalize_a_share_symbol(symbol)
        name = (
            str(position.get("name") or "").strip()
            or (reference.name if reference else "")
            or normalized
        )
        unrealized = _safe_float(position.get("unrealized_return_pct"))
        sellable = int(position.get("sellable_quantity") or position.get("quantity") or 0)
        decision = str(confirmation.get("decision") or "").strip()
        hard_failure = bool(confirmation.get("hard_failure"))
        risk_flags = [str(item) for item in confirmation.get("risk_flags") or []]

        sell_percentage: float | None = None
        trigger = ""
        if unrealized <= -4.5:
            sell_percentage = 100.0
            trigger = f"持仓浮亏 {unrealized:.2f}% 触发盘中硬止损"
        elif hard_failure or decision == "cancel_attack":
            sell_percentage = 50.0
            trigger = "第四层盘中确认取消进攻，自治减半风险敞口"
        elif decision == "downgrade_to_light" and unrealized <= -1.5:
            sell_percentage = 50.0
            trigger = f"第四层降级且持仓转弱 {unrealized:.2f}%，自治减半"
        elif unrealized <= -3.0:
            sell_percentage = 50.0
            trigger = f"持仓浮亏 {unrealized:.2f}% 触发盘中减仓"

        if sell_percentage is None or sellable <= 0:
            return None
        return AgentCandidate(
            rank=rank,
            symbol=normalized,
            code=code,
            name=name,
            score=max(0.0, 50.0 + min(unrealized, 0.0)),
            confidence=0.72 if sell_percentage >= 100 else 0.64,
            entry_plan="cancel",
            suggested_position_pct=0.0,
            risk_level="high" if sell_percentage >= 100 else "medium",
            public_summary=trigger,
            private_thesis=(
                f"{self.agent_id} 盘中自治: {trigger}；"
                f"sellable={sellable}，第四层={decision or 'unavailable'}。"
            ),
            metadata={
                "intraday_autonomy": True,
                "risk_trigger": trigger,
                "sell_percentage": sell_percentage,
                "position": {
                    "quantity": position.get("quantity"),
                    "sellable_quantity": sellable,
                    "avg_cost": position.get("avg_cost"),
                    "latest_price": position.get("latest_price"),
                    "unrealized_return_pct": position.get("unrealized_return_pct"),
                    "quote_time": position.get("quote_time"),
                    "quote_status": position.get("quote_status"),
                },
                "intraday_confirmation": {
                    "decision": decision or None,
                    "hard_failure": hard_failure,
                    "risk_flags": risk_flags,
                },
            },
        )

    def _intraday_observation_candidate(
        self,
        *,
        candidate: AgentCandidate,
        quote: Mapping[str, Any],
        quote_error: str | None,
        source_phase: str,
        rank: int,
    ) -> AgentCandidate:
        pct = _safe_float(quote.get("percent_change")) if quote else 0.0
        if quote_error:
            summary = f"盘中自治观察：{candidate.symbol} 行情刷新失败，保留原计划。"
            risk_level = "medium"
        elif pct <= -4.0:
            summary = f"盘中自治观察：{candidate.symbol} 当日跌幅 {_percent_text(pct)}，禁止追买。"
            risk_level = "high"
        elif pct >= 7.0:
            summary = f"盘中自治观察：{candidate.symbol} 当日涨幅 {_percent_text(pct)}，追高降权。"
            risk_level = "medium"
        else:
            summary = f"盘中自治观察：{candidate.symbol} 暂未触发自主动作。"
            risk_level = "low"
        return AgentCandidate(
            rank=rank,
            symbol=candidate.symbol,
            code=candidate.code,
            name=candidate.name,
            score=candidate.score,
            confidence=max(0.0, min(candidate.confidence, 0.65)),
            entry_plan="no_action",
            suggested_position_pct=0.0,
            risk_level=risk_level,
            public_summary=summary,
            private_thesis=(
                f"来自 {source_phase or 'unknown'} 的候选盘中观察；"
                f"原 entry_plan={candidate.entry_plan}；错误={quote_error or 'none'}。"
            ),
            metadata={
                "intraday_autonomy": True,
                "source_phase": source_phase,
                "source_entry_plan": candidate.entry_plan,
                "quote": dict(quote or {}),
                "quote_error": quote_error,
            },
        )

    def run_intraday_check(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        quota: Any | None = None,
    ) -> AgentPhaseResult:
        """盘中自治巡检。

        默认实现只做保守动作：读取现有持仓、最近阶段候选和第四层盘中
        确认结果；触发风险时输出 cancel/减仓候选，其余只观察，不新增买入。
        """
        try:
            engine = self._intraday_paper_engine()
            status_resp = engine.handle_command({
                "action": "status",
                "strategy_id": self.agent_id,
            })
            strategy = dict(status_resp.get("strategy") or {})
        except Exception as exc:
            return AgentPhaseResult(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                phase=INTRADAY_CHECK_PHASE,
                trade_date=trade_date,
                generated_at=_now_iso(),
                status="skipped",
                public_summary=f"盘中自治跳过：模拟盘账户不可用（{exc}）。",
                candidates=[],
                metadata={
                    "note": "模拟盘账户不可用，无法做持仓自治。",
                    "error": str(exc),
                    "quota_status": quota.status() if quota is not None else None,
                },
            )

        positions = list(strategy.get("positions") or [])
        source_phase, reference_candidates = self._intraday_reference_candidates(
            trade_date=trade_date,
            store=store,
        )
        candidate_by_symbol = {
            normalize_a_share_symbol(candidate.symbol)[2]: candidate
            for candidate in reference_candidates
            if candidate.symbol
        }
        watched_symbols = _dedup_strings(
            [
                *(str(item.get("symbol") or "") for item in positions),
                *(candidate.symbol for candidate in reference_candidates[:5]),
            ]
        )
        if quota is not None:
            quota.declare_watched(watched_symbols)

        confirmation = self._intraday_confirmation_context(
            trade_date=trade_date,
            store=store,
        )
        candidates: list[AgentCandidate] = []
        for position in positions:
            symbol = normalize_a_share_symbol(str(position.get("symbol") or ""))[2]
            risk_candidate = self._intraday_position_candidate(
                position=position,
                reference=candidate_by_symbol.get(symbol),
                confirmation=confirmation,
                rank=len(candidates) + 1,
            )
            if risk_candidate is not None:
                candidates.append(risk_candidate)

        held_symbols = {
            normalize_a_share_symbol(str(item.get("symbol") or ""))[2]
            for item in positions
            if item.get("symbol")
        }
        for reference in reference_candidates[:5]:
            symbol = normalize_a_share_symbol(reference.symbol)[2]
            if symbol in held_symbols:
                continue
            quote, quote_error = self._intraday_candidate_quote(
                symbol,
                quota=quota,
            )
            observation = self._intraday_observation_candidate(
                candidate=reference,
                quote=quote,
                quote_error=quote_error,
                source_phase=source_phase,
                rank=len(candidates) + 1,
            )
            candidates.append(observation)
            if len(candidates) >= 8:
                break

        actionable_count = sum(1 for item in candidates if item.entry_plan == "cancel")
        status = "ok"
        public_summary = (
            f"盘中自治完成，监控 {len(watched_symbols)} 只，"
            f"触发 {actionable_count} 个减仓/取消动作。"
            if actionable_count
            else f"盘中自治完成，监控 {len(watched_symbols)} 只，未触发自主交易动作。"
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=INTRADAY_CHECK_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status=status,
            public_summary=public_summary,
            candidates=candidates,
            metadata={
                "intraday_autonomy": True,
                "source_phase": source_phase or None,
                "watched_symbols": watched_symbols,
                "position_count": len(positions),
                "actionable_count": actionable_count,
                "intraday_confirmation": {
                    "decision": confirmation.get("decision"),
                    "hard_failure": confirmation.get("hard_failure"),
                    "checkpoint": confirmation.get("checkpoint"),
                    "risk_flags": confirmation.get("risk_flags") or [],
                    "status": confirmation.get("status"),
                    "error": confirmation.get("error"),
                },
                "quota_status": quota.status() if quota is not None else None,
            },
        )


class NirvanaMasterStrategyAgent(BaseMainSelectionAgent):
    AGENT_ID = "nirvana"
    AGENT_NAME = "涅槃主策"
    MECHANISM = "nirvana_master_strategy_auto_v1"

    def __init__(
        self,
        *,
        agent_id: str = AGENT_ID,
        agent_name: str = AGENT_NAME,
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        **_: Any,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism=self.MECHANISM,
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )

    def _bridge_only_result(self, *, trade_date: str, phase: str) -> AgentPhaseResult:
        result = self._skip_result(
            trade_date=trade_date,
            phase=phase,
            summary="涅槃主策由七层 master_strategy_auto 独立执行，本阶段不走旧主选股链路。",
        )
        result.metadata["bridge_only"] = True
        result.metadata["execution_entrypoint"] = "run_master_strategy_auto"
        return result

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        del phase, intel_context
        return {
            "summary": "涅槃主策的情报评估由七层 master_strategy_auto 链路完成。",
            "decisions": [],
        }

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del store, as_of
        return self._bridge_only_result(trade_date=trade_date, phase=SELECTION_PHASE)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del selection_result, store, as_of
        return self._bridge_only_result(trade_date=trade_date, phase=REVIEW_PHASE)

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del selection_result, review_result, store, as_of
        return self._bridge_only_result(trade_date=trade_date, phase=CLOSE_REVIEW_PREP_PHASE)

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del selection_result, review_result, prep_result, store, as_of
        return self._bridge_only_result(trade_date=trade_date, phase=CLOSE_REVIEW_PHASE)

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del selection_result, review_result, close_review_result, store, as_of
        return self._bridge_only_result(trade_date=trade_date, phase=REFLECTION_PHASE)

    def run_intraday_check(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        quota: Any | None = None,
    ) -> AgentPhaseResult:
        del store, quota
        return self._bridge_only_result(trade_date=trade_date, phase=INTRADAY_CHECK_PHASE)


class FormalRecommendationAgent(BaseMainSelectionAgent):
    def __init__(
        self,
        *,
        agent_id: str = "wyckoff",
        agent_name: str = "wyckoff",
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        recommendation_runner: Callable[..., dict[str, Any]] = generate_stock_recommendations,
        quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        top_n: int = 8,
        backup_count: int = 2,
        include_local_context: bool = True,
        refresh_ui: bool = False,
        open_local_score_threshold: float = 2.0,
        open_buy_min_local_score: float | None = None,
        open_buy_required_extra_hits: int = 1,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism="wyckoff",
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.recommendation_runner = recommendation_runner
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.stock_context_getter = stock_context_getter
        self.top_n = top_n
        self.backup_count = backup_count
        self.include_local_context = include_local_context
        self.refresh_ui = refresh_ui
        self.open_local_score_threshold = (
            open_buy_min_local_score
            if open_buy_min_local_score is not None
            else open_local_score_threshold
        )
        self.open_buy_required_extra_hits = int(open_buy_required_extra_hits)

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.55 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.2
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.7,
            etf_weight=etf_weight,
            board_weight=0.3,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "posture"
            if source == "sse_etf_tracker":
                decision = "accepted" if phase in (SELECTION_PHASE, REFLECTION_PHASE) else "discounted"
                effect = "position_size"
            elif source == "treasury_yield":
                decision = "accepted" if abs(bias) >= 1.0 else "observe_only"
                effect = "risk"
            elif source == "pizza_index":
                decision = "discounted" if abs(bias) >= 0.5 else "observe_only"
                effect = "posture"
            elif source == "polymarket":
                decision = "discounted"
                effect = "candidate_bias"
            elif source.startswith("board:"):
                decision = "accepted" if abs(bias) >= 1.0 else "observe_only"
                effect = "posture"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"资讯姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_threshold = self.open_local_score_threshold
        if profile["posture"] == "aggressive":
            dynamic_threshold = max(0.5, dynamic_threshold - 0.5)
        elif profile["posture"] == "defensive":
            dynamic_threshold += 0.8

        result = self.recommendation_runner(
            top_n=self.top_n,
            backup_count=self.backup_count,
            include_local_context=self.include_local_context,
            refresh_ui=self.refresh_ui,
        )
        candidates: list[AgentCandidate] = []
        for item in result.get("candidates", []) or []:
            rank = int(item.get("rank") or len(candidates) + 1)
            ranking_score = _safe_float(item.get("ranking_score"))
            local_score = _safe_float(item.get("local_context_score"))
            extra_hits = int(item.get("extra_hit_count") or 0)
            confidence = _clamp(
                0.42 + ranking_score / 200.0 + max(int(item.get("base_hit_count") or 0) - 2, 0) * 0.05,
                0.2,
                0.96,
            )
            entry_plan = "review_at_1000"
            position_pct = 0.12
            if (
                rank == 1
                and local_score >= dynamic_threshold
                and extra_hits >= self.open_buy_required_extra_hits
            ):
                entry_plan = "buy_at_open"
                position_pct = round(0.25 * profile["position_multiplier"], 4)
            elif rank > self.backup_count + 1:
                entry_plan = "watchlist"
                position_pct = 0.0
            risk_level = "medium"
            if local_score >= 5.0:
                risk_level = "low"
            elif local_score < 0:
                risk_level = "high"
            if profile["posture"] == "defensive" and risk_level == "medium":
                risk_level = "high"
            candidates.append(
                AgentCandidate(
                    rank=rank,
                    symbol=str(item.get("symbol") or item.get("code") or ""),
                    code=str(item.get("code") or item.get("symbol") or ""),
                    name=str(item.get("symbol") or item.get("code") or ""),
                    score=ranking_score,
                    confidence=confidence,
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level=risk_level,
                    public_summary=(
                        f"主筛{int(item.get('base_hit_count') or 0)}项，"
                        f"强化{extra_hits}项，本地分{local_score:.1f}"
                    ),
                    private_thesis=str(item.get("selection_logic") or ""),
                    review_required=entry_plan == "review_at_1000",
                    metadata={
                        "role": item.get("role"),
                        "local_context_score": local_score,
                        "intel_posture": profile["posture"],
                    },
                )
            )

        _sel_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 输出 {len(candidates)} 只候选，"
                f"开盘可执行 {sum(1 for item in candidates if item.entry_plan == 'buy_at_open')} 只。"
            ),
            candidates=candidates,
            private_notes=[
                "私有理由只保留在本 Agent 结果中。",
                f"推荐流程版本: {result.get('interface_version')}",
                str(intel_eval["summary"]),
            ],
            metrics={
                "candidate_count": len(candidates),
                "open_ready_count": sum(1 for item in candidates if item.entry_plan == "buy_at_open"),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"selection_threshold": round(dynamic_threshold, 2)},
            ),
        )
        return self._enrich_result_with_behavior(_sel_result, store)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        if selection_result is None or not selection_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="缺少 03:00 选股结果，无法执行 10:00 复看。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REVIEW_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reviewed: list[AgentCandidate] = []
        for original in selection_result.candidates[: max(self.backup_count + 1, 3)]:
            live = self._load_live_snapshot(original)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)

            entry_plan = "keep_waiting"
            position_pct = 0.0
            if pct <= -3.0 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif -1.5 <= pct <= (3.8 if profile["posture"] == "aggressive" else 3.2) and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_now"
                position_pct = round(original.suggested_position_pct * profile["position_multiplier"], 4)
            elif pct > 5.5:
                entry_plan = "watchlist"

            reviewed.append(
                AgentCandidate(
                    rank=original.rank,
                    symbol=original.symbol,
                    code=original.code,
                    name=original.name,
                    score=round(original.score + bullish * 1.5 - risk * 2.0, 2),
                    confidence=_clamp(original.confidence + bullish * 0.03 - risk * 0.05, 0.1, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if risk > bullish else original.risk_level,
                    public_summary=(
                        f"现价{_price_text(live.get('price'))}，涨跌{_percent_text(pct)}，"
                        f"偏多标签{bullish}，风险标签{risk}"
                    ),
                    private_thesis=(
                        f"{original.private_thesis}；10点复看：涨跌 {pct:+.2f}% ，"
                        f"偏多标签 {bullish} 个，风险标签 {risk} 个。"
                    ),
                    metadata={
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                    },
                )
            )

        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"10:00 复看完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只。"
            ),
            candidates=reviewed,
            private_notes=[
                "10 点复看只看本 Agent 自己的 03:00 候选。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "reviewed_count": len(reviewed),
                "buy_now_count": sum(1 for item in reviewed if item.entry_plan == "buy_now"),
            },
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            review_result.candidates
            if review_result and review_result.candidates
            else (selection_result.candidates if selection_result else [])
        )
        surviving = [
            item for item in base_candidates
            if item.entry_plan not in {"cancel", "watchlist"}
        ]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="没有可供 14:00 预取的存活候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PREP_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PREP_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        prepared: list[AgentCandidate] = []
        for item in surviving[: max(self.backup_count + 1, 3)]:
            live = self._load_live_snapshot(item)
            prepared.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=item.score,
                    confidence=item.confidence,
                    entry_plan="prepared",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=(
                        f"14:00 预取 | 现价{_price_text(live.get('price'))} | "
                        f"涨跌{_percent_text(live.get('percent_change'))}"
                    ),
                    private_thesis=f"{item.private_thesis}；14点预取资讯完成。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                        "raw_live_snapshot": live,
                    },
                )
            )
        strategy_impact_note = (
            f"{trade_date} 14:00 | {self.agent_name} | 姿态 {profile['posture']} | "
            f"偏置 {profile['bias_points']:+.1f}"
        )
        self._write_board_note(
            store=store,
            key="macro_snapshot",
            content="\n".join(
                [
                    f"{item.get('source')}: {item.get('summary')}"
                    for item in intel_context.get("observations", []) or []
                ]
            ) or "暂无可用宏观快照。",
        )
        self._write_board_note(
            store=store,
            key="strategy_impact",
            content=strategy_impact_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 预取完成，已整理 {len(prepared)} 只候选，当前姿态 {profile['posture']}。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"]), strategy_impact_note],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"strategy_impact_note": strategy_impact_note},
            ),
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="没有可供 14:45 再决策的候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PHASE,
            store=store,
            refresh_macro=prep_result is None,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        decided: list[AgentCandidate] = []
        for item in base_candidates[: max(self.backup_count + 1, 3)]:
            live = self._load_live_snapshot(item)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            entry_plan = "no_action"
            position_pct = 0.0
            if pct <= -3.0 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif -1.6 <= pct <= (4.0 if profile["posture"] != "defensive" else 2.8) and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_before_close"
                position_pct = round(max(item.suggested_position_pct, 0.08) * profile["position_multiplier"], 4)

            scale_in_allowed = (
                entry_plan == "buy_before_close"
                and item.rank == 1
                and pct <= 2.8
                and bullish > risk
                and profile["posture"] != "defensive"
            )
            decided.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=round(item.score + bullish - risk + profile["bias_points"], 2),
                    confidence=_clamp(item.confidence + bullish * 0.03 - risk * 0.05, 0.1, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if risk > bullish else item.risk_level,
                    public_summary=(
                        f"14:45 现价{_price_text(live.get('price'))}，涨跌{_percent_text(pct)}，"
                        f"姿态{profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；14:45 收盘前判断 {entry_plan}。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                        "scale_in_allowed": scale_in_allowed,
                        "scale_in_position_pct": 0.10 if scale_in_allowed else None,
                    },
                )
            )

        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"14:45 再决策完成，可收盘前执行 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只。"
            ),
            candidates=decided,
            private_notes=[str(intel_eval["summary"])],
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(
                    1 for item in decided if item.entry_plan == "buy_before_close"
                ),
            },
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            close_review_result.candidates
            if close_review_result and close_review_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REFLECTION_PHASE,
                summary="没有可复盘的候选记录。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REFLECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REFLECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reflected: list[AgentCandidate] = []
        returns: list[float] = []
        for item in base_candidates[: max(self.backup_count + 1, 3)]:
            live = self._load_live_snapshot(item)
            pct = _safe_float(live.get("percent_change"))
            returns.append(pct)
            reflected.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=pct,
                    confidence=item.confidence,
                    entry_plan="reflected",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=f"收盘参考涨跌{_percent_text(pct)}，前一阶段动作 {item.entry_plan}",
                    private_thesis=f"{item.private_thesis}；收盘参考涨跌 {pct:+.2f}%。",
                    metadata={"quote": live.get("quote"), "intel_posture": profile["posture"]},
                )
            )

        average_return = sum(returns) / len(returns) if returns else 0.0
        evolution = self._build_wyckoff_evolution(trade_date)
        reflection_note = (
            f"{trade_date} | 复盘姿态 {profile['posture']} | "
            f"采信 {', '.join(intel_context.get('intel_used') or []) or '无'} | "
            f"样本 {len(reflected)} 只"
        )
        self._write_board_note(
            store=store,
            key="reflection_memo",
            content=reflection_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"20:00 复盘完成，样本 {len(reflected)} 只，平均当日涨跌 {_percent_text(average_return)}。"
            ),
            candidates=reflected,
            private_notes=list(evolution.get("private_notes", [])) + [str(intel_eval["summary"]), reflection_note],
            metrics={"average_session_return_pct": round(average_return, 4)},
            evolution=evolution,
            metadata=self._build_intel_metadata(
                phase=REFLECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"reflection_note": reflection_note},
            ),
        )

    def _build_wyckoff_evolution(self, trade_date: str) -> dict[str, Any]:
        """根据近期胜率决定 shadow 的开盘阈值方向。"""
        win_rate = self._get_win_rate()
        if win_rate is not None and win_rate > 0.55:
            new_threshold = max(0.5, self.open_local_score_threshold - 1.0)
            desc = f"胜率{win_rate:.0%}偏高，测试更积极的开盘阈值（-1.0）"
        elif win_rate is not None and win_rate < 0.40:
            new_threshold = self.open_local_score_threshold + 2.5
            desc = f"胜率{win_rate:.0%}偏低，测试更严格的开盘阈值（+2.5）"
        else:
            new_threshold = self.open_local_score_threshold + 1.5
            desc = (
                f"胜率{win_rate:.0%}居中，保持默认保守变体"
                if win_rate is not None
                else "数据不足，使用默认保守变体"
            )
        return {
            "decision": "spawn_shadow",
            "public_summary": desc,
            "private_notes": [
                f"近30天胜率: {win_rate:.0%}" if win_rate is not None else "暂无胜率数据",
                "主版本继续保留，shadow 分支验证调整后的开盘阈值。",
            ],
            "shadow_agents": [
                {
                    "shadow_agent_id": "wyckoff_shadow_strict_open",
                    "base_agent_id": self.agent_id,
                    "summary": desc,
                    "trial_days_required": 14,
                    "retire_if_win_rate_below": 0.35,
                    "config_overrides": {
                        "open_local_score_threshold": round(new_threshold, 2),
                        "open_buy_required_extra_hits": self.open_buy_required_extra_hits,
                    },
                }
            ],
        }

    def _load_live_snapshot(self, candidate: AgentCandidate) -> dict[str, Any]:
        quote = {}
        context_summary = {}
        bullish = 0
        risk = 0
        try:
            quote = self.quote_provider.get_quotes([candidate.symbol]).get(candidate.symbol, {})
        except Exception as exc:
            quote = {"error": str(exc), "price": None, "percent_change": 0.0}
        try:
            context_summary = _read_context_signal_summary(
                candidate.code,
                self.stock_context_getter,
            )
            bullish = int(context_summary.get("bullish_count") or 0)
            risk = int(context_summary.get("risk_count") or 0)
        except Exception as exc:
            context_summary = {"error": str(exc)}
        return {
            "price": quote.get("price"),
            "percent_change": quote.get("percent_change") or 0.0,
            "quote": quote,
            "bullish_count": bullish,
            "risk_count": risk,
            "context_summary": context_summary,
        }

    def _probe_single_stock_candidate_pool(
        self,
        snapshot: SingleStockSnapshot,
    ) -> tuple[dict[str, Any] | None, str | None]:
        try:
            result = self.recommendation_runner(
                top_n=max(self.top_n, 50),
                backup_count=max(self.backup_count, 3),
                include_local_context=self.include_local_context,
                refresh_ui=self.refresh_ui,
                local_context_limit=max(self.top_n, 50),
            )
        except Exception as exc:
            return None, f"wyckoff 候选池回放失败: {exc}"
        for item in result.get("candidates", []) or []:
            item_code = str(item.get("code") or "").strip()
            item_symbol = str(item.get("symbol") or "").strip().upper()
            if item_code == snapshot.code or item_symbol == snapshot.symbol:
                return dict(item), None
        return None, None

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del as_of
        snapshot = self._load_single_stock_snapshot(stock)
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_threshold = self.open_local_score_threshold
        if profile["posture"] == "aggressive":
            dynamic_threshold = max(0.5, dynamic_threshold - 0.5)
        elif profile["posture"] == "defensive":
            dynamic_threshold += 0.8

        candidate_payload, pool_note = self._probe_single_stock_candidate_pool(snapshot)
        context_score = _safe_float(snapshot.context_summary.get("score"))
        bullish_count = int(snapshot.context_summary.get("bullish_count") or 0)
        risk_count = int(snapshot.context_summary.get("risk_count") or 0)
        base_hit_count = int((candidate_payload or {}).get("base_hit_count") or 0)
        extra_hit_count = int((candidate_payload or {}).get("extra_hit_count") or 0)
        local_score = _safe_float(
            (candidate_payload or {}).get("local_context_score"),
            default=context_score,
        )
        ranking_score = _safe_float(
            (candidate_payload or {}).get("ranking_score"),
            default=round(
                46.0
                + local_score * 4.0
                + bullish_count * 3.0
                - risk_count * 5.0
                + _safe_float(profile.get("bias_points")) * 2.0,
                2,
            ),
        )
        in_pool = candidate_payload is not None
        stance = "cautious"
        conclusion = "当前结构证据不够集中，先维持谨慎。"
        if (
            in_pool
            and local_score >= dynamic_threshold
            and extra_hit_count >= self.open_buy_required_extra_hits
            and risk_count == 0
            and snapshot.percent_change > -3.5
        ):
            stance = "bullish"
            conclusion = "单票结构仍在 wyckoff 主策可跟踪区间，维持偏多看法。"
        elif local_score >= max(dynamic_threshold - 3.0, 2.0) and bullish_count >= risk_count and snapshot.percent_change > -5.0:
            stance = "watch"
            conclusion = "结构不差，但更像等确认的观察对象，不宜直接上强结论。"
        elif risk_count >= bullish_count + 1 or snapshot.percent_change <= -5.0:
            stance = "bearish"
            conclusion = "局部结构承压，暂不适合按 wyckoff 主策积极看待。"
        if stance == "bullish" and not in_pool:
            stance = "watch"
            conclusion = "本地结构不弱，但当前还没进入 wyckoff 候选池，更适合先观察。"

        reason_parts = []
        if in_pool:
            reason_parts.append(
                f"候选池命中主筛 {base_hit_count} 项、强化 {extra_hit_count} 项"
            )
        else:
            reason_parts.append("当前不在 wyckoff 候选池，改看单票本地结构信号")
        reason_parts.append(f"本地信号分 {local_score:.1f}")
        reason_parts.append(f"偏多标签 {bullish_count}，风险标签 {risk_count}")
        if snapshot.price is not None:
            reason_parts.append(
                f"现价 {_price_text(snapshot.price)}，涨跌 {_percent_text(snapshot.percent_change)}"
            )
        reason_parts.append(f"资讯姿态 {profile['posture']}")
        selection_logic = str((candidate_payload or {}).get("selection_logic") or "").strip()
        if selection_logic:
            reason_parts.append(selection_logic)

        risk_warning = self._common_single_stock_risk_warning(
            snapshot,
            extra=[
                "当前不在 wyckoff 候选池" if not in_pool else "",
                pool_note or "",
            ],
        )
        confidence = (
            0.32
            + max(local_score, 0.0) / 18.0
            + base_hit_count * 0.05
            + extra_hit_count * 0.03
            - risk_count * 0.06
            - (0.08 if not in_pool else 0.0)
        )
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason="；".join(_dedup_strings(reason_parts)),
            risk_warning=risk_warning,
            confidence=confidence,
            score=ranking_score,
            metadata={
                "in_candidate_pool": in_pool,
                "base_hit_count": base_hit_count,
                "extra_hit_count": extra_hit_count,
                "local_context_score": round(local_score, 2),
                "intel_posture": profile["posture"],
                "quote": snapshot.quote,
                "context_summary": snapshot.context_summary,
            },
        )


class SentimentSelectionAgent(BaseMainSelectionAgent):
    def __init__(
        self,
        *,
        agent_id: str = "chan",
        agent_name: str = "chan",
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        screener_provider: TonghuashunScreenerProvider | None = None,
        sentiment_screener: Any | None = None,
        quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        query_pool: Iterable[str] = DEFAULT_BASE_QUERIES,
        shape_ids: Iterable[int] = DEFAULT_SHAPE_IDS,
        limit_per_query: int = 40,
        min_hits: int = 2,
        prefilter_top_n: int = 10,
        open_total_threshold: float = 72.0,
        open_buy_min_total_score: float | None = None,
        seed_candidate_builder: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism="chan",
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.screener_provider = screener_provider or TonghuashunScreenerProvider()
        if sentiment_screener is None:
            from wyckoff_quant.core.news_sentiment_analyzer import ScreeningWithSentiment

            sentiment_screener = ScreeningWithSentiment()
        self.sentiment_screener = sentiment_screener
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.stock_context_getter = stock_context_getter
        self.query_pool = tuple(query_pool)
        self.shape_ids = tuple(int(item) for item in shape_ids)
        self.limit_per_query = limit_per_query
        self.min_hits = min_hits
        self.prefilter_top_n = prefilter_top_n
        self.open_total_threshold = (
            open_buy_min_total_score
            if open_buy_min_total_score is not None
            else open_total_threshold
        )
        self.seed_candidate_builder = seed_candidate_builder

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.35 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.15
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=1.0,
            etf_weight=etf_weight,
            board_weight=0.55,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "posture"
            if source in {"treasury_yield", "polymarket"}:
                decision = "accepted" if abs(bias) >= 0.5 else "observe_only"
                effect = "candidate_bias"
            elif source == "pizza_index":
                decision = "discounted"
                effect = "risk"
            elif source == "sse_etf_tracker":
                decision = "discounted" if phase in (REVIEW_PHASE, CLOSE_REVIEW_PHASE) else "accepted"
                effect = "position_size"
            elif source.startswith("board:"):
                decision = "accepted" if abs(bias) >= 1.0 else "discounted"
                effect = "posture"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"情绪姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_threshold = self.open_total_threshold
        if profile["posture"] == "aggressive":
            dynamic_threshold = max(60.0, dynamic_threshold - 4.0)
        elif profile["posture"] == "defensive":
            dynamic_threshold += 4.0
        seed_candidates = self._build_seed_candidates()
        if not seed_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="情绪主 Agent 未拉到候选池。",
            )

        private_notes = ["候选池先走本 Agent 自己的命中池，再叠加情绪打分。"]
        try:
            with redirect_stdout(io.StringIO()):
                scored = self.sentiment_screener.screen_with_sentiment(seed_candidates)
        except Exception as exc:
            scored = [
                {
                    **item,
                    "sentiment_score": 0.0,
                    "sentiment_normalized": 50.0,
                    "total_score": round(_safe_float(item.get("technical_score")), 2),
                }
                for item in seed_candidates
            ]
            private_notes.append(f"情绪打分失败，已降级为技术排序: {exc}")

        candidates: list[AgentCandidate] = []
        for index, item in enumerate(scored[: self.prefilter_top_n], start=1):
            total_score = _safe_float(item.get("total_score"))
            sentiment_score = _safe_float(item.get("sentiment_score"))
            entry_plan = "review_at_1000"
            position_pct = 0.10
            if total_score >= dynamic_threshold and sentiment_score >= 0:
                entry_plan = "buy_at_open"
                position_pct = round(0.20 * profile["position_multiplier"], 4)
            elif total_score < 58:
                entry_plan = "watchlist"
                position_pct = 0.0
            candidates.append(
                AgentCandidate(
                    rank=index,
                    symbol=str(item.get("symbol") or item.get("code") or ""),
                    code=str(item.get("code") or item.get("symbol") or ""),
                    name=str(item.get("name") or item.get("code") or ""),
                    score=total_score,
                    confidence=_clamp(0.38 + abs(sentiment_score) * 0.25 + _safe_float(item.get("technical_score")) / 220.0, 0.15, 0.94),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if sentiment_score < 0 else "medium",
                    public_summary=(
                        f"技术{_safe_float(item.get('technical_score')):.1f}，"
                        f"情绪{_safe_float(item.get('sentiment_normalized')):.1f}，综合{total_score:.1f}"
                    ),
                    private_thesis=(
                        f"{item.get('selection_logic') or ''}；情绪分 {sentiment_score:+.2f}，综合分 {total_score:.1f}"
                    ),
                    review_required=entry_plan == "review_at_1000",
                    metadata={
                        "sentiment_score": sentiment_score,
                        "intel_posture": profile["posture"],
                    },
                )
            )

        _sent_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 输出 {len(candidates)} 只情绪候选，"
                f"开盘可执行 {sum(1 for item in candidates if item.entry_plan == 'buy_at_open')} 只。"
            ),
            candidates=candidates,
            private_notes=private_notes + [str(intel_eval["summary"])],
            metrics={"candidate_count": len(candidates)},
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"selection_threshold": round(dynamic_threshold, 2)},
            ),
        )
        return self._enrich_result_with_behavior(_sent_result, store)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        if selection_result is None or not selection_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="缺少 03:00 情绪选股结果，无法执行 10:00 复看。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REVIEW_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reviewed: list[AgentCandidate] = []
        for original in selection_result.candidates[:4]:
            live = self._load_live_snapshot(original)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            sentiment_score = _safe_float(original.metadata.get("sentiment_score"))

            entry_plan = "keep_waiting"
            position_pct = 0.0
            if sentiment_score < 0 or pct <= -2.5 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif pct < (4.2 if profile["posture"] == "aggressive" else 3.4) and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_now"
                position_pct = round(original.suggested_position_pct * profile["position_multiplier"], 4)

            reviewed.append(
                AgentCandidate(
                    rank=original.rank,
                    symbol=original.symbol,
                    code=original.code,
                    name=original.name,
                    score=round(original.score + sentiment_score * 8.0 - risk, 2),
                    confidence=_clamp(original.confidence + bullish * 0.02 - risk * 0.04, 0.1, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if sentiment_score < 0 or risk > bullish else "medium",
                    public_summary=(
                        f"现价{_price_text(live.get('price'))}，涨跌{_percent_text(pct)}，"
                        f"情绪{sentiment_score:+.2f}，偏多标签{bullish}，风险标签{risk}"
                    ),
                    private_thesis=(
                        f"{original.private_thesis}；10点复看：涨跌 {pct:+.2f}% ，"
                        f"情绪 {sentiment_score:+.2f}。"
                    ),
                    metadata={
                        "quote": live.get("quote"),
                        "intel_posture": profile["posture"],
                    },
                )
            )

        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"10:00 复看完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只。"
            ),
            candidates=reviewed,
            private_notes=[
                "情绪主 Agent 复看时继续只参考自己的凌晨候选。",
                str(intel_eval["summary"]),
            ],
            metrics={"reviewed_count": len(reviewed)},
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            review_result.candidates
            if review_result and review_result.candidates
            else (selection_result.candidates if selection_result else [])
        )
        surviving = [
            item for item in base_candidates
            if item.entry_plan not in {"cancel", "watchlist"}
        ]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="没有可供 14:00 预取的情绪候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PREP_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PREP_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        prepared: list[AgentCandidate] = []
        for item in surviving[:4]:
            live = self._load_live_snapshot(item)
            prepared.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=item.score,
                    confidence=item.confidence,
                    entry_plan="prepared",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=(
                        f"14:00 预取 | 现价{_price_text(live.get('price'))} | "
                        f"姿态{profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；14点预取资讯完成。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "intel_posture": profile["posture"],
                        "raw_live_snapshot": live,
                    },
                )
            )
        strategy_impact_note = (
            f"{trade_date} 14:00 | {self.agent_name} | 情绪姿态 {profile['posture']} | "
            f"偏置 {profile['bias_points']:+.1f}"
        )
        self._write_board_note(
            store=store,
            key="macro_snapshot",
            content="\n".join(
                [
                    f"{item.get('source')}: {item.get('summary')}"
                    for item in intel_context.get("observations", []) or []
                ]
            ) or "暂无可用宏观快照。",
        )
        self._write_board_note(
            store=store,
            key="strategy_impact",
            content=strategy_impact_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 预取完成，已整理 {len(prepared)} 只情绪候选，姿态 {profile['posture']}。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"]), strategy_impact_note],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"strategy_impact_note": strategy_impact_note},
            ),
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="没有可供 14:45 再决策的情绪候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PHASE,
            store=store,
            refresh_macro=prep_result is None,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        decided: list[AgentCandidate] = []
        for item in base_candidates[:4]:
            live = self._load_live_snapshot(item)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            sentiment_score = _safe_float(item.metadata.get("sentiment_score"))
            entry_plan = "no_action"
            position_pct = 0.0
            if sentiment_score < 0 or pct <= -2.5 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif pct <= 3.5 and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_before_close"
                position_pct = round(max(item.suggested_position_pct, 0.08) * profile["position_multiplier"], 4)
            scale_in_allowed = (
                entry_plan == "buy_before_close"
                and sentiment_score > 0
                and pct <= 2.0
                and profile["posture"] != "defensive"
            )
            decided.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=round(item.score + sentiment_score * 4.0 + profile["bias_points"], 2),
                    confidence=_clamp(item.confidence + bullish * 0.02 - risk * 0.05, 0.1, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if sentiment_score < 0 or risk > bullish else item.risk_level,
                    public_summary=(
                        f"14:45 现价{_price_text(live.get('price'))}，涨跌{_percent_text(pct)}，"
                        f"情绪{sentiment_score:+.2f}，姿态{profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；14:45 收盘前判断 {entry_plan}。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "intel_posture": profile["posture"],
                        "scale_in_allowed": scale_in_allowed,
                        "scale_in_position_pct": 0.08 if scale_in_allowed else None,
                    },
                )
            )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"14:45 情绪再决策完成，可收盘前执行 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只。"
            ),
            candidates=decided,
            private_notes=[str(intel_eval["summary"])],
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(
                    1 for item in decided if item.entry_plan == "buy_before_close"
                ),
            },
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            close_review_result.candidates
            if close_review_result and close_review_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REFLECTION_PHASE,
                summary="没有可复盘的情绪候选记录。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REFLECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REFLECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reflected: list[AgentCandidate] = []
        returns: list[float] = []
        for item in base_candidates[:4]:
            live = self._load_live_snapshot(item)
            pct = _safe_float(live.get("percent_change"))
            returns.append(pct)
            reflected.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=pct,
                    confidence=item.confidence,
                    entry_plan="reflected",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=f"收盘参考涨跌{_percent_text(pct)}，前一阶段动作 {item.entry_plan}",
                    private_thesis=f"{item.private_thesis}；收盘参考涨跌 {pct:+.2f}%。",
                    metadata={"quote": live.get("quote"), "intel_posture": profile["posture"]},
                )
            )

        average_return = sum(returns) / len(returns) if returns else 0.0
        evolution = self._build_chan_evolution(trade_date)
        reflection_note = (
            f"{trade_date} | 情绪复盘姿态 {profile['posture']} | "
            f"采信 {', '.join(intel_context.get('intel_used') or []) or '无'} | "
            f"样本 {len(reflected)} 只"
        )
        self._write_board_note(
            store=store,
            key="reflection_memo",
            content=reflection_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"20:00 复盘完成，样本 {len(reflected)} 只，平均当日涨跌 {_percent_text(average_return)}。"
            ),
            candidates=reflected,
            private_notes=list(evolution.get("private_notes", [])) + [str(intel_eval["summary"]), reflection_note],
            metrics={"average_session_return_pct": round(average_return, 4)},
            evolution=evolution,
            metadata=self._build_intel_metadata(
                phase=REFLECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"reflection_note": reflection_note},
            ),
        )

    def _build_chan_evolution(self, trade_date: str) -> dict[str, Any]:
        """根据近期胜率决定情绪阈值调整方向。"""
        win_rate = self._get_win_rate()
        if win_rate is not None and win_rate > 0.55:
            new_threshold = max(60.0, self.open_total_threshold - 4.0)
            desc = f"胜率{win_rate:.0%}偏高，测试更积极的情绪开盘阈值（-4.0）"
        elif win_rate is not None and win_rate < 0.40:
            new_threshold = self.open_total_threshold + 4.0
            desc = f"胜率{win_rate:.0%}偏低，测试更严格的情绪开盘阈值（+4.0）"
        else:
            new_threshold = max(60.0, self.open_total_threshold - 4.0)
            desc = (
                f"胜率{win_rate:.0%}居中，沿用积极情绪阈值变体"
                if win_rate is not None
                else "数据不足，沿用积极情绪阈值变体"
            )
        return {
            "decision": "spawn_shadow",
            "public_summary": desc,
            "private_notes": [
                f"近30天胜率: {win_rate:.0%}" if win_rate is not None else "暂无胜率数据",
                "主版本继续保留，shadow 分支验证调整后的情绪阈值。",
            ],
            "shadow_agents": [
                {
                    "shadow_agent_id": "chan_shadow_low_sentiment_weight",
                    "base_agent_id": self.agent_id,
                    "summary": desc,
                    "trial_days_required": 14,
                    "retire_if_win_rate_below": 0.35,
                    "config_overrides": {
                        "open_total_threshold": round(new_threshold, 2),
                    },
                }
            ],
        }

    def _build_seed_candidates(self) -> list[dict[str, Any]]:
        if self.seed_candidate_builder is not None:
            return list(self.seed_candidate_builder())

        candidate_map: dict[str, dict[str, Any]] = {}
        for query in self.query_pool:
            try:
                result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
            except Exception:
                continue
            for item in result.get("candidates", []) or []:
                symbol = str(item.get("symbol") or item.get("code") or "")
                if not symbol:
                    continue
                entry = candidate_map.setdefault(
                    symbol,
                    {
                        "code": item.get("code") or symbol,
                        "symbol": symbol,
                        "name": item.get("name") or symbol,
                        "hits": [],
                        "shape_hits": [],
                    },
                )
                entry["hits"].append(query)

        for strategy_id in self.shape_ids:
            try:
                result = self.screener_provider.search_by_shape(strategy_id, limit=self.limit_per_query)
            except Exception:
                continue
            strategy = result.get("strategy") or {"strategy_id": strategy_id}
            shape_label = str(strategy.get("name") or strategy_id)
            for item in result.get("candidates", []) or []:
                symbol = str(item.get("symbol") or item.get("code") or "")
                if not symbol:
                    continue
                entry = candidate_map.setdefault(
                    symbol,
                    {
                        "code": item.get("code") or symbol,
                        "symbol": symbol,
                        "name": item.get("name") or symbol,
                        "hits": [],
                        "shape_hits": [],
                    },
                )
                entry["shape_hits"].append(shape_label)

        shortlisted = []
        for entry in candidate_map.values():
            hit_count = len(entry["hits"])
            shape_hit_count = len(entry["shape_hits"])
            if hit_count < self.min_hits and shape_hit_count == 0:
                continue
            shortlisted.append(
                {
                    "code": entry["code"],
                    "name": entry["name"],
                    "symbol": entry["symbol"],
                    "technical_score": round(min(95.0, 48.0 + hit_count * 8.0 + shape_hit_count * 6.0), 1),
                    "selection_logic": f"情绪候选池命中 {hit_count} 项条件；形态命中 {shape_hit_count} 项。",
                }
            )
        return shortlisted[: self.prefilter_top_n]

    def _build_single_stock_seed_candidate(
        self,
        snapshot: SingleStockSnapshot,
    ) -> dict[str, Any]:
        hits: list[str] = []
        shape_hits: list[str] = []
        for query in self.query_pool:
            try:
                result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
            except Exception:
                continue
            matched = any(
                str(item.get("code") or "").strip() == snapshot.code
                or str(item.get("symbol") or "").strip().upper() == snapshot.symbol
                for item in result.get("candidates", []) or []
            )
            if matched:
                hits.append(query)
        for strategy_id in self.shape_ids:
            try:
                result = self.screener_provider.search_by_shape(strategy_id, limit=self.limit_per_query)
            except Exception:
                continue
            matched = any(
                str(item.get("code") or "").strip() == snapshot.code
                or str(item.get("symbol") or "").strip().upper() == snapshot.symbol
                for item in result.get("candidates", []) or []
            )
            if matched:
                strategy = result.get("strategy") or {"strategy_id": strategy_id}
                shape_hits.append(str(strategy.get("name") or strategy_id))
        technical_score = round(
            min(
                95.0,
                48.0
                + len(hits) * 8.0
                + len(shape_hits) * 6.0
                + max(_safe_float(snapshot.context_summary.get("score")), 0.0),
            ),
            1,
        )
        return {
            "code": snapshot.code,
            "name": snapshot.name,
            "symbol": snapshot.symbol,
            "hits": hits,
            "shape_hits": shape_hits,
            "technical_score": technical_score,
        }

    def _load_live_snapshot(self, candidate: AgentCandidate) -> dict[str, Any]:
        quote = {}
        bullish = 0
        risk = 0
        try:
            quote = self.quote_provider.get_quotes([candidate.symbol]).get(candidate.symbol, {})
        except Exception as exc:
            quote = {"error": str(exc), "price": None, "percent_change": 0.0}
        try:
            context_summary = _read_context_signal_summary(
                candidate.code,
                self.stock_context_getter,
            )
            bullish = int(context_summary.get("bullish_count") or 0)
            risk = int(context_summary.get("risk_count") or 0)
        except Exception:
            pass
        return {
            "price": quote.get("price"),
            "percent_change": quote.get("percent_change") or 0.0,
            "quote": quote,
            "bullish_count": bullish,
            "risk_count": risk,
        }

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del as_of
        snapshot = self._load_single_stock_snapshot(stock)
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_threshold = self.open_total_threshold
        if profile["posture"] == "aggressive":
            dynamic_threshold = max(60.0, dynamic_threshold - 4.0)
        elif profile["posture"] == "defensive":
            dynamic_threshold += 4.0

        seed_candidate = self._build_single_stock_seed_candidate(snapshot)
        hit_count = len(seed_candidate["hits"])
        shape_hit_count = len(seed_candidate["shape_hits"])
        has_seed_edge = hit_count >= self.min_hits or shape_hit_count > 0
        sentiment_note = ""
        try:
            with redirect_stdout(io.StringIO()):
                ranked = self.sentiment_screener.screen_with_sentiment(
                    [
                        {
                            "code": snapshot.code,
                            "name": snapshot.name,
                            "symbol": snapshot.symbol,
                            "technical_score": seed_candidate["technical_score"],
                            "selection_logic": (
                                f"情绪候选池命中 {hit_count} 项条件；形态命中 {shape_hit_count} 项。"
                            ),
                        }
                    ]
                )
            scored = dict(ranked[0]) if ranked else dict(seed_candidate)
        except Exception as exc:
            sentiment_note = f"情绪打分回退为技术面: {exc}"
            scored = {
                **seed_candidate,
                "sentiment_score": 0.0,
                "sentiment_normalized": 50.0,
                "total_score": seed_candidate["technical_score"],
            }

        bullish_count = int(snapshot.context_summary.get("bullish_count") or 0)
        risk_count = int(snapshot.context_summary.get("risk_count") or 0)
        sentiment_score = _safe_float(scored.get("sentiment_score"))
        sentiment_normalized = _safe_float(scored.get("sentiment_normalized"), default=50.0)
        total_score = _safe_float(
            scored.get("total_score"),
            default=seed_candidate["technical_score"],
        )
        stance = "cautious"
        conclusion = "情绪和候选池信号还没形成合力，先维持谨慎。"
        if (
            has_seed_edge
            and total_score >= dynamic_threshold
            and sentiment_score >= 0
            and risk_count <= bullish_count
        ):
            stance = "bullish"
            conclusion = "情绪与候选池同向，维持偏多跟踪。"
        elif total_score >= max(dynamic_threshold - 12.0, 60.0) and sentiment_score > -0.2 and bullish_count >= risk_count - 1:
            stance = "watch"
            conclusion = "情绪并未明显转坏，但更适合继续观察确认。"
        elif sentiment_score <= -0.35 or risk_count > bullish_count:
            stance = "bearish"
            conclusion = "情绪面偏弱，当前不适合按 chan 主策积极看待。"
        if stance == "bullish" and not has_seed_edge:
            stance = "watch"
            conclusion = "情绪本身不差，但它还没进入情绪候选池核心区，只适合观察。"

        reason_parts = [
            f"候选池命中 {hit_count} 项，形态命中 {shape_hit_count} 项",
            f"技术分 {seed_candidate['technical_score']:.1f}",
            f"情绪分 {sentiment_score:+.2f}（{sentiment_normalized:.1f}/100）",
            f"综合分 {total_score:.1f}",
            f"资讯姿态 {profile['posture']}",
        ]
        if snapshot.price is not None:
            reason_parts.append(
                f"现价 {_price_text(snapshot.price)}，涨跌 {_percent_text(snapshot.percent_change)}"
            )
        if sentiment_note:
            reason_parts.append(sentiment_note)

        risk_warning = self._common_single_stock_risk_warning(
            snapshot,
            extra=[
                "未进入情绪候选池核心区" if not has_seed_edge else "",
                "新闻情绪为负" if sentiment_score < 0 else "",
                sentiment_note,
            ],
        )
        confidence = (
            0.30
            + abs(sentiment_score) * 0.28
            + hit_count * 0.06
            + shape_hit_count * 0.04
            + max(_safe_float(snapshot.context_summary.get("score")), 0.0) / 30.0
            - risk_count * 0.04
        )
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason="；".join(_dedup_strings(reason_parts)),
            risk_warning=risk_warning,
            confidence=confidence,
            score=total_score,
            metadata={
                "hit_count": hit_count,
                "shape_hit_count": shape_hit_count,
                "technical_score": seed_candidate["technical_score"],
                "sentiment_score": round(sentiment_score, 4),
                "sentiment_normalized": round(sentiment_normalized, 2),
                "intel_posture": profile["posture"],
                "quote": snapshot.quote,
                "context_summary": snapshot.context_summary,
            },
        )


class WkfNewFunnelAgent(BaseMainSelectionAgent):
    def __init__(
        self,
        *,
        agent_id: str = "wkfnew",
        agent_name: str = "wkfnew",
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        screener_provider: TonghuashunScreenerProvider | None = None,
        quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        trend_queries: Iterable[str] = ("均线多头排列", "股价创60日新高"),
        ignition_queries: Iterable[str] = ("平台突破", "价升量涨", "今日涨停"),
        ambush_queries: Iterable[str] = ("近20日涨幅大于10%", "近5日跑赢大盘5%"),
        support_queries: Iterable[str] = ("主力净流入大于5000", "成交额大于10亿"),
        shape_ids: Iterable[int] = DEFAULT_SHAPE_IDS,
        limit_per_query: int = 40,
        min_total_hits: int = 2,
        top_n: int = 8,
        review_top_n: int = 4,
        context_limit: int | None = None,
        open_score_threshold: float = 80.0,
        open_buy_min_score: float | None = None,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism="wkfnew",
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.screener_provider = screener_provider or TonghuashunScreenerProvider()
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.stock_context_getter = stock_context_getter
        self.trend_queries = tuple(_dedup_strings(trend_queries))
        self.ignition_queries = tuple(_dedup_strings(ignition_queries))
        self.ambush_queries = tuple(_dedup_strings(ambush_queries))
        self.support_queries = tuple(_dedup_strings(support_queries))
        self.shape_ids = tuple(dict.fromkeys(int(item) for item in shape_ids))
        self.limit_per_query = limit_per_query
        self.min_total_hits = min_total_hits
        self.top_n = top_n
        self.review_top_n = review_top_n
        self.context_limit = context_limit or max(top_n * 2, review_top_n * 2, 12)
        self.open_score_threshold = (
            open_buy_min_score if open_buy_min_score is not None else open_score_threshold
        )

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.8 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.35
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.45,
            etf_weight=etf_weight,
            board_weight=0.25,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "posture"
            if source == "sse_etf_tracker":
                decision = "accepted"
                effect = "candidate_bias"
            elif source == "treasury_yield":
                decision = "accepted" if abs(bias) >= 1.0 else "discounted"
                effect = "risk"
            elif source == "pizza_index":
                decision = "discounted"
                effect = "posture"
            elif source == "polymarket":
                decision = "observe_only"
                effect = "posture"
            elif source.startswith("board:"):
                decision = "discounted" if abs(bias) >= 1.0 else "observe_only"
                effect = "posture"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"结构姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_open_score = self.open_score_threshold
        if profile["posture"] == "aggressive":
            dynamic_open_score = max(60.0, dynamic_open_score - 3.0)
        elif profile["posture"] == "defensive":
            dynamic_open_score += 5.0
        raw_candidates = self._build_funnel_candidates()
        if not raw_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="wkfnew 未拉到可用候选。",
            )

        candidates: list[AgentCandidate] = []
        for rank, item in enumerate(raw_candidates[: self.top_n], start=1):
            risk_count = int(item["context"].get("risk_count") or 0)
            bullish_count = int(item["context"].get("bullish_count") or 0)
            triggers = list(item["triggers"])
            channel_labels = list(item["channel_labels"])
            entry_plan = "review_at_1000"
            position_pct = 0.12
            if (
                item["total_score"] >= dynamic_open_score
                and "SOS" in triggers
                and risk_count == 0
            ):
                entry_plan = "buy_at_open"
                position_pct = round(0.22 * profile["position_multiplier"], 4)
            elif item["total_score"] < 58.0 or (risk_count > bullish_count and "SOS" not in triggers):
                entry_plan = "watchlist"
                position_pct = 0.0

            risk_level = "medium"
            if risk_count > bullish_count or "EVR" in triggers:
                risk_level = "high"
            elif item["markup"] or ("SOS" in triggers and risk_count == 0):
                risk_level = "low"

            track = item["track"]
            public_labels = " / ".join(channel_labels[:2]) if channel_labels else "待确认"
            public_triggers = " / ".join(triggers[:2]) if triggers else "无"
            candidates.append(
                AgentCandidate(
                    rank=rank,
                    symbol=item["symbol"],
                    code=item["code"],
                    name=item["name"],
                    score=item["total_score"],
                    confidence=item["confidence"],
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level=risk_level,
                    public_summary=(
                        f"{track}轨 | 通道 {public_labels} | 扳机 {public_triggers} | "
                        f"本地分 {item['context'].get('score', 0.0):.1f}"
                    ),
                    private_thesis=item["private_thesis"],
                    review_required=entry_plan == "review_at_1000",
                    metadata={
                        "track": track,
                        "channel_labels": channel_labels,
                        "triggers": triggers,
                        "markup": item["markup"],
                        "context": item["context"],
                        "intel_posture": profile["posture"],
                    },
                )
            )

        _wkf_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 输出 {len(candidates)} 只 Funnel 候选，"
                f"开盘可执行 {sum(1 for item in candidates if item.entry_plan == 'buy_at_open')} 只。"
            ),
            candidates=candidates,
            private_notes=[
                "基于 Wyckoff Funnel 的轻量项目化实现。",
                "当前使用同花顺条件池和本地上下文近似六通道、Markup 与 Trigger。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "candidate_count": len(candidates),
                "open_ready_count": sum(1 for item in candidates if item.entry_plan == "buy_at_open"),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"selection_threshold": round(dynamic_open_score, 2)},
            ),
        )
        return self._enrich_result_with_behavior(_wkf_result, store)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        if selection_result is None or not selection_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="缺少 03:00 wkfnew 选股结果，无法执行 10:00 复看。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REVIEW_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reviewed: list[AgentCandidate] = []
        for original in selection_result.candidates[: self.review_top_n]:
            live = self._load_live_snapshot(original)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            metadata = dict(original.metadata)
            track = str(metadata.get("track") or "mixed")
            triggers = [str(item) for item in metadata.get("triggers", []) or []]
            entry_plan = "keep_waiting"
            position_pct = 0.0
            if pct <= -2.8 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif track == "trend" and -1.0 <= pct <= (5.0 if profile["posture"] == "aggressive" else 4.0) and ("SOS" in triggers or metadata.get("markup")):
                entry_plan = "buy_now"
                position_pct = round(original.suggested_position_pct * profile["position_multiplier"], 4)
            elif track == "accumulation" and -2.0 <= pct <= 3.0 and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_now"
                position_pct = round(min(original.suggested_position_pct, 0.15) * profile["position_multiplier"], 4)
            elif pct > 6.5 and "SOS" not in triggers:
                entry_plan = "watchlist"

            reviewed.append(
                AgentCandidate(
                    rank=original.rank,
                    symbol=original.symbol,
                    code=original.code,
                    name=original.name,
                    score=round(original.score + bullish * 1.2 - risk * 2.4 + pct, 2),
                    confidence=_clamp(original.confidence + bullish * 0.03 - risk * 0.05, 0.12, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if risk > bullish or "EVR" in triggers else original.risk_level,
                    public_summary=(
                        f"{track}轨复看 | 现价{_price_text(live.get('price'))} | "
                        f"涨跌{_percent_text(pct)} | 偏多{bullish} | 风险{risk}"
                    ),
                    private_thesis=(
                        f"{original.private_thesis}；10点复看：涨跌 {pct:+.2f}% ，"
                        f"偏多标签 {bullish} 个，风险标签 {risk} 个。"
                    ),
                    metadata={
                        **metadata,
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                    },
                )
            )

        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"10:00 Funnel 复看完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只。"
            ),
            candidates=reviewed,
            private_notes=[
                "wkfnew 复看只使用自己凌晨产出的 Funnel 候选。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "reviewed_count": len(reviewed),
                "buy_now_count": sum(1 for item in reviewed if item.entry_plan == "buy_now"),
            },
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            review_result.candidates
            if review_result and review_result.candidates
            else (selection_result.candidates if selection_result else [])
        )
        surviving = [
            item for item in base_candidates
            if item.entry_plan not in {"cancel", "watchlist"}
        ]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="没有可供 14:00 预取的 Funnel 候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PREP_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PREP_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        prepared: list[AgentCandidate] = []
        for item in surviving[: self.review_top_n]:
            live = self._load_live_snapshot(item)
            prepared.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=item.score,
                    confidence=item.confidence,
                    entry_plan="prepared",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=(
                        f"14:00 预取 | 现价{_price_text(live.get('price'))} | "
                        f"{item.metadata.get('track', 'mixed')}轨 | 姿态{profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；14点预取资讯完成。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                        "raw_live_snapshot": live,
                    },
                )
            )
        strategy_impact_note = (
            f"{trade_date} 14:00 | {self.agent_name} | 结构姿态 {profile['posture']} | "
            f"偏置 {profile['bias_points']:+.1f}"
        )
        self._write_board_note(
            store=store,
            key="macro_snapshot",
            content="\n".join(
                [
                    f"{item.get('source')}: {item.get('summary')}"
                    for item in intel_context.get("observations", []) or []
                ]
            ) or "暂无可用宏观快照。",
        )
        self._write_board_note(
            store=store,
            key="strategy_impact",
            content=strategy_impact_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 Funnel 预取完成，已整理 {len(prepared)} 只候选，姿态 {profile['posture']}。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"]), strategy_impact_note],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"strategy_impact_note": strategy_impact_note},
            ),
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="没有可供 14:45 再决策的 Funnel 候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PHASE,
            store=store,
            refresh_macro=prep_result is None,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        decided: list[AgentCandidate] = []
        for item in base_candidates[: self.review_top_n]:
            live = self._load_live_snapshot(item)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            metadata = dict(item.metadata)
            track = str(metadata.get("track") or "mixed")
            triggers = [str(value) for value in metadata.get("triggers", []) or []]
            entry_plan = "no_action"
            position_pct = 0.0
            if pct <= -2.8 or risk > bullish - profile["risk_tolerance_shift"] or "EVR" in triggers:
                entry_plan = "cancel"
            elif track == "trend" and -1.5 <= pct <= 4.0 and ("SOS" in triggers or metadata.get("markup")):
                entry_plan = "buy_before_close"
                position_pct = round(max(item.suggested_position_pct, 0.09) * profile["position_multiplier"], 4)
            elif track == "accumulation" and -1.8 <= pct <= 3.0 and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_before_close"
                position_pct = round(min(max(item.suggested_position_pct, 0.08), 0.15) * profile["position_multiplier"], 4)
            scale_in_allowed = (
                entry_plan == "buy_before_close"
                and track == "trend"
                and ("SOS" in triggers or metadata.get("markup"))
                and pct <= 2.5
                and profile["posture"] != "defensive"
            )
            decided.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=round(item.score + bullish - risk + profile["bias_points"], 2),
                    confidence=_clamp(item.confidence + bullish * 0.03 - risk * 0.05, 0.12, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if risk > bullish or "EVR" in triggers else item.risk_level,
                    public_summary=(
                        f"14:45 {track}轨 | 现价{_price_text(live.get('price'))} | "
                        f"涨跌{_percent_text(pct)} | 姿态{profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；14:45 收盘前判断 {entry_plan}。",
                    metadata={
                        **metadata,
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                        "scale_in_allowed": scale_in_allowed,
                        "scale_in_position_pct": 0.10 if scale_in_allowed else None,
                    },
                )
            )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"14:45 Funnel 再决策完成，可收盘前执行 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只。"
            ),
            candidates=decided,
            private_notes=[str(intel_eval["summary"])],
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(
                    1 for item in decided if item.entry_plan == "buy_before_close"
                ),
            },
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        base_candidates = (
            close_review_result.candidates
            if close_review_result and close_review_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REFLECTION_PHASE,
                summary="没有可复盘的 wkfnew Funnel 候选记录。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REFLECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REFLECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reflected: list[AgentCandidate] = []
        returns: list[float] = []
        for item in base_candidates[: self.review_top_n]:
            live = self._load_live_snapshot(item)
            pct = _safe_float(live.get("percent_change"))
            returns.append(pct)
            reflected.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=pct,
                    confidence=item.confidence,
                    entry_plan="reflected",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=f"收盘参考涨跌{_percent_text(pct)}，前一阶段动作 {item.entry_plan}",
                    private_thesis=f"{item.private_thesis}；收盘参考涨跌 {pct:+.2f}%。",
                    metadata={"quote": live.get("quote"), "intel_posture": profile["posture"]},
                )
            )

        average_return = sum(returns) / len(returns) if returns else 0.0
        evolution = self._build_wkfnew_evolution(trade_date)
        reflection_note = (
            f"{trade_date} | Funnel 复盘姿态 {profile['posture']} | "
            f"采信 {', '.join(intel_context.get('intel_used') or []) or '无'} | "
            f"样本 {len(reflected)} 只"
        )
        self._write_board_note(
            store=store,
            key="reflection_memo",
            content=reflection_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"20:00 Funnel 复盘完成，样本 {len(reflected)} 只，平均当日涨跌 {_percent_text(average_return)}。"
            ),
            candidates=reflected,
            private_notes=list(evolution.get("private_notes", [])) + [str(intel_eval["summary"]), reflection_note],
            metrics={"average_session_return_pct": round(average_return, 4)},
            evolution=evolution,
            metadata=self._build_intel_metadata(
                phase=REFLECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"reflection_note": reflection_note},
            ),
        )

    def _build_wkfnew_evolution(self, trade_date: str) -> dict[str, Any]:
        """根据近期胜率决定 Funnel 阈值调整方向。"""
        win_rate = self._get_win_rate()
        if win_rate is not None and win_rate > 0.55:
            new_score_threshold = max(60.0, self.open_score_threshold - 2.0)
            new_min_hits = self.min_total_hits
            desc = f"胜率{win_rate:.0%}偏高，测试更积极的 Funnel 开盘阈值（-2.0）"
        elif win_rate is not None and win_rate < 0.40:
            new_score_threshold = self.open_score_threshold + 6.0
            new_min_hits = self.min_total_hits + 1
            desc = f"胜率{win_rate:.0%}偏低，测试更严格的 Funnel 阈值（+6.0）并提高最小命中数"
        else:
            new_score_threshold = self.open_score_threshold + 4.0
            new_min_hits = self.min_total_hits + 1
            desc = (
                f"胜率{win_rate:.0%}居中，使用默认保守 Funnel 变体"
                if win_rate is not None
                else "数据不足，使用默认保守 Funnel 变体"
            )
        return {
            "decision": "spawn_shadow",
            "public_summary": desc,
            "private_notes": [
                f"近30天胜率: {win_rate:.0%}" if win_rate is not None else "暂无胜率数据",
                "主版本继续保留，shadow 分支验证调整后的 Funnel 阈值。",
            ],
            "shadow_agents": [
                {
                    "shadow_agent_id": "wkfnew_shadow_trigger_strict",
                    "base_agent_id": self.agent_id,
                    "summary": desc,
                    "trial_days_required": 14,
                    "retire_if_win_rate_below": 0.35,
                    "config_overrides": {
                        "min_total_hits": new_min_hits,
                        "open_score_threshold": round(new_score_threshold, 2),
                    },
                }
            ],
        }

    def _build_funnel_candidates(self) -> list[dict[str, Any]]:
        candidate_map: dict[str, dict[str, Any]] = {}

        def _ensure_entry(item: Mapping[str, Any]) -> dict[str, Any] | None:
            symbol = str(item.get("symbol") or item.get("code") or "")
            if not symbol:
                return None
            return candidate_map.setdefault(
                symbol,
                {
                    "symbol": symbol,
                    "code": str(item.get("code") or symbol),
                    "name": str(item.get("name") or symbol),
                    "trend_hits": [],
                    "ignition_hits": [],
                    "ambush_hits": [],
                    "support_hits": [],
                    "shape_hits": [],
                },
            )

        for query in self.trend_queries:
            try:
                result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
            except Exception:
                continue
            for item in result.get("candidates", []) or []:
                entry = _ensure_entry(item)
                if entry is not None:
                    entry["trend_hits"].append(query)
        for query in self.ignition_queries:
            try:
                result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
            except Exception:
                continue
            for item in result.get("candidates", []) or []:
                entry = _ensure_entry(item)
                if entry is not None:
                    entry["ignition_hits"].append(query)
        for query in self.ambush_queries:
            try:
                result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
            except Exception:
                continue
            for item in result.get("candidates", []) or []:
                entry = _ensure_entry(item)
                if entry is not None:
                    entry["ambush_hits"].append(query)
        for query in self.support_queries:
            try:
                result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
            except Exception:
                continue
            for item in result.get("candidates", []) or []:
                entry = _ensure_entry(item)
                if entry is not None:
                    entry["support_hits"].append(query)

        for strategy_id in self.shape_ids:
            try:
                result = self.screener_provider.search_by_shape(strategy_id, limit=self.limit_per_query)
            except Exception:
                continue
            strategy = result.get("strategy") or {"strategy_id": strategy_id}
            shape_label = str(strategy.get("name") or strategy_id)
            for item in result.get("candidates", []) or []:
                entry = _ensure_entry(item)
                if entry is not None:
                    entry["shape_hits"].append(shape_label)

        coarse_ranked = []
        for entry in candidate_map.values():
            total_hits = (
                len(entry["trend_hits"])
                + len(entry["ignition_hits"])
                + len(entry["ambush_hits"])
                + len(entry["support_hits"])
                + len(entry["shape_hits"])
            )
            if total_hits < self.min_total_hits:
                continue
            coarse_ranked.append(
                (
                    (
                        len(entry["trend_hits"]) * 4
                        + len(entry["ignition_hits"]) * 5
                        + len(entry["ambush_hits"]) * 3
                        + len(entry["support_hits"]) * 2
                        + len(entry["shape_hits"]) * 3
                    ),
                    entry,
                )
            )
        coarse_ranked.sort(key=lambda item: (-item[0], item[1]["symbol"]))

        ranked: list[dict[str, Any]] = []
        for _, entry in coarse_ranked[: self.context_limit]:

            context_summary = _read_context_signal_summary(entry["code"], self.stock_context_getter)
            channel_labels = self._derive_channel_labels(entry, context_summary)
            if not channel_labels:
                continue
            markup = bool(
                set(("均线多头排列", "股价创60日新高")).issubset(set(entry["trend_hits"]))
            )
            triggers = self._derive_triggers(entry, context_summary, channel_labels, markup)
            total_score = self._score_candidate(entry, context_summary, channel_labels, triggers, markup)
            confidence = _clamp(
                0.3
                + len(channel_labels) * 0.08
                + len(triggers) * 0.06
                + max(context_summary.get("score", 0.0), 0.0) / 30.0,
                0.18,
                0.96,
            )
            track = self._derive_track(channel_labels, triggers, markup)
            private_parts = [
                f"通道: {', '.join(channel_labels)}",
                f"扳机: {', '.join(triggers) if triggers else '无'}",
                f"主升命中 {len(entry['trend_hits'])} 项: {', '.join(entry['trend_hits']) or '无'}",
                f"点火命中 {len(entry['ignition_hits'])} 项: {', '.join(entry['ignition_hits']) or '无'}",
                f"潜伏/支撑命中 {len(entry['ambush_hits']) + len(entry['support_hits'])} 项",
                f"形态命中 {len(entry['shape_hits'])} 项",
                f"本地信号分 {context_summary.get('score', 0.0):.1f}",
            ]
            if markup:
                private_parts.append("满足项目化 Markup 近似条件")
            ranked.append(
                {
                    "symbol": entry["symbol"],
                    "code": entry["code"],
                    "name": entry["name"],
                    "channel_labels": channel_labels,
                    "triggers": triggers,
                    "track": track,
                    "markup": markup,
                    "confidence": round(confidence, 4),
                    "total_score": round(total_score, 2),
                    "context": context_summary,
                    "private_thesis": "；".join(private_parts),
                }
            )

        ranked.sort(
            key=lambda item: (
                -float(item["total_score"]),
                -len(item["triggers"]),
                -len(item["channel_labels"]),
                item["symbol"],
            )
        )
        return ranked

    def _derive_channel_labels(
        self,
        entry: Mapping[str, Any],
        context_summary: Mapping[str, Any],
    ) -> list[str]:
        labels: list[str] = []
        trend_hits = len(entry["trend_hits"])
        ignition_hits = len(entry["ignition_hits"])
        ambush_hits = len(entry["ambush_hits"])
        support_hits = len(entry["support_hits"])
        shape_hits = len(entry["shape_hits"])
        bullish = int(context_summary.get("bullish_count") or 0)
        risk = int(context_summary.get("risk_count") or 0)

        if trend_hits >= 2 or (trend_hits >= 1 and support_hits >= 1):
            labels.append("主升通道")
        if ignition_hits >= 2 or ("平台突破" in entry["ignition_hits"] and "价升量涨" in entry["ignition_hits"]):
            labels.append("点火破局")
        if ambush_hits >= 1 and support_hits >= 1:
            labels.append("潜伏通道")
        if shape_hits >= 1:
            labels.append("吸筹通道")
        if shape_hits >= 1 and bullish >= risk and context_summary.get("score", 0.0) >= 2.0:
            labels.append("地量蓄势")
        if support_hits >= 1 and bullish > risk:
            labels.append("暗中护盘")
        return _dedup_strings(labels)

    def _derive_triggers(
        self,
        entry: Mapping[str, Any],
        context_summary: Mapping[str, Any],
        channel_labels: Sequence[str],
        markup: bool,
    ) -> list[str]:
        del channel_labels
        triggers: list[str] = []
        ignition_hits = len(entry["ignition_hits"])
        shape_hits = len(entry["shape_hits"])
        bullish = int(context_summary.get("bullish_count") or 0)
        watch = int(context_summary.get("watch_count") or 0)
        risk = int(context_summary.get("risk_count") or 0)

        if ignition_hits >= 2:
            triggers.append("SOS")
        if shape_hits >= 1 and bullish >= 1 and risk == 0:
            triggers.append("Spring")
        if shape_hits >= 1 and (watch >= 1 or bullish >= 2):
            triggers.append("LPS")
        if risk >= bullish + 1 and (markup or ignition_hits >= 1):
            triggers.append("EVR")
        if markup:
            triggers.append("Markup")
        return _dedup_strings(triggers)

    def _derive_track(
        self,
        channel_labels: Sequence[str],
        triggers: Sequence[str],
        markup: bool,
    ) -> str:
        trend_side = {"主升通道", "点火破局"} & set(channel_labels)
        accum_side = {"潜伏通道", "吸筹通道", "地量蓄势", "暗中护盘"} & set(channel_labels)
        if trend_side and (markup or "SOS" in triggers or len(trend_side) >= len(accum_side)):
            return "trend"
        if accum_side and "SOS" not in triggers:
            return "accumulation"
        return "mixed"

    def _score_candidate(
        self,
        entry: Mapping[str, Any],
        context_summary: Mapping[str, Any],
        channel_labels: Sequence[str],
        triggers: Sequence[str],
        markup: bool,
    ) -> float:
        channel_weights = {
            "主升通道": 20.0,
            "点火破局": 18.0,
            "潜伏通道": 11.0,
            "吸筹通道": 9.0,
            "地量蓄势": 8.0,
            "暗中护盘": 10.0,
        }
        trigger_weights = {
            "SOS": 14.0,
            "Spring": 9.0,
            "LPS": 8.0,
            "EVR": -8.0,
            "Markup": 10.0,
        }
        score = 28.0
        score += sum(channel_weights.get(label, 0.0) for label in channel_labels)
        score += sum(trigger_weights.get(label, 0.0) for label in triggers)
        score += len(entry["support_hits"]) * 3.0
        score += len(entry["trend_hits"]) * 4.0
        score += len(entry["shape_hits"]) * 3.0
        score += float(context_summary.get("score") or 0.0)
        if markup:
            score += 4.0
        return _clamp(score, 20.0, 99.0)

    def _build_single_stock_funnel_candidate(
        self,
        snapshot: SingleStockSnapshot,
    ) -> dict[str, Any] | None:
        entry = {
            "symbol": snapshot.symbol,
            "code": snapshot.code,
            "name": snapshot.name,
            "trend_hits": [],
            "ignition_hits": [],
            "ambush_hits": [],
            "support_hits": [],
            "shape_hits": [],
        }
        query_groups = (
            ("trend_hits", self.trend_queries),
            ("ignition_hits", self.ignition_queries),
            ("ambush_hits", self.ambush_queries),
            ("support_hits", self.support_queries),
        )
        for bucket, queries in query_groups:
            for query in queries:
                try:
                    result = self.screener_provider.search_by_query(query, limit=self.limit_per_query)
                except Exception:
                    continue
                matched = any(
                    str(item.get("code") or "").strip() == snapshot.code
                    or str(item.get("symbol") or "").strip().upper() == snapshot.symbol
                    for item in result.get("candidates", []) or []
                )
                if matched:
                    entry[bucket].append(query)
        for strategy_id in self.shape_ids:
            try:
                result = self.screener_provider.search_by_shape(strategy_id, limit=self.limit_per_query)
            except Exception:
                continue
            matched = any(
                str(item.get("code") or "").strip() == snapshot.code
                or str(item.get("symbol") or "").strip().upper() == snapshot.symbol
                for item in result.get("candidates", []) or []
            )
            if matched:
                strategy = result.get("strategy") or {"strategy_id": strategy_id}
                entry["shape_hits"].append(str(strategy.get("name") or strategy_id))

        total_hits = sum(len(entry[key]) for key in ("trend_hits", "ignition_hits", "ambush_hits", "support_hits", "shape_hits"))
        if total_hits == 0:
            return None
        context_summary = snapshot.context_summary
        channel_labels = self._derive_channel_labels(entry, context_summary)
        if not channel_labels:
            return None
        markup = bool(
            set(("均线多头排列", "股价创60日新高")).issubset(set(entry["trend_hits"]))
        )
        triggers = self._derive_triggers(entry, context_summary, channel_labels, markup)
        track = self._derive_track(channel_labels, triggers, markup)
        total_score = self._score_candidate(
            entry,
            context_summary,
            channel_labels,
            triggers,
            markup,
        )
        confidence = _clamp(
            0.3
            + len(channel_labels) * 0.08
            + len(triggers) * 0.06
            + max(_safe_float(context_summary.get("score")), 0.0) / 30.0,
            0.18,
            0.96,
        )
        return {
            "entry": entry,
            "channel_labels": channel_labels,
            "triggers": triggers,
            "track": track,
            "markup": markup,
            "total_score": round(total_score, 2),
            "confidence": round(confidence, 4),
        }

    def _load_live_snapshot(self, candidate: AgentCandidate) -> dict[str, Any]:
        quote = {}
        context_summary: dict[str, Any] = {}
        try:
            quote = self.quote_provider.get_quotes([candidate.symbol]).get(candidate.symbol, {})
        except Exception as exc:
            quote = {"error": str(exc), "price": None, "percent_change": 0.0}
        context_summary = _read_context_signal_summary(candidate.code, self.stock_context_getter)
        return {
            "price": quote.get("price"),
            "percent_change": quote.get("percent_change") or 0.0,
            "quote": quote,
            "bullish_count": context_summary.get("bullish_count", 0),
            "risk_count": context_summary.get("risk_count", 0),
            "context_summary": context_summary,
        }

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del as_of
        snapshot = self._load_single_stock_snapshot(stock)
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_open_score = self.open_score_threshold
        if profile["posture"] == "aggressive":
            dynamic_open_score = max(60.0, dynamic_open_score - 3.0)
        elif profile["posture"] == "defensive":
            dynamic_open_score += 5.0

        candidate = self._build_single_stock_funnel_candidate(snapshot)
        bullish_count = int(snapshot.context_summary.get("bullish_count") or 0)
        risk_count = int(snapshot.context_summary.get("risk_count") or 0)
        stance = "cautious"
        conclusion = "当前还没形成足够清晰的 Funnel 结构，先谨慎观察。"
        total_score = _safe_float(snapshot.context_summary.get("score"))
        confidence = 0.22 + max(total_score, 0.0) / 40.0 - risk_count * 0.03
        metadata: dict[str, Any] = {
            "intel_posture": profile["posture"],
            "quote": snapshot.quote,
            "context_summary": snapshot.context_summary,
        }
        reason_parts = [
            f"资讯姿态 {profile['posture']}",
            f"本地信号分 {_safe_float(snapshot.context_summary.get('score')):.1f}",
        ]
        risk_extra: list[str] = []
        if candidate is None:
            reason_parts.append("当前未命中可执行的 Funnel 通道/扳机组合")
            risk_extra.append("尚未形成 Funnel 通道")
        else:
            entry = dict(candidate["entry"])
            track = str(candidate["track"])
            triggers = [str(item) for item in candidate["triggers"]]
            channel_labels = [str(item) for item in candidate["channel_labels"]]
            total_score = _safe_float(candidate["total_score"])
            confidence = _safe_float(candidate["confidence"])
            metadata.update(
                {
                    "track": track,
                    "channel_labels": channel_labels,
                    "triggers": triggers,
                    "markup": bool(candidate["markup"]),
                    "trend_hits": list(entry["trend_hits"]),
                    "ignition_hits": list(entry["ignition_hits"]),
                    "ambush_hits": list(entry["ambush_hits"]),
                    "support_hits": list(entry["support_hits"]),
                    "shape_hits": list(entry["shape_hits"]),
                }
            )
            if (
                total_score >= dynamic_open_score
                and "SOS" in triggers
                and risk_count == 0
            ):
                stance = "bullish"
                conclusion = "Funnel 通道和扳机已成形，维持偏多跟踪。"
            elif total_score >= 58.0 and not (risk_count > bullish_count and "SOS" not in triggers):
                stance = "watch"
                conclusion = "结构在形成中，但更适合等进一步确认。"
            elif "EVR" in triggers or risk_count > bullish_count or snapshot.percent_change <= -4.0:
                stance = "bearish"
                conclusion = "结构破坏信号偏多，暂不适合积极跟随。"
            reason_parts.extend(
                [
                    f"{track}轨",
                    f"通道 {', '.join(channel_labels)}",
                    f"扳机 {', '.join(triggers) if triggers else '无'}",
                    f"总分 {total_score:.1f}",
                ]
            )
            if "EVR" in triggers:
                risk_extra.append("已出现 EVR 破坏信号")
        if snapshot.price is not None:
            reason_parts.append(
                f"现价 {_price_text(snapshot.price)}，涨跌 {_percent_text(snapshot.percent_change)}"
            )
        risk_warning = self._common_single_stock_risk_warning(snapshot, extra=risk_extra)
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason="；".join(_dedup_strings(reason_parts)),
            risk_warning=risk_warning,
            confidence=confidence,
            score=total_score,
            metadata=metadata,
        )


class DuanxianKingAgent(WkfNewFunnelAgent):
    def __init__(
        self,
        *,
        agent_id: str = "duanxian-king",
        agent_name: str = "duanxian-king",
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        screener_provider: TonghuashunScreenerProvider | None = None,
        quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        runtime_root: str | Path | None = None,
        bar_loader: Callable[[str], Any] | None = None,
        momentum_queries: Iterable[str] = DUANXIAN_DEFAULT_MOMENTUM_QUERIES,
        pullback_queries: Iterable[str] = DUANXIAN_DEFAULT_PULLBACK_QUERIES,
        support_queries: Iterable[str] = DUANXIAN_DEFAULT_SUPPORT_QUERIES,
        shape_ids: Iterable[int] = DUANXIAN_DEFAULT_SHAPE_IDS,
        limit_per_query: int = 80,
        top_n: int = 8,
        review_top_n: int = 4,
        context_limit: int | None = None,
        open_score_threshold: float = 83.0,
        open_buy_min_score: float | None = None,
    ) -> None:
        effective_screener_provider = screener_provider
        if effective_screener_provider is None:
            # 当前环境里 THS seed 不稳定时，短线主策应尽快退回 daily_screener cache，
            # 而不是在 selection 窗口里连续等待多轮超时。
            effective_screener_provider = TonghuashunScreenerProvider(
                timeout=4.0,
                max_retries=1,
                retry_delay=0.0,
            )
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
            screener_provider=effective_screener_provider,
            quote_provider=quote_provider,
            stock_context_getter=stock_context_getter,
            trend_queries=(),
            ignition_queries=(),
            ambush_queries=(),
            support_queries=(),
            shape_ids=shape_ids,
            limit_per_query=limit_per_query,
            min_total_hits=1,
            top_n=top_n,
            review_top_n=review_top_n,
            context_limit=context_limit,
            open_score_threshold=open_buy_min_score
            if open_buy_min_score is not None
            else open_score_threshold,
        )
        self.mechanism = "duanxian_king"
        self.runtime_root = Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT.parent
        self.duanxian_momentum_queries = tuple(_dedup_strings(momentum_queries))
        self.duanxian_pullback_queries = tuple(_dedup_strings(pullback_queries))
        self.duanxian_support_queries = tuple(_dedup_strings(support_queries))
        self._pattern_engine = DuanxianPatternEngine(
            runtime_root=self.runtime_root,
            screener_provider=self.screener_provider,
            bar_loader=bar_loader,
            momentum_queries=self.duanxian_momentum_queries,
            pullback_queries=self.duanxian_pullback_queries,
            support_queries=self.duanxian_support_queries,
            shape_ids=self.shape_ids,
            limit_per_query=limit_per_query,
        )

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.65 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.25
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.55,
            etf_weight=etf_weight,
            board_weight=0.35,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "posture"
            if source == "sse_etf_tracker":
                decision = "accepted"
                effect = "position_size"
            elif source == "treasury_yield":
                decision = "accepted" if abs(bias) >= 1.0 else "discounted"
                effect = "risk"
            elif source == "pizza_index":
                decision = "discounted"
                effect = "risk"
            elif source == "polymarket":
                decision = "observe_only"
                effect = "posture"
            elif source.startswith("board:"):
                decision = "accepted" if abs(bias) >= 1.0 else "discounted"
                effect = "posture"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"短线姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def _build_funnel_candidates(self) -> list[dict[str, Any]]:
        scanned = self._pattern_engine.scan(max_candidates=self.context_limit)
        ranked: list[dict[str, Any]] = []
        for item in scanned:
            context_summary = _read_context_signal_summary(item["code"], self.stock_context_getter)
            context_score = _safe_float(context_summary.get("score"))
            bullish = int(context_summary.get("bullish_count") or 0)
            risk = int(context_summary.get("risk_count") or 0)
            channel_labels = _dedup_strings(
                [str(label) for label in item.get("channel_labels", []) or []]
            )
            triggers = _dedup_strings(
                [str(label) for label in item.get("triggers", []) or []]
            )
            if item.get("direction") == "momentum" and "SOS" not in triggers:
                triggers.insert(0, "SOS")
            if item.get("direction") == "pullback" and not {"Spring", "LPS"} & set(triggers):
                triggers.append("LPS")
            total_score = _clamp(item["base_score"] + max(context_score, -4.0) * 1.25, 20.0, 99.0)
            confidence = _clamp(
                item["confidence"] + bullish * 0.03 - risk * 0.05,
                0.18,
                0.96,
            )
            evidence = [str(value) for value in item.get("evidence", []) or []]
            invalidations = [
                str(value) for value in item.get("invalidations", []) or []
            ]
            pattern_label = str(item.get("pattern_label") or item.get("pattern_id") or "未知模式")
            direction_text = "追涨" if item.get("direction") == "momentum" else "低吸"
            private_parts = [
                f"模式: {pattern_label} ({item.get('pattern_id')})",
                f"方向: {direction_text}",
                f"种子命中: {', '.join(item.get('seed_hits', []) or []) or '无'}",
                f"证据: {', '.join(evidence) or '无'}",
                f"失效: {', '.join(invalidations) or '无'}",
                f"本地信号分 {context_score:.1f}",
            ]
            ranked.append(
                {
                    "symbol": item["symbol"],
                    "code": item["code"],
                    "name": item["name"],
                    "seed_source": str(item.get("seed_source") or "ths"),
                    "channel_labels": channel_labels,
                    "triggers": triggers,
                    "track": str(item.get("track") or "mixed"),
                    "markup": bool(item.get("markup")),
                    "confidence": round(confidence, 4),
                    "total_score": round(total_score, 2),
                    "context": context_summary,
                    "private_thesis": "；".join(private_parts),
                    "pattern_id": str(item.get("pattern_id") or ""),
                    "pattern_label": pattern_label,
                    "direction": str(item.get("direction") or ""),
                    "seed_hits": [str(value) for value in item.get("seed_hits", []) or []],
                    "evidence": evidence,
                    "invalidations": invalidations,
                }
            )

        ranked.sort(
            key=lambda item: (
                -float(item["total_score"]),
                -len(item["triggers"]),
                -len(item["channel_labels"]),
                item["symbol"],
            )
        )
        return ranked

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        dynamic_open_score = self.open_score_threshold
        if profile["posture"] == "aggressive":
            dynamic_open_score = max(72.0, dynamic_open_score - 3.0)
        elif profile["posture"] == "defensive":
            dynamic_open_score += 4.0

        raw_candidates = self._build_funnel_candidates()
        if not raw_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="短线主策未识别到可执行的追涨/低吸结构。",
            )

        candidates: list[AgentCandidate] = []
        for rank, item in enumerate(raw_candidates[: self.top_n], start=1):
            context = dict(item.get("context") or {})
            risk_count = int(context.get("risk_count") or 0)
            bullish_count = int(context.get("bullish_count") or 0)
            triggers = [str(value) for value in item.get("triggers", []) or []]
            channel_labels = [str(value) for value in item.get("channel_labels", []) or []]
            track = str(item.get("track") or "mixed")
            seed_source = str(item.get("seed_source") or "ths")
            entry_plan = "review_at_1000"
            position_pct = 0.10 if track == "accumulation" else 0.12
            if (
                track == "trend"
                and item["total_score"] >= dynamic_open_score
                and "SOS" in triggers
                and risk_count == 0
                and _safe_float(context.get("score")) >= 0
                and seed_source == "ths"
            ):
                entry_plan = "buy_at_open"
                position_pct = round(0.20 * profile["position_multiplier"], 4)
            elif item["total_score"] < 60.0 or risk_count > bullish_count + 1:
                entry_plan = "watchlist"
                position_pct = 0.0

            risk_level = "medium"
            if risk_count > bullish_count or "EVR" in triggers:
                risk_level = "high"
            elif track == "trend" and ("Markup" in triggers or "SOS" in triggers):
                risk_level = "low"

            direction_text = "追涨" if item.get("direction") == "momentum" else "低吸"
            public_triggers = " / ".join(triggers[:2]) if triggers else "无"
            candidates.append(
                AgentCandidate(
                    rank=rank,
                    symbol=item["symbol"],
                    code=item["code"],
                    name=item["name"],
                    score=item["total_score"],
                    confidence=item["confidence"],
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level=risk_level,
                    public_summary=(
                        f"{direction_text} | {item['pattern_label']} | "
                        f"扳机 {public_triggers} | 本地分 {context.get('score', 0.0):.1f}"
                    ),
                    private_thesis=item["private_thesis"],
                    review_required=entry_plan == "review_at_1000",
                    metadata={
                        "track": track,
                        "channel_labels": channel_labels,
                        "triggers": triggers,
                        "markup": bool(item.get("markup")),
                        "context": context,
                        "pattern_id": item["pattern_id"],
                        "pattern_label": item["pattern_label"],
                        "direction": item["direction"],
                        "seed_source": seed_source,
                        "seed_hits": list(item.get("seed_hits") or []),
                        "evidence": list(item.get("evidence") or []),
                        "invalidations": list(item.get("invalidations") or []),
                        "intel_posture": profile["posture"],
                    },
                )
            )

        _duanxian_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 输出 {len(candidates)} 只短线候选，"
                f"开盘可执行 {sum(1 for item in candidates if item.entry_plan == 'buy_at_open')} 只。"
            ),
            candidates=candidates,
            private_notes=[
                "基于《短线追涨与低吸技术》的双通道实现。",
                "当前优先使用 THS 条件池做 seed，再用 TDX 日线近似识别追涨/低吸结构。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "candidate_count": len(candidates),
                "open_ready_count": sum(1 for item in candidates if item.entry_plan == "buy_at_open"),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"selection_threshold": round(dynamic_open_score, 2)},
            ),
        )
        return self._enrich_result_with_behavior(_duanxian_result, store)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        result = super().run_review(
            trade_date=trade_date,
            selection_result=selection_result,
            store=store,
            as_of=as_of,
        )
        if result.status == "ok":
            posture = str(result.metadata.get("intel_posture") or "balanced")
            promoted = False
            for candidate in result.candidates:
                metadata = dict(candidate.metadata or {})
                track = str(metadata.get("track") or "")
                triggers = [str(value) for value in metadata.get("triggers", []) or []]
                context_summary = dict(metadata.get("context_summary") or {})
                pct = _safe_float((metadata.get("quote") or {}).get("percent_change"))
                bullish = int(context_summary.get("bullish_count") or 0)
                risk = int(context_summary.get("risk_count") or 0)
                if candidate.entry_plan != "keep_waiting" or track != "trend":
                    continue
                if posture == "defensive":
                    continue
                if not (-1.6 <= pct <= 4.2 and bullish >= risk and ("SOS" in triggers or metadata.get("markup"))):
                    continue
                candidate.entry_plan = "buy_now"
                candidate.suggested_position_pct = round(
                    max(candidate.suggested_position_pct, 0.12),
                    4,
                )
                promoted = True
            if promoted:
                buy_now_count = sum(
                    1 for item in result.candidates if item.entry_plan == "buy_now"
                )
                result.metrics["buy_now_count"] = buy_now_count
                result.public_summary = f"10:00 短线复看完成，可立即执行 {buy_now_count} 只。"
        return self._retag_result_language(result)

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        return self._retag_result_language(
            super().run_close_review_prep(
                trade_date=trade_date,
                selection_result=selection_result,
                review_result=review_result,
                store=store,
                as_of=as_of,
            )
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        return self._retag_result_language(
            super().run_close_review(
                trade_date=trade_date,
                selection_result=selection_result,
                review_result=review_result,
                prep_result=prep_result,
                store=store,
                as_of=as_of,
            )
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        return self._retag_result_language(
            super().run_reflection(
                trade_date=trade_date,
                selection_result=selection_result,
                review_result=review_result,
                close_review_result=close_review_result,
                store=store,
                as_of=as_of,
            )
        )

    def _retag_result_language(self, result: AgentPhaseResult) -> AgentPhaseResult:
        replacements = (
            ("Wyckoff Funnel", "短线追涨与低吸"),
            ("wkfnew", self.agent_id),
            ("Funnel", "短线"),
            ("结构姿态", "短线姿态"),
        )

        def _apply(text: str) -> str:
            updated = str(text or "")
            for source, target in replacements:
                updated = updated.replace(source, target)
            return updated

        result.public_summary = _apply(result.public_summary)
        result.private_notes = [_apply(item) for item in result.private_notes]
        if result.evolution:
            result.evolution = {
                key: (
                    [_apply(item) for item in value]
                    if key == "private_notes" and isinstance(value, list)
                    else _apply(value)
                    if key == "public_summary" and isinstance(value, str)
                    else value
                )
                for key, value in result.evolution.items()
            }
        return result

    def _build_wkfnew_evolution(self, trade_date: str) -> dict[str, Any]:
        del trade_date
        win_rate = self._get_win_rate()
        if win_rate is not None and win_rate > 0.55:
            new_score_threshold = max(75.0, self.open_score_threshold - 3.0)
            desc = f"胜率{win_rate:.0%}偏高，测试更积极的短线开盘阈值（-3.0）"
        elif win_rate is not None and win_rate < 0.40:
            new_score_threshold = self.open_score_threshold + 6.0
            desc = f"胜率{win_rate:.0%}偏低，测试更严格的短线阈值（+6.0）"
        else:
            new_score_threshold = self.open_score_threshold + 3.0
            desc = (
                f"胜率{win_rate:.0%}居中，使用默认保守短线变体"
                if win_rate is not None
                else "数据不足，使用默认保守短线变体"
            )
        return {
            "decision": "spawn_shadow",
            "public_summary": desc,
            "private_notes": [
                f"近30天胜率: {win_rate:.0%}" if win_rate is not None else "暂无胜率数据",
                "主版本继续保留，shadow 分支验证更保守/更积极的短线开盘阈值。",
            ],
            "shadow_agents": [
                {
                    "shadow_agent_id": "duanxian-king_shadow_guarded_open",
                    "base_agent_id": self.agent_id,
                    "summary": desc,
                    "trial_days_required": 14,
                    "retire_if_win_rate_below": 0.35,
                    "config_overrides": {
                        "open_score_threshold": round(new_score_threshold, 2),
                    },
                }
            ],
        }


class PankouEvidenceAgent(BaseMainSelectionAgent):
    AGENT_ID = "pankou"
    DISPLAY_NAME = "盘口解密主策"
    MECHANISM = "pankou"
    DEFAULT_SEED_QUERIES = (
        "均线多头排列",
        "股价创60日新高",
        "价升量涨",
        "成交额大于10亿",
        "平台突破",
        "主力净流入大于5000",
    )

    def __init__(
        self,
        *,
        agent_id: str = AGENT_ID,
        agent_name: str = DISPLAY_NAME,
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        screener_provider: TonghuashunScreenerProvider | None = None,
        quote_provider: Any | None = None,
        intraday_quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        runtime_root: str | Path | None = None,
        seed_queries: Iterable[str] = DEFAULT_SEED_QUERIES,
        seed_limit_per_query: int = 60,
        top_n: int = 8,
        review_top_n: int = 4,
        buy_threshold: float = 65.0,
        watch_threshold: float = 50.0,
        exclude_threshold: float = 40.0,
        max_risk_count: int = 3,
        evidence_min_count: int = 1,
    ) -> None:
        effective_screener_provider = screener_provider
        if effective_screener_provider is None:
            effective_screener_provider = TonghuashunScreenerProvider(
                timeout=4.0,
                max_retries=1,
                retry_delay=0.0,
            )
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism=self.MECHANISM,
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.screener_provider = effective_screener_provider
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.intraday_quote_provider = (
            intraday_quote_provider or build_default_intraday_quote_provider()
        )
        self.stock_context_getter = stock_context_getter
        self.runtime_root = (
            Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT.parent
        )
        self.seed_queries = tuple(_dedup_strings(seed_queries))
        self.seed_limit_per_query = max(10, int(seed_limit_per_query))
        self.top_n = max(1, int(top_n))
        self.review_top_n = max(1, int(review_top_n))
        self.buy_threshold = float(buy_threshold)
        self.watch_threshold = float(watch_threshold)
        self.exclude_threshold = float(exclude_threshold)
        self.max_risk_count = max(1, int(max_risk_count))
        self.evidence_min_count = max(0, int(evidence_min_count))

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.7 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.25
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.65,
            etf_weight=etf_weight,
            board_weight=0.45,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "posture"
            if source == "sse_etf_tracker":
                decision = "accepted"
                effect = "position_size"
            elif source == "treasury_yield":
                decision = "accepted" if abs(bias) >= 1.0 else "observe_only"
                effect = "risk"
            elif source == "pizza_index":
                decision = "discounted"
                effect = "risk"
            elif source == "polymarket":
                decision = "observe_only"
                effect = "posture"
            elif source.startswith("board:"):
                decision = "accepted" if abs(bias) >= 1.0 else "discounted"
                effect = "posture"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"盘口姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def _load_daily_screener_fallback(self) -> list[dict[str, Any]]:
        try:
            from wyckoff_quant.interfaces.ai_daily_screener import load_cached_daily_screener

            payload = load_cached_daily_screener(runtime_root=self.runtime_root)
        except Exception:
            return []
        candidates = list(payload.get("combined") or [])
        normalized: list[dict[str, Any]] = []
        for item in candidates:
            raw_code = str(item.get("code") or item.get("symbol") or "").strip()
            if not raw_code:
                continue
            try:
                code, _exchange, symbol = normalize_a_share_symbol(raw_code)
            except Exception:
                code = raw_code.split(".")[0]
                symbol = _symbol_with_market(code)
            normalized.append(
                {
                    "code": code,
                    "symbol": symbol,
                    "name": str(item.get("name") or code),
                    "seed_hits": [str(item.get("trigger_method") or "daily_screener")],
                    "seed_source": "daily_screener",
                    "seed_score": _safe_float(item.get("score"), 50.0),
                }
            )
        return normalized

    def _collect_seed_candidates(self) -> list[dict[str, Any]]:
        candidate_map: dict[str, dict[str, Any]] = {}
        for query in self.seed_queries:
            try:
                result = self.screener_provider.search_by_query(
                    query,
                    limit=self.seed_limit_per_query,
                )
            except Exception:
                continue
            for item in result.get("candidates", []) or []:
                raw_code = str(item.get("code") or item.get("symbol") or "").strip()
                if not raw_code:
                    continue
                try:
                    code, _exchange, symbol = normalize_a_share_symbol(raw_code)
                except Exception:
                    code = raw_code.split(".")[0]
                    symbol = _symbol_with_market(code)
                entry = candidate_map.setdefault(
                    code,
                    {
                        "code": code,
                        "symbol": symbol,
                        "name": str(item.get("name") or code),
                        "seed_hits": [],
                        "seed_source": "ths",
                        "seed_score": 0.0,
                    },
                )
                entry["seed_hits"].append(query)
                entry["seed_score"] = max(
                    _safe_float(entry.get("seed_score")),
                    _safe_float(item.get("score")),
                )
        if not candidate_map:
            return self._load_daily_screener_fallback()
        seeds = list(candidate_map.values())
        seeds.sort(
            key=lambda item: (
                -len(item.get("seed_hits") or []),
                -_safe_float(item.get("seed_score")),
                item.get("symbol") or "",
            )
        )
        return seeds

    def _top_sector(self, context: Mapping[str, Any]) -> tuple[str | None, str | None]:
        market_sectors = list(context.get("market_sectors") or [])
        if not market_sectors:
            return None, None
        sector = max(market_sectors, key=lambda item: _safe_float(item.get("heat_score")))
        return str(sector.get("current_stage") or "").upper() or None, str(
            sector.get("sector_name") or ""
        ).strip() or None

    def _load_quote(self, symbol: str) -> dict[str, Any]:
        try:
            return dict(self.quote_provider.get_quotes([symbol]).get(symbol) or {})
        except Exception as exc:
            return {"symbol": symbol, "error": str(exc), "price": None, "percent_change": 0.0}

    def _capture_intraday(self, symbol: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
        try:
            bundle = self.intraday_quote_provider.capture_intraday_bundle(
                symbol,
                include_order_queue=True,
            )
        except Exception as exc:
            return None, None, str(exc)
        try:
            from wyckoff_quant.core.orderbook_behavior_analyzer import (
                analyze_orderbook_behavior,
            )

            return bundle, analyze_orderbook_behavior(bundle), None
        except Exception as exc:
            return bundle, None, str(exc)

    def _detect_intraday_blowoff(self, bundle: Mapping[str, Any] | None) -> bool:
        points = list((((bundle or {}).get("trend") or {}).get("points") or []))
        if len(points) < 3:
            return False
        prices = [_safe_float(item.get("price")) for item in points]
        valid_prices = [price for price in prices if price is not None]
        if len(valid_prices) < 3:
            return False
        session_high = max(valid_prices)
        latest_price = valid_prices[-1]
        if latest_price <= 0:
            return False
        first_price = valid_prices[0]
        return session_high >= latest_price * 1.015 and latest_price <= first_price * 1.002

    def _build_evidence_card(
        self,
        *,
        context: Mapping[str, Any],
        phase: str,
        orderbook_behavior: Mapping[str, Any] | None = None,
        intraday_blowoff: bool = False,
    ) -> dict[str, Any]:
        context_summary = _extract_context_signal_summary(context)
        sector_stage, sector_name = self._top_sector(context)
        return {
            "phase": phase,
            "behavior_type": str(((context.get("operator_behavior") or {}).get("behavior_type")) or ""),
            "turnover_cost": dict(context.get("turnover_cost") or {}),
            "volume_price": dict(context.get("volume_price") or {}),
            "distribution_warning": dict(context.get("distribution_warning") or {}),
            "relative_strength": dict(context.get("relative_strength") or {}),
            "risk_count": int(context_summary.get("risk_count") or 0),
            "bullish_count": int(context_summary.get("bullish_count") or 0),
            "context_score": _safe_float(context_summary.get("score")),
            "sector_stage": sector_stage,
            "sector_name": sector_name,
            "orderbook_behavior": dict(orderbook_behavior or {}),
            "intraday_blowoff": intraday_blowoff,
        }

    def _score_evidence(
        self,
        evidence_card: Mapping[str, Any],
        *,
        phase: str,
    ) -> dict[str, Any]:
        score = 20.0
        positive_count = 0
        negative_count = 0
        details: list[str] = []

        def _apply(label: str, delta: float) -> None:
            nonlocal score, positive_count, negative_count
            score += delta
            details.append(f"{label}{delta:+.0f}")
            if delta > 0:
                positive_count += 1
            elif delta < 0:
                negative_count += 1

        behavior_type = str(evidence_card.get("behavior_type") or "").upper()
        if behavior_type == "ACCUMULATING":
            _apply("行为吸筹 ", 15)
        elif behavior_type == "LIFTING":
            _apply("行为拉升 ", 12)
        elif behavior_type == "PROBING":
            _apply("行为试盘 ", 6)
        elif behavior_type == "DISTRIBUTING":
            _apply("行为出货 ", -15)

        turnover_cost = dict(evidence_card.get("turnover_cost") or {})
        if (
            str(turnover_cost.get("migration_direction") or "") == "up"
            and _safe_float(turnover_cost.get("elevation_rate")) > 0.02
        ):
            _apply("成本上移 ", 12)
        if turnover_cost.get("high_turnover_with_hold"):
            _apply("高换手持稳 ", 8)

        volume_price = dict(evidence_card.get("volume_price") or {})
        daily_confirmation = str(volume_price.get("daily_confirmation") or "")
        if daily_confirmation == "confirmed":
            _apply("量价确认 ", 10)
        elif daily_confirmation == "divergent":
            _apply("量价背离 ", -6)
        if volume_price.get("stopping_volume"):
            _apply("止跌量 ", 8)
        if volume_price.get("climax_volume"):
            _apply("高潮量 ", -4)
        if volume_price.get("low_volume_test"):
            _apply("缩量测试 ", 6)

        relative_strength = dict(evidence_card.get("relative_strength") or {})
        if _safe_float(relative_strength.get("rs_5d")) > 1.1:
            _apply("5日相对强弱 ", 8)
        if relative_strength.get("against_market"):
            _apply("逆市走强 ", 10)

        sector_stage = str(evidence_card.get("sector_stage") or "")
        if sector_stage == "AWAKENING":
            _apply("板块觉醒 ", 6)
        elif sector_stage == "LAUNCHING":
            _apply("板块启动 ", 4)
        elif sector_stage == "CLIMAX":
            _apply("板块高潮 ", -4)

        distribution_warning = dict(evidence_card.get("distribution_warning") or {})
        distribution_risk = str(distribution_warning.get("risk_level") or "safe")
        if distribution_risk == "warning":
            _apply("出货预警 ", -12)
        elif distribution_risk == "danger":
            _apply("出货危险 ", -20)

        orderbook_behavior = dict(evidence_card.get("orderbook_behavior") or {})
        if phase in {REVIEW_PHASE, CLOSE_REVIEW_PHASE} and orderbook_behavior:
            if _safe_float(orderbook_behavior.get("pressure_ratio")) > 1.5:
                _apply("盘口买压 ", 8)
            defense = dict(orderbook_behavior.get("key_level_defense") or {})
            if str(defense.get("defense_strength") or "") == "strong":
                _apply("关键位防守 ", 10)
            active_sweep = dict(orderbook_behavior.get("active_sweep") or {})
            if active_sweep.get("detected") and str(active_sweep.get("direction") or "") == "buy":
                _apply("主动扫单 ", 8)
            session_strength = str(orderbook_behavior.get("session_phase_strength") or "")
            if phase == REVIEW_PHASE and session_strength == "morning_strong":
                _apply("早盘强势 ", 4)
            if phase == CLOSE_REVIEW_PHASE and session_strength == "eod_spike":
                _apply("尾盘异动 ", 4)
            if phase == CLOSE_REVIEW_PHASE and session_strength == "eod_dump":
                _apply("尾盘打压 ", -8)
            if evidence_card.get("intraday_blowoff"):
                _apply("冲高回落 ", -8)

        return {
            "total_score": round(_clamp(score, 0.0, 99.0), 2),
            "positive_count": positive_count,
            "negative_count": negative_count,
            "details": details,
            "distribution_risk": distribution_risk,
        }

    def _selection_thresholds(self, posture: str) -> tuple[float, float]:
        buy_threshold = self.buy_threshold
        if posture == "aggressive":
            buy_threshold -= 3.0
        elif posture == "defensive":
            buy_threshold += 5.0
        return buy_threshold, self.watch_threshold

    def _candidate_risk_level(
        self,
        evidence_card: Mapping[str, Any],
        *,
        score_payload: Mapping[str, Any],
    ) -> str:
        distribution_risk = str(score_payload.get("distribution_risk") or "safe")
        risk_count = int(evidence_card.get("risk_count") or 0)
        if distribution_risk in {"warning", "danger"} or risk_count >= self.max_risk_count:
            return "high"
        if _safe_float(score_payload.get("total_score")) >= self.buy_threshold:
            return "low"
        return "medium"

    def _selection_position_pct(self, posture: str, entry_plan: str) -> float:
        if entry_plan == "buy_at_open":
            multiplier = INTEL_POSTURE_MULTIPLIERS.get(posture, {}).get(
                "position_multiplier",
                1.0,
            )
            return round(0.18 * _safe_float(multiplier, 1.0), 4)
        if entry_plan == "review_at_1000":
            return 0.10
        return 0.0

    def _build_selection_candidate(
        self,
        *,
        rank: int,
        seed: Mapping[str, Any],
        context: Mapping[str, Any],
        score_payload: Mapping[str, Any],
        evidence_card: Mapping[str, Any],
        posture: str,
    ) -> AgentCandidate:
        buy_threshold, watch_threshold = self._selection_thresholds(posture)
        risk_count = int(evidence_card.get("risk_count") or 0)
        distribution_risk = str(score_payload.get("distribution_risk") or "safe")
        total_score = _safe_float(score_payload.get("total_score"))
        entry_plan = "watchlist"
        if (
            total_score >= buy_threshold
            and distribution_risk == "safe"
            and risk_count < self.max_risk_count
            and int(score_payload.get("positive_count") or 0) >= self.evidence_min_count
        ):
            entry_plan = "buy_at_open"
        elif total_score >= watch_threshold:
            entry_plan = "review_at_1000"
        sector_note = str(evidence_card.get("sector_name") or evidence_card.get("sector_stage") or "无板块映射")
        detail_text = "；".join(score_payload.get("details") or []) or "无强证据"
        return AgentCandidate(
            rank=rank,
            symbol=str(seed.get("symbol") or _symbol_with_market(str(seed.get("code") or ""))),
            code=str(seed.get("code") or ""),
            name=str(seed.get("name") or seed.get("code") or ""),
            score=total_score,
            confidence=_clamp(0.28 + total_score / 100.0 * 0.6, 0.12, 0.97),
            entry_plan=entry_plan,
            suggested_position_pct=self._selection_position_pct(posture, entry_plan),
            risk_level=self._candidate_risk_level(evidence_card, score_payload=score_payload),
            public_summary=(
                f"证据分 {total_score:.1f} | 行为 {evidence_card.get('behavior_type') or '未知'} | "
                f"出货 {distribution_risk} | 板块 {sector_note}"
            ),
            private_thesis=(
                f"seed: {', '.join(seed.get('seed_hits') or []) or seed.get('seed_source') or 'unknown'}；"
                f"证据: {detail_text}"
            ),
            review_required=entry_plan == "review_at_1000",
            metadata={
                "seed_hits": list(seed.get("seed_hits") or []),
                "seed_source": seed.get("seed_source") or "ths",
                "context_summary": _extract_context_signal_summary(context),
                "evidence_card": dict(evidence_card),
                "score_details": list(score_payload.get("details") or []),
                "distribution_risk": distribution_risk,
                "intel_posture": posture,
            },
        )

    def _build_review_candidate(
        self,
        *,
        original: AgentCandidate,
        context: Mapping[str, Any],
        score_payload: Mapping[str, Any],
        evidence_card: Mapping[str, Any],
        quote: Mapping[str, Any],
        posture: str,
        phase: str,
        intraday_error: str | None = None,
    ) -> AgentCandidate:
        total_score = _safe_float(score_payload.get("total_score"))
        distribution_risk = str(score_payload.get("distribution_risk") or "safe")
        risk_count = int(evidence_card.get("risk_count") or 0)
        pct = _safe_float(quote.get("percent_change"))
        pressure_ratio = _safe_float(
            ((evidence_card.get("orderbook_behavior") or {}).get("pressure_ratio"))
        )
        buy_threshold, watch_threshold = self._selection_thresholds(posture)

        entry_plan = "keep_waiting" if phase == REVIEW_PHASE else "no_action"
        position_pct = 0.0
        if distribution_risk == "danger" or pct <= -3.5 or risk_count > self.max_risk_count:
            entry_plan = "cancel"
        elif (
            total_score >= buy_threshold
            and distribution_risk == "safe"
            and int(score_payload.get("positive_count") or 0) >= self.evidence_min_count
        ):
            entry_plan = "buy_now" if phase == REVIEW_PHASE else "buy_before_close"
            multiplier = INTEL_POSTURE_MULTIPLIERS.get(posture, {}).get(
                "position_multiplier",
                1.0,
            )
            position_pct = round(
                max(original.suggested_position_pct, 0.10) * _safe_float(multiplier, 1.0),
                4,
            )
        elif total_score < watch_threshold:
            entry_plan = "watchlist" if phase == REVIEW_PHASE else "no_action"

        summary_bits = [
            f"证据分 {total_score:.1f}",
            f"涨跌 {_percent_text(pct)}",
            f"出货 {distribution_risk}",
        ]
        if pressure_ratio > 0:
            summary_bits.append(f"压比 {pressure_ratio:.2f}")
        if intraday_error:
            summary_bits.append("盘口降级")

        metadata = {
            **dict(original.metadata),
            "quote": dict(quote),
            "context_summary": _extract_context_signal_summary(context),
            "evidence_card": dict(evidence_card),
            "score_details": list(score_payload.get("details") or []),
            "distribution_risk": distribution_risk,
            "intel_posture": posture,
            "intraday_error": intraday_error,
        }
        if phase == CLOSE_REVIEW_PHASE:
            metadata["scale_in_allowed"] = (
                entry_plan == "buy_before_close"
                and distribution_risk == "safe"
                and pressure_ratio > 1.5
            )
            metadata["scale_in_position_pct"] = (
                0.10 if metadata["scale_in_allowed"] else None
            )

        return AgentCandidate(
            rank=original.rank,
            symbol=original.symbol,
            code=original.code,
            name=original.name,
            score=total_score,
            confidence=_clamp(0.24 + total_score / 100.0 * 0.65, 0.1, 0.98),
            entry_plan=entry_plan,
            suggested_position_pct=position_pct,
            risk_level=self._candidate_risk_level(evidence_card, score_payload=score_payload),
            public_summary=" | ".join(summary_bits),
            private_thesis=f"{original.private_thesis}；复看证据 {'；'.join(score_payload.get('details') or []) or '无'}",
            metadata=metadata,
        )

    def _selection_candidates_contexts(
        self,
        seeds: Sequence[Mapping[str, Any]],
    ) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
        scored_items: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
        for seed in seeds:
            context = self._load_single_stock_context(str(seed.get("code") or ""))
            evidence_card = self._build_evidence_card(
                context=context,
                phase=SELECTION_PHASE,
            )
            score_payload = self._score_evidence(
                evidence_card,
                phase=SELECTION_PHASE,
            )
            if (
                _safe_float(score_payload.get("total_score")) < self.exclude_threshold
                and int(evidence_card.get("bullish_count") or 0) <= int(evidence_card.get("risk_count") or 0)
            ):
                continue
            scored_items.append((dict(seed), context, {**score_payload, "_evidence_card": evidence_card}))
        scored_items.sort(
            key=lambda item: (
                -_safe_float(item[2].get("total_score")),
                -int(item[2].get("positive_count") or 0),
                item[0].get("symbol") or "",
            )
        )
        return scored_items

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        seeds = self._collect_seed_candidates()
        if not seeds:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="盘口主策未拉到可评分的候选池。",
            )

        scored_items = self._selection_candidates_contexts(
            seeds[: max(self.top_n * 3, 15)]
        )
        if not scored_items:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="盘口主策评分后没有留下可跟踪候选。",
            )

        candidates: list[AgentCandidate] = []
        for rank, (seed, context, score_payload) in enumerate(
            scored_items[: self.top_n],
            start=1,
        ):
            evidence_card = dict(score_payload.pop("_evidence_card") or {})
            candidates.append(
                self._build_selection_candidate(
                    rank=rank,
                    seed=seed,
                    context=context,
                    score_payload=score_payload,
                    evidence_card=evidence_card,
                    posture=str(profile.get("posture") or "balanced"),
                )
            )

        buy_threshold, _watch_threshold = self._selection_thresholds(
            str(profile.get("posture") or "balanced")
        )
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 输出 {len(candidates)} 只盘口候选，"
                f"开盘可执行 {sum(1 for item in candidates if item.entry_plan == 'buy_at_open')} 只。"
            ),
            candidates=candidates,
            private_notes=[
                "盘口主策采用日线 + 盘口双层证据卡，不依赖单一条件。",
                "THS 候选池为空时回退到 daily_screener 缓存继续评分。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "candidate_count": len(candidates),
                "open_ready_count": sum(
                    1 for item in candidates if item.entry_plan == "buy_at_open"
                ),
                "seed_count": len(seeds),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"selection_threshold": round(buy_threshold, 2)},
            ),
        )
        return self._enrich_result_with_behavior(result, store)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        if selection_result is None or not selection_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="缺少 03:00 盘口候选，无法执行 10:00 复看。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REVIEW_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reviewed: list[AgentCandidate] = []
        for item in selection_result.candidates[: self.review_top_n]:
            context = self._load_single_stock_context(item.code)
            bundle, orderbook_behavior, intraday_error = self._capture_intraday(item.symbol)
            quote = (
                dict((((bundle or {}).get("snapshot") or {}).get("items") or [{}])[0])
                if bundle
                else self._load_quote(item.symbol)
            )
            evidence_card = self._build_evidence_card(
                context=context,
                phase=REVIEW_PHASE,
                orderbook_behavior=orderbook_behavior,
                intraday_blowoff=self._detect_intraday_blowoff(bundle),
            )
            score_payload = self._score_evidence(
                evidence_card,
                phase=REVIEW_PHASE,
            )
            reviewed.append(
                self._build_review_candidate(
                    original=item,
                    context=context,
                    score_payload=score_payload,
                    evidence_card=evidence_card,
                    quote=quote,
                    posture=str(profile.get("posture") or "balanced"),
                    phase=REVIEW_PHASE,
                    intraday_error=intraday_error,
                )
            )

        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"10:00 盘口复看完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只。"
            ),
            candidates=reviewed,
            private_notes=[
                "复看阶段尽量叠加 Fuyao 盘口；不可用时退化为日线 + 实时行情。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "reviewed_count": len(reviewed),
                "buy_now_count": sum(
                    1 for item in reviewed if item.entry_plan == "buy_now"
                ),
            },
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        base_candidates = (
            review_result.candidates
            if review_result and review_result.candidates
            else (selection_result.candidates if selection_result else [])
        )
        surviving = [
            item for item in base_candidates if item.entry_plan not in {"cancel", "watchlist"}
        ]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="没有可供 14:00 预取的盘口候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PREP_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PREP_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        prepared: list[AgentCandidate] = []
        for item in surviving[: self.review_top_n]:
            bundle, orderbook_behavior, intraday_error = self._capture_intraday(item.symbol)
            quote = (
                dict((((bundle or {}).get("snapshot") or {}).get("items") or [{}])[0])
                if bundle
                else self._load_quote(item.symbol)
            )
            pressure_ratio = _safe_float((orderbook_behavior or {}).get("pressure_ratio"))
            prepared.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=item.score,
                    confidence=item.confidence,
                    entry_plan="prepared",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=(
                        f"14:00 预取 | 现价 {_price_text(quote.get('price'))} | "
                        f"压比 {pressure_ratio:.2f}" if pressure_ratio > 0 else
                        f"14:00 预取 | 现价 {_price_text(quote.get('price'))}"
                    ),
                    private_thesis=f"{item.private_thesis}；14点已预取盘口快照。",
                    metadata={
                        **dict(item.metadata),
                        "quote": quote,
                        "orderbook_behavior": dict(orderbook_behavior or {}),
                        "raw_live_snapshot": {"bundle": bundle, "error": intraday_error},
                        "intel_posture": profile["posture"],
                    },
                )
            )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 预取完成，已整理 {len(prepared)} 只盘口候选。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"])],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        base_candidates = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="没有可供 14:45 再决策的盘口候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PHASE,
            store=store,
            refresh_macro=prep_result is None,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        decided: list[AgentCandidate] = []
        for item in base_candidates[: self.review_top_n]:
            context = self._load_single_stock_context(item.code)
            bundle, orderbook_behavior, intraday_error = self._capture_intraday(item.symbol)
            quote = (
                dict((((bundle or {}).get("snapshot") or {}).get("items") or [{}])[0])
                if bundle
                else self._load_quote(item.symbol)
            )
            evidence_card = self._build_evidence_card(
                context=context,
                phase=CLOSE_REVIEW_PHASE,
                orderbook_behavior=orderbook_behavior,
                intraday_blowoff=self._detect_intraday_blowoff(bundle),
            )
            score_payload = self._score_evidence(
                evidence_card,
                phase=CLOSE_REVIEW_PHASE,
            )
            decided.append(
                self._build_review_candidate(
                    original=item,
                    context=context,
                    score_payload=score_payload,
                    evidence_card=evidence_card,
                    quote=quote,
                    posture=str(profile.get("posture") or "balanced"),
                    phase=CLOSE_REVIEW_PHASE,
                    intraday_error=intraday_error,
                )
            )

        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"14:45 盘口再决策完成，可收盘前执行 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只。"
            ),
            candidates=decided,
            private_notes=[str(intel_eval["summary"])],
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(
                    1 for item in decided if item.entry_plan == "buy_before_close"
                ),
            },
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        base_candidates = (
            close_review_result.candidates
            if close_review_result and close_review_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REFLECTION_PHASE,
                summary="没有可复盘的盘口候选记录。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REFLECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REFLECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])

        reflected: list[AgentCandidate] = []
        returns: list[float] = []
        for item in base_candidates[: self.review_top_n]:
            quote = self._load_quote(item.symbol)
            pct = _safe_float(quote.get("percent_change"))
            returns.append(pct)
            reflected.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=pct,
                    confidence=item.confidence,
                    entry_plan="reflected",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=f"收盘参考涨跌 {_percent_text(pct)}，前一阶段动作 {item.entry_plan}",
                    private_thesis=f"{item.private_thesis}；收盘参考涨跌 {pct:+.2f}%。",
                    metadata={"quote": quote, "intel_posture": profile["posture"]},
                )
            )

        average_return = sum(returns) / len(returns) if returns else 0.0
        evolution = self._build_pankou_evolution()
        reflection_note = (
            f"{trade_date} | 盘口复盘姿态 {profile['posture']} | "
            f"采信 {', '.join(intel_context.get('intel_used') or []) or '无'} | "
            f"样本 {len(reflected)} 只"
        )
        self._write_board_note(
            store=store,
            key="reflection_memo",
            content=reflection_note,
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"20:00 盘口复盘完成，样本 {len(reflected)} 只，平均当日涨跌 {_percent_text(average_return)}。"
            ),
            candidates=reflected,
            private_notes=list(evolution.get("private_notes", []))
            + [str(intel_eval["summary"]), reflection_note],
            metrics={"average_session_return_pct": round(average_return, 4)},
            evolution=evolution,
            metadata=self._build_intel_metadata(
                phase=REFLECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"reflection_note": reflection_note},
            ),
        )

    def _build_pankou_evolution(self) -> dict[str, Any]:
        win_rate = self._get_win_rate()
        if win_rate is not None and win_rate > 0.55:
            buy_delta = -3.0
            evidence_delta = -1
            desc = f"胜率{win_rate:.0%}偏高，测试更积极的证据门槛。"
        elif win_rate is not None and win_rate < 0.40:
            buy_delta = 5.0
            evidence_delta = 1
            desc = f"胜率{win_rate:.0%}偏低，测试更严格的证据门槛。"
        else:
            buy_delta = 2.0
            evidence_delta = 0
            desc = (
                f"胜率{win_rate:.0%}居中，盘口 shadow 保持轻微保守。"
                if win_rate is not None
                else "数据不足，盘口 shadow 保持轻微保守。"
            )
        return {
            "decision": "spawn_shadow",
            "public_summary": desc,
            "private_notes": [
                f"近30天胜率: {win_rate:.0%}" if win_rate is not None else "暂无胜率数据",
                "主版本继续保留，shadow 分支验证更严格/更宽松的证据要求。",
            ],
            "shadow_agents": [
                {
                    "shadow_agent_id": "pankou_shadow_strict_evidence",
                    "base_agent_id": self.agent_id,
                    "summary": desc,
                    "trial_days_required": 14,
                    "retire_if_win_rate_below": 0.35,
                    "config_overrides": {
                        "buy_threshold": round(self.buy_threshold + buy_delta, 2),
                        "evidence_min_count": max(0, self.evidence_min_count + evidence_delta),
                    },
                }
            ],
        }

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del as_of
        snapshot = self._load_single_stock_snapshot(stock)
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        evidence_card = self._build_evidence_card(
            context=snapshot.context,
            phase=SELECTION_PHASE,
        )
        score_payload = self._score_evidence(
            evidence_card,
            phase=SELECTION_PHASE,
        )
        total_score = _safe_float(score_payload.get("total_score"))
        distribution_risk = str(score_payload.get("distribution_risk") or "safe")
        risk_count = int(evidence_card.get("risk_count") or 0)
        buy_threshold, watch_threshold = self._selection_thresholds(
            str(profile.get("posture") or "balanced")
        )

        stance = "cautious"
        conclusion = "当前证据还没形成明显优势，先保持谨慎观察。"
        if (
            total_score >= buy_threshold
            and distribution_risk == "safe"
            and risk_count < self.max_risk_count
        ):
            stance = "bullish"
            conclusion = "日线证据已经偏强，盘口主策维持偏多判断。"
        elif total_score >= watch_threshold:
            stance = "watch"
            conclusion = "证据不差，但更适合等盘中确认后再提高动作级别。"
        elif distribution_risk in {"warning", "danger"} or risk_count >= self.max_risk_count:
            stance = "bearish"
            conclusion = "出货或风险证据偏多，当前不宜按盘口主策积极看待。"

        reason_parts = [
            f"证据分 {total_score:.1f}",
            f"行为 {evidence_card.get('behavior_type') or '未知'}",
            f"出货 {distribution_risk}",
            f"风险标签 {risk_count} 个",
            f"资讯姿态 {profile['posture']}",
            "；".join(score_payload.get("details") or []),
        ]
        if snapshot.price is not None:
            reason_parts.append(
                f"现价 {_price_text(snapshot.price)}，涨跌 {_percent_text(snapshot.percent_change)}"
            )

        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason="；".join(_dedup_strings(reason_parts)),
            risk_warning=self._common_single_stock_risk_warning(
                snapshot,
                extra=[f"出货风险 {distribution_risk}"],
            ),
            confidence=0.24 + total_score / 100.0 * 0.68,
            score=total_score,
            metadata={
                "evidence_card": dict(evidence_card),
                "score_details": list(score_payload.get("details") or []),
                "distribution_risk": distribution_risk,
                "intel_posture": profile["posture"],
                "quote": snapshot.quote,
                "context_summary": snapshot.context_summary,
            },
        )

class ZihanReversalAgent(BaseMainSelectionAgent):
    AGENT_ID = "zihan"
    DISPLAY_NAME = "子涵主策"
    MECHANISM = "zihan_reversal"
    PROFIT_TAKE_STATE_NAME = "profit_take_state"
    FIRST_TAKE_PROFIT_PCT = 15.0
    FINAL_TAKE_PROFIT_PCT = 18.0

    def __init__(
        self,
        *,
        agent_id: str = AGENT_ID,
        agent_name: str = DISPLAY_NAME,
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        runtime_root: str | Path | None = None,
        quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        reversal_engine: OversoldReversalEngine | None = None,
        selection_pool_size: int = 12,
        review_top_n: int = 6,
        buy_position_pct: float = 0.12,
        review_gap_limit_pct: float = 3.0,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism=self.MECHANISM,
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.runtime_root = (
            Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT.parent
        )
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.stock_context_getter = stock_context_getter
        self.reversal_engine = reversal_engine or OversoldReversalEngine(
            OversoldReversalConfig()
        )
        self.selection_pool_size = max(3, int(selection_pool_size))
        self.review_top_n = max(1, int(review_top_n))
        self.buy_position_pct = float(buy_position_pct)
        self.review_gap_limit_pct = float(review_gap_limit_pct)

    def _macd_green_shrinking(self, signal_card: Mapping[str, Any]) -> bool:
        daily = dict(signal_card.get("daily") or {})
        macd = dict(daily.get("macd") or {})
        return bool(macd.get("green_shrinking"))

    def _buy_ready_with_macd(self, signal_card: Mapping[str, Any]) -> bool:
        buy_signal = dict(signal_card.get("buy_signal") or {})
        return bool(buy_signal.get("ready")) and self._macd_green_shrinking(signal_card)

    def _load_profit_take_state(self, store: AgentRuntimeStore) -> dict[str, dict[str, Any]]:
        payload = store.load_agent_state(self.agent_id, self.PROFIT_TAKE_STATE_NAME) or {}
        by_symbol = payload.get("symbols") or {}
        if not isinstance(by_symbol, Mapping):
            return {}
        return {
            normalize_a_share_symbol(symbol)[2]: dict(state)
            for symbol, state in by_symbol.items()
            if symbol and isinstance(state, Mapping)
        }

    def _save_profit_take_state(
        self,
        store: AgentRuntimeStore,
        by_symbol: Mapping[str, Mapping[str, Any]],
    ) -> None:
        store.save_agent_state(
            self.agent_id,
            self.PROFIT_TAKE_STATE_NAME,
            {
                "updated_at": _now_iso(),
                "symbols": {symbol: dict(state) for symbol, state in by_symbol.items()},
            },
        )

    def _sync_profit_take_state(
        self,
        *,
        positions: Sequence[Mapping[str, Any]],
        store: AgentRuntimeStore,
    ) -> dict[str, dict[str, Any]]:
        existing = self._load_profit_take_state(store)
        synced: dict[str, dict[str, Any]] = {}
        changed = False

        for position in positions:
            raw_symbol = str(position.get("symbol") or "").strip()
            if not raw_symbol:
                continue
            symbol = normalize_a_share_symbol(raw_symbol)[2]
            quantity = int(position.get("quantity") or 0)
            avg_cost = _safe_float(position.get("avg_cost")) or 0.0
            previous = dict(existing.get(symbol) or {})
            previous_baseline = int(previous.get("baseline_quantity") or 0)
            previous_cost = _safe_float(previous.get("entry_avg_cost"))
            reset_required = (
                not previous
                or previous_cost is None
                or abs(previous_cost - avg_cost) > 1e-6
                or quantity > previous_baseline
            )
            if reset_required:
                synced[symbol] = {
                    "baseline_quantity": quantity,
                    "entry_avg_cost": round(avg_cost, 4),
                }
                changed = True
            else:
                synced[symbol] = previous

        if set(existing) != set(synced):
            changed = True
        if changed:
            self._save_profit_take_state(store, synced)
        return synced

    def _profit_take_progress(
        self,
        *,
        position: Mapping[str, Any],
        state: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        quantity = int(position.get("quantity") or 0)
        baseline_quantity = max(int((state or {}).get("baseline_quantity") or 0), quantity)
        return {
            "quantity": quantity,
            "baseline_quantity": baseline_quantity,
            "stage_one_done": baseline_quantity > 0 and quantity < baseline_quantity,
        }

    def _build_profit_take_candidate(
        self,
        *,
        position: Mapping[str, Any],
        state: Mapping[str, Any] | None,
        rank: int,
    ) -> AgentCandidate | None:
        raw_symbol = str(position.get("symbol") or "").strip()
        if not raw_symbol:
            return None
        sellable_quantity = int(position.get("sellable_quantity") or 0)
        if sellable_quantity <= 0:
            return None

        normalized_symbol = normalize_a_share_symbol(raw_symbol)[2]
        unrealized_return_pct = _safe_float(position.get("unrealized_return_pct"))
        latest_price = _safe_float(position.get("latest_price"))
        avg_cost = _safe_float(position.get("avg_cost"))
        if unrealized_return_pct is None and latest_price not in (None, 0.0) and avg_cost not in (None, 0.0):
            unrealized_return_pct = (latest_price / avg_cost - 1.0) * 100.0
        if unrealized_return_pct is None:
            return None

        progress = self._profit_take_progress(position=position, state=state)
        stage_one_done = bool(progress["stage_one_done"])
        if unrealized_return_pct >= self.FINAL_TAKE_PROFIT_PCT:
            sell_percentage = 100.0
            reason = "take_profit_18"
            summary = (
                "收益已到 +18%，执行剩余仓位落袋。"
                if stage_one_done
                else "收益直接到 +18%，按两级目标同时命中处理，直接退出。"
            )
        elif unrealized_return_pct >= self.FIRST_TAKE_PROFIT_PCT and not stage_one_done:
            sell_percentage = 50.0
            reason = "take_profit_15"
            summary = "收益已到 +15%，先兑现一半仓位。"
        else:
            return None

        code = normalize_a_share_symbol(normalized_symbol)[0]
        position_name = str(position.get("name") or "").strip() or normalized_symbol
        return AgentCandidate(
            rank=rank,
            symbol=normalized_symbol,
            code=code,
            name=position_name,
            score=round(unrealized_return_pct, 4),
            confidence=0.82 if sell_percentage >= 100.0 else 0.74,
            entry_plan="cancel",
            suggested_position_pct=0.0,
            risk_level="medium",
            public_summary=summary,
            private_thesis=(
                f"子涵主策分批止盈：收益 {unrealized_return_pct:.2f}% ，"
                f"现价 {_price_text(latest_price)}，成本 {_price_text(avg_cost)}，"
                f"基准仓位 {progress['baseline_quantity']} 股，当前 {progress['quantity']} 股。"
            ),
            metadata={
                "position": dict(position),
                "sell_percentage": sell_percentage,
                "sell_reason": reason,
                "unrealized_return_pct": round(unrealized_return_pct, 4),
                "baseline_quantity": progress["baseline_quantity"],
                "stage_one_done": stage_one_done,
                "take_profit_threshold_pct": (
                    self.FINAL_TAKE_PROFIT_PCT
                    if sell_percentage >= 100.0
                    else self.FIRST_TAKE_PROFIT_PCT
                ),
            },
        )

    def _merge_intraday_profit_takes(
        self,
        *,
        base_candidates: Sequence[AgentCandidate],
        profit_candidates: Sequence[AgentCandidate],
    ) -> list[AgentCandidate]:
        merged = list(base_candidates)
        index_by_symbol: dict[str, int] = {}
        for index, candidate in enumerate(merged):
            if candidate.entry_plan != "cancel":
                continue
            symbol = normalize_a_share_symbol(candidate.symbol)[2]
            index_by_symbol[symbol] = index

        for candidate in profit_candidates:
            symbol = normalize_a_share_symbol(candidate.symbol)[2]
            existing_index = index_by_symbol.get(symbol)
            if existing_index is None:
                merged.append(candidate)
                index_by_symbol[symbol] = len(merged) - 1
                continue

            existing = merged[existing_index]
            existing_sell_pct = _safe_float(existing.metadata.get("sell_percentage")) or 100.0
            candidate_sell_pct = _safe_float(candidate.metadata.get("sell_percentage")) or 100.0
            if candidate_sell_pct > existing_sell_pct:
                merged[existing_index] = candidate

        for index, candidate in enumerate(merged, start=1):
            candidate.rank = index
        return merged

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.45 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.15
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.55,
            etf_weight=etf_weight,
            board_weight=0.35,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "position_size"
            if source == "sse_etf_tracker":
                decision = "accepted" if abs(bias) >= 0.8 else "observe_only"
            elif source == "treasury_yield":
                decision = "discounted"
                effect = "risk"
            elif source.startswith("board:"):
                decision = "discounted" if abs(bias) >= 1.0 else "observe_only"
                effect = "candidate_bias"
            elif source in {"pizza_index", "polymarket"}:
                decision = "observe_only"
                effect = "candidate_bias"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"子涵主策姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def _load_selection_universe(self) -> dict[str, list[dict[str, Any]]]:
        raw = self.reversal_engine.load_tdx_snapshot_bars(self.runtime_root)
        return {
            str(symbol): list(bars)
            for symbol, bars in raw.items()
            if _is_a_share_equity_code(symbol)
        }

    def _load_symbol_bars(self, symbol_or_code: str) -> list[dict[str, Any]]:
        code, _exchange, _symbol = normalize_a_share_symbol(symbol_or_code)
        path = self.runtime_root / "market_cache" / "tdx" / "kline" / f"{code}.json"
        if path.exists():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
            bars = payload.get("bars") or []
            if isinstance(bars, list) and bars:
                return [dict(item) for item in bars[-180:] if isinstance(item, Mapping)]
        return list(self._load_selection_universe().get(code) or [])

    def _resolve_candidate_name(
        self,
        *,
        code: str,
        normalized_symbol: str,
        context: Mapping[str, Any] | None = None,
        quote: Mapping[str, Any] | None = None,
    ) -> str:
        stock_block = dict(context.get("stock") or {}) if isinstance(context, Mapping) else {}
        return (
            str(stock_block.get("name") or "").strip()
            or str((quote or {}).get("name") or "").strip()
            or normalized_symbol
        )

    def _load_quote(self, symbol: str) -> dict[str, Any]:
        try:
            return dict(self.quote_provider.get_quotes([symbol]).get(symbol) or {})
        except Exception as exc:
            return {"symbol": symbol, "error": str(exc), "price": None, "percent_change": 0.0}

    def _candidate_position_pct(self, posture: str, *, buy_ready: bool) -> float:
        base = self.buy_position_pct if buy_ready else self.buy_position_pct * 0.85
        if posture == "aggressive":
            base *= 1.08
        elif posture == "defensive":
            base *= 0.82
        return _clamp(base, 0.05, 0.18)

    def _build_selection_candidate(
        self,
        *,
        rank: int,
        signal_card: Mapping[str, Any],
        profile: Mapping[str, Any],
    ) -> AgentCandidate:
        symbol = str(signal_card.get("symbol") or "").strip()
        code, _exchange, normalized_symbol = normalize_a_share_symbol(symbol)
        context = self._load_single_stock_context(code)
        quote = dict((context.get("realtime_quote") or {}) if isinstance(context, Mapping) else {})
        name = self._resolve_candidate_name(
            code=code,
            normalized_symbol=normalized_symbol,
            context=context,
            quote=quote,
        )
        buy_signal = dict(signal_card.get("buy_signal") or {})
        weekly = dict(signal_card.get("weekly") or {})
        daily = dict(signal_card.get("daily") or {})
        boll = dict(daily.get("boll") or {})
        doji = dict(daily.get("doji") or {})
        primary_rsi = _safe_float(weekly.get("primary_rsi"))
        down_count = int(weekly.get("nine_turn_down_count") or 0)
        base_buy_ready = bool(buy_signal.get("ready"))
        macd_green_shrinking = self._macd_green_shrinking(signal_card)
        buy_ready = base_buy_ready and macd_green_shrinking
        entry_plan = "buy_at_open" if buy_ready else "review_at_1000"
        position_pct = self._candidate_position_pct(
            str(profile.get("posture") or "balanced"),
            buy_ready=buy_ready,
        )
        confidence = _clamp(
            0.42 + _safe_float(buy_signal.get("score")) / 100.0 * 0.5,
            0.35,
            0.92,
        )
        public_summary = (
            f"周线九转 {down_count} | RSI2 {_safe_float(primary_rsi):.2f} | "
            f"下轨距离 {_safe_float(boll.get('near_lower_pct')) * 100:.2f}% | "
            f"十字星 {'是' if doji.get('is_doji') else '否'} | "
            f"MACD绿柱缩短 {'是' if macd_green_shrinking else '否'}"
        )
        private_thesis = (
            f"子涵主策看周线超跌反转：九转 {down_count}，RSI(2)={_safe_float(primary_rsi):.2f}；"
            f"日线下轨附近={boll.get('near_lower')}，十字星={doji.get('is_doji')}，"
            f"MACD绿柱缩短硬门槛={macd_green_shrinking}。"
        )
        return AgentCandidate(
            rank=rank,
            symbol=normalized_symbol,
            code=code,
            name=name,
            score=_safe_float(buy_signal.get("score")),
            confidence=confidence,
            entry_plan=entry_plan,
            suggested_position_pct=position_pct,
            risk_level="medium" if buy_ready else "high",
            public_summary=public_summary,
            private_thesis=private_thesis,
            review_required=not buy_ready,
            metadata={
                "reversal_signal": dict(signal_card),
                "buy_ready": buy_ready,
                "buy_ready_base": base_buy_ready,
                "selection_reference_close": dict(daily.get("latest_bar") or {}).get("close"),
                "selection_reference_date": signal_card.get("effective_trade_date"),
                "macd_green_shrinking": macd_green_shrinking,
                "intel_posture": profile.get("posture"),
                "context_summary": _extract_context_signal_summary(context),
            },
        )

    def _load_live_signal_card(
        self,
        symbol: str,
        *,
        trade_date: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        quote = self._load_quote(symbol)
        bars = self._load_symbol_bars(symbol)
        signal_card = self.reversal_engine.evaluate_symbol(
            symbol,
            bars,
            live_quote=quote if not quote.get("error") else None,
            trade_date=trade_date,
        )
        return signal_card, quote

    def _build_monitor_candidate(
        self,
        *,
        original: AgentCandidate,
        signal_card: Mapping[str, Any],
        quote: Mapping[str, Any],
        profile: Mapping[str, Any],
        phase: str,
    ) -> AgentCandidate:
        del profile
        buy_signal = dict(signal_card.get("buy_signal") or {})
        weekly = dict(signal_card.get("weekly") or {})
        daily = dict(signal_card.get("daily") or {})
        boll = dict(daily.get("boll") or {})
        previous_close = _safe_float(original.metadata.get("selection_reference_close"))
        price = _safe_float(quote.get("price"))
        gap_pct = (
            (price / previous_close - 1.0) * 100.0
            if price is not None and previous_close not in (None, 0.0)
            else None
        )
        selection_ready = bool(original.metadata.get("buy_ready"))
        selection_ready_base = bool(original.metadata.get("buy_ready_base"))
        weekly_gate = bool(weekly.get("buy_gate"))
        macd_green_shrinking = self._macd_green_shrinking(signal_card)
        live_buy_ready = self._buy_ready_with_macd(signal_card)
        live_base_ready = bool(buy_signal.get("ready"))

        if phase == REVIEW_PHASE:
            if selection_ready and bool(boll.get("near_lower")) and (gap_pct is None or gap_pct <= self.review_gap_limit_pct):
                entry_plan = "buy_now"
                summary = "10:00 价格仍贴近下轨且 MACD 绿柱延续缩短，可执行试错买入。"
                risk_level = "medium"
            elif selection_ready_base and not selection_ready:
                entry_plan = "keep_waiting"
                summary = "10:00 四项共振还在，但 MACD 绿柱未缩短，不开仓。"
                risk_level = "high"
            elif selection_ready:
                entry_plan = "keep_waiting"
                summary = "10:00 价格已偏离理想反转买点，继续等尾盘再确认。"
                risk_level = "medium"
            else:
                entry_plan = "keep_waiting"
                summary = "周线门槛已过，但日线共振尚未闭环。"
                risk_level = "high"
        else:
            if live_buy_ready:
                entry_plan = "buy_before_close"
                summary = "14:45 周线超跌 + 日线下轨/十字星/MACD 共振闭环，可尾盘试错买入。"
                risk_level = "medium"
            elif live_base_ready:
                entry_plan = "watchlist"
                summary = "尾盘四项共振成立，但 MACD 绿柱未缩短，继续观察。"
                risk_level = "high"
            elif weekly_gate:
                entry_plan = "watchlist"
                summary = "尾盘仍未闭环，继续保留为下一交易日观察对象。"
                risk_level = "high"
            else:
                entry_plan = "cancel"
                summary = "尾盘共振条件走弱，本轮反转计划取消。"
                risk_level = "high"

        return AgentCandidate(
            rank=original.rank,
            symbol=original.symbol,
            code=original.code,
            name=original.name,
            score=_safe_float(buy_signal.get("score")),
            confidence=original.confidence,
            entry_plan=entry_plan,
            suggested_position_pct=original.suggested_position_pct,
            risk_level=risk_level,
            public_summary=summary,
            private_thesis=(
                f"{summary} 周线九转={weekly.get('nine_turn_down_count')}，"
                f"RSI(2)={_safe_float(weekly.get('primary_rsi')):.2f}，"
                f"下轨距离={_safe_float(boll.get('near_lower_pct')) * 100:.2f}% ，"
                f"MACD绿柱缩短={macd_green_shrinking}。"
            ),
            review_required=entry_plan not in {"buy_now", "buy_before_close"},
            metadata={
                **dict(original.metadata),
                "reversal_signal_live": dict(signal_card),
                "quote": dict(quote),
                "gap_from_selection_close_pct": gap_pct,
                "live_buy_ready": live_buy_ready,
                "live_buy_ready_base": live_base_ready,
                "macd_green_shrinking_live": macd_green_shrinking,
            },
        )

    def _load_open_positions(self) -> list[dict[str, Any]]:
        try:
            engine = self._intraday_paper_engine()
            status_resp = engine.handle_command({
                "action": "status",
                "strategy_id": self.agent_id,
            })
            strategy = dict(status_resp.get("strategy") or {})
            return [dict(item) for item in strategy.get("positions") or []]
        except Exception:
            return []

    def _build_sell_candidates(
        self,
        *,
        trade_date: str,
        base_rank: int,
        store: AgentRuntimeStore,
    ) -> list[AgentCandidate]:
        candidates: list[AgentCandidate] = []
        positions = self._load_open_positions()
        profit_state = self._sync_profit_take_state(positions=positions, store=store)
        for offset, position in enumerate(positions, start=1):
            symbol = str(position.get("symbol") or "").strip()
            if not symbol:
                continue
            normalized = normalize_a_share_symbol(symbol)[2]
            profit_take_candidate = self._build_profit_take_candidate(
                position=position,
                state=profit_state.get(normalized),
                rank=base_rank + offset,
            )
            if profit_take_candidate is not None:
                candidates.append(profit_take_candidate)
                continue
            signal_card, quote = self._load_live_signal_card(normalized, trade_date=trade_date)
            if signal_card.get("status") != "ok":
                continue
            sell_signal = dict(signal_card.get("sell_signal") or {})
            if not sell_signal.get("ready"):
                continue
            candidates.append(
                AgentCandidate(
                    rank=base_rank + offset,
                    symbol=normalized,
                    code=normalize_a_share_symbol(normalized)[0],
                    name=str(position.get("name") or quote.get("name") or normalized),
                    score=_safe_float(sell_signal.get("score")),
                    confidence=0.78,
                    entry_plan="cancel",
                    suggested_position_pct=0.0,
                    risk_level="high",
                    public_summary="上涨九转 + 高位 RSI + 上轨附近十字星共振，触发对称卖点。",
                    private_thesis=(
                        f"对子涵主策持仓做对称卖出：{normalized} 已出现上涨九转高位结构，"
                        "在未命中分批止盈前，按对称卖点执行兜底退出。"
                    ),
                    metadata={
                        "reversal_signal_live": dict(signal_card),
                        "quote": dict(quote),
                        "position": dict(position),
                    },
                )
            )
        return candidates

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        universe = self._load_selection_universe()
        if not universe:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="子涵主策未找到可扫描的 TDX 日线缓存。",
            )

        screened = self.reversal_engine.screen_buy_candidates(
            universe,
            limit=max(self.selection_pool_size * 3, 24),
        )
        if not screened:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="子涵主策本轮没有发现周线九转 + RSI 极弱的反转候选。",
            )

        candidates = [
            self._build_selection_candidate(
                rank=rank,
                signal_card=signal_card,
                profile=profile,
            )
            for rank, signal_card in enumerate(
                screened[: self.selection_pool_size],
                start=1,
            )
        ]
        ready_count = sum(1 for item in candidates if item.entry_plan == "buy_at_open")
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 周线超跌预筛完成，输出 {len(candidates)} 只候选，"
                f"其中 {ready_count} 只已满足含 MACD 的完整共振。"
            ),
            candidates=candidates,
            private_notes=[
                "子涵主策先扫 TDX 全市场缓存，优先找周线九转 7/8/9 + RSI(2)<=5 的极弱票。",
                "MACD 绿柱缩短已经升格为硬开仓门槛，但候选池仍允许提前监控周线极弱票。",
                "日线下轨附近 + 十字星 + MACD 绿柱缩短为硬买点，review 主要承接隔夜已完成的共振，close_review 才允许今日新闭环。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "screened_symbol_count": len(universe),
                "weekly_gate_count": len(screened),
                "candidate_count": len(candidates),
                "ready_count": ready_count,
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={
                    "selection_mode": "weekly_prefilter_plus_daily_resonance",
                    "sell_logic": "partial_take_15_18_plus_symmetric_fallback",
                },
            ),
        )
        return self._enrich_result_with_behavior(result, store)

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        if selection_result is None or not selection_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="缺少子涵主策 03:00 候选，无法执行 10:00 复看。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REVIEW_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        reviewed: list[AgentCandidate] = []
        for item in selection_result.candidates[: self.review_top_n]:
            signal_card, quote = self._load_live_signal_card(item.symbol, trade_date=trade_date)
            reviewed.append(
                self._build_monitor_candidate(
                    original=item,
                    signal_card=signal_card,
                    quote=quote,
                    profile=profile,
                    phase=REVIEW_PHASE,
                )
            )
        reviewed.extend(
            self._build_sell_candidates(
                trade_date=trade_date,
                base_rank=len(reviewed),
                store=store,
            )
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"10:00 复看完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只，"
                f"卖出候选 {sum(1 for item in reviewed if item.entry_plan == 'cancel')} 只。"
            ),
            candidates=reviewed,
            private_notes=[
                "10:00 主要承接隔夜已闭环的反转信号；四项共振就算齐了，MACD 没有绿柱缩短也不能开仓。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "reviewed_count": len(reviewed),
                "buy_now_count": sum(1 for item in reviewed if item.entry_plan == "buy_now"),
                "cancel_count": sum(1 for item in reviewed if item.entry_plan == "cancel"),
            },
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del selection_result, as_of
        base_candidates = review_result.candidates if review_result and review_result.candidates else []
        surviving = [item for item in base_candidates if item.entry_plan != "cancel"]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="子涵主策没有需要 14:00 预取的候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PREP_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PREP_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        prepared: list[AgentCandidate] = []
        for item in surviving[: self.review_top_n]:
            quote = self._load_quote(item.symbol)
            prepared.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=item.score,
                    confidence=item.confidence,
                    entry_plan="prepared",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=(
                        f"14:00 预取 | 现价 {_price_text(quote.get('price'))} | "
                        f"姿态 {profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；14点已记录实时价，等待尾盘十字星确认。",
                    metadata={**dict(item.metadata), "quote": dict(quote)},
                )
            )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 已整理 {len(prepared)} 只子涵候选等待尾盘确认。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"])],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del selection_result, as_of
        base_candidates = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (review_result.candidates if review_result and review_result.candidates else [])
        )
        if not base_candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="子涵主策没有可供 14:45 再决策的候选。",
            )

        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PHASE,
            store=store,
            refresh_macro=prep_result is None,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        decided: list[AgentCandidate] = []
        for item in base_candidates[: self.review_top_n]:
            signal_card, quote = self._load_live_signal_card(item.symbol, trade_date=trade_date)
            decided.append(
                self._build_monitor_candidate(
                    original=item,
                    signal_card=signal_card,
                    quote=quote,
                    profile=profile,
                    phase=CLOSE_REVIEW_PHASE,
                )
            )
        decided.extend(
            self._build_sell_candidates(
                trade_date=trade_date,
                base_rank=len(decided),
                store=store,
            )
        )
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"14:45 再决策完成，可尾盘买入 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只，"
                f"卖出 {sum(1 for item in decided if item.entry_plan == 'cancel')} 只。"
            ),
            candidates=decided,
            private_notes=[
                "尾盘允许用实时 open/high/low/price 合成临时日 K，判断今天是否形成十字星、下轨附近以及 MACD 绿柱缩短共振。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(
                    1 for item in decided if item.entry_plan == "buy_before_close"
                ),
                "cancel_count": sum(1 for item in decided if item.entry_plan == "cancel"),
            },
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        del as_of
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REFLECTION_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=REFLECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        positions = self._load_open_positions()
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"20:00 复盘完成：当前持仓 {len(positions)} 只；"
                "子涵主策继续记录哪些假反转需要补硬否决。"
            ),
            candidates=[],
            private_notes=[
                "本版本先不内置硬否决，把假反转样本留到 reflection / nudge 再决定是否添加。",
                "卖出已切到 +15% 先减半、+18% 再清余仓，对称卖点只做兜底。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "selection_candidate_count": len(selection_result.candidates) if selection_result else 0,
                "review_buy_count": sum(
                    1 for item in (review_result.candidates if review_result else [])
                    if item.entry_plan == "buy_now"
                ),
                "close_buy_count": sum(
                    1 for item in (close_review_result.candidates if close_review_result else [])
                    if item.entry_plan == "buy_before_close"
                ),
                "position_count": len(positions),
            },
            metadata=self._build_intel_metadata(
                phase=REFLECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={
                    "hard_veto_mode": "reflection_log_only",
                    "profit_take_mode": "partial_take_15_18",
                    "position_symbols": [str(item.get("symbol") or "") for item in positions],
                },
            ),
        )
        return self._enrich_result_with_behavior(result, store)

    def run_intraday_check(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        quota: Any | None = None,
    ) -> AgentPhaseResult:
        result = super().run_intraday_check(
            trade_date=trade_date,
            store=store,
            quota=quota,
        )
        if result.status != "ok":
            return result

        positions = self._load_open_positions()
        profit_state = self._sync_profit_take_state(positions=positions, store=store)
        profit_candidates: list[AgentCandidate] = []
        for position in positions:
            symbol = normalize_a_share_symbol(str(position.get("symbol") or ""))[2]
            candidate = self._build_profit_take_candidate(
                position=position,
                state=profit_state.get(symbol),
                rank=len(result.candidates) + len(profit_candidates) + 1,
            )
            if candidate is not None:
                profit_candidates.append(candidate)

        if not profit_candidates:
            result.metrics["profit_take_count"] = 0
            result.metadata["profit_take_count"] = 0
            result.metadata["profit_take_mode"] = "partial_take_15_18"
            return result

        result.candidates = self._merge_intraday_profit_takes(
            base_candidates=result.candidates,
            profit_candidates=profit_candidates,
        )
        actionable_count = sum(1 for item in result.candidates if item.entry_plan == "cancel")
        result.public_summary = (
            f"盘中自治完成，监控 {len(result.metadata.get('watched_symbols') or [])} 只，"
            f"触发 {actionable_count} 个减仓/取消动作，其中止盈 {len(profit_candidates)} 个。"
        )
        result.metrics["profit_take_count"] = len(profit_candidates)
        result.metadata["actionable_count"] = actionable_count
        result.metadata["profit_take_count"] = len(profit_candidates)
        result.metadata["profit_take_mode"] = "partial_take_15_18"
        return result

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del as_of
        snapshot = self._load_single_stock_snapshot(stock)
        bars = self._load_symbol_bars(snapshot.symbol)
        signal_card = self.reversal_engine.evaluate_symbol(
            snapshot.symbol,
            bars,
            live_quote=snapshot.quote if snapshot.quote else None,
            trade_date=trade_date,
        )
        if signal_card.get("status") != "ok":
            return self._build_single_stock_analysis(
                snapshot=snapshot,
                trade_date=trade_date,
                stance="error",
                conclusion="数据不足，子涵主策暂时无法完成该票的反转判断。",
                brief_reason=f"signal_status={signal_card.get('status')}",
                risk_warning="缺少足够日线/周线数据。",
                confidence=0.0,
                score=0.0,
                metadata={"signal_status": signal_card.get("status")},
                status="error",
            )

        buy_signal = dict(signal_card.get("buy_signal") or {})
        sell_signal = dict(signal_card.get("sell_signal") or {})
        weekly = dict(signal_card.get("weekly") or {})
        daily = dict(signal_card.get("daily") or {})
        macd_green_shrinking = self._macd_green_shrinking(signal_card)
        macd_buy_ready = self._buy_ready_with_macd(signal_card)
        stance = "watch"
        conclusion = "周线超跌门槛已接近，但还没形成完整买点。"
        if macd_buy_ready:
            stance = "bullish"
            conclusion = "周线超跌 + 日线共振闭环且 MACD 绿柱缩短，子涵主策偏多。"
        elif bool(buy_signal.get("ready")):
            stance = "watch"
            conclusion = "四项共振已到，但 MACD 绿柱还没缩短，先不按子涵主策开仓。"
        elif bool(sell_signal.get("ready")):
            stance = "bearish"
            conclusion = "对子涵主策而言，当前更像对称卖点而不是买点。"
        elif not weekly.get("buy_gate"):
            stance = "cautious"
            conclusion = "连周线九转与 RSI 极弱门槛都没到，先不按子涵主策介入。"

        reason = (
            f"周线九转下跌 {weekly.get('nine_turn_down_count')}，"
            f"上涨 {weekly.get('nine_turn_up_count')}；"
            f"RSI(2)={_safe_float(weekly.get('primary_rsi')):.2f}；"
            f"下轨距离 {_safe_float(dict(daily.get('boll') or {}).get('near_lower_pct')) * 100:.2f}%；"
            f"十字星 {'是' if dict(daily.get('doji') or {}).get('is_doji') else '否'}；"
            f"MACD 绿柱缩短 {'是' if macd_green_shrinking else '否'}。"
        )
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason=reason,
            risk_warning=self._common_single_stock_risk_warning(snapshot),
            confidence=_clamp(0.3 + _safe_float(buy_signal.get("score")) / 100.0 * 0.6, 0.0, 0.92),
            score=_safe_float(buy_signal.get("score")),
            metadata={
                "signal_card": dict(signal_card),
                "quote": snapshot.quote,
                "context_summary": snapshot.context_summary,
            },
        )


class ChainAnalystAgent(BaseMainSelectionAgent):
    def __init__(
        self,
        *,
        agent_id: str = "chain",
        agent_name: str = "资讯流主策",
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        runtime_root: str | Path | None = None,
        quote_provider: Any | None = None,
        screener_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        max_narratives: int = 2,
        max_candidates_per_narrative: int = 2,
        open_confidence_threshold: float = 0.78,
    ) -> None:
        super().__init__(
            agent_id=agent_id,
            agent_name=agent_name,
            mechanism="chain",
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.chain_runtime_root = Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT.parent
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.screener_provider = screener_provider or TonghuashunScreenerProvider()
        self.stock_context_getter = stock_context_getter
        self.max_narratives = max(1, int(max_narratives))
        self.max_candidates_per_narrative = max(1, int(max_candidates_per_narrative))
        self.open_confidence_threshold = float(open_confidence_threshold)
        self.tencent_news_cli = TencentNewsCLI()
        self.news_analyzer = NewsSentimentAnalyzer() if NewsSentimentAnalyzer is not None else None

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        etf_weight = 0.25 if phase in (SELECTION_PHASE, REFLECTION_PHASE) else 0.1
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.9,
            etf_weight=etf_weight,
            board_weight=0.65,
        )
        decisions: list[dict[str, Any]] = []
        for item in intel_context.get("observations", []) or []:
            source = str(item.get("source") or "")
            bias = _safe_float(item.get("bias"))
            decision = "observe_only"
            effect = "narrative_priority"
            if source.startswith("board:"):
                decision = "accepted" if abs(bias) >= 1.0 else "observe_only"
                effect = "narrative_focus"
            elif source in {"treasury_yield", "polymarket"}:
                decision = "discounted"
                effect = "risk"
            elif source == "sse_etf_tracker":
                decision = "discounted"
                effect = "position_size"
            decisions.append(
                {
                    "source": source,
                    "freshness": item.get("freshness"),
                    "decision": decision,
                    "effect": effect,
                    "note": item.get("summary"),
                }
            )
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"产业链姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def _analyst(self) -> ChainAnalyst:
        return ChainAnalyst(self.chain_runtime_root)

    def _request_store(self) -> ChainDataRequestStore:
        return ChainDataRequestStore(self.chain_runtime_root)

    def uses_dynamic_schedule(self) -> bool:
        return True

    def dynamic_auto_max_steps(self) -> int:
        return 4

    def dynamic_schedule_grace(
        self,
        *,
        trade_date: str,
        next_phase: str,
        now: datetime,
        next_run_at: datetime,
        store: AgentRuntimeStore,
    ) -> timedelta:
        del trade_date, next_run_at, store
        local_time = now.astimezone().timetz().replace(tzinfo=None)
        if next_phase not in {REVIEW_PHASE, CLOSE_REVIEW_PREP_PHASE, CLOSE_REVIEW_PHASE}:
            return timedelta(0)
        if local_time >= time(14, 45):
            return timedelta(minutes=15)
        if local_time >= time(14, 30):
            return timedelta(minutes=8)
        return timedelta(0)

    def resolve_dynamic_phase(
        self,
        *,
        trade_date: str,
        now: datetime,
        store: AgentRuntimeStore,
    ) -> str | None:
        state = store.load_agent_schedule_state(self.agent_id, trade_date)
        if not state:
            return SELECTION_PHASE
        current = now.astimezone()
        raw_status = str(state.get("status") or "").strip().lower()
        raw_current_phase = str(state.get("current_phase") or state.get("phase") or "").strip().lower()
        current_phase = PHASE_ALIAS.get(raw_current_phase, raw_current_phase)
        if raw_status == "error" and current_phase in {SELECTION_PHASE, REVIEW_PHASE, CLOSE_REVIEW_PREP_PHASE}:
            retry_at = self._selection_retry_run_time(trade_date, as_of=current)
            if retry_at is not None:
                next_run_at = _parse_iso_datetime(state.get("next_run_at"))
                effective_next_run_at = next_run_at or retry_at
                if current < effective_next_run_at.astimezone():
                    return None
                return SELECTION_PHASE
            if current_phase != REFLECTION_PHASE:
                return REFLECTION_PHASE
        raw_next_phase = str(state.get("next_phase") or "").strip().lower()
        next_phase = PHASE_ALIAS.get(raw_next_phase, raw_next_phase)
        if not next_phase:
            return None
        next_run_at = _parse_iso_datetime(state.get("next_run_at"))
        if next_run_at is not None and current < next_run_at.astimezone():
            grace = self.dynamic_schedule_grace(
                trade_date=trade_date,
                next_phase=next_phase,
                now=current,
                next_run_at=next_run_at,
                store=store,
            )
            if current + grace < next_run_at.astimezone():
                return None
        return next_phase

    def _chain_data_cache_root(self) -> Path:
        path = self.chain_runtime_root / "chain_data"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _resolve_internal_chain_request(
        self,
        data_type: str,
        params: Mapping[str, Any],
    ) -> dict[str, Any]:
        query = str(params.get("query") or params.get("narrative") or "").strip()
        limit = int(params.get("limit") or 50)
        if data_type in {"ths_industry_stock_list", "ths_concept_list"}:
            if not query:
                raise ValueError(f"{data_type} 缺少 query")
            return self.screener_provider.search_by_query(query, limit=limit)
        if data_type == "ths_code_lookup":
            if not query:
                raise ValueError("ths_code_lookup 缺少 query")
            return self.screener_provider.lookup_codes(query)
        raise ValueError(f"内部暂不支持的数据类型: {data_type}")

    def _serialize_data_request(
        self,
        record: Any,
        *,
        status: str,
        cache_path: Path | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "request_id": str(getattr(record, "request_id", "") or ""),
            "data_type": str(getattr(record, "data_type", "") or ""),
            "status": status,
            "priority": str(getattr(record, "priority", "") or "medium"),
            "params": dict(getattr(record, "params", {}) or {}),
            "notes": str(getattr(record, "notes", "") or ""),
            "requested_by": str(getattr(record, "requested_by", self.agent_id) or self.agent_id),
            "source": "chain_internal_fetch" if status == "fulfilled" else "chain_request_store",
        }
        if cache_path is not None:
            payload["cache_path"] = str(cache_path)
        if error:
            payload["error"] = error
        return payload

    def _selection_retry_run_time(
        self,
        trade_date: str,
        *,
        as_of: datetime,
    ) -> datetime | None:
        local_time = as_of.timetz().replace(tzinfo=None)
        if local_time >= time(15, 0):
            return None
        delay = timedelta(minutes=8)
        if local_time < time(14, 0):
            delay = timedelta(minutes=45)
        elif local_time < time(14, 40):
            delay = timedelta(minutes=20)
        next_run_at = as_of + delay
        if next_run_at >= _trade_datetime(trade_date, time(15, 0), reference=as_of):
            return None
        return next_run_at

    def _reflection_run_time(
        self,
        trade_date: str,
        *,
        as_of: datetime,
    ) -> datetime:
        target = _trade_datetime(trade_date, time(20, 5), reference=as_of)
        if as_of >= target:
            return as_of + timedelta(minutes=1)
        return target

    def _ready_next_schedule(
        self,
        *,
        phase: str,
        trade_date: str,
        as_of: datetime,
        keep_searching: bool = False,
    ) -> tuple[str | None, datetime | None]:
        local_time = as_of.timetz().replace(tzinfo=None)
        if phase == SELECTION_PHASE:
            if local_time >= time(15, 0):
                return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
            if local_time < time(9, 55):
                return REVIEW_PHASE, _trade_datetime(trade_date, time(10, 5), reference=as_of)
            if local_time < time(14, 35):
                return REVIEW_PHASE, as_of + timedelta(minutes=20)
            if local_time < time(14, 55):
                return REVIEW_PHASE, as_of + timedelta(minutes=5)
            return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
        if phase == REVIEW_PHASE:
            if keep_searching:
                retry_at = self._selection_retry_run_time(trade_date, as_of=as_of)
                if retry_at is None:
                    return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
                return SELECTION_PHASE, retry_at
            if local_time >= time(15, 0):
                return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
            if local_time < time(14, 0):
                return CLOSE_REVIEW_PREP_PHASE, _trade_datetime(trade_date, time(14, 5), reference=as_of)
            if local_time < time(14, 42):
                return CLOSE_REVIEW_PREP_PHASE, as_of + timedelta(minutes=10)
            if local_time < time(14, 57):
                return CLOSE_REVIEW_PREP_PHASE, as_of + timedelta(minutes=3)
            return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
        if phase == CLOSE_REVIEW_PREP_PHASE:
            if keep_searching:
                retry_at = self._selection_retry_run_time(trade_date, as_of=as_of)
                if retry_at is None:
                    return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
                return SELECTION_PHASE, retry_at
            if local_time >= time(15, 0):
                return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
            if local_time < time(14, 40):
                return CLOSE_REVIEW_PHASE, _trade_datetime(trade_date, time(14, 45), reference=as_of)
            if local_time < time(14, 57):
                return CLOSE_REVIEW_PHASE, as_of + timedelta(minutes=3)
            return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
        if phase == CLOSE_REVIEW_PHASE:
            return REFLECTION_PHASE, self._reflection_run_time(trade_date, as_of=as_of)
        return None, None

    def _apply_chain_schedule(
        self,
        result: AgentPhaseResult,
        *,
        next_phase: str | None,
        next_run_at: datetime | None,
        blocking_reason: str | None = None,
        data_requests: Sequence[Mapping[str, Any]] | None = None,
        required_inputs: Sequence[str] | None = None,
    ) -> AgentPhaseResult:
        result.current_phase = result.phase
        result.next_phase = next_phase
        result.next_run_at = _iso_from_datetime(next_run_at)
        result.blocking_reason = blocking_reason
        result.data_requests = [dict(item) for item in data_requests or []]
        result.required_inputs = _dedup_strings(required_inputs or [])
        return result

    def _chain_blocked_result(
        self,
        *,
        trade_date: str,
        phase: str,
        summary: str,
        as_of: datetime,
        next_phase: str | None,
        blocking_reason: str,
        data_requests: Sequence[Mapping[str, Any]] | None = None,
        required_inputs: Sequence[str] | None = None,
    ) -> AgentPhaseResult:
        next_run_at: datetime | None = None
        if next_phase == SELECTION_PHASE:
            next_run_at = self._selection_retry_run_time(trade_date, as_of=as_of)
        elif next_phase == REFLECTION_PHASE:
            next_run_at = self._reflection_run_time(trade_date, as_of=as_of)
        elif next_phase is not None:
            _, next_run_at = self._ready_next_schedule(
                phase=phase,
                trade_date=trade_date,
                as_of=as_of,
            )
        return self._blocked_result(
            trade_date=trade_date,
            phase=phase,
            summary=summary,
            next_phase=next_phase,
            next_run_at=_iso_from_datetime(next_run_at),
            blocking_reason=blocking_reason,
            data_requests=data_requests,
            required_inputs=required_inputs,
        )

    def _error_result(
        self,
        *,
        trade_date: str,
        phase: str,
        error: Exception,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        current = (as_of or _now_local()).astimezone()
        retry_phase: str | None = None
        retry_at: datetime | None = None
        if phase in {SELECTION_PHASE, REVIEW_PHASE, CLOSE_REVIEW_PREP_PHASE}:
            retry_at = self._selection_retry_run_time(trade_date, as_of=current)
            retry_phase = SELECTION_PHASE if retry_at is not None else REFLECTION_PHASE
        elif phase == CLOSE_REVIEW_PHASE:
            retry_phase = REFLECTION_PHASE
        summary = f"{phase} 执行失败，已降级保留其他 Agent 结果。"
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=phase,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="error",
            public_summary=summary,
            private_notes=[str(error)],
            metadata={"mechanism": self.mechanism, "error": str(error)},
            current_phase=phase,
            next_phase=retry_phase,
            next_run_at=_iso_from_datetime(retry_at if retry_phase == SELECTION_PHASE else (self._reflection_run_time(trade_date, as_of=current) if retry_phase == REFLECTION_PHASE else None)),
            blocking_reason=str(error),
        )

    def _flatten_texts(self, value: Any) -> list[str]:
        texts: list[str] = []
        if isinstance(value, Mapping):
            for item in value.values():
                texts.extend(self._flatten_texts(item))
            return texts
        if isinstance(value, (list, tuple, set)):
            for item in value:
                texts.extend(self._flatten_texts(item))
            return texts
        if isinstance(value, str):
            text = value.strip()
            if text:
                texts.append(text)
        return texts

    def _fetch_tencent_news_bundle(self) -> dict[str, Any]:
        try:
            return self.tencent_news_cli.fetch_market_bundle(search_limit=3)
        except Exception as exc:
            return {"status": "error", "items": [], "error": str(exc)}

    def _fetch_single_stock_news_bundle(
        self,
        snapshot: SingleStockSnapshot,
    ) -> dict[str, Any]:
        if self.news_analyzer is None:
            return {"status": "error", "items": [], "error": "news_analyzer_unavailable"}
        try:
            items = self.news_analyzer.search_stock_news(
                snapshot.code,
                snapshot.name,
                extra_topics=["军工", "大飞机", "订单", "业绩"],
                num_results=3,
            )
        except Exception as exc:
            return {"status": "error", "items": [], "error": str(exc)}
        return {
            "status": "ok" if items else "empty",
            "items": [
                {
                    "title": item.title,
                    "summary": item.content,
                    "source": item.source,
                    "publish_time": item.published_date,
                    "url": item.url,
                    "feed": "stock_search",
                }
                for item in items
            ],
        }

    def _is_market_relevant_news_text(self, text: str) -> bool:
        normalized = str(text or "").strip()
        if not normalized:
            return False
        primary_keywords = (
            "算力", "服务器", "光模块", "机器人", "半导体", "芯片", "光伏", "储能", "低空", "无人机",
            "铜缆", "连接器", "固态电池", "AI4S", "AIDC", "HBM", "电解质", "石英砂", "逆变器",
            "减速器", "伺服", "丝杠", "先进封装", "eVTOL", "脑机", "脑机接口", "BCI", "脑电",
        )
        support_keywords = ("景气", "扩产", "投产", "涨价", "订单", "概念", "板块", "材料", "设备")
        deny_keywords = (
            "乌军", "导弹", "袭击", "冲突", "地震", "外交部", "总统", "克里米亚", "航班",
            "共享单车", "过户", "汽车被盗", "事故", "文旅", "明星", "演唱会", "体育", "海关",
            "零关税", "非洲建交国", "外贸起势", "车主", "国务院新闻办公室",
        )
        if any(keyword in normalized for keyword in deny_keywords):
            return False
        if any(keyword in normalized for keyword in primary_keywords):
            return True
        return any(keyword in normalized for keyword in support_keywords) and (
            "公司" in normalized or "企业" in normalized or "厂商" in normalized
        )

    def _collect_narrative_texts(self, intel_context: Mapping[str, Any]) -> list[str]:
        texts: list[str] = []
        texts.extend(self._flatten_texts(intel_context.get("macro_snapshot") or {}))
        board_payload = dict(intel_context.get("board_payload") or {})
        for note in (board_payload.get("notes") or {}).values():
            texts.extend(self._flatten_texts(note.get("content")))
        for item in intel_context.get("observations", []) or []:
            texts.extend(self._flatten_texts(item.get("summary")))
        news_bundle = self._fetch_tencent_news_bundle()
        for item in news_bundle.get("items", []) or []:
            title = str(item.get("title") or "").strip()
            summary = str(item.get("summary") or "").strip()
            source = str(item.get("source") or "").strip()
            line = " | ".join(part for part in [title, summary, f"来源:{source}" if source else ""] if part)
            if line and self._is_market_relevant_news_text(line):
                texts.append(line)
        return _dedup_strings(texts)

    def _collect_single_stock_narrative_texts(
        self,
        intel_context: Mapping[str, Any],
        snapshot: SingleStockSnapshot,
    ) -> list[str]:
        texts: list[str] = []
        texts.extend(self._flatten_texts(intel_context.get("macro_snapshot") or {}))
        board_payload = dict(intel_context.get("board_payload") or {})
        for note in (board_payload.get("notes") or {}).values():
            texts.extend(self._flatten_texts(note.get("content")))
        for item in intel_context.get("observations", []) or []:
            texts.extend(self._flatten_texts(item.get("summary")))
        news_bundle = self._fetch_single_stock_news_bundle(snapshot)
        for item in news_bundle.get("items", []) or []:
            title = str(item.get("title") or "").strip()
            summary = str(item.get("summary") or "").strip()
            source = str(item.get("source") or "").strip()
            line = " | ".join(part for part in [title, summary, f"来源:{source}" if source else ""] if part)
            if line:
                texts.append(line)
        return _dedup_strings(texts)

    def _load_live_snapshot(self, code: str) -> dict[str, Any]:
        symbol = _symbol_with_market(code)
        quote = {}
        try:
            quote = self.quote_provider.get_quotes([symbol]).get(symbol, {})
        except Exception as exc:
            quote = {"error": str(exc), "price": None, "percent_change": 0.0}
        context_summary = _read_context_signal_summary(code, self.stock_context_getter)
        return {
            "symbol": symbol,
            "price": quote.get("price"),
            "percent_change": quote.get("percent_change") or 0.0,
            "quote": quote,
            "context_summary": context_summary,
            "bullish_count": context_summary.get("bullish_count", 0),
            "risk_count": context_summary.get("risk_count", 0),
        }

    def _build_candidates_from_analyses(
        self,
        analyses: Sequence[Mapping[str, Any]],
        *,
        profile: Mapping[str, Any],
        phase: str,
    ) -> list[AgentCandidate]:
        candidates: list[AgentCandidate] = []
        for analysis in analyses:
            chain_name = str(analysis.get("chain_name") or analysis.get("chain_id") or "")
            node = dict(analysis.get("top_node") or {})
            related_codes = [str(item) for item in analysis.get("related_codes", []) or []]
            for code in related_codes[: self.max_candidates_per_narrative]:
                live = self._load_live_snapshot(code)
                rank = len(candidates) + 1
                confidence = _safe_float(analysis.get("confidence"))
                entry_plan = "review_at_1000"
                position_pct = 0.0
                if (
                    rank == 1
                    and phase == SELECTION_PHASE
                    and confidence >= self.open_confidence_threshold
                    and profile.get("posture") != "defensive"
                ):
                    entry_plan = "buy_at_open"
                    position_pct = round(0.18 * _safe_float(profile.get("position_multiplier"), 1.0), 4)
                elif phase == SELECTION_PHASE:
                    position_pct = 0.10
                risk_level = "low" if confidence >= 0.8 else ("medium" if confidence >= 0.65 else "high")
                candidates.append(
                    AgentCandidate(
                        rank=rank,
                        symbol=str(live.get("symbol") or _symbol_with_market(code)),
                        code=str(code),
                        name=f"{node.get('label') or chain_name} {code}",
                        score=round(confidence * 100.0, 2),
                        confidence=confidence,
                        entry_plan=entry_plan,
                        suggested_position_pct=position_pct,
                        risk_level=risk_level,
                        public_summary=(
                            f"{chain_name}{' [实验]' if analysis.get('experimental') else ''} → {node.get('label')} | "
                            f"议价权置信度 {confidence:.2f}"
                        ),
                        private_thesis=str(analysis.get("reason") or ""),
                        review_required=entry_plan == "review_at_1000",
                        metadata={
                            "chain_id": analysis.get("chain_id"),
                            "chain_name": chain_name,
                            "narrative": analysis.get("narrative"),
                            "matched_keywords": list(analysis.get("matched_keywords") or []),
                            "top_node_label": node.get("label"),
                            "top_node_industry_code": node.get("industry_code"),
                            "live_snapshot": live,
                            "intel_posture": profile.get("posture"),
                            "chain_analysis": dict(analysis),
                            "library_source": analysis.get("library_source") or "official",
                            "experimental": bool(analysis.get("experimental")),
                        },
                    )
                )
        return candidates

    def _ensure_analysis_requests(
        self,
        analyses: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        store = self._request_store()
        request_items: list[dict[str, Any]] = []
        cache_root = self._chain_data_cache_root()
        for analysis in analyses:
            notes = f"{analysis.get('chain_name')} 叙事需要补充数据验证议价权。"
            for data_type in analysis.get("missing_data_types", []) or []:
                record = store.ensure_request(
                    requested_by=self.agent_id,
                    data_type=str(data_type),
                    params={
                        "query": analysis.get("chain_name"),
                        "narrative": analysis.get("narrative"),
                        "chain_id": analysis.get("chain_id"),
                    },
                    priority="high" if str(data_type).startswith("ths_") else "medium",
                    notes=notes,
                )
                try:
                    payload = self._resolve_internal_chain_request(record.data_type, record.params)
                    cache_path = cache_root / f"{record.request_id}.json"
                    cache_path.write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    store.mark_fulfilled(
                        record.request_id,
                        notes=f"{record.notes} | cache={cache_path}".strip(" |"),
                    )
                    request_items.append(
                        self._serialize_data_request(
                            record,
                            status="fulfilled",
                            cache_path=cache_path,
                        )
                    )
                except Exception as exc:
                    request_items.append(
                        self._serialize_data_request(
                            record,
                            status="pending",
                            error=str(exc),
                        )
                    )
        return request_items

    def _pending_blocking_requests(
        self,
        data_requests: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        blocking: list[dict[str, Any]] = []
        for item in data_requests:
            if str(item.get("status") or "") != "pending":
                continue
            if str(item.get("data_type") or "").startswith("ths_"):
                blocking.append(dict(item))
        return blocking

    def _analyze_current_narratives(
        self,
        *,
        intel_context: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        analyst = self._analyst()
        narrative_texts = self._collect_narrative_texts(intel_context)
        analyst.update_candidate_chains_from_texts(narrative_texts)
        narratives = analyst.extract_narratives(narrative_texts)[: self.max_narratives]
        analyses: list[dict[str, Any]] = []
        seen_chain_ids: set[str] = set()
        for narrative in narratives:
            try:
                analysis = analyst.analyze_narrative(narrative).to_dict()
            except Exception:
                continue
            chain_id = str(analysis.get("chain_id") or "")
            if not chain_id or chain_id in seen_chain_ids:
                continue
            seen_chain_ids.add(chain_id)
            analyses.append(analysis)
        return analyses

    def _find_stock_chain_matches(
        self,
        code: str,
    ) -> list[dict[str, Any]]:
        library = self._analyst().load_chain_library()
        matches: list[dict[str, Any]] = []
        for chain in library.values():
            for node in chain.get("nodes", []) or []:
                stock_codes = [
                    str(item).strip()
                    for item in node.get("stock_codes", []) or []
                    if str(item).strip()
                ]
                if code not in stock_codes:
                    continue
                matches.append(
                    {
                        "chain_id": str(chain.get("chain_id") or ""),
                        "chain_name": str(chain.get("chain_name") or chain.get("chain_id") or ""),
                        "library_source": str(chain.get("library_source") or "official"),
                        "experimental": bool(chain.get("experimental")),
                        "node": dict(node),
                    }
                )
        matches.sort(
            key=lambda item: _safe_float((item.get("node") or {}).get("pricing_power_score")),
            reverse=True,
        )
        return matches

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentSingleStockAnalysis:
        del as_of
        snapshot = self._load_single_stock_snapshot(stock)
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        analyst = self._analyst()
        narrative_texts = self._collect_single_stock_narrative_texts(intel_context, snapshot)
        analyst.update_candidate_chains_from_texts(narrative_texts)
        narratives = analyst.extract_narratives(narrative_texts)[: self.max_narratives]
        analyses: list[dict[str, Any]] = []
        seen_chain_ids: set[str] = set()
        for narrative in narratives:
            try:
                analysis = analyst.analyze_narrative(narrative).to_dict()
            except Exception:
                continue
            chain_id = str(analysis.get("chain_id") or "")
            if not chain_id or chain_id in seen_chain_ids:
                continue
            seen_chain_ids.add(chain_id)
            analyses.append(analysis)
        matches = self._find_stock_chain_matches(snapshot.code)
        bullish_count = int(snapshot.context_summary.get("bullish_count") or 0)
        risk_count = int(snapshot.context_summary.get("risk_count") or 0)

        matched_analysis: dict[str, Any] | None = None
        preferred_match: dict[str, Any] | None = matches[0] if matches else None
        chain_ids = {str(item.get("chain_id") or "") for item in matches}
        for analysis in analyses:
            analysis_chain_id = str(analysis.get("chain_id") or "")
            related_codes = [str(item) for item in analysis.get("related_codes", []) or []]
            if snapshot.code in related_codes or analysis_chain_id in chain_ids:
                matched_analysis = dict(analysis)
                if matches:
                    preferred_match = next(
                        (
                            item
                            for item in matches
                            if str(item.get("chain_id") or "") == analysis_chain_id
                        ),
                        preferred_match,
                    )
                break

        stance = "cautious"
        conclusion = "当前资讯流主策还没把它识别成核心议价权机会，先谨慎观察。"
        confidence = 0.22 + max(_safe_float(snapshot.context_summary.get("score")), 0.0) / 40.0
        score = _safe_float(snapshot.context_summary.get("score"))
        reason_parts = [f"资讯姿态 {profile['posture']}"]
        risk_extra: list[str] = []
        metadata: dict[str, Any] = {
            "intel_posture": profile["posture"],
            "quote": snapshot.quote,
            "context_summary": snapshot.context_summary,
            "narrative_count": len(analyses),
        }

        if matched_analysis is not None:
            top_node = dict(matched_analysis.get("top_node") or {})
            chain_name = str(matched_analysis.get("chain_name") or matched_analysis.get("chain_id") or "")
            confidence = _safe_float(matched_analysis.get("confidence"))
            score = round(confidence * 100.0, 2)
            if (
                confidence >= self.open_confidence_threshold
                and profile["posture"] != "defensive"
                and risk_count <= bullish_count + 1
            ):
                stance = "bullish"
                conclusion = "当前市场叙事已经落到这条产业链上，维持偏多跟踪。"
            elif confidence >= 0.65:
                stance = "watch"
                conclusion = "它处在当前叙事链上，但更适合观察确认而不是直接下强判断。"
            reason_parts.extend(
                [
                    f"当前叙事命中 {chain_name}",
                    f"对应节点 {top_node.get('label') or '未知节点'}",
                    f"议价权置信度 {confidence:.2f}",
                    (
                        f"关键词 {', '.join(matched_analysis.get('matched_keywords', []) or [])}"
                        if matched_analysis.get("matched_keywords")
                        else ""
                    ),
                ]
            )
            missing_types = [
                str(item) for item in matched_analysis.get("missing_data_types", []) or []
            ]
            if missing_types:
                risk_extra.append(f"仍缺少 {', '.join(missing_types)} 验证")
            metadata.update(
                {
                    "chain_id": matched_analysis.get("chain_id"),
                    "chain_name": chain_name,
                    "matched_keywords": list(matched_analysis.get("matched_keywords") or []),
                    "top_node_label": top_node.get("label"),
                    "library_source": matched_analysis.get("library_source") or "official",
                    "experimental": bool(matched_analysis.get("experimental")),
                    "missing_data_types": missing_types,
                    "narrative": matched_analysis.get("narrative"),
                }
            )
        elif preferred_match is not None:
            node = dict(preferred_match.get("node") or {})
            pricing_power = _safe_float(node.get("pricing_power_score"))
            confidence = _clamp(0.26 + pricing_power * 0.55, 0.18, 0.84)
            score = round(pricing_power * 100.0, 2)
            if pricing_power >= 0.8 and bullish_count >= risk_count:
                stance = "watch"
                conclusion = "它属于高议价权节点，但当前市场叙事还没明确聚焦过来。"
            reason_parts.extend(
                [
                    f"产业链库命中 {preferred_match.get('chain_name')}",
                    f"对应节点 {node.get('label') or '未知节点'}",
                    f"节点议价权分 {pricing_power:.2f}",
                    "但当前市场叙事未明显聚焦到这条链",
                ]
            )
            risk_extra.append("当前叙事尚未聚焦到该节点")
            metadata.update(
                {
                    "chain_id": preferred_match.get("chain_id"),
                    "chain_name": preferred_match.get("chain_name"),
                    "top_node_label": node.get("label"),
                    "library_source": preferred_match.get("library_source"),
                    "experimental": bool(preferred_match.get("experimental")),
                }
            )
        else:
            if analyses:
                narrative_names = _dedup_strings(
                    str(item.get("chain_name") or item.get("chain_id") or "")
                    for item in analyses
                )
                reason_parts.append(
                    f"当前市场叙事更偏向 {', '.join(narrative_names[:2])}"
                )
            else:
                reason_parts.append("当前没有足够明确的市场产业链叙事")
            if risk_count > bullish_count or snapshot.percent_change <= -5.0:
                stance = "bearish"
                conclusion = "资讯流和个股状态都不占优，暂不适合按 chain 主策看多。"
            risk_extra.append("不在当前高议价权节点映射里")

        if snapshot.price is not None:
            reason_parts.append(
                f"现价 {_price_text(snapshot.price)}，涨跌 {_percent_text(snapshot.percent_change)}"
            )
        risk_warning = self._common_single_stock_risk_warning(snapshot, extra=risk_extra)
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason="；".join(_dedup_strings(reason_parts)),
            risk_warning=risk_warning,
            confidence=confidence,
            score=score,
            metadata=metadata,
        )

    def run_selection(
        self,
        *,
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        current = (as_of or _now_local()).astimezone()
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        analyses = self._analyze_current_narratives(intel_context=intel_context)
        if not analyses:
            next_phase = (
                SELECTION_PHASE
                if self._selection_retry_run_time(trade_date, as_of=current)
                else REFLECTION_PHASE
            )
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="当前未识别到可拆解的市场产业链叙事，暂不进入后续交易阶段。",
                as_of=current,
                next_phase=next_phase,
                blocking_reason="缺少足够明确的产业链叙事输入。",
                required_inputs=["新的市场相关叙事", "更多市场资讯"],
            )

        data_requests = self._ensure_analysis_requests(analyses)
        pending_blockers = self._pending_blocking_requests(data_requests)
        candidates = self._build_candidates_from_analyses(
            analyses,
            profile=profile,
            phase=SELECTION_PHASE,
        )
        if not candidates:
            next_phase = (
                SELECTION_PHASE
                if self._selection_retry_run_time(trade_date, as_of=current)
                else REFLECTION_PHASE
            )
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="产业链叙事已识别，但暂未形成可执行候选，继续停留在 selection。",
                as_of=current,
                next_phase=next_phase,
                blocking_reason="缺少可执行候选，不能进入 review。",
                data_requests=data_requests,
                required_inputs=["候选股票映射", "更多产业链上下文"],
            )

        _chain_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"selection 完成：拆解 {len(analyses)} 条叙事，锁定 {len(candidates)} 只议价权候选。"
            ),
            candidates=candidates,
            private_notes=[
                f"命中叙事: {', '.join(item.get('chain_name') or '' for item in analyses)}",
                str(intel_eval["summary"]),
            ],
            metrics={
                "narrative_count": len(analyses),
                "candidate_count": len(candidates),
                "pending_request_count": len(pending_blockers),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={
                    "chain_analyses": analyses,
                    "chain_request_ids": [item.get("request_id") for item in data_requests if item.get("request_id")],
                    "candidate_chain_count": sum(1 for item in analyses if item.get("library_source") == "candidate"),
                },
            ),
            data_requests=data_requests,
            required_inputs=_dedup_strings(
                item.get("data_type") for item in pending_blockers
            ),
        )
        analyst = self._analyst()
        for analysis in analyses:
            analyst.append_observation(
                str(analysis.get("chain_id") or "unknown"),
                event="selection_used",
                payload={
                    "trade_date": trade_date,
                    "library_source": analysis.get("library_source") or "official",
                    "experimental": bool(analysis.get("experimental")),
                    "confidence": analysis.get("confidence"),
                },
            )
        _chain_result = self._enrich_result_with_behavior(_chain_result, store)
        if pending_blockers:
            blocker_types = _dedup_strings(item.get("data_type") for item in pending_blockers)
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary=(
                    f"已识别 {len(analyses)} 条叙事和 {len(candidates)} 只候选，"
                    f"但仍缺少 {', '.join(blocker_types)}，暂不进入 review。"
                ),
                as_of=current,
                next_phase=(
                    SELECTION_PHASE
                    if self._selection_retry_run_time(trade_date, as_of=current)
                    else REFLECTION_PHASE
                ),
                blocking_reason="内部同花顺补数仍未完成，交易阶段继续等待。",
                data_requests=data_requests,
                required_inputs=blocker_types,
            )
        next_phase, next_run_at = self._ready_next_schedule(
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            as_of=current,
        )
        return self._apply_chain_schedule(
            _chain_result,
            next_phase=next_phase,
            next_run_at=next_run_at,
            data_requests=data_requests,
        )

    def run_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        current = (as_of or _now_local()).astimezone()
        if (
            selection_result is None
            or selection_result.status in {"blocked", "skipped"}
            or not selection_result.candidates
        ):
            blocking_reason = (
                selection_result.blocking_reason
                if selection_result is not None and selection_result.blocking_reason
                else "缺少可用 selection 结果。"
            )
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="review 未执行：selection 结果尚未准备好，先回到 selection 补足前置条件。",
                as_of=current,
                next_phase=(
                    SELECTION_PHASE
                    if self._selection_retry_run_time(trade_date, as_of=current)
                    else REFLECTION_PHASE
                ),
                blocking_reason=blocking_reason,
                data_requests=(selection_result.data_requests if selection_result else []),
                required_inputs=(
                    selection_result.required_inputs
                    if selection_result and selection_result.required_inputs
                    else ["selection"]
                ),
            )
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REVIEW_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        reviewed: list[AgentCandidate] = []
        for item in selection_result.candidates[: self.max_narratives * self.max_candidates_per_narrative]:
            live = self._load_live_snapshot(item.code)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            entry_plan = "keep_waiting"
            position_pct = 0.0
            if pct <= -3.0 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif -1.5 <= pct <= 4.2 and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_now"
                position_pct = round(max(item.suggested_position_pct, 0.08) * _safe_float(profile.get("position_multiplier"), 1.0), 4)
            reviewed.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=round(item.score + bullish * 1.5 - risk * 2.0 + pct, 2),
                    confidence=_clamp(item.confidence + bullish * 0.03 - risk * 0.05, 0.1, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if risk > bullish else item.risk_level,
                    public_summary=(
                        f"{item.metadata.get('chain_name')}{' [实验]' if item.metadata.get('experimental') else ''} → {item.metadata.get('top_node_label')} | "
                        f"现价{_price_text(live.get('price'))} | 涨跌{_percent_text(pct)}"
                    ),
                    private_thesis=f"{item.private_thesis}；10点复看：涨跌 {pct:+.2f}% 。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                    },
                )
            )
        review_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"review 完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只。"
            ),
            candidates=reviewed,
            private_notes=[str(intel_eval["summary"])],
            metrics={"reviewed_count": len(reviewed)},
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
            data_requests=[dict(item) for item in selection_result.data_requests],
            required_inputs=list(selection_result.required_inputs),
        )
        next_phase, next_run_at = self._ready_next_schedule(
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            as_of=current,
            keep_searching=not any(item.entry_plan != "cancel" for item in reviewed),
        )
        if not any(item.entry_plan != "cancel" for item in reviewed) and current.timetz().replace(tzinfo=None) >= time(15, 0):
            next_phase = REFLECTION_PHASE
            next_run_at = self._reflection_run_time(trade_date, as_of=current)
        return self._apply_chain_schedule(
            review_result,
            next_phase=next_phase,
            next_run_at=next_run_at,
            data_requests=selection_result.data_requests,
            required_inputs=selection_result.required_inputs,
        )

    def run_close_review_prep(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        current = (as_of or _now_local()).astimezone()
        upstream_requests = (
            review_result.data_requests
            if review_result and review_result.data_requests
            else (selection_result.data_requests if selection_result else [])
        )
        upstream_required_inputs = (
            review_result.required_inputs
            if review_result and review_result.required_inputs
            else (selection_result.required_inputs if selection_result else [])
        )
        base_candidates = (
            review_result.candidates
            if review_result and review_result.candidates
            else (selection_result.candidates if selection_result else [])
        )
        surviving = [item for item in base_candidates if item.entry_plan not in {"cancel", "watchlist"}]
        if not surviving:
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="close_review_prep 未执行：当前没有可继续跟踪的产业链候选。",
                as_of=current,
                next_phase=SELECTION_PHASE if self._selection_retry_run_time(trade_date, as_of=current) else REFLECTION_PHASE,
                blocking_reason="缺少存活候选，先重新 selection 或等待日终 reflection。",
                data_requests=upstream_requests,
                required_inputs=upstream_required_inputs or ["selection"],
            )
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PREP_PHASE,
            store=store,
            refresh_macro=True,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PREP_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        prepared: list[AgentCandidate] = []
        for item in surviving:
            live = self._load_live_snapshot(item.code)
            prepared.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=item.score,
                    confidence=item.confidence,
                    entry_plan="prepared",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=(
                        f"预取 | {item.metadata.get('chain_name')} → "
                        f"{item.metadata.get('top_node_label')} | 姿态{profile['posture']}"
                    ),
                    private_thesis=f"{item.private_thesis}；预取资讯完成。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                        "raw_live_snapshot": live,
                    },
                )
            )
        strategy_impact_note = (
            f"{trade_date} | {self.agent_name} | 产业链姿态 {profile['posture']} | "
            f"偏置 {profile['bias_points']:+.1f}"
        )
        self._write_board_note(
            store=store,
            key="strategy_impact",
            content=strategy_impact_note,
        )
        prep_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"close_review_prep 完成，已整理 {len(prepared)} 只候选。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"]), strategy_impact_note],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"strategy_impact_note": strategy_impact_note},
            ),
            data_requests=[dict(item) for item in upstream_requests],
            required_inputs=list(upstream_required_inputs),
        )
        next_phase, next_run_at = self._ready_next_schedule(
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            as_of=current,
        )
        return self._apply_chain_schedule(
            prep_result,
            next_phase=next_phase,
            next_run_at=next_run_at,
            data_requests=upstream_requests,
            required_inputs=upstream_required_inputs,
        )

    def run_close_review(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        prep_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        current = (as_of or _now_local()).astimezone()
        upstream_requests = (
            prep_result.data_requests
            if prep_result and prep_result.data_requests
            else (
                review_result.data_requests
                if review_result and review_result.data_requests
                else (selection_result.data_requests if selection_result else [])
            )
        )
        upstream_required_inputs = (
            prep_result.required_inputs
            if prep_result and prep_result.required_inputs
            else (
                review_result.required_inputs
                if review_result and review_result.required_inputs
                else (selection_result.required_inputs if selection_result else [])
            )
        )
        base_candidates = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="close_review 未执行：没有可供收盘前再决策的候选。",
                as_of=current,
                next_phase=SELECTION_PHASE if self._selection_retry_run_time(trade_date, as_of=current) else REFLECTION_PHASE,
                blocking_reason="缺少可执行候选，收盘前交易阶段暂不继续。",
                data_requests=upstream_requests,
                required_inputs=upstream_required_inputs or ["selection"],
            )
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=CLOSE_REVIEW_PHASE,
            store=store,
            refresh_macro=prep_result is None,
        )
        intel_eval = self._evaluate_intel(
            phase=CLOSE_REVIEW_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        decided: list[AgentCandidate] = []
        for item in base_candidates:
            live = self._load_live_snapshot(item.code)
            pct = _safe_float(live.get("percent_change"))
            bullish = int(live.get("bullish_count") or 0)
            risk = int(live.get("risk_count") or 0)
            entry_plan = "no_action"
            position_pct = 0.0
            if pct <= -3.0 or risk > bullish - profile["risk_tolerance_shift"]:
                entry_plan = "cancel"
            elif -1.5 <= pct <= 4.0 and bullish >= max(risk - profile["risk_tolerance_shift"], 0):
                entry_plan = "buy_before_close"
                position_pct = round(max(item.suggested_position_pct, 0.08) * _safe_float(profile.get("position_multiplier"), 1.0), 4)
            decided.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=round(item.score + bullish - risk + profile["bias_points"], 2),
                    confidence=_clamp(item.confidence + bullish * 0.03 - risk * 0.05, 0.1, 0.98),
                    entry_plan=entry_plan,
                    suggested_position_pct=position_pct,
                    risk_level="high" if risk > bullish else item.risk_level,
                    public_summary=(
                        f"收盘前再决策 | {item.metadata.get('chain_name')} → {item.metadata.get('top_node_label')} | "
                        f"现价{_price_text(live.get('price'))} | 涨跌{_percent_text(pct)}"
                    ),
                    private_thesis=f"{item.private_thesis}；收盘前判断 {entry_plan}。",
                    metadata={
                        **dict(item.metadata),
                        "quote": live.get("quote"),
                        "context_summary": live.get("context_summary"),
                        "intel_posture": profile["posture"],
                        "scale_in_allowed": entry_plan == "buy_before_close" and item.rank == 1,
                        "scale_in_position_pct": 0.08 if entry_plan == "buy_before_close" and item.rank == 1 else None,
                    },
                )
            )
        close_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"close_review 完成，可收盘前执行 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只。"
            ),
            candidates=decided,
            private_notes=[str(intel_eval["summary"])],
            metrics={"close_review_count": len(decided)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
            ),
            data_requests=[dict(item) for item in upstream_requests],
            required_inputs=list(upstream_required_inputs),
        )
        next_phase, next_run_at = self._ready_next_schedule(
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            as_of=current,
        )
        return self._apply_chain_schedule(
            close_result,
            next_phase=next_phase,
            next_run_at=next_run_at,
            data_requests=upstream_requests,
            required_inputs=upstream_required_inputs,
        )

    def run_reflection(
        self,
        *,
        trade_date: str,
        selection_result: AgentPhaseResult | None,
        review_result: AgentPhaseResult | None,
        close_review_result: AgentPhaseResult | None,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        upstream_requests = (
            close_review_result.data_requests
            if close_review_result and close_review_result.data_requests
            else (
                review_result.data_requests
                if review_result and review_result.data_requests
                else (selection_result.data_requests if selection_result else [])
            )
        )
        upstream_required_inputs = (
            close_review_result.required_inputs
            if close_review_result and close_review_result.required_inputs
            else (
                review_result.required_inputs
                if review_result and review_result.required_inputs
                else (selection_result.required_inputs if selection_result else [])
            )
        )
        base_candidates = (
            close_review_result.candidates
            if close_review_result and close_review_result.candidates
            else (
                review_result.candidates
                if review_result and review_result.candidates
                else (selection_result.candidates if selection_result else [])
            )
        )
        if not base_candidates:
            return self._chain_blocked_result(
                trade_date=trade_date,
                phase=REFLECTION_PHASE,
                summary="reflection 未执行：今天没有形成可复盘的产业链样本。",
                as_of=(as_of or _now_local()).astimezone(),
                next_phase=None,
                blocking_reason="没有候选闭环样本，今日 chain 触发到此结束。",
                data_requests=upstream_requests,
                required_inputs=upstream_required_inputs,
            )
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=REFLECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=REFLECTION_PHASE,
            intel_context=intel_context,
        )
        profile = dict(intel_eval["profile"])
        reflected: list[AgentCandidate] = []
        returns: list[float] = []
        for item in base_candidates:
            live = self._load_live_snapshot(item.code)
            pct = _safe_float(live.get("percent_change"))
            returns.append(pct)
            reflected.append(
                AgentCandidate(
                    rank=item.rank,
                    symbol=item.symbol,
                    code=item.code,
                    name=item.name,
                    score=pct,
                    confidence=item.confidence,
                    entry_plan="reflected",
                    suggested_position_pct=item.suggested_position_pct,
                    risk_level=item.risk_level,
                    public_summary=f"收盘参考涨跌{_percent_text(pct)}，前一阶段动作 {item.entry_plan}",
                    private_thesis=f"{item.private_thesis}；收盘参考涨跌 {pct:+.2f}%。",
                    metadata={**dict(item.metadata), "quote": live.get("quote"), "intel_posture": profile["posture"]},
                )
            )
        average_return = sum(returns) / len(returns) if returns else 0.0
        top_analysis = (
            dict(base_candidates[0].metadata.get("chain_analysis") or {})
            if base_candidates else {}
        )
        if top_analysis:
            self._analyst().record_pattern(
                trade_date=trade_date,
                analysis=top_analysis,
                outcome="confirmed" if average_return >= 0 else "rejected",
                note=(
                    f"平均表现 {_percent_text(average_return)}，"
                    f"样本 {len(reflected)} 只"
                ),
            )
        reflection_note = (
            f"{trade_date} | 产业链复盘姿态 {profile['posture']} | "
            f"样本 {len(reflected)} 只 | 平均涨跌 {_percent_text(average_return)}"
        )
        self._write_board_note(
            store=store,
            key="reflection_memo",
            content=reflection_note,
        )
        self._ensure_analysis_requests([item for item in (top_analysis,) if item])
        reflection_result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"reflection 完成，样本 {len(reflected)} 只，平均当日涨跌 {_percent_text(average_return)}。"
            ),
            candidates=reflected,
            private_notes=[str(intel_eval["summary"]), reflection_note],
            metrics={"average_session_return_pct": round(average_return, 4)},
            metadata=self._build_intel_metadata(
                phase=REFLECTION_PHASE,
                intel_context=intel_context,
                profile=profile,
                decisions=intel_eval["decisions"],
                extra={"reflection_note": reflection_note},
            ),
            data_requests=[dict(item) for item in upstream_requests],
            required_inputs=list(upstream_required_inputs),
        )
        return self._apply_chain_schedule(
            reflection_result,
            next_phase=None,
            next_run_at=None,
            data_requests=upstream_requests,
            required_inputs=upstream_required_inputs,
        )


class DailyPhaseScheduler:
    def __init__(
        self,
        *,
        store: AgentRuntimeStore,
        windows: Mapping[str, tuple[time, time]] = PHASE_WINDOWS,
    ) -> None:
        self.store = store
        self.windows = dict(windows)

    def _active_phase_index(self, current_time: time) -> int | None:
        for index, phase in enumerate(PHASE_ORDER):
            start, end = self.windows[phase]
            if start <= current_time <= end:
                return index
        return None

    def due_phases(self, *, now: datetime | None = None) -> list[str]:
        current = now or _now_local()
        current_time = current.timetz().replace(tzinfo=None)
        trade_date = _trade_date(current)
        active_index = self._active_phase_index(current_time)
        if active_index is None:
            return []

        due: list[str] = []
        for phase in PHASE_ORDER[: active_index + 1]:
            if not self.store.phase_completed(trade_date, phase):
                due.append(phase)
        return due

    def due_phase_plan(
        self,
        *,
        now: datetime | None = None,
        agent_ids: Sequence[str],
    ) -> dict[str, list[str]]:
        current = now or _now_local()
        current_time = current.timetz().replace(tzinfo=None)
        trade_date = _trade_date(current)
        active_index = self._active_phase_index(current_time)
        if active_index is None:
            return {}

        due: dict[str, list[str]] = {}
        for phase in PHASE_ORDER[: active_index + 1]:
            missing_agent_ids = [
                agent_id
                for agent_id in _dedup_strings(agent_ids)
                if not self.store.agent_phase_completed(agent_id, trade_date, phase)
            ]
            if missing_agent_ids:
                due[phase] = missing_agent_ids
        return due


class MainSelectionOrchestrator:
    def __init__(
        self,
        *,
        runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
        registry: MainSelectionAgentRegistry | None = None,
        store: AgentRuntimeStore | None = None,
        notifier: Any | None = None,
        event_repo: MainSelectionRuntimeEventRepository | None = None,
        actor_adapter: PassiveStrategyActorAdapter | None = None,
    ) -> None:
        self.store = store or AgentRuntimeStore(runtime_root)
        self.registry = registry or build_default_main_selection_registry(runtime_root=runtime_root)
        self.scheduler = DailyPhaseScheduler(store=self.store)
        self.notifier = notifier
        self.event_repo = event_repo or MainSelectionRuntimeEventRepository(self.store.root)
        self.actor_adapter = actor_adapter or PassiveStrategyActorAdapter(self.event_repo)
        if self.notifier is None:
            try:
                from wyckoff_quant.interfaces.openclaw_group_notifier import (
                    OpenClawGroupNotifier,
                )

                self.notifier = OpenClawGroupNotifier.from_runtime_root(self.store.root)
            except Exception:
                self.notifier = None

    def _append_phase_runtime_event(self, result: AgentPhaseResult) -> None:
        with suppress(Exception):
            self.event_repo.append_event(
                trade_date=result.trade_date,
                event_type="agent_phase_result_saved",
                generated_at=result.generated_at,
                payload={
                    "agent_id": result.agent_id,
                    "agent_name": result.agent_name,
                    "phase": result.phase,
                    "status": result.status,
                    "candidate_count": len(result.candidates),
                    "current_phase": result.current_phase or result.phase,
                    "next_phase": result.next_phase,
                    "next_run_at": result.next_run_at,
                    "blocking_reason": result.blocking_reason,
                    "data_request_count": len(result.data_requests),
                    "required_inputs": list(result.required_inputs),
                },
            )

    def _record_strategy_actor_observation(self, result: AgentPhaseResult) -> None:
        with suppress(Exception):
            self.actor_adapter.observe_phase_result(result)

    def _append_public_summary_runtime_event(
        self,
        *,
        trade_date: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> None:
        with suppress(Exception):
            self.event_repo.append_event(
                trade_date=trade_date,
                event_type="public_summary_saved",
                generated_at=str(payload.get("generated_at") or _now_iso()),
                payload={
                    "phase": phase,
                    "mode": payload.get("mode"),
                    "agent_count": payload.get("agent_count"),
                    "result_agent_ids": [
                        str(item.get("agent_id") or "")
                        for item in payload.get("results", []) or []
                        if str(item.get("agent_id") or "").strip()
                    ],
                    "updated_agent_ids": list(payload.get("updated_agent_ids", []) or []),
                },
            )

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str | None = None,
        agent_ids: Sequence[str] | None = None,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        current = (as_of or _now_local()).astimezone()
        resolved_trade_date = str(trade_date or _trade_date(current))
        effective_agent_ids = list(agent_ids or DEFAULT_SINGLE_STOCK_AGENT_IDS)
        agents = self.registry.resolve(effective_agent_ids)
        if not agents:
            raise ValueError("没有可用的主策可执行单股分析。")

        target = agents[0]._normalize_single_stock_input(stock)
        stock_name = target.get("name") or target["symbol"]
        analyses: list[dict[str, Any]] = []
        for agent in agents:
            try:
                analysis = agent.analyze_single_stock(
                    stock=target,
                    trade_date=resolved_trade_date,
                    store=self.store,
                    as_of=current,
                )
            except Exception as exc:
                try:
                    snapshot = agent._load_single_stock_snapshot(target)
                except Exception:
                    snapshot = SingleStockSnapshot(
                        query=target["query"],
                        code=target["code"],
                        symbol=target["symbol"],
                        name=stock_name,
                        context={},
                        context_summary=dict(_extract_context_signal_summary({})),
                        quote={},
                        price=None,
                        percent_change=0.0,
                    )
                analysis = agent._single_stock_error_analysis(
                    snapshot=snapshot,
                    trade_date=resolved_trade_date,
                    error=exc,
                )
            analysis_payload = analysis.to_dict()
            stock_block = dict(analysis_payload.get("stock") or {})
            if str(stock_block.get("name") or "").strip():
                stock_name = str(stock_block["name"]).strip()
            analyses.append(analysis_payload)

        summary = _summarize_single_stock_analyses(analyses)
        payload = {
            "interface_version": "selection-agents-single-stock/v1",
            "trade_date": resolved_trade_date,
            "generated_at": current.isoformat(timespec="seconds"),
            "stock": {
                "query": target["query"],
                "code": target["code"],
                "symbol": target["symbol"],
                "name": stock_name,
            },
            "agent_ids": [item.agent_id for item in agents],
            "agent_count": len(agents),
            "summary": summary,
            "results": analyses,
        }
        payload["prompt_context"] = _build_single_stock_analysis_prompt(payload)
        return payload

    def _run_agent_phase(
        self,
        agent: BaseMainSelectionAgent,
        *,
        phase: str,
        trade_date: str,
        as_of: datetime | None = None,
    ) -> AgentPhaseResult:
        if phase == SELECTION_PHASE:
            return agent.run_selection(
                trade_date=trade_date,
                store=self.store,
                as_of=as_of,
            )
        if phase == REVIEW_PHASE:
            return agent.run_review(
                trade_date=trade_date,
                selection_result=self.store.load_agent_result(agent.agent_id, trade_date, SELECTION_PHASE),
                store=self.store,
                as_of=as_of,
            )
        if phase == CLOSE_REVIEW_PREP_PHASE:
            return agent.run_close_review_prep(
                trade_date=trade_date,
                selection_result=self.store.load_agent_result(agent.agent_id, trade_date, SELECTION_PHASE),
                review_result=self.store.load_agent_result(agent.agent_id, trade_date, REVIEW_PHASE),
                store=self.store,
                as_of=as_of,
            )
        if phase == CLOSE_REVIEW_PHASE:
            return agent.run_close_review(
                trade_date=trade_date,
                selection_result=self.store.load_agent_result(agent.agent_id, trade_date, SELECTION_PHASE),
                review_result=self.store.load_agent_result(agent.agent_id, trade_date, REVIEW_PHASE),
                prep_result=self.store.load_agent_result(agent.agent_id, trade_date, CLOSE_REVIEW_PREP_PHASE),
                store=self.store,
                as_of=as_of,
            )
        if phase == REFLECTION_PHASE:
            return agent.run_reflection(
                trade_date=trade_date,
                selection_result=self.store.load_agent_result(agent.agent_id, trade_date, SELECTION_PHASE),
                review_result=self.store.load_agent_result(agent.agent_id, trade_date, REVIEW_PHASE),
                close_review_result=self.store.load_agent_result(agent.agent_id, trade_date, CLOSE_REVIEW_PHASE),
                store=self.store,
                as_of=as_of,
            )
        raise ValueError(f"未知 phase: {phase}")

    def _merge_public_payload(
        self,
        *,
        trade_date: str,
        phase: str,
        payload: Mapping[str, Any],
        updated_agent_ids: Sequence[str],
    ) -> dict[str, Any]:
        existing = self.store.load_public_summary(phase, trade_date=trade_date)
        if not existing:
            return dict(payload)
        merged_by_id: dict[str, dict[str, Any]] = {
            str(item.get("agent_id") or ""): dict(item)
            for item in existing.get("results", []) or []
            if str(item.get("agent_id") or "").strip()
        }
        for item in payload.get("results", []) or []:
            agent_id = str(item.get("agent_id") or "").strip()
            if not agent_id:
                continue
            merged_by_id[agent_id] = dict(item)
        order_map = {
            agent.agent_id: index
            for index, agent in enumerate(self.registry.list_agents())
        }
        merged_payload = {
            **existing,
            **dict(payload),
            "agent_count": len(merged_by_id),
            "results": sorted(
                merged_by_id.values(),
                key=lambda item: order_map.get(str(item.get("agent_id") or ""), len(order_map)),
            ),
            "updated_agent_ids": list(updated_agent_ids),
        }
        merged_payload["prompt_context"] = build_main_selection_prompt_context(merged_payload)
        return merged_payload

    def _build_static_auto_phase_plan(
        self,
        *,
        agents: Sequence[BaseMainSelectionAgent],
        current: datetime,
    ) -> dict[str, list[str]]:
        static_agents = [agent for agent in agents if not agent.uses_dynamic_schedule()]
        if not static_agents:
            return {}
        return self.scheduler.due_phase_plan(
            now=current,
            agent_ids=[agent.agent_id for agent in static_agents],
        )

    def _build_dynamic_auto_phase_plan(
        self,
        *,
        agents: Sequence[BaseMainSelectionAgent],
        current: datetime,
        trade_date: str,
        step_counts: Mapping[str, int] | None = None,
    ) -> dict[str, list[str]]:
        phase_plan: dict[str, list[str]] = {}
        for agent in agents:
            if not agent.uses_dynamic_schedule():
                continue
            if step_counts is not None and step_counts.get(agent.agent_id, 0) >= max(agent.dynamic_auto_max_steps(), 0):
                continue
            due_phase = agent.resolve_dynamic_phase(
                trade_date=trade_date,
                now=current,
                store=self.store,
            )
            if due_phase:
                phase_plan.setdefault(due_phase, []).append(agent.agent_id)
        return {
            phase: _dedup_strings(agent_ids)
            for phase, agent_ids in phase_plan.items()
            if agent_ids
        }

    def _collect_agent_schedules(
        self,
        *,
        agents: Sequence[BaseMainSelectionAgent],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        schedules: list[dict[str, Any]] = []
        for agent in agents:
            state = self.store.load_agent_schedule_state(agent.agent_id, trade_date)
            if not state:
                continue
            schedules.append(
                {
                    "agent_id": agent.agent_id,
                    "agent_name": agent.agent_name,
                    "dynamic_schedule": agent.uses_dynamic_schedule(),
                    **dict(state),
                }
            )
        return schedules

    def run_phase(
        self,
        phase: str,
        *,
        trade_date: str | None = None,
        agent_ids: Sequence[str] | None = None,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        normalized_trade_date = trade_date or _trade_date()
        resolved_agents = self.registry.resolve(agent_ids)
        results: list[dict[str, Any]] = []
        for agent in resolved_agents:
            try:
                phase_result = self._run_agent_phase(
                    agent,
                    phase=phase,
                    trade_date=normalized_trade_date,
                    as_of=as_of,
                )
            except Exception as exc:
                phase_result = agent._error_result(
                    trade_date=normalized_trade_date,
                    phase=phase,
                    error=exc,
                    as_of=as_of,
                )
            if phase == SELECTION_PHASE:
                phase_result = agent._apply_creative_strategy_to_selection(
                    phase_result,
                    store=self.store,
                )
            if phase == REFLECTION_PHASE:
                phase_result = agent._review_creative_strategy_after_reflection(
                    phase_result,
                    store=self.store,
                )
                phase_result = agent._review_base_capabilities_after_reflection(
                    phase_result,
                    store=self.store,
                )
            self.store.save_agent_result(phase_result)
            self._append_phase_runtime_event(phase_result)
            self._record_strategy_actor_observation(phase_result)
            if phase == REFLECTION_PHASE:
                agent._post_reflection_nudge(
                    trade_date=normalized_trade_date,
                    store=self.store,
                    reflection_result=phase_result,
                )
            public_result = phase_result.to_public_dict()
            results.append(public_result)
            if self.notifier is not None:
                self.notifier.notify_phase_result(public_result)

        payload = {
            "interface_version": "selection-agents/v1",
            "mode": "phase",
            "phase": phase,
            "trade_date": normalized_trade_date,
            "generated_at": _now_iso(),
            "agent_count": len(results),
            "results": results,
        }
        payload["prompt_context"] = build_main_selection_prompt_context(payload)
        persist_payload = dict(payload)
        if len(resolved_agents) < len(self.registry.list_agents()):
            persist_payload = self._merge_public_payload(
                trade_date=normalized_trade_date,
                phase=phase,
                payload=payload,
                updated_agent_ids=[agent.agent_id for agent in resolved_agents],
            )
        self.store.save_public_summary(normalized_trade_date, phase, persist_payload)
        self._append_public_summary_runtime_event(
            trade_date=normalized_trade_date,
            phase=phase,
            payload=persist_payload,
        )
        return payload

    def run_auto(
        self,
        *,
        now: datetime | None = None,
        agent_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        current = now or _now_local()
        trade_date = _trade_date(current)
        if not is_a_share_trade_day(current):
            reason = a_share_market_guard_reason(current) or "当前为 A 股非交易日"
            return {
                "interface_version": "selection-agents/v1",
                "mode": "auto",
                "status": "skipped",
                "reason": "non_trade_day",
                "skip_detail": reason,
                "trade_date": trade_date,
                "generated_at": current.isoformat(timespec="seconds"),
                "executed_phases": [],
                "agent_count": 0,
                "results": [],
                "agent_schedules": [],
                "prompt_context": f"非交易日跳过主选股自动执行：{reason}",
            }

        resolved_agents = self.registry.resolve(agent_ids)
        dynamic_agents = [
            agent for agent in resolved_agents
            if agent.uses_dynamic_schedule() and agent.dynamic_auto_max_steps() > 0
        ]
        dynamic_step_counts = {agent.agent_id: 0 for agent in dynamic_agents}
        dynamic_agent_ids = set(dynamic_step_counts)
        pending_static_plan = self._build_static_auto_phase_plan(
            agents=resolved_agents,
            current=current,
        )
        max_dynamic_rounds = max(
            1,
            sum(max(agent.dynamic_auto_max_steps(), 0) for agent in dynamic_agents),
        )
        results: list[dict[str, Any]] = []
        executed_phases: list[str] = []
        rounds = 0

        while True:
            phase_plan: dict[str, list[str]] = {}
            if pending_static_plan:
                phase_plan.update(
                    {
                        phase: list(agent_ids_for_phase)
                        for phase, agent_ids_for_phase in pending_static_plan.items()
                    }
                )
                pending_static_plan = {}

            dynamic_plan = self._build_dynamic_auto_phase_plan(
                agents=dynamic_agents,
                current=current,
                trade_date=trade_date,
                step_counts=dynamic_step_counts,
            )
            for phase, dynamic_agent_ids_for_phase in dynamic_plan.items():
                phase_plan.setdefault(phase, [])
                phase_plan[phase].extend(dynamic_agent_ids_for_phase)
                phase_plan[phase] = _dedup_strings(phase_plan[phase])

            due_phases = [phase for phase in PHASE_ORDER if phase_plan.get(phase)]
            if not due_phases:
                break
            if rounds >= max_dynamic_rounds:
                break
            rounds += 1

            for phase in due_phases:
                target_agent_ids = phase_plan.get(phase)
                if not target_agent_ids:
                    continue
                phase_payload = self.run_phase(
                    phase,
                    trade_date=trade_date,
                    agent_ids=target_agent_ids,
                    as_of=current,
                )
                results.append(phase_payload)
                executed_phases.append(phase)
                for agent_id in target_agent_ids:
                    if agent_id in dynamic_agent_ids:
                        dynamic_step_counts[agent_id] = dynamic_step_counts.get(agent_id, 0) + 1

        payload = {
            "interface_version": "selection-agents/v1",
            "mode": "auto",
            "trade_date": trade_date,
            "generated_at": current.isoformat(timespec="seconds"),
            "executed_phases": executed_phases,
            "agent_count": len(results),
            "results": results,
            "agent_schedules": self._collect_agent_schedules(
                agents=resolved_agents,
                trade_date=trade_date,
            ),
        }
        payload["prompt_context"] = build_main_selection_prompt_context(payload)
        return payload


def _load_shadow_specs(
    store: AgentRuntimeStore,
    agent_id: str,
) -> list[dict[str, Any]]:
    from wyckoff_quant.core.agent_evolution_guard import validate_shadow_experiment_spec

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    alias_ids = (agent_id,) + tuple(LEGACY_AGENT_IDS.get(agent_id, ()))
    for current_id in alias_ids:
        for spec in store.load_active_experiments(current_id):
            shadow_id = str(spec.get("shadow_agent_id") or spec.get("experiment_id") or "").strip()
            if not shadow_id or shadow_id in seen:
                continue
            if spec.get("retired"):  # 已退役的 shadow 不再注册
                continue
            validation = validate_shadow_experiment_spec(agent_id, spec)
            if not validation.accepted or validation.sanitized is None:
                continue
            seen.add(shadow_id)
            merged.append(dict(validation.sanitized))
    return merged


def _prune_retired_experiments(
    store: "AgentRuntimeStore",
    agent_id: str,
    performance_tracker: Any | None,
) -> None:
    """
    检查各 shadow 的真实模拟盘胜率，超过试验期且胜率不达标时标记 retired=True。

    条件（同时满足才淘汰）：
    1. shadow 运行天数 >= spec.trial_days_required（默认 14）
    2. 胜率不足（win_rate_30d < spec.retire_if_win_rate_below，默认 0.35）
    """
    if performance_tracker is None:
        return
    specs = store.load_active_experiments(agent_id)
    if not specs:
        return
    changed = False
    for spec in specs:
        if spec.get("retired"):
            continue
        shadow_id = str(
            spec.get("shadow_agent_id") or spec.get("experiment_id") or ""
        ).strip()
        if not shadow_id:
            continue
        trial_days_required = int(spec.get("trial_days_required", 14))
        retire_threshold = float(spec.get("retire_if_win_rate_below", 0.35))
        try:
            summary = performance_tracker.get_summary(shadow_id)
        except Exception:
            continue
        total_days = summary.get("total_days", 0)
        if total_days < trial_days_required:
            continue  # 试验期未满，不评估
        if summary.get("insufficient_data", True):
            continue
        _wr30 = summary.get("win_rate_30d")
        _wrall = summary.get("win_rate_all")
        win_rate = _wr30 if _wr30 is not None else (_wrall if _wrall is not None else 0.5)
        if win_rate < retire_threshold:
            spec["retired"] = True
            changed = True
    if changed:
        store.save_active_experiments(agent_id, specs)


def build_default_selection_agents(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    include_shadow: bool = True,
    agent_ids: Sequence[str] | None = None,
    performance_tracker: Any | None = None,
    macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
    etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
    board_factory: Callable[[str, Path], Any] | None = None,
    recommendation_runner: Callable[..., dict[str, Any]] = generate_stock_recommendations,
    screener_provider: TonghuashunScreenerProvider | None = None,
    sentiment_screener: Any | None = None,
    quote_provider: Any | None = None,
    stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
    seed_candidate_builder: Callable[[], list[dict[str, Any]]] | None = None,
    **_: Any,
) -> list[BaseMainSelectionAgent]:
    store = AgentRuntimeStore(runtime_root)
    requested_agent_ids = {
        AGENT_ID_ALIASES.get(str(item or "").strip(), str(item or "").strip())
        for item in (agent_ids or [])
        if str(item or "").strip()
    }

    # 仅对默认 getter 注入 runtime_root；注入的 mock 不受影响
    if stock_context_getter is get_ai_stock_context:
        _market_root = Path(runtime_root).parent  # runtime/  (selection_agents/ 的上一级)
        _effective_getter: Callable[..., dict[str, Any]] = functools.partial(
            stock_context_getter, runtime_root=_market_root
        )
    else:
        _effective_getter = stock_context_getter

    # 构建性能追踪器（延迟导入，避免模块级循环）
    if performance_tracker is None:
        from wyckoff_quant.core.agent_performance_tracker import AgentPerformanceTracker
        performance_tracker = AgentPerformanceTracker(
            Path(runtime_root).parent / "performance"
        )

    effective_seed_builder = seed_candidate_builder
    if effective_seed_builder is None and recommendation_runner is not generate_stock_recommendations:
        def _fallback_seed_builder() -> list[dict[str, Any]]:
            result = recommendation_runner(
                top_n=8,
                backup_count=2,
                include_local_context=False,
                refresh_ui=False,
            )
            return list(result.get("project_candidates", []) or [])
        effective_seed_builder = _fallback_seed_builder

    _common_kwargs: dict[str, Any] = dict(
        performance_tracker=performance_tracker,
        macro_intel_getter=macro_intel_getter,
        etf_snapshot_getter=etf_snapshot_getter,
        board_factory=board_factory,
        quote_provider=quote_provider,
        stock_context_getter=_effective_getter,
    )
    _extra_by_class: dict[str, dict[str, Any]] = {
        "FormalRecommendationAgent": dict(recommendation_runner=recommendation_runner),
        "SentimentSelectionAgent": dict(
            screener_provider=screener_provider,
            sentiment_screener=sentiment_screener,
            seed_candidate_builder=effective_seed_builder,
        ),
        "WkfNewFunnelAgent": dict(screener_provider=screener_provider),
        "DuanxianKingAgent": dict(
            runtime_root=Path(runtime_root).parent,
            screener_provider=screener_provider,
        ),
        "PankouEvidenceAgent": dict(
            runtime_root=Path(runtime_root).parent,
            screener_provider=screener_provider,
        ),
        "ZihanReversalAgent": dict(runtime_root=Path(runtime_root).parent),
        "ChainAnalystAgent": dict(runtime_root=Path(runtime_root).parent),
        "OversoldHammerAgent": dict(runtime_root=Path(runtime_root).parent),
        "OversoldEngulfAgent": dict(runtime_root=Path(runtime_root).parent),
        "StoppingVolumeReversalAgent": dict(runtime_root=Path(runtime_root).parent),
        "Ma5ReclaimReversalAgent": dict(runtime_root=Path(runtime_root).parent),
        "OversoldGapReversalAgent": dict(runtime_root=Path(runtime_root).parent),
        "DouyinEliteSignalAgent": dict(runtime_root=Path(runtime_root).parent),
    }

    from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY, get_agent_class

    agents: list[BaseMainSelectionAgent] = []
    for _spec in AGENT_REGISTRY:
        if requested_agent_ids and _spec.agent_id not in requested_agent_ids:
            continue
        _cls = get_agent_class(_spec.agent_class)
        _kwargs = {**_common_kwargs, **_extra_by_class.get(_spec.agent_class, {})}
        agents.append(_cls(**_kwargs))

    if not include_shadow:
        return agents

    for _spec in AGENT_REGISTRY:
        if requested_agent_ids and _spec.agent_id not in requested_agent_ids:
            continue
        if not _spec.can_branch:
            continue
        _prune_retired_experiments(store, _spec.agent_id, performance_tracker)

    for _spec in AGENT_REGISTRY:
        if requested_agent_ids and _spec.agent_id not in requested_agent_ids:
            continue
        if not _spec.can_branch:
            continue
        _cls = get_agent_class(_spec.agent_class)
        _extra = _extra_by_class.get(_spec.agent_class, {})
        for shadow_spec in _load_shadow_specs(store, _spec.agent_id):
            _shadow_kwargs: dict[str, Any] = {
                **_common_kwargs,
                **_extra,
                "agent_id": str(shadow_spec.get("shadow_agent_id") or shadow_spec.get("experiment_id") or ""),
                "agent_name": str(shadow_spec.get("display_name") or shadow_spec.get("shadow_agent_id") or shadow_spec.get("experiment_id") or ""),
                "parent_agent_id": _spec.agent_id,
                **dict(shadow_spec.get("config_overrides") or {}),
            }
            agents.append(_cls(**_shadow_kwargs))

    return agents


def build_default_main_selection_registry(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    include_shadow: bool = True,
    agent_ids: Sequence[str] | None = None,
    performance_tracker: Any | None = None,
    **kwargs: Any,
) -> MainSelectionAgentRegistry:
    registry = MainSelectionAgentRegistry()
    for agent in build_default_selection_agents(
        runtime_root=runtime_root,
        include_shadow=include_shadow,
        agent_ids=agent_ids,
        performance_tracker=performance_tracker,
        **kwargs,
    ):
        registry.register(agent)
    return registry


__all__ = [
    "AgentCandidate",
    "AgentPhaseResult",
    "AgentRuntimeStore",
    "AnalysisUpdateEvent",
    "BaseMainSelectionAgent",
    "CLOSE_REVIEW_PHASE",
    "CLOSE_REVIEW_PREP_PHASE",
    "CONTINUOUS_EXECUTION_PHASE",
    "CONTINUOUS_EXECUTION_DISPATCH_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_PROPOSAL_EVENT",
    "CONTINUOUS_EXECUTION_PROPOSAL_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_PROPOSAL_REQUEST_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_HANDOFF_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_ORCHESTRATION_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_STATE_VERSION",
    "CONTINUOUS_EXECUTION_READINESS_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_REHEARSAL_INTERFACE_VERSION",
    "CONTINUOUS_EXECUTION_SCHEDULER_INTERFACE_VERSION",
    "DASHBOARD_HTML_INTERFACE_VERSION",
    "DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION",
    "DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION",
    "ContinuousExecutionProposal",
    "ContinuousExecutionProposalDispatcher",
    "ContinuousExecutionProposalRequest",
    "ContinuousExecutionProposalScheduler",
    "ContinuousExecutionOrchestrator",
    "ContinuousPaperExecutionEntry",
    "ContinuousExecutionReadinessEvaluator",
    "ContinuousExecutionRehearsalReporter",
    "DASHBOARD_SNAPSHOT_INTERFACE_VERSION",
    "DEFAULT_AGENT_RUNTIME_ROOT",
    "DailyPhaseScheduler",
    "DEFAULT_RUNTIME_ROOT",
    "DuanxianKingAgent",
    "FormalRecommendationAgent",
    "INTRADAY_CHECK_PHASE",
    "PHASE_ALIAS",
    "MainSelectionAgentRegistry",
    "MainSelectionRuntimeEventRepository",
    "MainSelectionOrchestrator",
    "MainSelectionDashboardSnapshotBuilder",
    "MainSelectionStrategyActivityReadModel",
    "MarketSnapshotEvent",
    "NirvanaMasterStrategyAgent",
    "PankouEvidenceAgent",
    "PassiveStrategyActorAdapter",
    "PHASE_ORDER",
    "PHASE_WINDOWS",
    "REFLECTION_PHASE",
    "REVIEW_PHASE",
    "SELECTION_PHASE",
    "SentimentSelectionAgent",
    "StrategyActorObservation",
    "StrategyActorEvent",
    "TimerTick",
    "TradingIntent",
    "TradingIntentAuditGate",
    "TradingIntentRejection",
    "WkfNewFunnelAgent",
    "ZihanReversalAgent",
    "build_default_selection_agents",
    "build_default_main_selection_registry",
    "build_main_selection_prompt_context",
    "build_main_selection_dashboard_snapshot",
    "render_main_selection_dashboard_html",
    "export_main_selection_dashboard_web_bundle",
    "create_main_selection_dashboard_http_server",
    "serve_main_selection_dashboard_console",
    "build_continuous_execution_orchestration_result",
    "build_continuous_paper_migration_plan",
    "build_continuous_paper_state_from_legacy",
    "build_deferred_live_execution_record",
    "build_historical_data_manifest",
    "build_main_strategy_actor_manifest",
    "create_legacy_project_archive",
    "write_continuous_paper_state",
    "build_continuous_execution_readiness_snapshot",
    "build_continuous_execution_rehearsal_report",
    "build_continuous_execution_proposal_requests_from_execution_bridge_phase_result",
    "build_continuous_execution_phase_payload",
    "build_continuous_execution_proposal_requests_from_phase_payload",
]
