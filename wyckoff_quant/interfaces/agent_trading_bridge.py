"""
把主选股 agent 的执行信号自动桥接到本地模拟盘。

阶段规则
--------
- selection : 确保各 agent 的模拟盘策略账户已存在（configure_strategy）
- review    : buy_now → 买入；cancel → 平仓（仅当持仓中）；
              同时补执行同日 selection 里的 experimental buy_at_open
- close_review: buy_before_close → 买入；cancel → 平仓（仅当持仓中）
- intraday_check: 只执行 cancel / sell_percentage 风控动作，不新增买入
- reflection: 读取模拟盘 P&L，追加到
              runtime/performance/<agent_id>/daily_returns.jsonl

设计约束
--------
- 单 agent 级别的所有错误都被捕获，不影响其他 agent 的桥接执行
- bridge 不修改 phase_result，只返回本次桥接操作摘要
- MIN_BUY_BUDGET 是安全门槛，低于此金额不下单（避免废单）
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_agents import CONTINUOUS_EXECUTION_PHASE
from wyckoff_quant.agents.main_selection_agents import INTRADAY_CHECK_PHASE
from wyckoff_quant.agents.main_selection_agents import PHASE_WINDOWS
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.agents.main_selection_intents import (
    BUY_INTENT_ENTRY_PLANS,
    TradingIntent,
    TradingIntentAuditGate,
    TradingIntentRejection,
)
from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.core.time_utils import a_share_market_guard_reason, is_a_share_trade_day

DEFAULT_PERFORMANCE_ROOT = DEFAULT_RUNTIME_ROOT.parent / "performance"
MIN_BUY_BUDGET = 2_000.0  # 单笔买入最低金额（元）
MAIN_STRATEGY_IDS = {
    spec.agent_id
    for spec in AGENT_REGISTRY
    if int(spec.generation or 0) == 0
}


def _now_local() -> datetime:
    return datetime.now().astimezone()


class AgentTradingBridge:
    """
    把 run_phase() 输出的 phase_result 自动转成本地模拟盘操作。

    用法::

        bridge = AgentTradingBridge()
        summary = bridge.execute(phase_result)
        # summary["bridge_actions"] 包含本次执行明细
    """

    def __init__(
        self,
        *,
        engine: PaperTradingEngine | None = None,
        performance_root: str | Path = DEFAULT_PERFORMANCE_ROOT,
        runtime_root: str | Path | None = None,
        notifier: Any | None = None,
        now_provider: Callable[[], datetime] = _now_local,
        enforce_phase_windows: bool = True,
        league: Any | None = None,  # AgentLeague 实例，可选
        event_repo: MainSelectionRuntimeEventRepository | None = None,
        intent_gate: TradingIntentAuditGate | None = None,
        enable_continuous_execution: bool = False,
    ) -> None:
        self.engine = engine or PaperTradingEngine()
        self.performance_root = Path(performance_root)
        self.runtime_root = Path(runtime_root) if runtime_root is not None else None
        self.notifier = notifier
        self.now_provider = now_provider
        self.enforce_phase_windows = enforce_phase_windows
        self.league = league  # 联赛实例，None 表示不启用联赛功能
        self.event_repo = event_repo
        if self.event_repo is None and self.runtime_root is not None:
            self.event_repo = MainSelectionRuntimeEventRepository(self.runtime_root)
        self.intent_gate = intent_gate or TradingIntentAuditGate(self.event_repo)
        self.enable_continuous_execution = bool(enable_continuous_execution)
        if self.notifier is None and self.runtime_root is not None:
            try:
                from wyckoff_quant.interfaces.openclaw_group_notifier import (
                    OpenClawGroupNotifier,
                )

                self.notifier = OpenClawGroupNotifier.from_runtime_root(self.runtime_root)
            except Exception:
                self.notifier = None

    def execute(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        """根据 phase 分发到对应处理逻辑，返回桥接摘要。"""
        phase = str(phase_result.get("phase") or "")
        if phase == "selection":
            return self._on_selection(phase_result)
        if phase == "review":
            return self._on_review(phase_result)
        if phase == "close_review":
            return self._on_close_review(phase_result)
        if phase == INTRADAY_CHECK_PHASE:
            return self._on_intraday_check(phase_result)
        if phase == CONTINUOUS_EXECUTION_PHASE:
            return self._on_continuous_execution(phase_result)
        if phase == "reflection":
            return self._on_reflection(phase_result)
        return {
            "phase": phase,
            "trade_date": phase_result.get("trade_date"),
            "bridge_actions": [],
            "note": "此阶段无需桥接操作",
        }

    # ------------------------------------------------------------------ #
    # selection：确保策略账户存在                                          #
    # ------------------------------------------------------------------ #

    def _on_selection(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        actions: list[dict[str, Any]] = []
        for agent_result in phase_result.get("results", []) or []:
            agent_id = str(agent_result.get("agent_id") or "")
            if not agent_id:
                continue
            try:
                # 如果联赛已启用，先注册 agent 并获取资金配额
                configure_cmd: dict[str, Any] = {
                    "action": "configure_strategy",
                    "strategy_id": agent_id,
                    "display_name": agent_result.get("agent_name") or agent_id,
                    "mechanism": agent_id,
                }
                if self.league is not None:
                    try:
                        display_name = agent_result.get("agent_name") or agent_id
                        self.league.ensure_registered(agent_id, display_name)
                        initial_cash = self.league.get_capital(agent_id)
                        configure_cmd["initial_cash"] = initial_cash
                    except Exception:
                        # 联赛异常不影响主流程，降级为不传 initial_cash
                        pass
                self.engine.handle_command(configure_cmd)
                actions.append({
                    "agent_id": agent_id,
                    "op": "configure_strategy",
                    "status": "ok",
                })
            except Exception as exc:
                actions.append({
                    "agent_id": agent_id,
                    "op": "configure_strategy",
                    "status": "error",
                    "error": str(exc),
                })
        return {
            "phase": "selection",
            "trade_date": phase_result.get("trade_date"),
            "bridge_actions": actions,
        }

    # ------------------------------------------------------------------ #
    # review：执行 buy_now / cancel                                       #
    # ------------------------------------------------------------------ #

    def _on_review(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        return self._execute_intraday_phase(
            phase_result,
            phase_name="review",
            buy_entry_plan="buy_now",
            note_suffix="review",
        )

    def _on_close_review(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        return self._execute_intraday_phase(
            phase_result,
            phase_name="close_review",
            buy_entry_plan="buy_before_close",
            note_suffix="close_review",
        )

    def _on_intraday_check(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        return self._execute_intraday_phase(
            phase_result,
            phase_name=INTRADAY_CHECK_PHASE,
            buy_entry_plan="__intraday_buy_disabled__",
            note_suffix="intraday_check",
        )

    def _on_continuous_execution(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        if not self.enable_continuous_execution:
            actions: list[dict[str, Any]] = []
            reason = "continuous_execution feature flag disabled"
            for agent_result in phase_result.get("results", []) or []:
                agent_id = str(agent_result.get("agent_id") or "")
                if not agent_id:
                    continue
                self._record_phase_rejection(
                    phase_result=phase_result,
                    phase_name=CONTINUOUS_EXECUTION_PHASE,
                    agent_id=agent_id,
                    reason_code="continuous_execution_disabled",
                    reason=reason,
                )
                actions.append({
                    "agent_id": agent_id,
                    "op": "continuous_execution_disabled",
                    "reason": reason,
                })
            return {
                "phase": CONTINUOUS_EXECUTION_PHASE,
                "trade_date": phase_result.get("trade_date"),
                "bridge_actions": actions,
                "note": reason,
            }
        return self._execute_intraday_phase(
            phase_result,
            phase_name=CONTINUOUS_EXECUTION_PHASE,
            buy_entry_plan="buy_now",
            note_suffix=CONTINUOUS_EXECUTION_PHASE,
        )

    def _execute_intraday_phase(
        self,
        phase_result: dict[str, Any],
        *,
        phase_name: str,
        buy_entry_plan: str,
        note_suffix: str,
    ) -> dict[str, Any]:
        actions: list[dict[str, Any]] = []
        non_trade_day_reason = self._non_trade_day_reason(phase_name)
        if non_trade_day_reason is not None:
            for agent_result in phase_result.get("results", []) or []:
                agent_id = str(agent_result.get("agent_id") or "")
                if not agent_id:
                    continue
                self._record_phase_rejection(
                    phase_result=phase_result,
                    phase_name=phase_name,
                    agent_id=agent_id,
                    reason_code="non_trade_day",
                    reason=non_trade_day_reason,
                )
                actions.append({
                    "agent_id": agent_id,
                    "op": "phase_window_skip",
                    "reason": non_trade_day_reason,
                })
            return {
                "phase": phase_name,
                "trade_date": phase_result.get("trade_date"),
                "bridge_actions": actions,
                "note": non_trade_day_reason,
            }
        phase_window_reason = None
        if self.enforce_phase_windows and not self._in_phase_window(phase_name):
            phase_window_reason = self._phase_window_reason(phase_name)
        if phase_window_reason is not None:
            for agent_result in phase_result.get("results", []) or []:
                agent_id = str(agent_result.get("agent_id") or "")
                if not agent_id:
                    continue
                self._record_phase_rejection(
                    phase_result=phase_result,
                    phase_name=phase_name,
                    agent_id=agent_id,
                    reason_code="phase_window_skip",
                    reason=phase_window_reason,
                )
                actions.append({
                    "agent_id": agent_id,
                    "op": "phase_window_skip",
                    "reason": phase_window_reason,
                })
            return {
                "phase": phase_name,
                "trade_date": phase_result.get("trade_date"),
                "bridge_actions": actions,
                "note": phase_window_reason,
            }
        market_session_reason = self._market_session_reason(phase_name)
        if market_session_reason is not None:
            for agent_result in phase_result.get("results", []) or []:
                agent_id = str(agent_result.get("agent_id") or "")
                if not agent_id:
                    continue
                self._record_phase_rejection(
                    phase_result=phase_result,
                    phase_name=phase_name,
                    agent_id=agent_id,
                    reason_code="market_session_skip",
                    reason=market_session_reason,
                )
                actions.append({
                    "agent_id": agent_id,
                    "op": "phase_window_skip",
                    "reason": market_session_reason,
                })
            return {
                "phase": phase_name,
                "trade_date": phase_result.get("trade_date"),
                "bridge_actions": actions,
                "note": market_session_reason,
            }
        for agent_result in phase_result.get("results", []) or []:
            agent_id = str(agent_result.get("agent_id") or "")
            if not agent_id:
                continue
            # 跳过本次选股本身就失败或跳过的 agent
            if agent_result.get("status") in ("error", "skipped", "blocked"):
                self._record_phase_rejection(
                    phase_result=phase_result,
                    phase_name=phase_name,
                    agent_id=agent_id,
                    reason_code="agent_status_skipped",
                    reason=f"agent status={agent_result.get('status')}",
                )
                actions.append({
                    "agent_id": agent_id,
                    "op": "skipped",
                    "reason": f"agent status={agent_result.get('status')}",
                })
                continue

            # 拉当前账户状态
            try:
                status_resp = self.engine.handle_command({
                    "action": "status",
                    "strategy_id": agent_id,
                })
                available_cash = float(
                    status_resp["strategy"]["totals"]["cash"]
                )
                positions: dict[str, Any] = {
                    p["symbol"]: p
                    for p in (status_resp["strategy"].get("positions") or [])
                }
            except Exception as exc:
                self._record_phase_rejection(
                    phase_result=phase_result,
                    phase_name=phase_name,
                    agent_id=agent_id,
                    reason_code="status_failed",
                    reason=str(exc),
                )
                actions.append({
                    "agent_id": agent_id,
                    "op": "status_failed",
                    "status": "error",
                    "error": str(exc),
                })
                continue

            candidates = self._phase_candidates_for_execution(
                phase_result=phase_result,
                agent_result=agent_result,
                phase_name=phase_name,
                buy_entry_plan=buy_entry_plan,
            )
            candidates = self._append_execution_bridge_position_exit_candidates(
                candidates=candidates,
                positions=positions,
            )

            # 先卖出 cancel
            for candidate in candidates:
                symbol = str(candidate.get("symbol") or "")
                entry_plan = str(candidate.get("entry_plan") or "")
                if entry_plan != "cancel":
                    continue
                if symbol not in positions:
                    self._record_candidate_rejection(
                        phase_result=phase_result,
                        agent_result=agent_result,
                        phase_name=phase_name,
                        candidate=candidate,
                        side="sell",
                        reason_code="no_position_to_sell",
                        reason="cancel 候选无当前持仓，按旧桥接规则不卖出",
                    )
                    continue
                try:
                    metadata = dict(candidate.get("metadata") or {})
                    sell_command = {
                        "action": "sell",
                        "strategy_id": agent_id,
                        "symbol": symbol,
                        "note": f"{agent_id} {note_suffix} cancel",
                    }
                    sell_percentage = candidate.get("sell_percentage")
                    if sell_percentage is None:
                        sell_percentage = metadata.get("sell_percentage")
                    if sell_percentage not in (None, ""):
                        sell_command["percentage"] = float(sell_percentage)
                    self._record_candidate_intent(
                        phase_result=phase_result,
                        agent_result=agent_result,
                        phase_name=phase_name,
                        candidate=candidate,
                        side="sell",
                        sell_percentage=sell_command.get("percentage"),
                    )
                    response = self.engine.handle_command(sell_command)
                    order = dict(response.get("order") or {})
                    actions.append({
                        "agent_id": agent_id,
                        "symbol": symbol,
                        "op": "sell",
                        "status": "ok",
                        "percentage": sell_command.get("percentage"),
                        "order": order,
                    })
                    # 如果是实验性仓位，记录卖出到探索池
                    if self.league is not None:
                        try:
                            exp_syms = self.league.get_experimental_symbols(agent_id)
                            if symbol in exp_syms:
                                pos_data = positions.get(symbol) or {}
                                sell_price = float(pos_data.get("current_price") or 0)
                                sold_shares = int(pos_data.get("shares") or 0)
                                if sell_price > 0 and sold_shares > 0:
                                    self.league.mark_experimental_sell(
                                        agent_id, symbol, sell_price, sold_shares
                                    )
                        except Exception:
                            pass
                except Exception as exc:
                    self._record_candidate_rejection(
                        phase_result=phase_result,
                        agent_result=agent_result,
                        phase_name=phase_name,
                        candidate=candidate,
                        side="sell",
                        reason_code="sell_failed",
                        reason=str(exc),
                    )
                    actions.append({
                        "agent_id": agent_id,
                        "symbol": symbol,
                        "op": "sell",
                        "status": "error",
                        "error": str(exc),
                    })

            try:
                status_resp = self.engine.handle_command({
                    "action": "status",
                    "strategy_id": agent_id,
                })
                available_cash = float(
                    status_resp["strategy"]["totals"]["cash"]
                )
                positions = {
                    p["symbol"]: p
                    for p in (status_resp["strategy"].get("positions") or [])
                }
            except Exception:
                pass

            # 再处理买入
            for candidate in candidates:
                symbol = str(candidate.get("symbol") or "")
                entry_plan = str(candidate.get("entry_plan") or "")
                if not symbol:
                    continue

                if entry_plan in BUY_INTENT_ENTRY_PLANS and entry_plan != buy_entry_plan:
                    self._record_candidate_rejection(
                        phase_result=phase_result,
                        agent_result=agent_result,
                        phase_name=phase_name,
                        candidate=candidate,
                        side="buy",
                        reason_code="entry_plan_not_executable_in_phase",
                        reason=f"{phase_name} 不执行 entry_plan={entry_plan}",
                    )
                    continue
                if entry_plan == buy_entry_plan:
                    pct = float(candidate.get("suggested_position_pct") or 0.10)
                    metadata = dict(candidate.get("metadata") or {})
                    has_position = symbol in positions
                    if has_position and metadata.get("scale_in_allowed"):
                        pct = float(
                            metadata.get("scale_in_position_pct")
                            or pct * 0.5
                        )
                    budget = round(available_cash * pct, 2)
                    intent = self._record_candidate_intent(
                        phase_result=phase_result,
                        agent_result=agent_result,
                        phase_name=phase_name,
                        candidate=candidate,
                        side="buy",
                        budget=budget,
                    )
                    if has_position and not metadata.get("scale_in_allowed"):
                        self._record_candidate_rejection(
                            phase_result=phase_result,
                            agent_result=agent_result,
                            phase_name=phase_name,
                            candidate=candidate,
                            side="buy",
                            reason_code="existing_position_requires_scale_in",
                            reason="已持仓且 agent 未授权加仓",
                            intent=intent,
                        )
                        actions.append({
                            "agent_id": agent_id,
                            "symbol": symbol,
                            "op": "buy_skipped_existing_position",
                            "reason": "已持仓且 agent 未授权加仓",
                        })
                        continue
                    if budget < MIN_BUY_BUDGET:
                        self._record_candidate_rejection(
                            phase_result=phase_result,
                            agent_result=agent_result,
                            phase_name=phase_name,
                            candidate=candidate,
                            side="buy",
                            reason_code="budget_below_minimum",
                            reason=(
                                f"预算 {budget:.0f} 元低于最小门槛 {MIN_BUY_BUDGET:.0f} 元"
                            ),
                            budget=budget,
                            intent=intent,
                        )
                        actions.append({
                            "agent_id": agent_id,
                            "symbol": symbol,
                            "op": "buy_skipped",
                            "reason": (
                                f"预算 {budget:.0f} 元低于最小门槛 {MIN_BUY_BUDGET:.0f} 元"
                            ),
                        })
                        continue
                    try:
                        response = self.engine.handle_command({
                            "action": "buy",
                            "strategy_id": agent_id,
                            "symbol": symbol,
                            "budget": budget,
                            "note": f"{agent_id} {note_suffix} {buy_entry_plan}",
                        })
                        order = dict(response.get("order") or {})
                        available_cash -= budget  # 本地估算，避免同次循环超买
                        action_record = {
                            "agent_id": agent_id,
                            "symbol": symbol,
                            "op": "buy",
                            "budget": budget,
                            "status": "ok",
                            "order": order,
                        }
                        actions.append(action_record)
                        # 如果是实验性候选，记录到探索池
                        if self.league is not None and self._is_experimental_candidate(candidate):
                            recorded = self._record_experimental_buy(
                                agent_id=agent_id,
                                symbol=symbol,
                                candidate=candidate,
                                order=order,
                                budget=budget,
                                trade_date=str(phase_result.get("trade_date") or ""),
                            )
                            if recorded:
                                action_record["exploration_recorded"] = True
                    except Exception as exc:
                        self._record_candidate_rejection(
                            phase_result=phase_result,
                            agent_result=agent_result,
                            phase_name=phase_name,
                            candidate=candidate,
                            side="buy",
                            reason_code="buy_failed",
                            reason=str(exc),
                            budget=budget,
                            intent=intent,
                        )
                        actions.append({
                            "agent_id": agent_id,
                            "symbol": symbol,
                            "op": "buy",
                            "status": "error",
                            "error": str(exc),
                        })

        summary = {
            "phase": phase_name,
            "trade_date": phase_result.get("trade_date"),
            "bridge_actions": actions,
        }
        portfolio_card_agent_ids = self._portfolio_card_agent_ids(
            phase_name=phase_name,
            phase_result=phase_result,
            actions=actions,
        )
        if portfolio_card_agent_ids and self.runtime_root is not None:
            summary["agent_reports"] = self._build_agent_reports(
                trade_date=str(phase_result.get("trade_date") or ""),
                phase=phase_name,
                actions=actions,
                agent_ids=portfolio_card_agent_ids,
            )
        if self.notifier is not None and portfolio_card_agent_ids and self.runtime_root is not None:
            card_records = self._emit_agent_portfolio_cards(
                reports=dict(summary.get("agent_reports") or {}),
            )
            if card_records:
                summary["portfolio_cards"] = card_records
        return summary

    def _phase_candidates_for_execution(
        self,
        *,
        phase_result: dict[str, Any],
        agent_result: dict[str, Any],
        phase_name: str,
        buy_entry_plan: str,
    ) -> list[dict[str, Any]]:
        candidates = list(agent_result.get("candidates", []) or [])
        if phase_name != "review" or buy_entry_plan != "buy_now":
            return candidates
        return candidates + self._load_selection_creative_buy_candidates(
            phase_result=phase_result,
            agent_result=agent_result,
            existing_candidates=candidates,
        )

    def _append_execution_bridge_position_exit_candidates(
        self,
        *,
        candidates: list[dict[str, Any]],
        positions: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if not positions or not self._has_execution_bridge_global_exit(candidates):
            return candidates
        existing_symbols = {
            str(item.get("symbol") or "")
            for item in candidates
            if item.get("symbol")
        }
        augmented = list(candidates)
        for symbol, position in positions.items():
            if not symbol or symbol in existing_symbols:
                continue
            code = str(position.get("code") or symbol.split(".", 1)[0])
            augmented.append({
                "symbol": symbol,
                "code": code,
                "name": str(position.get("name") or ""),
                "entry_plan": "cancel",
                "suggested_position_pct": 0.0,
                "metadata": {
                    "execution_bridge_v0": True,
                    "synthetic_position_exit": True,
                    "source": "execution_bridge_global_exit",
                    "sell_action": "exit",
                    "downgrade_action": "exit_all_candidates",
                    "max_total_exposure": 0.0,
                },
            })
            existing_symbols.add(symbol)
        return augmented

    def _has_execution_bridge_global_exit(
        self,
        candidates: list[dict[str, Any]],
    ) -> bool:
        for candidate in candidates:
            if str(candidate.get("entry_plan") or "") != "cancel":
                continue
            metadata = dict(candidate.get("metadata") or {})
            if not metadata.get("execution_bridge_v0"):
                continue
            if str(metadata.get("sell_action") or "") != "exit":
                continue
            if str(metadata.get("downgrade_action") or "") != "exit_all_candidates":
                continue
            if self._safe_float(metadata.get("max_total_exposure"), default=1.0) <= 0:
                return True
        return False

    def _load_selection_creative_buy_candidates(
        self,
        *,
        phase_result: dict[str, Any],
        agent_result: dict[str, Any],
        existing_candidates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if self.runtime_root is None:
            return []
        agent_id = str(agent_result.get("agent_id") or "")
        trade_date = str(phase_result.get("trade_date") or "")
        if not agent_id or not trade_date:
            return []
        existing_symbols = {
            str(item.get("symbol") or "")
            for item in existing_candidates
            if item.get("symbol")
        }
        selection_agent = self._load_public_selection_agent_result(trade_date, agent_id)
        if not selection_agent:
            return []
        if selection_agent.get("status") in ("error", "skipped", "blocked"):
            return []
        imported: list[dict[str, Any]] = []
        for candidate in selection_agent.get("candidates", []) or []:
            if not isinstance(candidate, dict):
                continue
            symbol = str(candidate.get("symbol") or "")
            if not symbol or symbol in existing_symbols:
                continue
            if str(candidate.get("entry_plan") or "") != "buy_at_open":
                continue
            if not self._is_experimental_candidate(candidate):
                continue
            converted = dict(candidate)
            converted["entry_plan"] = "buy_now"
            metadata = dict(converted.get("metadata") or {})
            metadata["experimental"] = True
            metadata["creative_execution_source"] = "selection_buy_at_open"
            metadata["original_entry_plan"] = "buy_at_open"
            converted["metadata"] = metadata
            imported.append(converted)
            existing_symbols.add(symbol)
        return imported

    def _load_public_selection_agent_result(
        self,
        trade_date: str,
        agent_id: str,
    ) -> dict[str, Any] | None:
        if self.runtime_root is None:
            return None
        path = self.runtime_root / "public" / trade_date / "selection.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        for item in payload.get("results", []) or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("agent_id") or "") == agent_id:
                return item
        return None

    @staticmethod
    def _is_experimental_candidate(candidate: dict[str, Any]) -> bool:
        return bool(
            candidate.get("experimental")
            or dict(candidate.get("metadata") or {}).get("experimental")
        )

    def _record_experimental_buy(
        self,
        *,
        agent_id: str,
        symbol: str,
        candidate: dict[str, Any],
        order: dict[str, Any],
        budget: float,
        trade_date: str,
    ) -> bool:
        if self.league is None:
            return False
        metadata = dict(candidate.get("metadata") or {})
        quote = dict(metadata.get("quote") or {})
        price = self._safe_float(
            order.get("fill_price")
            or order.get("market_price")
            or quote.get("price")
        )
        if price <= 0:
            return False
        shares = self._safe_int(order.get("quantity"))
        if shares <= 0:
            shares = int(budget / price / 100) * 100
        if shares <= 0:
            return False
        try:
            self.league.mark_experimental_buy(
                agent_id,
                symbol,
                price,
                shares,
                trade_date,
            )
            return True
        except Exception:
            return False

    def _record_candidate_intent(
        self,
        *,
        phase_result: dict[str, Any],
        agent_result: dict[str, Any],
        phase_name: str,
        candidate: dict[str, Any],
        side: str,
        budget: float | None = None,
        sell_percentage: float | None = None,
    ) -> TradingIntent | None:
        intent = TradingIntent.from_candidate(
            trade_date=str(phase_result.get("trade_date") or ""),
            phase=phase_name,
            agent_id=str(agent_result.get("agent_id") or ""),
            agent_name=str(agent_result.get("agent_name") or ""),
            candidate=candidate,
            side=side,
            generated_at=self._intent_generated_at(),
            budget=budget,
            sell_percentage=sell_percentage,
        )
        try:
            self.intent_gate.record_intent(intent)
        except Exception:
            pass
        return intent

    def _record_candidate_rejection(
        self,
        *,
        phase_result: dict[str, Any],
        agent_result: dict[str, Any],
        phase_name: str,
        candidate: dict[str, Any],
        side: str,
        reason_code: str,
        reason: str,
        budget: float | None = None,
        intent: TradingIntent | None = None,
    ) -> None:
        if intent is None:
            intent = TradingIntent.from_candidate(
                trade_date=str(phase_result.get("trade_date") or ""),
                phase=phase_name,
                agent_id=str(agent_result.get("agent_id") or ""),
                agent_name=str(agent_result.get("agent_name") or ""),
                candidate=candidate,
                side=side,
                generated_at=self._intent_generated_at(),
                budget=budget,
            )
        rejection = TradingIntentRejection(
            trade_date=str(phase_result.get("trade_date") or ""),
            phase=phase_name,
            agent_id=str(agent_result.get("agent_id") or ""),
            symbol=str(candidate.get("symbol") or ""),
            side=side,
            reason_code=reason_code,
            reason=reason,
            generated_at=self._intent_generated_at(),
            intent=intent,
        )
        try:
            self.intent_gate.record_rejection(rejection)
        except Exception:
            pass

    def _record_phase_rejection(
        self,
        *,
        phase_result: dict[str, Any],
        phase_name: str,
        agent_id: str,
        reason_code: str,
        reason: str,
    ) -> None:
        rejection = TradingIntentRejection(
            trade_date=str(phase_result.get("trade_date") or ""),
            phase=phase_name,
            agent_id=agent_id,
            reason_code=reason_code,
            reason=reason,
            generated_at=self._intent_generated_at(),
        )
        try:
            self.intent_gate.record_rejection(rejection)
        except Exception:
            pass

    def _intent_generated_at(self) -> str:
        try:
            return self.now_provider().isoformat(timespec="seconds")
        except Exception:
            return _now_local().isoformat(timespec="seconds")

    @staticmethod
    def _safe_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------ #
    # reflection：读取 P&L，落盘到 daily_returns.jsonl                    #
    # ------------------------------------------------------------------ #

    def _on_reflection(self, phase_result: dict[str, Any]) -> dict[str, Any]:
        trade_date = str(phase_result.get("trade_date") or "")
        records: list[dict[str, Any]] = []
        for agent_result in phase_result.get("results", []) or []:
            agent_id = str(agent_result.get("agent_id") or "")
            if not agent_id:
                continue
            try:
                status_resp = self.engine.handle_command({
                    "action": "status",
                    "strategy_id": agent_id,
                })
                totals = status_resp["strategy"].get("totals") or {}
                record: dict[str, Any] = {
                    "trade_date": trade_date,
                    "agent_id": agent_id,
                    "equity": totals.get("equity"),
                    "total_pnl": totals.get("total_pnl"),
                    "total_return_pct": totals.get("total_return_pct"),
                    "realized_pnl": totals.get("realized_pnl"),
                    "unrealized_pnl": totals.get("unrealized_pnl"),
                    "position_count": len(
                        status_resp["strategy"].get("positions") or []
                    ),
                }
                self._append_daily_return(agent_id, record)
                self._refresh_summary(agent_id)
                self._review_creative_strategy(agent_id, trade_date, record)
                records.append({**record, "status": "ok"})
            except Exception as exc:
                records.append({
                    "agent_id": agent_id,
                    "trade_date": trade_date,
                    "status": "error",
                    "error": str(exc),
                })
        bridge_summary: dict[str, Any] = {
            "phase": "reflection",
            "trade_date": trade_date,
            "performance_records": records,
        }
        # 联赛月度结算检查（在 P&L 落盘和 refresh_summary 之后执行）
        if self.league is not None:
            try:
                settlement = self.league.check_and_settle(self.performance_root)
                if settlement:
                    bridge_summary["league_settlement"] = settlement
            except Exception:
                # 联赛结算异常不能影响主反思流程
                pass

        # 检查各 agent 探索池毕业
        if self.league is not None:
            graduations: list[dict[str, Any]] = []
            for agent_result in phase_result.get("results", []) or []:
                agent_id = str(agent_result.get("agent_id") or "")
                if not agent_id:
                    continue
                try:
                    # 取当前持仓价格
                    status_resp = self.engine.handle_command({
                        "action": "status",
                        "strategy_id": agent_id,
                    })
                    current_prices = {
                        p["symbol"]: float(p.get("current_price") or 0)
                        for p in (status_resp["strategy"].get("positions") or [])
                        if p.get("symbol") and p.get("current_price")
                    }
                    grad = self.league.check_exploration_graduation(agent_id, current_prices)
                    if grad:
                        graduations.append(grad)
                except Exception:
                    pass
            if graduations:
                bridge_summary["exploration_graduations"] = graduations

        return bridge_summary

    def _review_creative_strategy(
        self,
        agent_id: str,
        trade_date: str,
        record: dict[str, Any],
    ) -> None:
        if self.runtime_root is None:
            return
        try:
            from wyckoff_quant.core.creative_strategy_store import (
                DEFAULT_CREATIVE_STRATEGIES,
                CreativeStrategyStore,
            )

            if agent_id not in DEFAULT_CREATIVE_STRATEGIES:
                return
            store = CreativeStrategyStore(self.runtime_root)
            strategy = store.ensure_strategy(agent_id)
            store.review_strategy(
                agent_id,
                trade_date=trade_date,
                phase_status="ok",
                performance=record,
                strategy=strategy,
                source="bridge_performance",
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # 内部工具                                                              #
    # ------------------------------------------------------------------ #

    def _append_daily_return(self, agent_id: str, record: dict[str, Any]) -> None:
        path = self.performance_root / agent_id / "daily_returns.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _refresh_summary(self, agent_id: str) -> None:
        try:
            from wyckoff_quant.core.agent_performance_tracker import AgentPerformanceTracker
            AgentPerformanceTracker(self.performance_root).refresh_summary(agent_id)
        except Exception:
            pass

    def _in_phase_window(self, phase_name: str) -> bool:
        current = self.now_provider().timetz().replace(tzinfo=None)
        start, end = PHASE_WINDOWS[phase_name]
        return start <= current <= end

    def _non_trade_day_reason(self, phase_name: str) -> str | None:
        current = self.now_provider()
        if is_a_share_trade_day(current):
            return None
        reason = a_share_market_guard_reason(current) or "当前为非交易日"
        return f"{phase_name} 仅允许在 A 股交易日执行桥接下单，{reason}。"

    def _phase_window_reason(self, phase_name: str) -> str:
        start, end = PHASE_WINDOWS[phase_name]
        return (
            f"{phase_name} 仅允许在 {start.strftime('%H:%M')} - "
            f"{end.strftime('%H:%M')} 执行桥接下单，当前已跳过。"
        )

    def _market_session_reason(self, phase_name: str) -> str | None:
        current = self.now_provider()
        reason = a_share_market_guard_reason(current)
        if reason is None or not is_a_share_trade_day(current):
            return None
        return f"{phase_name} 仅允许在 A 股盘中执行桥接下单，{reason}。"

    def _real_trade_agent_ids(self, actions: list[dict[str, Any]]) -> list[str]:
        return sorted(
            {
                str(item.get("agent_id") or "")
                for item in actions
                if str(item.get("agent_id") or "") in MAIN_STRATEGY_IDS
                and str(item.get("op") or "") in {"buy", "sell"}
                and str(item.get("status") or "") == "ok"
            }
        )

    def _portfolio_card_agent_ids(
        self,
        *,
        phase_name: str,
        phase_result: dict[str, Any],
        actions: list[dict[str, Any]],
    ) -> list[str]:
        agent_ids = set(self._real_trade_agent_ids(actions))
        if phase_name == "review":
            agent_ids.update(self._static_review_card_agent_ids(phase_result))
        return sorted(agent_id for agent_id in agent_ids if agent_id)

    def _static_review_card_agent_ids(self, phase_result: dict[str, Any]) -> list[str]:
        agent_ids: set[str] = set()
        for agent_result in phase_result.get("results", []) or []:
            agent_id = str(agent_result.get("agent_id") or "")
            if agent_id not in MAIN_STRATEGY_IDS:
                continue
            if str(agent_result.get("status") or "") != "ok":
                continue
            if self._result_has_dynamic_followup(agent_result):
                continue
            if not list(agent_result.get("candidates") or []):
                continue
            agent_ids.add(agent_id)
        return sorted(agent_ids)

    def _result_has_dynamic_followup(self, agent_result: dict[str, Any]) -> bool:
        return bool(agent_result.get("next_phase")) or bool(agent_result.get("next_run_at"))

    def _build_agent_reports(
        self,
        *,
        trade_date: str,
        phase: str,
        actions: list[dict[str, Any]],
        agent_ids: list[str],
    ) -> dict[str, dict[str, Any]]:
        try:
            from wyckoff_quant.interfaces.group_portfolio_card import (
                AgentPortfolioCardReporter,
            )

            reporter = AgentPortfolioCardReporter(
                engine=self.engine,
                performance_root=self.performance_root,
                reports_root=self.runtime_root.parent / "reports" / "agent_portfolio_cards",
                league=self.league,
            )
            reports: dict[str, dict[str, Any]] = {}
            for agent_id in agent_ids:
                reports[agent_id] = reporter.generate(
                    trade_date=trade_date,
                    phase=phase,
                    agent_id=agent_id,
                    actions=[
                        dict(item)
                        for item in actions
                        if str(item.get("agent_id") or "") == agent_id
                        and str(item.get("op") or "") in {"buy", "sell"}
                        and str(item.get("status") or "") == "ok"
                    ],
                )
            return reports
        except Exception as exc:
            return {
                agent_id: {
                    "kind": "agent_portfolio_card",
                    "agent_id": agent_id,
                    "trade_date": trade_date,
                    "phase": phase,
                    "status": "error",
                    "error": str(exc),
                }
                for agent_id in agent_ids
            }

    def _emit_agent_portfolio_cards(self, *, reports: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for agent_id, report in reports.items():
            if report.get("status") == "error":
                records.append(dict(report))
                continue
            try:
                records.append(self.notifier.notify_agent_portfolio_card(report))
            except Exception as exc:
                records.append({
                    "kind": "agent_portfolio_card",
                    "agent_id": agent_id,
                    "trade_date": report.get("trade_date"),
                    "phase": report.get("phase"),
                    "status": "error",
                    "error": str(exc),
                })
        return records


__all__ = ["AgentTradingBridge", "DEFAULT_PERFORMANCE_ROOT", "MIN_BUY_BUDGET"]
