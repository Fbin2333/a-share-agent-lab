"""
AgentTradingBridge 单元测试。

用 FakePaperTradingEngine 替代真实引擎，验证：
- selection: 每个 agent 都被 configure_strategy
- review: buy_now 触发买入；cancel 且持仓时触发卖出；cancel 但无持仓时跳过
- review: agent status=error 时整个 agent 跳过
- review: 预算低于门槛时跳过买入
- reflection: P&L 落盘到 daily_returns.jsonl，且格式正确
- 单 agent 引擎抛异常时不影响其他 agent
"""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from wyckoff_quant.core.agent_league import AgentLeague
from wyckoff_quant.agents.main_selection_agents import CONTINUOUS_EXECUTION_PHASE
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository
from wyckoff_quant.agents.main_selection_intents import TRADING_INTENT_INTERFACE_VERSION
from wyckoff_quant.interfaces.agent_trading_bridge import AgentTradingBridge


# ------------------------------------------------------------------ #
# Fake 引擎                                                           #
# ------------------------------------------------------------------ #

class FakePaperTradingEngine:
    """只记录调用序列，不做真实交易。"""

    def __init__(
        self,
        *,
        initial_cash: float = 100_000.0,
        positions: dict[str, Any] | None = None,
        raise_on_strategy_id: str | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._cash = initial_cash
        self._positions: list[dict[str, Any]] = list(positions or [])
        self._raise_on = raise_on_strategy_id  # 指定某个 agent_id 时抛异常

    def handle_command(self, command: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(command))
        action = str(command.get("action") or "")
        strategy_id = str(command.get("strategy_id") or "")

        if self._raise_on and strategy_id == self._raise_on:
            raise RuntimeError(f"fake error for {strategy_id}")

        if action == "configure_strategy":
            return {"strategy": {"strategy_id": strategy_id}}

        if action == "status":
            return {
                "strategy": {
                    "strategy_id": strategy_id,
                    "totals": {
                        "cash": self._cash,
                        "equity": self._cash + 5000.0,
                        "total_pnl": 500.0,
                        "total_return_pct": 0.5,
                        "realized_pnl": 200.0,
                        "unrealized_pnl": 300.0,
                    },
                    "positions": self._positions,
                }
            }

        if action in ("buy", "sell"):
            return {"order": {"order_id": "fake_order"}}

        return {}


class StubNotifier:
    def __init__(self) -> None:
        self.phase_results: list[dict[str, Any]] = []
        self.bridge_calls: list[dict[str, Any]] = []
        self.portfolio_cards: list[dict[str, Any]] = []

    def notify_phase_result(self, agent_result: dict[str, Any]) -> dict[str, Any]:
        self.phase_results.append(dict(agent_result))
        return {"status": "ok"}

    def notify_bridge_actions(
        self,
        phase_result: dict[str, Any],
        bridge_summary: dict[str, Any],
    ) -> list[dict[str, Any]]:
        self.bridge_calls.append(
            {
                "phase_result": dict(phase_result),
                "bridge_summary": dict(bridge_summary),
            }
        )
        return [{"status": "ok", "agent_id": "stub"}]

    def notify_portfolio_card(self, report: dict[str, Any]) -> dict[str, Any]:
        self.portfolio_cards.append(dict(report))
        return {"status": "ok", "message_id": "portfolio-card-1"}

    def notify_agent_portfolio_card(self, report: dict[str, Any]) -> dict[str, Any]:
        self.portfolio_cards.append(dict(report))
        return {"status": "ok", "message_id": "agent-portfolio-card-1"}


class FakePortfolioCardEngine(FakePaperTradingEngine):
    def handle_command(self, command: dict[str, Any]) -> dict[str, Any]:
        action = str(command.get("action") or "")
        strategy_id = str(command.get("strategy_id") or "")
        if action == "status" and not strategy_id:
            return {
                "summary": {
                    "strategy_count": 1,
                    "cash": 85000.0,
                    "market_value": 16000.0,
                    "equity": 101000.0,
                    "total_pnl": 1000.0,
                },
                "leaderboard": [
                    {
                        "strategy_id": "wyckoff",
                        "display_name": "wyckoff",
                        "mechanism": "wyckoff",
                        "equity": 101000.0,
                        "total_pnl": 1000.0,
                        "positions_count": 1,
                    }
                ],
            }
        return super().handle_command(command)


# ------------------------------------------------------------------ #
# 辅助函数：构造 phase_result                                          #
# ------------------------------------------------------------------ #

def _make_phase_result(
    phase: str,
    trade_date: str = "2026-04-03",
    *,
    agents: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "phase": phase,
        "trade_date": trade_date,
        "results": agents,
    }


def _agent(
    agent_id: str,
    *,
    status: str = "ok",
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "agent_id": agent_id,
        "agent_name": agent_id,
        "status": status,
        "candidates": candidates or [],
    }


def _candidate(symbol: str, entry_plan: str, position_pct: float = 0.15) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "entry_plan": entry_plan,
        "suggested_position_pct": position_pct,
    }


