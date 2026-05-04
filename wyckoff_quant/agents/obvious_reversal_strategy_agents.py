from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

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
from wyckoff_quant.core.obvious_reversal_strategies import (
    ObviousReversalSignalEngine,
    ObviousReversalStrategyProfile,
    PROFILE_BY_ID,
    load_tdx_kline_bars,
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


def _price_text(value: Any) -> str:
    raw = _safe_float(value)
    if raw is None:
        return "N/A"
    return f"{raw:.2f}"


def _holding_date(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        return None


class ObviousReversalStrategyAgent(BaseMainSelectionAgent):
    PROFILE_ID = ""
    AGENT_ID = ""
    DISPLAY_NAME = ""
    MECHANISM = ""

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
        signal_engine: ObviousReversalSignalEngine | None = None,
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
        self.signal_engine = signal_engine or ObviousReversalSignalEngine()
        self.profile: ObviousReversalStrategyProfile = PROFILE_BY_ID[self.PROFILE_ID]
        self._selection_universe_cache: dict[str, list[dict[str, Any]]] | None = None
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
            macro_weight=0.55,
            etf_weight=0.20 if phase in {SELECTION_PHASE, REFLECTION_PHASE} else 0.12,
            board_weight=0.33,
        )
        decisions = [
            {
                "source": str(item.get("source") or ""),
                "decision": "observe_only",
                "note": item.get("summary"),
            }
            for item in intel_context.get("observations", []) or []
            if isinstance(item, Mapping)
        ]
        return {
            "profile": profile,
            "decisions": decisions,
            "summary": f"{self.agent_name} 姿态 {profile['posture']}，偏置 {profile['bias_points']:+.1f}",
        }

    def _load_selection_universe(self) -> dict[str, list[dict[str, Any]]]:
        if self._selection_universe_cache is None:
            raw = load_tdx_kline_bars(self.runtime_root)
            self._selection_universe_cache = {
                symbol: bars[-260:]
                for symbol, bars in raw.items()
                if bars
            }
        return self._selection_universe_cache

    def _load_symbol_bars(self, symbol_or_code: str) -> list[dict[str, Any]]:
        code, _exchange, normalized_symbol = normalize_a_share_symbol(symbol_or_code)
        cache_key = normalized_symbol
        if cache_key in self._symbol_bars_cache:
            return list(self._symbol_bars_cache[cache_key])
        path = self.runtime_root / "market_cache" / "tdx" / "kline" / f"{code}.json"
        if path.exists():
            try:
                import json

                payload = json.loads(path.read_text(encoding="utf-8"))
                bars = [dict(item) for item in payload.get("bars") or [] if isinstance(item, Mapping)]
                if bars:
                    self._symbol_bars_cache[cache_key] = bars[-260:]
                    return list(self._symbol_bars_cache[cache_key])
            except Exception:
                pass
        bars = list(self._load_selection_universe().get(code) or [])
        self._symbol_bars_cache[cache_key] = bars
        return list(bars)

    def _resolve_candidate_name(
        self,
        *,
        code: str,
        normalized_symbol: str,
        context: Mapping[str, Any] | None,
        quote: Mapping[str, Any] | None,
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

    def _load_open_positions(self) -> list[dict[str, Any]]:
        try:
            engine = self._intraday_paper_engine()
            status_resp = engine.handle_command(
                {
                    "action": "status",
                    "strategy_id": self.agent_id,
                }
            )
            strategy = dict(status_resp.get("strategy") or {})
            return [dict(item) for item in strategy.get("positions") or []]
        except Exception:
            return []

    def _selection_position_pct(self, posture: str) -> float:
        base = self.profile.buy_position_pct
        if posture == "aggressive":
            base *= 1.08
        elif posture == "defensive":
            base *= 0.82
        return _clamp(base, 0.05, 0.16)

    def _build_selection_candidate(
        self,
        *,
        rank: int,
        card: Mapping[str, Any],
        posture: str,
    ) -> AgentCandidate:
        symbol = str(card.get("symbol") or "").strip()
        code, _exchange, normalized_symbol = normalize_a_share_symbol(symbol)
        context = self._load_single_stock_context(code)
        quote = dict((context.get("realtime_quote") or {}) if isinstance(context, Mapping) else {})
        name = self._resolve_candidate_name(
            code=code,
            normalized_symbol=normalized_symbol,
            context=context,
            quote=quote,
        )
        fields = dict(card.get("signal_fields") or {})
        score = float(card.get("score") or 0.0)
        return AgentCandidate(
            rank=rank,
            symbol=normalized_symbol,
            code=code,
            name=name,
            score=score,
            confidence=_clamp(0.45 + score / 100.0 * 0.4, 0.40, 0.90),
            entry_plan="buy_at_open",
            suggested_position_pct=self._selection_position_pct(posture),
            risk_level="medium",
            public_summary=(
                f"{self.profile.display_name} | 九转 {fields.get('down_count')} | "
                f"RSI2 {fields.get('primary_rsi')} | 下轨距离 {fields.get('near_lower_pct')} | "
                f"MACD缩短 {'是' if fields.get('macd_green_shrinking') else '否'}"
            ),
            private_thesis=(
                f"{self.profile.description}；"
                f"score={score:.2f}，lower_shadow={fields.get('lower_shadow_ratio')}，"
                f"stopping_volume={fields.get('stopping_volume')}，"
                f"ret10={fields.get('ret10_pct')}。"
            ),
            metadata={
                "strategy_id": self.PROFILE_ID,
                "strategy_display_name": self.profile.display_name,
                "selection_reference_close": dict(card.get("metadata") or {}).get("signal_close"),
                "selection_signal_low": dict(card.get("metadata") or {}).get("signal_low"),
                "selection_signal_open": dict(card.get("metadata") or {}).get("signal_open"),
                "selection_score": score,
                "signal_fields": fields,
                "effective_trade_date": card.get("effective_trade_date"),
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
        reference_close = _safe_float(original.metadata.get("selection_reference_close"))
        signal_low = _safe_float(original.metadata.get("selection_signal_low"))
        gap_pct = (
            (price / reference_close - 1.0) * 100.0
            if price is not None and reference_close not in (None, 0.0)
            else None
        )
        invalidated = signal_low not in (None, 0.0) and price is not None and price < signal_low * 0.99
        phase_limit = (
            self.profile.review_chase_limit_pct
            if phase == REVIEW_PHASE
            else self.profile.close_chase_limit_pct
        )
        if price is None:
            entry_plan = "keep_waiting"
            summary = "实时价缺失，继续等待。"
        elif invalidated:
            entry_plan = "keep_waiting"
            summary = f"价格已跌破信号低点 {signal_low:.2f}，买点作废。"
        elif gap_pct is not None and gap_pct > phase_limit:
            entry_plan = "keep_waiting"
            summary = f"当前相对信号收盘已高开 {gap_pct:.2f}%，超过追价门槛。"
        else:
            entry_plan = "buy_now" if phase == REVIEW_PHASE else "buy_before_close"
            summary = (
                "10:00 价格仍在可追价区间，允许执行。"
                if phase == REVIEW_PHASE
                else "尾盘仍未破坏信号低点，允许收盘前执行。"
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
                f"price={_price_text(price)}，signal_close={_price_text(reference_close)}，"
                f"signal_low={_price_text(signal_low)}，gap_pct={gap_pct:.2f}。"
                if gap_pct is not None
                else f"price={_price_text(price)}，signal_close={_price_text(reference_close)}。"
            ),
            review_required=entry_plan not in {"buy_now", "buy_before_close"},
            metadata={
                **dict(original.metadata),
                "quote": dict(quote or {}),
                "gap_pct": round(gap_pct, 4) if gap_pct is not None else None,
                "signal_invalidated": invalidated,
            },
        )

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
            if unrealized_return_pct is not None and unrealized_return_pct <= self.profile.stop_loss_pct:
                reason = f"浮亏 {unrealized_return_pct:.2f}% 触发止损。"
            elif unrealized_return_pct is not None and unrealized_return_pct >= self.profile.take_profit_pct:
                reason = f"浮盈 {unrealized_return_pct:.2f}% 达到止盈门槛。"
            elif holding_sessions >= self.profile.hold_days:
                reason = f"已持有 {holding_sessions} 个交易日，触发时间止盈。"
            if not reason:
                continue
            code, _exchange, normalized = normalize_a_share_symbol(symbol)
            name = str(position.get("name") or "").strip() or normalized
            candidates.append(
                AgentCandidate(
                    rank=base_rank + offset,
                    symbol=normalized,
                    code=code,
                    name=name,
                    score=max(0.0, 50.0 + float(unrealized_return_pct or 0.0)),
                    confidence=0.76,
                    entry_plan="cancel",
                    suggested_position_pct=0.0,
                    risk_level="medium",
                    public_summary=reason,
                    private_thesis=(
                        f"opened_at={position.get('opened_at')}，holding_sessions={holding_sessions}，"
                        f"avg_cost={_price_text(position.get('avg_cost'))}，"
                        f"latest={_price_text(position.get('latest_price'))}。"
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
        intel_context = self._load_intel_context(
            trade_date=trade_date,
            phase=SELECTION_PHASE,
            store=store,
        )
        intel_eval = self._evaluate_intel(
            phase=SELECTION_PHASE,
            intel_context=intel_context,
        )
        posture = str(dict(intel_eval["profile"]).get("posture") or "balanced")
        universe = self._load_selection_universe()
        cards = self.signal_engine.screen_buy_candidates(
            self.PROFILE_ID,
            universe,
            limit=self.profile.selection_pool_size,
        )
        if not cards:
            return self._skip_result(
                trade_date=trade_date,
                phase=SELECTION_PHASE,
                summary=f"{self.profile.display_name} 本轮没有发现满足条件的候选。",
            )
        candidates = [
            self._build_selection_candidate(
                rank=rank,
                card=card,
                posture=posture,
            )
            for rank, card in enumerate(cards, start=1)
        ]
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=SELECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"03:00 {self.profile.display_name} 输出 {len(candidates)} 只候选，"
                "等待 10:00 复核追价风险。"
            ),
            candidates=candidates,
            private_notes=[
                self.profile.description,
                str(intel_eval["summary"]),
            ],
            metrics={
                "screened_symbol_count": len(universe),
                "candidate_count": len(candidates),
                "open_ready_count": len(candidates),
            },
            metadata=self._build_intel_metadata(
                phase=SELECTION_PHASE,
                intel_context=intel_context,
                profile=intel_eval["profile"],
                decisions=intel_eval["decisions"],
                extra={
                    "strategy_id": self.PROFILE_ID,
                    "hold_days_rule": self.profile.hold_days,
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
                summary=f"缺少 {self.profile.display_name} 03:00 候选，无法执行 10:00 复核。",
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
        reviewed = [
            self._monitor_candidate(
                original=item,
                quote=self._load_quote(item.symbol),
                phase=REVIEW_PHASE,
            )
            for item in selection_result.candidates[: self.profile.review_top_n]
        ]
        reviewed.extend(
            self._build_sell_candidates(
                trade_date=trade_date,
                base_rank=len(reviewed),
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
                f"10:00 复核完成，可立即执行 "
                f"{sum(1 for item in reviewed if item.entry_plan == 'buy_now')} 只，"
                f"卖出 {sum(1 for item in reviewed if item.entry_plan == 'cancel')} 只。"
            ),
            candidates=reviewed,
            private_notes=[str(intel_eval["summary"])],
            metrics={
                "reviewed_count": len(reviewed),
                "buy_now_count": sum(1 for item in reviewed if item.entry_plan == "buy_now"),
                "cancel_count": sum(1 for item in reviewed if item.entry_plan == "cancel"),
            },
            metadata=self._build_intel_metadata(
                phase=REVIEW_PHASE,
                intel_context=intel_context,
                profile=intel_eval["profile"],
                decisions=intel_eval["decisions"],
                extra={"strategy_id": self.PROFILE_ID},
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
        if review_result is None or not review_result.candidates:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary=f"{self.profile.display_name} 没有需要 14:00 预取的候选。",
            )
        surviving = [
            item
            for item in review_result.candidates
            if item.entry_plan not in {"cancel"}
        ]
        if not surviving:
            return self._skip_result(
                trade_date=trade_date,
                phase=CLOSE_REVIEW_PREP_PHASE,
                summary=f"{self.profile.display_name} 当前没有待尾盘再确认的候选。",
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
                public_summary=f"14:00 预取 | 现价 {_price_text(self._load_quote(item.symbol).get('price'))}",
                private_thesis=f"{item.private_thesis}；14:00 已刷新价格，等待尾盘再决策。",
                metadata=dict(item.metadata),
            )
            for item in surviving[: self.profile.review_top_n]
        ]
        return AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=CLOSE_REVIEW_PREP_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=f"14:00 已整理 {len(prepared)} 只候选等待尾盘确认。",
            candidates=prepared,
            private_notes=[str(intel_eval["summary"])],
            metrics={"prepared_count": len(prepared)},
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PREP_PHASE,
                intel_context=intel_context,
                profile=intel_eval["profile"],
                decisions=intel_eval["decisions"],
                extra={"strategy_id": self.PROFILE_ID},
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
                summary=f"{self.profile.display_name} 没有可供 14:45 再决策的候选。",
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
        decided = [
            self._monitor_candidate(
                original=item,
                quote=self._load_quote(item.symbol),
                phase=CLOSE_REVIEW_PHASE,
            )
            for item in base_candidates[: self.profile.review_top_n]
        ]
        decided.extend(
            self._build_sell_candidates(
                trade_date=trade_date,
                base_rank=len(decided),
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
            private_notes=[str(intel_eval["summary"])],
            metrics={
                "close_review_count": len(decided),
                "buy_before_close_count": sum(1 for item in decided if item.entry_plan == "buy_before_close"),
                "cancel_count": sum(1 for item in decided if item.entry_plan == "cancel"),
            },
            metadata=self._build_intel_metadata(
                phase=CLOSE_REVIEW_PHASE,
                intel_context=intel_context,
                profile=intel_eval["profile"],
                decisions=intel_eval["decisions"],
                extra={"strategy_id": self.PROFILE_ID},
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
        positions = self._load_open_positions()
        result = AgentPhaseResult(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            phase=REFLECTION_PHASE,
            trade_date=trade_date,
            generated_at=_now_iso(),
            status="ok",
            public_summary=(
                f"20:00 复盘完成：{self.profile.display_name} 当前持仓 {len(positions)} 只。"
            ),
            candidates=[],
            private_notes=[
                self.profile.description,
                f"时间止盈规则：{self.profile.hold_days} 个交易日。",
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
                profile=intel_eval["profile"],
                decisions=intel_eval["decisions"],
                extra={
                    "strategy_id": self.PROFILE_ID,
                    "hold_days_rule": self.profile.hold_days,
                    "stop_loss_pct": self.profile.stop_loss_pct,
                    "take_profit_pct": self.profile.take_profit_pct,
                },
            ),
        )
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
        bars = self._load_symbol_bars(snapshot.symbol)
        card = self.signal_engine.evaluate_symbol(self.PROFILE_ID, snapshot.symbol, bars)
        if card.get("status") != "ok":
            return self._build_single_stock_analysis(
                snapshot=snapshot,
                trade_date=trade_date,
                stance="error",
                conclusion="数据不足，暂时无法完成该票判断。",
                brief_reason=f"signal_status={card.get('status')}",
                risk_warning="缺少足够日线/周线数据。",
                confidence=0.0,
                score=0.0,
                metadata={"signal_status": card.get("status")},
                status="error",
            )
        fields = dict(card.get("signal_fields") or {})
        signal_ready = bool(card.get("signal_ready"))
        weekly_gate = bool(card.get("weekly_buy_gate"))
        if signal_ready:
            stance = "bullish"
            conclusion = f"{self.profile.display_name} 条件齐备，属于可跟踪的超跌反转。"
        elif weekly_gate:
            stance = "watch"
            conclusion = "周线极弱门槛已到，但日线触发还没完整闭环。"
        else:
            stance = "cautious"
            conclusion = f"{self.profile.display_name} 的周线极弱门槛尚未成立。"
        return self._build_single_stock_analysis(
            snapshot=snapshot,
            trade_date=trade_date,
            stance=stance,
            conclusion=conclusion,
            brief_reason=(
                f"九转 {fields.get('down_count')}，RSI2={fields.get('primary_rsi')}，"
                f"下轨距离={fields.get('near_lower_pct')}，"
                f"MACD缩短={'是' if fields.get('macd_green_shrinking') else '否'}。"
            ),
            risk_warning=self._common_single_stock_risk_warning(snapshot),
            confidence=_clamp(0.35 + float(card.get("score") or 0.0) / 100.0 * 0.5, 0.0, 0.92),
            score=float(card.get("score") or 0.0),
            metadata={
                "signal_fields": fields,
                "signal_ready": signal_ready,
            },
        )


class OversoldHammerAgent(ObviousReversalStrategyAgent):
    PROFILE_ID = "oversold-hammer"
    AGENT_ID = "oversold-hammer"
    DISPLAY_NAME = "超跌锤子主策"
    MECHANISM = "oversold_hammer_reversal"


class OversoldEngulfAgent(ObviousReversalStrategyAgent):
    PROFILE_ID = "oversold-engulf"
    AGENT_ID = "oversold-engulf"
    DISPLAY_NAME = "超跌吞没主策"
    MECHANISM = "oversold_engulf_reversal"


class StoppingVolumeReversalAgent(ObviousReversalStrategyAgent):
    PROFILE_ID = "stopping-volume-reversal"
    AGENT_ID = "stopping-volume-reversal"
    DISPLAY_NAME = "止跌放量主策"
    MECHANISM = "stopping_volume_reversal"


class Ma5ReclaimReversalAgent(ObviousReversalStrategyAgent):
    PROFILE_ID = "ma5-reclaim-reversal"
    AGENT_ID = "ma5-reclaim-reversal"
    DISPLAY_NAME = "五日线收复主策"
    MECHANISM = "ma5_reclaim_reversal"


class OversoldGapReversalAgent(ObviousReversalStrategyAgent):
    PROFILE_ID = "oversold-gap-reversal"
    AGENT_ID = "oversold-gap-reversal"
    DISPLAY_NAME = "跳空反包主策"
    MECHANISM = "oversold_gap_reversal"


__all__ = [
    "Ma5ReclaimReversalAgent",
    "ObviousReversalStrategyAgent",
    "OversoldEngulfAgent",
    "OversoldGapReversalAgent",
    "OversoldHammerAgent",
    "StoppingVolumeReversalAgent",
]
