from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping
import json

from wyckoff_quant.agents.main_selection_agents import (
    CLOSE_REVIEW_PHASE,
    CLOSE_REVIEW_PREP_PHASE,
    REFLECTION_PHASE,
    REVIEW_PHASE,
    SELECTION_PHASE,
    AgentCandidate,
    AgentPhaseResult,
    AgentRuntimeStore,
    BaseMainSelectionAgent,
    build_default_quote_provider,
    get_ai_stock_context,
    normalize_a_share_symbol,
)
from wyckoff_quant.core.douyin_recommendation_signal import (
    DouyinRecommendationSignal,
    DouyinSignalStrategyConfig,
    load_recent_douyin_recommendation_signals,
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _holding_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        return None


class DouyinEliteSignalAgent(BaseMainSelectionAgent):
    AGENT_ID = "douyin-elite-signal"
    DISPLAY_NAME = "抖音高手信号主策"
    MECHANISM = "douyin_elite_signal_v1"

    def __init__(
        self,
        *,
        agent_id: str | None = None,
        agent_name: str | None = None,
        parent_agent_id: str | None = None,
        performance_tracker: Any | None = None,
        macro_intel_getter: Callable[[int], dict[str, Any]] | None = None,
        etf_snapshot_getter: Callable[..., dict[str, Any]] | None = None,
        board_factory: Callable[[str, Path], Any] | None = None,
        runtime_root: str | Path | None = None,
        quote_provider: Any | None = None,
        stock_context_getter: Callable[..., dict[str, Any]] = get_ai_stock_context,
        signal_loader: Callable[..., list[DouyinRecommendationSignal]] = load_recent_douyin_recommendation_signals,
        signal_config: DouyinSignalStrategyConfig | None = None,
    ) -> None:
        super().__init__(
            agent_id=agent_id or self.AGENT_ID,
            agent_name=agent_name or self.DISPLAY_NAME,
            mechanism=self.MECHANISM,
            parent_agent_id=parent_agent_id,
            performance_tracker=performance_tracker,
            macro_intel_getter=macro_intel_getter,
            etf_snapshot_getter=etf_snapshot_getter,
            board_factory=board_factory,
        )
        self.runtime_root = Path(runtime_root) if runtime_root is not None else Path(__file__).resolve().parents[2] / "runtime"
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.stock_context_getter = stock_context_getter
        self.signal_loader = signal_loader
        self.signal_config = signal_config or DouyinSignalStrategyConfig()
        self._symbol_bars_cache: dict[str, list[dict[str, Any]]] = {}

    def _apply_creative_strategy_to_selection(
        self,
        result: AgentPhaseResult,
        *,
        store: AgentRuntimeStore,
    ) -> AgentPhaseResult:
        del store
        return result

    def _evaluate_intel(
        self,
        *,
        phase: str,
        intel_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        profile = self._intel_profile(
            phase=phase,
            intel_context=intel_context,
            macro_weight=0.45,
            etf_weight=0.18,
            board_weight=0.25,
        )
        return {
            "profile": profile,
            "decisions": [],
            "summary": f"{self.agent_name} 市场姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def _load_signals(self, trade_date: str) -> list[DouyinRecommendationSignal]:
        return self.signal_loader(
            trade_date=trade_date,
            config=self.signal_config,
        )

    def _load_quote(self, symbol: str) -> dict[str, Any]:
        try:
            return dict(self.quote_provider.get_quotes([symbol]).get(symbol) or {})
        except Exception as exc:
            return {"symbol": symbol, "error": str(exc), "price": None, "percent_change": 0.0}

    def _load_symbol_bars(self, symbol_or_code: str) -> list[dict[str, Any]]:
        code, _exchange, normalized_symbol = normalize_a_share_symbol(symbol_or_code)
        if normalized_symbol in self._symbol_bars_cache:
            return list(self._symbol_bars_cache[normalized_symbol])
        path = self.runtime_root / "market_cache" / "tdx" / "kline" / f"{code}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            bars = [dict(item) for item in payload.get("bars") or [] if isinstance(item, Mapping)]
        except Exception:
            bars = []
        bars.sort(key=lambda item: str(item.get("date") or ""))
        self._symbol_bars_cache[normalized_symbol] = bars[-320:]
        return list(self._symbol_bars_cache[normalized_symbol])

    def _load_open_positions(self) -> list[dict[str, Any]]:
        try:
            engine = self._intraday_paper_engine()
            status_resp = engine.handle_command({"action": "status", "strategy_id": self.agent_id})
            strategy = dict(status_resp.get("strategy") or {})
            return [dict(item) for item in strategy.get("positions") or []]
        except Exception:
            return []

    def _holding_sessions(self, symbol: str, opened_date: str, trade_date: str) -> int:
        bars = self._load_symbol_bars(symbol)
        by_date = {
            str(item.get("date") or ""): index
            for index, item in enumerate(bars)
            if item.get("date")
        }
        if opened_date not in by_date or trade_date not in by_date:
            return 0
        return max(0, by_date[trade_date] - by_date[opened_date])

    def _resolve_candidate_name(
        self,
        *,
        code: str,
        normalized_symbol: str,
        stock_name: str,
        context: Mapping[str, Any] | None,
        quote: Mapping[str, Any] | None,
    ) -> str:
        stock_block = dict(context.get("stock") or {}) if isinstance(context, Mapping) else {}
        return (
            str(stock_name or "").strip()
            or str(stock_block.get("name") or "").strip()
            or str((quote or {}).get("name") or "").strip()
            or normalized_symbol
        )

    def _build_selection_candidate(
        self,
        *,
        rank: int,
        signal: DouyinRecommendationSignal,
        posture: str,
    ) -> AgentCandidate:
        code, _exchange, normalized_symbol = normalize_a_share_symbol(signal.symbol or signal.code)
        context = self._load_single_stock_context(code)
        quote = dict((context.get("realtime_quote") or {}) if isinstance(context, Mapping) else {})
        name = self._resolve_candidate_name(
            code=code,
            normalized_symbol=normalized_symbol,
            stock_name=signal.stock_name,
            context=context,
            quote=quote,
        )
        position_pct = self.signal_config.buy_position_pct
        if posture == "aggressive":
            position_pct *= 1.10
        elif posture == "defensive":
            position_pct *= 0.72
        public_stats = (
            f"历史{signal.user_completed_mentions}次 / "
            f"胜率{signal.user_win_rate:.0%} / "
            f"均值{signal.user_avg_return_pct:.1f}%"
        )
        return AgentCandidate(
            rank=rank,
            symbol=normalized_symbol,
            code=code,
            name=name,
            score=signal.score,
            confidence=signal.confidence,
            entry_plan="buy_at_open",
            suggested_position_pct=_clamp(position_pct, 0.03, 0.08),
            risk_level="medium",
            public_summary=f"抖音高胜率评论者荐股，{public_stats}，等待盘中价格确认。",
            private_thesis=(
                f"source=douyin_stock_signal_tracker; signal_id={signal.signal_id}; "
                f"account={signal.account_id}; nickname={signal.user_nickname}; "
                f"mention={signal.mention_text}; comment={signal.comment_text[:160]}"
            ),
            review_required=True,
            metadata={
                "source": "douyin_stock_signal_tracker",
                "source_signal_ref": signal.public_signal_ref(),
                "signal_date": signal.signal_date,
                "baseline_date": signal.baseline_date,
                "baseline_open": signal.baseline_open,
                "user_completed_mentions": signal.user_completed_mentions,
                "user_win_rate": round(signal.user_win_rate, 4),
                "user_avg_return_pct": round(signal.user_avg_return_pct, 4),
                "user_tier": signal.user_tier,
                "reason_code": signal.reason_code,
                "max_hold_days": self.signal_config.max_hold_days,
                "stop_loss_pct": self.signal_config.stop_loss_pct,
                "take_profit_pct": self.signal_config.take_profit_pct,
                "intel_posture": posture,
            },
        )

    def _monitor_candidate(
        self,
        *,
        original: AgentCandidate,
        quote: Mapping[str, Any],
        phase: str,
    ) -> AgentCandidate:
        price = _safe_float(quote.get("price"))
        baseline_open = _safe_float(original.metadata.get("baseline_open"))
        gap_pct = (
            (price / baseline_open - 1.0) * 100.0
            if price is not None and baseline_open not in (None, 0.0)
            else None
        )
        chase_limit = (
            self.signal_config.review_chase_limit_pct
            if phase == REVIEW_PHASE
            else self.signal_config.close_chase_limit_pct
        )
        stop_line = self.signal_config.stop_loss_pct
        if price is None:
            entry_plan = "keep_waiting"
            summary = "实时价缺失，先不执行荐股信号。"
        elif gap_pct is not None and gap_pct <= stop_line:
            entry_plan = "keep_waiting"
            summary = f"相对荐股基准已回撤 {gap_pct:.2f}%，跌破默认止损线，放弃追入。"
        elif gap_pct is not None and gap_pct > chase_limit:
            entry_plan = "keep_waiting"
            summary = f"相对荐股基准已上涨 {gap_pct:.2f}%，超过追价门槛。"
        else:
            entry_plan = "buy_now" if phase == REVIEW_PHASE else "buy_before_close"
            summary = (
                "10:00 价格仍在荐股信号的可执行区间，允许轻仓跟随。"
                if phase == REVIEW_PHASE
                else "尾盘仍未过度追高，允许轻仓跟随。"
            )
        return AgentCandidate(
            rank=original.rank,
            symbol=original.symbol,
            code=original.code,
            name=original.name,
            score=original.score,
            confidence=original.confidence,
            entry_plan=entry_plan,
            suggested_position_pct=original.suggested_position_pct,
            risk_level="medium" if entry_plan in {"buy_now", "buy_before_close"} else "high",
            public_summary=summary,
            private_thesis=(
                f"{original.private_thesis}; price={price}; baseline_open={baseline_open}; gap_pct={gap_pct}"
            ),
            review_required=entry_plan not in {"buy_now", "buy_before_close"},
            metadata={
                **dict(original.metadata),
                "gap_pct": round(gap_pct, 4) if gap_pct is not None else None,
                "phase_chase_limit_pct": chase_limit,
            },
        )

    def _build_sell_candidates(
        self,
        *,
        trade_date: str,
        base_rank: int,
    ) -> list[AgentCandidate]:
        candidates: list[AgentCandidate] = []
        for offset, position in enumerate(self._load_open_positions(), start=1):
            symbol = str(position.get("symbol") or "").strip()
            if not symbol:
                continue
            normalized_symbol = normalize_a_share_symbol(symbol)[2]
            unrealized_return_pct = _safe_float(position.get("unrealized_return_pct"))
            opened_date = _holding_date(position.get("opened_at"))
            holding_sessions = self._holding_sessions(normalized_symbol, opened_date, trade_date) if opened_date else 0
            reason = ""
            if unrealized_return_pct is not None and unrealized_return_pct <= self.signal_config.stop_loss_pct:
                reason = f"浮亏 {unrealized_return_pct:.2f}% 触发抖音信号止损。"
            elif unrealized_return_pct is not None and unrealized_return_pct >= self.signal_config.take_profit_pct:
                reason = f"浮盈 {unrealized_return_pct:.2f}% 达到抖音信号止盈线。"
            elif holding_sessions >= self.signal_config.max_hold_days:
                reason = f"已持有 {holding_sessions} 个交易日，触发时间退出。"
            if not reason:
                continue
            code, _exchange, normalized = normalize_a_share_symbol(symbol)
            candidates.append(
                AgentCandidate(
                    rank=base_rank + offset,
                    symbol=normalized,
                    code=code,
                    name=str(position.get("name") or "").strip() or normalized,
                    score=max(0.0, 50.0 + float(unrealized_return_pct or 0.0)),
                    confidence=0.76,
                    entry_plan="cancel",
                    suggested_position_pct=0.0,
                    risk_level="medium",
                    public_summary=reason,
                    private_thesis=(
                        f"opened_at={position.get('opened_at')}; holding_sessions={holding_sessions}; "
                        f"unrealized_return_pct={unrealized_return_pct}"
                    ),
                    metadata={
                        "sell_reason": reason,
                        "unrealized_return_pct": unrealized_return_pct,
                        "holding_sessions": holding_sessions,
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
        intel_context = self._load_intel_context(trade_date=trade_date, phase=SELECTION_PHASE, store=store)
        intel_eval = self._evaluate_intel(phase=SELECTION_PHASE, intel_context=intel_context)
        posture = str(dict(intel_eval["profile"]).get("posture") or "balanced")
        signals = self._load_signals(trade_date)
        if not signals:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary="抖音高手信号本轮没有满足宽口径历史阈值的荐股。",
            )
        candidates = [
            self._build_selection_candidate(rank=rank, signal=signal, posture=posture)
            for rank, signal in enumerate(signals, start=1)
        ]
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"03:00 抖音高手信号输出 {len(candidates)} 只候选，默认轻仓等待 10:00 复核。",
            candidates=candidates,
            private_notes=[
                "宽口径参数：prior_n>=2, prior_win_rate>=65%, prior_avg>=2%, hold=6, stop=-6, take=4。",
                str(intel_eval["summary"]),
            ],
            metrics={
                "signal_count": len(signals),
                "candidate_count": len(candidates),
                "buy_at_open_count": len(candidates),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=intel_eval["profile"],
                decisions=intel_eval["decisions"],
                extra={
                    "strategy_id": self.AGENT_ID,
                    "source": "douyin_stock_signal_tracker",
                    "min_completed_mentions": self.signal_config.min_completed_mentions,
                    "min_win_rate": self.signal_config.min_win_rate,
                    "min_avg_return_pct": self.signal_config.min_avg_return_pct,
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
        del store, as_of
        if selection_result is None or not selection_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=REVIEW_PHASE,
                summary="缺少抖音高手信号 03:00 候选，无法执行 10:00 复核。",
            )
        reviewed = [
            self._monitor_candidate(
                original=item,
                quote=self._load_quote(item.symbol),
                phase=REVIEW_PHASE,
            )
            for item in selection_result.candidates[: self.signal_config.review_top_n]
        ]
        reviewed.extend(self._build_sell_candidates(trade_date=trade_date, base_rank=len(reviewed)))
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"10:00 抖音信号复核完成，可买 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只，"
                f"卖出 {sum(1 for item in reviewed if item.entry_plan == 'cancel')} 只。"
            ),
            candidates=reviewed,
            metrics={
                "reviewed_count": len(reviewed),
                "buy_now_count": sum(1 for item in reviewed if item.entry_plan == "buy_now"),
                "cancel_count": sum(1 for item in reviewed if item.entry_plan == "cancel"),
            },
            metadata={"mechanism": self.mechanism, "source": "douyin_stock_signal_tracker"},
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
        del selection_result, store, as_of
        base = review_result.candidates if review_result and review_result.candidates else []
        surviving = [item for item in base if item.entry_plan not in {"cancel", "keep_waiting"}]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary="抖音高手信号当前没有需要尾盘再确认的候选。",
            )
        prepared = [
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
                public_summary="14:00 已预取价格，等待尾盘确认是否仍不过度追高。",
                private_thesis=f"{item.private_thesis}; close_review_prep=prepared",
                review_required=True,
                metadata=dict(item.metadata),
            )
            for item in surviving[: self.signal_config.review_top_n]
        ]
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 已整理 {len(prepared)} 只抖音信号候选等待尾盘确认。",
            candidates=prepared,
            metrics={"prepared_count": len(prepared)},
            metadata={"mechanism": self.mechanism, "source": "douyin_stock_signal_tracker"},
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
        del selection_result, store, as_of
        base = (
            prep_result.candidates
            if prep_result and prep_result.candidates
            else (review_result.candidates if review_result and review_result.candidates else [])
        )
        base = [item for item in base if item.entry_plan != "cancel"]
        if not base:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PHASE,
                summary="抖音高手信号没有可供尾盘执行的候选。",
            )
        decided = [
            self._monitor_candidate(
                original=item,
                quote=self._load_quote(item.symbol),
                phase=CLOSE_REVIEW_PHASE,
            )
            for item in base[: self.signal_config.review_top_n]
        ]
        decided.extend(self._build_sell_candidates(trade_date=trade_date, base_rank=len(decided)))
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"14:45 抖音信号尾盘确认完成，可买 "
                f"{sum(1 for item in decided if item.entry_plan == 'buy_before_close')} 只，"
                f"卖出 {sum(1 for item in decided if item.entry_plan == 'cancel')} 只。"
            ),
            candidates=decided,
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(1 for item in decided if item.entry_plan == "buy_before_close"),
                "cancel_count": sum(1 for item in decided if item.entry_plan == "cancel"),
            },
            metadata={"mechanism": self.mechanism, "source": "douyin_stock_signal_tracker"},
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
        positions = self._load_open_positions()
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"20:00 抖音高手信号复盘完成：当前持仓 {len(positions)} 只。",
            private_notes=[
                "该主策只消费已入库的抖音荐股信号；宽口径收益由仓位和止损控制，不扩大单票风险。",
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
            metadata={
                "mechanism": self.mechanism,
                "source": "douyin_stock_signal_tracker",
                "max_hold_days": self.signal_config.max_hold_days,
                "stop_loss_pct": self.signal_config.stop_loss_pct,
                "take_profit_pct": self.signal_config.take_profit_pct,
            },
        )
        result = self._review_base_capabilities_after_reflection(result, store=store)
        return self._enrich_result_with_behavior(result, store)

    def analyze_single_stock(
        self,
        *,
        stock: str | Mapping[str, Any],
        trade_date: str,
        store: AgentRuntimeStore,
        as_of: datetime | None = None,
    ):
        del store, as_of
        snapshot = self._load_single_stock_snapshot(stock)
        signals = [
            item for item in self._load_signals(trade_date)
            if normalize_a_share_symbol(item.symbol)[2] == snapshot.symbol
        ]
        if not signals:
            return self._build_single_stock_analysis(
                snapshot=snapshot,
                trade_date=trade_date,
                stance="watch",
                conclusion="当前没有命中抖音高手信号主策的宽口径荐股池。",
                brief_reason="未找到满足历史胜率、样本数和平均收益阈值的近期评论信号。",
                risk_warning=self._common_single_stock_risk_warning(snapshot),
                confidence=0.42,
                score=0.0,
                metadata={"source": "douyin_stock_signal_tracker", "matched_signal_count": 0},
            )
        best = signals[0]
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance="bullish",
            conclusion="该票命中抖音高手信号，适合轻仓观察并等待盘中价格确认。",
            brief_reason=(
                f"历史{best.user_completed_mentions}次，胜率{best.user_win_rate:.0%}，"
                f"平均收益{best.user_avg_return_pct:.1f}%。"
            ),
            risk_warning=self._common_single_stock_risk_warning(
                snapshot,
                extra=[f"单票默认仓位 {self.signal_config.buy_position_pct:.0%}，隔夜跳空可能使实际亏损超过日线止损。"],
            ),
            confidence=best.confidence,
            score=best.score,
            metadata=best.to_public_dict(),
        )


__all__ = ["DouyinEliteSignalAgent"]