# ------------------------------------------------------------------ #
# 测试用例                                                             #
# ------------------------------------------------------------------ #

class TestAgentTradingBridgeSelection(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.perf_root = Path(self.tempdir.name) / "performance"
        self.engine = FakePaperTradingEngine()
        self.bridge = AgentTradingBridge(
            engine=self.engine,
            performance_root=self.perf_root,
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_selection_configures_all_agents(self) -> None:
        phase_result = _make_phase_result(
            "selection",
            agents=[
                _agent("wyckoff"),
                _agent("chan"),
                _agent("wkfnew"),
                _agent("duanxian-king"),
                _agent("chain"),
                _agent("pankou"),
                _agent("zihan"),
                _agent("oversold-hammer"),
                _agent("oversold-engulf"),
                _agent("stopping-volume-reversal"),
                _agent("ma5-reclaim-reversal"),
                _agent("oversold-gap-reversal"),
                _agent("nirvana"),
            ],
        )
        summary = self.bridge.execute(phase_result)
        self.assertEqual(summary["phase"], "selection")
        configured = [
            c["strategy_id"]
            for c in self.engine.calls
            if c.get("action") == "configure_strategy"
        ]
        self.assertCountEqual(
            configured,
            [
                "wyckoff",
                "chan",
                "wkfnew",
                "duanxian-king",
                "chain",
                "pankou",
                "zihan",
                "oversold-hammer",
                "oversold-engulf",
                "stopping-volume-reversal",
                "ma5-reclaim-reversal",
                "oversold-gap-reversal",
                "nirvana",
            ],
        )

    def test_selection_records_ok_for_each_agent(self) -> None:
        phase_result = _make_phase_result(
            "selection",
            agents=[_agent("wyckoff"), _agent("chan")],
        )
        summary = self.bridge.execute(phase_result)
        statuses = [a["status"] for a in summary["bridge_actions"]]
        self.assertEqual(statuses, ["ok", "ok"])

    def test_selection_engine_error_recorded_per_agent(self) -> None:
        engine = FakePaperTradingEngine(raise_on_strategy_id="chan")
        bridge = AgentTradingBridge(engine=engine, performance_root=self.perf_root)
        phase_result = _make_phase_result(
            "selection",
            agents=[_agent("wyckoff"), _agent("chan")],
        )
        summary = bridge.execute(phase_result)
        by_id = {a["agent_id"]: a for a in summary["bridge_actions"]}
        self.assertEqual(by_id["wyckoff"]["status"], "ok")
        self.assertEqual(by_id["chan"]["status"], "error")


class TestAgentTradingBridgeReview(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.perf_root = Path(self.tempdir.name) / "performance"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _bridge(self, **engine_kwargs: Any) -> tuple[AgentTradingBridge, FakePaperTradingEngine]:
        engine = FakePaperTradingEngine(**engine_kwargs)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
        )
        return bridge, engine

    def test_buy_now_triggers_buy(self) -> None:
        bridge, engine = self._bridge(initial_cash=100_000.0)
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        buy_calls = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(buy_calls), 1)
        self.assertEqual(buy_calls[0]["symbol"], "600519.SH")
        self.assertAlmostEqual(buy_calls[0]["budget"], 20_000.0, places=1)

        action_ops = [a["op"] for a in summary["bridge_actions"]]
        self.assertIn("buy", action_ops)

    def test_buy_now_records_intent_without_changing_buy_command(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
            event_repo=event_repo,
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )

        summary = bridge.execute(phase_result)

        self.assertNotIn("intents", summary)
        buy_calls = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(buy_calls), 1)
        self.assertEqual(buy_calls[0]["symbol"], "600519.SH")
        self.assertAlmostEqual(buy_calls[0]["budget"], 20_000.0, places=1)
        intents = event_repo.load_stream("2026-04-03", "intents")
        self.assertEqual(len(intents), 1)
        payload = intents[0]["payload"]
        self.assertEqual(payload["intent_interface_version"], TRADING_INTENT_INTERFACE_VERSION)
        self.assertEqual(payload["agent_id"], "wyckoff")
        self.assertEqual(payload["symbol"], "600519.SH")
        self.assertEqual(payload["side"], "buy")
        self.assertAlmostEqual(payload["budget"], 20_000.0, places=1)
        self.assertEqual(event_repo.load_stream("2026-04-03", "rejections"), [])

    def test_cancel_with_position_triggers_sell(self) -> None:
        positions = [{"symbol": "000001.SZ", "quantity": 1000}]
        bridge, engine = self._bridge(positions=positions)
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("chan", candidates=[
                    _candidate("000001.SZ", "cancel"),
                ]),
            ],
        )
        bridge.execute(phase_result)
        sell_calls = [c for c in engine.calls if c.get("action") == "sell"]
        self.assertEqual(len(sell_calls), 1)
        self.assertEqual(sell_calls[0]["symbol"], "000001.SZ")

    def test_cancel_with_sell_percentage_passes_reduce_to_engine(self) -> None:
        positions = [{"symbol": "000001.SZ", "quantity": 1000}]
        bridge, engine = self._bridge(positions=positions)
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("chan", candidates=[
                    {
                        "symbol": "000001.SZ",
                        "entry_plan": "cancel",
                        "metadata": {"sell_percentage": 50},
                    },
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        sell_calls = [c for c in engine.calls if c.get("action") == "sell"]
        self.assertEqual(len(sell_calls), 1)
        self.assertEqual(sell_calls[0]["percentage"], 50.0)
        sell_actions = [a for a in summary["bridge_actions"] if a.get("op") == "sell"]
        self.assertEqual(sell_actions[0]["percentage"], 50.0)

    def test_cancel_without_position_no_sell(self) -> None:
        bridge, engine = self._bridge(positions=[])  # 空持仓
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("chan", candidates=[
                    _candidate("000001.SZ", "cancel"),
                ]),
            ],
        )
        bridge.execute(phase_result)
        sell_calls = [c for c in engine.calls if c.get("action") == "sell"]
        self.assertEqual(len(sell_calls), 0)

    def test_execution_bridge_global_exit_sells_unlisted_position(self) -> None:
        positions = [{"symbol": "600330.SH", "quantity": 100, "name": "天通股份"}]
        bridge, engine = self._bridge(positions=positions)
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("nirvana", candidates=[
                    {
                        "symbol": "600381.SH",
                        "entry_plan": "cancel",
                        "metadata": {
                            "execution_bridge_v0": True,
                            "sell_action": "exit",
                            "downgrade_action": "exit_all_candidates",
                            "max_total_exposure": 0.0,
                        },
                    },
                ]),
            ],
        )

        summary = bridge.execute(phase_result)

        sell_calls = [c for c in engine.calls if c.get("action") == "sell"]
        self.assertEqual(len(sell_calls), 1)
        self.assertEqual(sell_calls[0]["strategy_id"], "nirvana")
        self.assertEqual(sell_calls[0]["symbol"], "600330.SH")
        sell_actions = [a for a in summary["bridge_actions"] if a.get("op") == "sell"]
        self.assertEqual(sell_actions[0]["symbol"], "600330.SH")

    def test_intraday_check_executes_cancel_but_never_buys(self) -> None:
        positions = [{"symbol": "000001.SZ", "quantity": 1000}]
        engine = FakePaperTradingEngine(initial_cash=100_000.0, positions=positions)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T11:00:00+08:00"),
        )
        phase_result = _make_phase_result(
            "intraday_check",
            agents=[
                _agent(
                    "wyckoff",
                    candidates=[
                        {
                            "symbol": "000001.SZ",
                            "entry_plan": "cancel",
                            "metadata": {"sell_percentage": 50},
                        },
                        _candidate("600519.SH", "buy_now", position_pct=0.20),
                    ],
                ),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertEqual(summary["phase"], "intraday_check")
        sell_calls = [c for c in engine.calls if c.get("action") == "sell"]
        buy_calls = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(sell_calls), 1)
        self.assertEqual(sell_calls[0]["percentage"], 50.0)
        self.assertEqual(len(buy_calls), 0)

    def test_intraday_check_records_buy_rejection_without_buying(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T11:00:00+08:00"),
            event_repo=event_repo,
        )
        phase_result = _make_phase_result(
            "intraday_check",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )

        bridge.execute(phase_result)

        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        rejections = event_repo.load_stream("2026-04-03", "rejections")
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0]["payload"]["reason_code"], "entry_plan_not_executable_in_phase")
        self.assertEqual(rejections[0]["payload"]["intent"]["symbol"], "600519.SH")

    def test_budget_below_min_skips_buy(self) -> None:
        # 可用现金极少，budget 会低于 MIN_BUY_BUDGET
        bridge, engine = self._bridge(initial_cash=100.0)
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.10),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        buy_calls = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(buy_calls), 0)
        skipped = [a for a in summary["bridge_actions"] if a.get("op") == "buy_skipped"]
        self.assertEqual(len(skipped), 1)

    def test_budget_below_min_records_rejection_without_buying(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        engine = FakePaperTradingEngine(initial_cash=100.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
            event_repo=event_repo,
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.10),
                ]),
            ],
        )

        bridge.execute(phase_result)

        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        self.assertEqual(len(event_repo.load_stream("2026-04-03", "intents")), 1)
        rejections = event_repo.load_stream("2026-04-03", "rejections")
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0]["payload"]["reason_code"], "budget_below_minimum")
        self.assertAlmostEqual(rejections[0]["payload"]["intent"]["budget"], 10.0, places=1)

    def test_error_agent_status_skips_all_candidates(self) -> None:
        bridge, engine = self._bridge()
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", status="error", candidates=[
                    _candidate("600519.SH", "buy_now"),
                ]),
            ],
        )
        bridge.execute(phase_result)
        buy_calls = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(buy_calls), 0)

    def test_review_does_not_emit_text_trade_notification(self) -> None:
        notifier = StubNotifier()
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            notifier=notifier,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertEqual(len(notifier.bridge_calls), 0)
        self.assertNotIn("notifications", summary)

    def test_review_emits_agent_portfolio_card(self) -> None:
        notifier = StubNotifier()
        engine = FakePortfolioCardEngine(
            initial_cash=100_000.0,
            positions=[
                {
                    "symbol": "600519.SH",
                    "name": "贵州茅台",
                    "quantity": 100,
                    "sellable_quantity": 100,
                    "t1_blocked_quantity": 0,
                    "avg_cost": 100.0,
                    "latest_price": 101.0,
                    "unrealized_pnl": 100.0,
                    "unrealized_return_pct": 1.0,
                }
            ],
        )
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        runtime_root.mkdir(parents=True, exist_ok=True)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            notifier=notifier,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("000001.SZ", "buy_now", position_pct=0.12),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertEqual(len(notifier.portfolio_cards), 1)
        self.assertEqual(summary["portfolio_cards"][0]["status"], "ok")
        self.assertTrue(
            (runtime_root.parent / "reports" / "agent_portfolio_cards" / "2026-04-03" / "review" / "wyckoff.png").exists()
        )

    def test_engine_buy_error_does_not_affect_other_agents(self) -> None:
        engine = FakePaperTradingEngine(raise_on_strategy_id="wyckoff")
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now"),
                ]),
                _agent("wkfnew", candidates=[
                    _candidate("000001.SZ", "buy_now"),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        by_id_and_symbol = {
            (a.get("agent_id"), a.get("symbol")): a
            for a in summary["bridge_actions"]
            if a.get("symbol")
        }
        # wyckoff 的 status 拉取会失败（raise_on_strategy_id）
        wyckoff_actions = [
            a for a in summary["bridge_actions"] if a.get("agent_id") == "wyckoff"
        ]
        self.assertTrue(any(a.get("status") == "error" for a in wyckoff_actions))
        # wkfnew 的买入应该成功
        wkfnew_buy = by_id_and_symbol.get(("wkfnew", "000001.SZ"))
        self.assertIsNotNone(wkfnew_buy)
        self.assertEqual(wkfnew_buy["status"], "ok")

    def test_close_review_sells_then_buys(self) -> None:
        positions = [{"symbol": "000001.SZ", "quantity": 1000}]
        engine = FakePaperTradingEngine(initial_cash=100_000.0, positions=positions)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T14:45:00+08:00"),
        )
        phase_result = _make_phase_result(
            "close_review",
            agents=[
                _agent(
                    "wyckoff",
                    candidates=[
                        _candidate("000001.SZ", "cancel"),
                        _candidate("600519.SH", "buy_before_close", position_pct=0.20),
                    ],
                ),
            ],
        )
        summary = bridge.execute(phase_result)
        ops = [call["action"] for call in engine.calls]
        self.assertIn("sell", ops)
        self.assertIn("buy", ops)
        sell_index = ops.index("sell")
        buy_index = ops.index("buy")
        self.assertLess(sell_index, buy_index)
        self.assertEqual(summary["phase"], "close_review")

    def test_close_review_existing_position_requires_scale_in_flag(self) -> None:
        positions = [{"symbol": "600519.SH", "quantity": 1000}]
        engine = FakePaperTradingEngine(initial_cash=100_000.0, positions=positions)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T14:45:00+08:00"),
        )
        phase_result = _make_phase_result(
            "close_review",
            agents=[
                _agent(
                    "wyckoff",
                    candidates=[
                        {
                            "symbol": "600519.SH",
                            "entry_plan": "buy_before_close",
                            "suggested_position_pct": 0.20,
                            "metadata": {},
                        }
                    ],
                ),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertFalse(any(call.get("action") == "buy" for call in engine.calls))
        skipped = [item for item in summary["bridge_actions"] if item.get("op") == "buy_skipped_existing_position"]
        self.assertEqual(len(skipped), 1)

    def test_close_review_existing_position_allows_scale_in(self) -> None:
        positions = [{"symbol": "600519.SH", "quantity": 1000}]
        engine = FakePaperTradingEngine(initial_cash=100_000.0, positions=positions)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T14:45:00+08:00"),
        )
        phase_result = _make_phase_result(
            "close_review",
            agents=[
                _agent(
                    "wyckoff",
                    candidates=[
                        {
                            "symbol": "600519.SH",
                            "entry_plan": "buy_before_close",
                            "suggested_position_pct": 0.20,
                            "metadata": {
                                "scale_in_allowed": True,
                                "scale_in_position_pct": 0.10,
                            },
                        }
                    ],
                ),
            ],
        )
        bridge.execute(phase_result)
        buy_calls = [call for call in engine.calls if call.get("action") == "buy"]
        self.assertEqual(len(buy_calls), 1)
        self.assertAlmostEqual(buy_calls[0]["budget"], 10_000.0, places=1)

    def test_review_outside_window_skips_buy(self) -> None:
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T01:39:00+08:00"),
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        self.assertEqual(summary["bridge_actions"][0]["op"], "phase_window_skip")

    def test_review_outside_window_records_phase_rejection(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T01:39:00+08:00"),
            event_repo=event_repo,
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )

        bridge.execute(phase_result)

        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        rejections = event_repo.load_stream("2026-04-03", "rejections")
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0]["payload"]["reason_code"], "phase_window_skip")

    def test_review_on_weekend_skips_buy(self) -> None:
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-04T10:00:00+08:00"),
        )
        phase_result = _make_phase_result(
            "review",
            trade_date="2026-04-04",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        self.assertEqual(summary["bridge_actions"][0]["op"], "phase_window_skip")
        self.assertIn("非交易日", summary["bridge_actions"][0]["reason"])

    def test_review_on_weekend_with_off_window_execution_still_skips_buy(self) -> None:
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-04T10:00:00+08:00"),
            enforce_phase_windows=False,
        )
        phase_result = _make_phase_result(
            "review",
            trade_date="2026-04-04",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )
        summary = bridge.execute(phase_result)
        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        self.assertEqual(summary["bridge_actions"][0]["op"], "phase_window_skip")
        self.assertIn("非交易日", summary["bridge_actions"][0]["reason"])

    def test_continuous_execution_disabled_by_default(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        event_repo = MainSelectionRuntimeEventRepository(runtime_root)
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
            event_repo=event_repo,
        )
        phase_result = _make_phase_result(
            CONTINUOUS_EXECUTION_PHASE,
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )

        summary = bridge.execute(phase_result)

        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        self.assertEqual(summary["phase"], CONTINUOUS_EXECUTION_PHASE)
        self.assertEqual(summary["bridge_actions"][0]["op"], "continuous_execution_disabled")
        rejections = event_repo.load_stream("2026-04-03", "rejections")
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0]["payload"]["reason_code"], "continuous_execution_disabled")

    def test_continuous_execution_flag_allows_buy_now_during_market_session(self) -> None:
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:00:00+08:00"),
            enable_continuous_execution=True,
        )
        phase_result = _make_phase_result(
            CONTINUOUS_EXECUTION_PHASE,
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )

        summary = bridge.execute(phase_result)

        buy_calls = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(buy_calls), 1)
        self.assertEqual(buy_calls[0]["symbol"], "600519.SH")
        self.assertAlmostEqual(buy_calls[0]["budget"], 20_000.0, places=1)
        self.assertEqual(summary["phase"], CONTINUOUS_EXECUTION_PHASE)
        self.assertIn("buy", [item["op"] for item in summary["bridge_actions"]])

    def test_continuous_execution_flag_still_skips_lunch_break(self) -> None:
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T12:00:00+08:00"),
            enable_continuous_execution=True,
        )
        phase_result = _make_phase_result(
            CONTINUOUS_EXECUTION_PHASE,
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("600519.SH", "buy_now", position_pct=0.20),
                ]),
            ],
        )

        summary = bridge.execute(phase_result)

        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))
        self.assertEqual(summary["bridge_actions"][0]["op"], "phase_window_skip")
        self.assertIn("A 股交易时段", summary["bridge_actions"][0]["reason"])


    def test_experimental_metadata_records_exploration_buy(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        league = AgentLeague(runtime_root)
        bridge = AgentTradingBridge(
            engine=FakePaperTradingEngine(initial_cash=100_000.0),
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:05:00+08:00"),
            league=league,
        )
        phase_result = _make_phase_result(
            "review",
            agents=[
                _agent(
                    "wyckoff",
                    candidates=[
                        {
                            "symbol": "000001.SZ",
                            "entry_plan": "buy_now",
                            "suggested_position_pct": 0.10,
                            "metadata": {
                                "experimental": True,
                                "quote": {"price": 10.0},
                            },
                        }
                    ],
                )
            ],
        )

        bridge.execute(phase_result)

        self.assertIn("000001.SZ", league.get_experimental_symbols("wyckoff"))

    def test_review_imports_selection_creative_buy_at_open(self) -> None:
        class FillAwareFakeEngine(FakePaperTradingEngine):
            def handle_command(self, command: dict[str, Any]) -> dict[str, Any]:
                if command.get("action") == "buy":
                    self.calls.append(dict(command))
                    return {
                        "order": {
                            "order_id": "creative_order",
                            "fill_price": 12.0,
                            "quantity": 800,
                        }
                    }
                return super().handle_command(command)

        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        selection_dir = runtime_root / "public" / "2026-04-03"
        selection_dir.mkdir(parents=True, exist_ok=True)
        (selection_dir / "selection.json").write_text(
            json.dumps(
                {
                    "phase": "selection",
                    "trade_date": "2026-04-03",
                    "results": [
                        {
                            "agent_id": "wyckoff",
                            "status": "ok",
                            "candidates": [
                                {
                                    "symbol": "000001.SZ",
                                    "entry_plan": "buy_at_open",
                                    "suggested_position_pct": 0.08,
                                    "experimental": True,
                                    "metadata": {"experimental": True},
                                }
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        league = AgentLeague(runtime_root)
        engine = FillAwareFakeEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:05:00+08:00"),
            league=league,
        )
        phase_result = _make_phase_result(
            "review",
            trade_date="2026-04-03",
            agents=[_agent("wyckoff", candidates=[])],
        )

        summary = bridge.execute(phase_result)

        buys = [c for c in engine.calls if c.get("action") == "buy"]
        self.assertEqual(len(buys), 1)
        self.assertEqual(buys[0]["symbol"], "000001.SZ")
        buy_actions = [a for a in summary["bridge_actions"] if a.get("op") == "buy"]
        self.assertEqual(buy_actions[0]["status"], "ok")
        self.assertTrue(buy_actions[0]["exploration_recorded"])
        self.assertIn("000001.SZ", league.get_experimental_symbols("wyckoff"))

    def test_review_current_candidate_blocks_selection_creative_import(self) -> None:
        runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        selection_dir = runtime_root / "public" / "2026-04-03"
        selection_dir.mkdir(parents=True, exist_ok=True)
        (selection_dir / "selection.json").write_text(
            json.dumps(
                {
                    "phase": "selection",
                    "trade_date": "2026-04-03",
                    "results": [
                        {
                            "agent_id": "wyckoff",
                            "status": "ok",
                            "candidates": [
                                {
                                    "symbol": "000001.SZ",
                                    "entry_plan": "buy_at_open",
                                    "suggested_position_pct": 0.08,
                                    "experimental": True,
                                    "metadata": {
                                        "experimental": True,
                                        "quote": {"price": 10.0},
                                    },
                                }
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        engine = FakePaperTradingEngine(initial_cash=100_000.0)
        bridge = AgentTradingBridge(
            engine=engine,
            performance_root=self.perf_root,
            runtime_root=runtime_root,
            now_provider=lambda: datetime.fromisoformat("2026-04-03T10:05:00+08:00"),
            league=AgentLeague(runtime_root),
        )
        phase_result = _make_phase_result(
            "review",
            trade_date="2026-04-03",
            agents=[
                _agent("wyckoff", candidates=[
                    _candidate("000001.SZ", "keep_waiting", position_pct=0.08),
                ]),
            ],
        )

        bridge.execute(phase_result)

        self.assertFalse(any(c.get("action") == "buy" for c in engine.calls))


class TestAgentTradingBridgeReflection(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.perf_root = Path(self.tempdir.name) / "performance"
        self.engine = FakePaperTradingEngine()
        self.bridge = AgentTradingBridge(
            engine=self.engine,
            performance_root=self.perf_root,
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_reflection_appends_daily_returns(self) -> None:
        phase_result = _make_phase_result(
            "reflection",
            trade_date="2026-04-05",
            agents=[_agent("wyckoff"), _agent("chan")],
        )
        summary = self.bridge.execute(phase_result)
        self.assertEqual(summary["phase"], "reflection")
        records = summary["performance_records"]
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r["status"] == "ok" for r in records))

        # 检查文件落盘
        for agent_id in ("wyckoff", "chan"):
            path = self.perf_root / agent_id / "daily_returns.jsonl"
            self.assertTrue(path.exists(), f"{path} 不存在")
            lines = path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            row = json.loads(lines[0])
            self.assertEqual(row["trade_date"], "2026-04-05")
            self.assertEqual(row["agent_id"], agent_id)
            self.assertIn("total_pnl", row)
            self.assertIn("total_return_pct", row)

    def test_reflection_appends_multiple_days(self) -> None:
        for date in ("2026-04-05", "2026-04-06"):
            phase_result = _make_phase_result(
                "reflection",
                trade_date=date,
                agents=[_agent("wyckoff")],
            )
            self.bridge.execute(phase_result)

        path = self.perf_root / "wyckoff" / "daily_returns.jsonl"
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        dates = [json.loads(line)["trade_date"] for line in lines]
        self.assertEqual(dates, ["2026-04-05", "2026-04-06"])

    def test_reflection_engine_error_recorded_per_agent(self) -> None:
        engine = FakePaperTradingEngine(raise_on_strategy_id="chan")
        bridge = AgentTradingBridge(engine=engine, performance_root=self.perf_root)
        phase_result = _make_phase_result(
            "reflection",
            agents=[_agent("wyckoff"), _agent("chan")],
        )
        summary = bridge.execute(phase_result)
        by_id = {r["agent_id"]: r for r in summary["performance_records"]}
        self.assertEqual(by_id["wyckoff"]["status"], "ok")
        self.assertEqual(by_id["chan"]["status"], "error")
        # wyckoff 的文件仍应落盘
        self.assertTrue((self.perf_root / "wyckoff" / "daily_returns.jsonl").exists())
        # chan 没有文件
        self.assertFalse((self.perf_root / "chan" / "daily_returns.jsonl").exists())


class TestAgentTradingBridgeUnknownPhase(unittest.TestCase):
    def test_unknown_phase_returns_no_op(self) -> None:
        engine = FakePaperTradingEngine()
        bridge = AgentTradingBridge(engine=engine)
        summary = bridge.execute({"phase": "unknown", "results": []})
        self.assertEqual(summary["bridge_actions"], [])
        self.assertIn("note", summary)


if __name__ == "__main__":
    unittest.main()
