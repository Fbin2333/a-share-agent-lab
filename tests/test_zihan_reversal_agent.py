from __future__ import annotations

import tempfile
import unittest

from wyckoff_quant.agents.main_selection_agents import (
    AgentPhaseResult,
    AgentRuntimeStore,
    ZihanReversalAgent,
)


class StaticQuoteProvider:
    def get_quotes(self, symbols):
        return {
            symbol: {
                "symbol": symbol,
                "price": 10.0,
                "percent_change": 0.0,
                "as_of": "2026-04-27T10:00:00+08:00",
            }
            for symbol in symbols
        }


class FakePaperEngine:
    def __init__(self, positions):
        self.positions = positions

    def handle_command(self, command):
        if command.get("action") == "status":
            return {
                "strategy": {
                    "strategy_id": command.get("strategy_id"),
                    "positions": self.positions,
                    "totals": {"cash": 100000.0},
                }
            }
        raise AssertionError(f"unexpected command: {command}")


class FakeReversalEngine:
    def load_tdx_snapshot_bars(self, _runtime_root):
        return {
            "000001": [
                {
                    "date": "2026-04-24",
                    "open": 10.0,
                    "high": 10.1,
                    "low": 9.9,
                    "close": 10.0,
                    "volume": 1000000,
                }
            ]
        }

    def evaluate_symbol(self, symbol, _bars, *, live_quote=None, trade_date=None):
        card = _signal_card(macd_green_shrinking=True)
        card["symbol"] = symbol
        card["status"] = "ok"
        card["effective_trade_date"] = trade_date
        if live_quote:
            card["daily"]["latest_bar"]["close"] = live_quote.get("price") or 10.0
        return card


class TestableZihanAgent(ZihanReversalAgent):
    def __init__(self, engine, *, reversal_engine=None):
        super().__init__(
            quote_provider=StaticQuoteProvider(),
            stock_context_getter=lambda *_args, **_kwargs: {},
            reversal_engine=reversal_engine,
        )
        self.engine = engine

    def _intraday_paper_engine(self):
        return self.engine


def _signal_card(*, macd_green_shrinking: bool) -> dict[str, object]:
    return {
        "symbol": "000001.SZ",
        "effective_trade_date": "2026-04-24",
        "buy_signal": {
            "ready": True,
            "score": 86.0,
        },
        "weekly": {
            "primary_rsi": 4.2,
            "nine_turn_down_count": 8,
            "buy_gate": True,
        },
        "daily": {
            "latest_bar": {"close": 10.0},
            "boll": {"near_lower": True, "near_lower_pct": 0.012},
            "doji": {"is_doji": True},
            "macd": {"green_shrinking": macd_green_shrinking},
        },
    }


class ZihanReversalAgentTest(unittest.TestCase):
    def test_selection_candidate_requires_macd_to_be_open_ready(self) -> None:
        agent = TestableZihanAgent(FakePaperEngine([]))

        candidate = agent._build_selection_candidate(
            rank=1,
            signal_card=_signal_card(macd_green_shrinking=False),
            profile={"posture": "balanced"},
        )

        self.assertEqual(candidate.entry_plan, "review_at_1000")
        self.assertFalse(candidate.metadata["buy_ready"])
        self.assertTrue(candidate.metadata["buy_ready_base"])

    def test_review_loads_quote_and_produces_buy_now(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent = TestableZihanAgent(
                FakePaperEngine([]),
                reversal_engine=FakeReversalEngine(),
            )
            store = AgentRuntimeStore(tmp)
            selection_candidate = agent._build_selection_candidate(
                rank=1,
                signal_card=_signal_card(macd_green_shrinking=True),
                profile={"posture": "balanced"},
            )
            selection = AgentPhaseResult(
                agent_id=agent.agent_id,
                agent_name=agent.agent_name,
                phase="selection",
                trade_date="2026-04-27",
                generated_at="2026-04-27T03:00:00+08:00",
                status="ok",
                public_summary="selection",
                candidates=[selection_candidate],
            )

            review = agent.run_review(
                trade_date="2026-04-27",
                selection_result=selection,
                store=store,
            )

            self.assertEqual(review.status, "ok")
            self.assertEqual(review.candidates[0].entry_plan, "buy_now")

    def test_intraday_profit_take_does_not_repeat_half_sell_after_partial_fill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = FakePaperEngine(
                [
                    {
                        "symbol": "000001.SZ",
                        "name": "平安银行",
                        "quantity": 1000,
                        "sellable_quantity": 1000,
                        "avg_cost": 10.0,
                        "latest_price": 11.6,
                        "unrealized_return_pct": 16.0,
                    }
                ]
            )
            agent = TestableZihanAgent(engine)
            store = AgentRuntimeStore(tmp)

            first = agent.run_intraday_check(
                trade_date="2026-04-27",
                store=store,
            )

            self.assertEqual(first.metadata["profit_take_count"], 1)
            self.assertEqual(first.candidates[0].metadata["sell_percentage"], 50.0)
            self.assertEqual(first.candidates[0].metadata["sell_reason"], "take_profit_15")

            engine.positions = [
                {
                    "symbol": "000001.SZ",
                    "name": "平安银行",
                    "quantity": 500,
                    "sellable_quantity": 500,
                    "avg_cost": 10.0,
                    "latest_price": 11.6,
                    "unrealized_return_pct": 16.0,
                }
            ]
            second = agent.run_intraday_check(
                trade_date="2026-04-27",
                store=store,
            )

            self.assertEqual(second.metadata["profit_take_count"], 0)
            self.assertFalse(any(
                item.metadata.get("sell_reason") == "take_profit_15"
                for item in second.candidates
            ))

            engine.positions = [
                {
                    "symbol": "000001.SZ",
                    "name": "平安银行",
                    "quantity": 500,
                    "sellable_quantity": 500,
                    "avg_cost": 10.0,
                    "latest_price": 11.9,
                    "unrealized_return_pct": 19.0,
                }
            ]
            third = agent.run_intraday_check(
                trade_date="2026-04-27",
                store=store,
            )

            profit_actions = [
                item for item in third.candidates if item.metadata.get("sell_reason") == "take_profit_18"
            ]
            self.assertEqual(len(profit_actions), 1)
            self.assertEqual(profit_actions[0].metadata["sell_percentage"], 100.0)


if __name__ == "__main__":
    unittest.main()
