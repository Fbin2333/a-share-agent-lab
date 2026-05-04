import tempfile
import unittest

from wyckoff_quant.agents.main_selection_agents import (
    AgentCandidate,
    AgentPhaseResult,
    AgentRuntimeStore,
    BaseMainSelectionAgent,
)


class FakePaperEngine:
    def __init__(self, positions):
        self.positions = positions

    def handle_command(self, command):
        if command.get("action") == "status":
            return {
                "strategy": {
                    "strategy_id": command.get("strategy_id"),
                    "totals": {"cash": 100000.0},
                    "positions": self.positions,
                }
            }
        raise AssertionError(f"unexpected command: {command}")


class FakeQuoteProvider:
    def get_quotes(self, symbols):
        return {
            symbol: {
                "symbol": symbol,
                "price": 10.0,
                "percent_change": -4.5,
                "as_of": "2026-04-24T11:00:00+08:00",
            }
            for symbol in symbols
        }


class DummyMainAgent(BaseMainSelectionAgent):
    def __init__(self, engine):
        super().__init__(
            agent_id="dummy",
            agent_name="dummy",
            mechanism="dummy",
        )
        self.engine = engine
        self.quote_provider = FakeQuoteProvider()

    def _intraday_paper_engine(self):
        return self.engine

    def _evaluate_intel(self, *, phase, intel_context):
        return {}

    def run_selection(self, *, trade_date, store, as_of=None):
        raise NotImplementedError

    def run_review(self, *, trade_date, selection_result, store, as_of=None):
        raise NotImplementedError

    def run_close_review_prep(self, *, trade_date, selection_result, review_result, store, as_of=None):
        raise NotImplementedError

    def run_close_review(self, *, trade_date, selection_result, review_result, prep_result, store, as_of=None):
        raise NotImplementedError

    def run_reflection(self, *, trade_date, selection_result, review_result, close_review_result, store, as_of=None):
        raise NotImplementedError


class IntradayAutonomyTest(unittest.TestCase):
    def test_default_intraday_autonomy_emits_cancel_for_hard_position_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(tmp)
            selection = AgentPhaseResult(
                agent_id="dummy",
                agent_name="dummy",
                phase="review",
                trade_date="2026-04-24",
                generated_at="2026-04-24T10:00:00+08:00",
                status="ok",
                public_summary="review ok",
                candidates=[
                    AgentCandidate(
                        rank=1,
                        symbol="000001.SZ",
                        code="000001",
                        name="平安银行",
                        score=70.0,
                        confidence=0.8,
                        entry_plan="buy_now",
                        suggested_position_pct=0.1,
                        risk_level="medium",
                        public_summary="test",
                        private_thesis="test",
                    ),
                    AgentCandidate(
                        rank=2,
                        symbol="600519.SH",
                        code="600519",
                        name="贵州茅台",
                        score=65.0,
                        confidence=0.7,
                        entry_plan="keep_waiting",
                        suggested_position_pct=0.0,
                        risk_level="medium",
                        public_summary="test",
                        private_thesis="test",
                    ),
                ],
            )
            store.save_agent_result(selection)
            agent = DummyMainAgent(
                FakePaperEngine(
                    [
                        {
                            "symbol": "000001.SZ",
                            "name": "平安银行",
                            "quantity": 1000,
                            "sellable_quantity": 1000,
                            "avg_cost": 10.0,
                            "latest_price": 9.4,
                            "unrealized_return_pct": -6.0,
                        }
                    ]
                )
            )

            result = agent.run_intraday_check(
                trade_date="2026-04-24",
                store=store,
            )

            self.assertEqual(result.status, "ok")
            self.assertEqual(result.candidates[0].entry_plan, "cancel")
            self.assertEqual(result.candidates[0].metadata["sell_percentage"], 100.0)
            self.assertEqual(result.metadata["actionable_count"], 1)
            self.assertTrue(result.metadata["intraday_autonomy"])

    def test_intraday_result_does_not_overwrite_chain_schedule_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(tmp)
            planned = AgentPhaseResult(
                agent_id="dummy",
                agent_name="dummy",
                phase="review",
                trade_date="2026-04-24",
                generated_at="2026-04-24T09:25:00+08:00",
                status="scheduled",
                current_phase="review",
                next_phase="close_review",
                next_run_at="2026-04-24T14:50:00+08:00",
                public_summary="review 已完成，等待尾盘复盘。",
            )
            store.save_agent_result(planned)
            intraday = AgentPhaseResult(
                agent_id="dummy",
                agent_name="dummy",
                phase="intraday_check",
                trade_date="2026-04-24",
                generated_at="2026-04-24T10:30:00+08:00",
                status="ok",
                current_phase="intraday_check",
                public_summary="盘中无动作。",
            )

            phase_path = store.save_agent_result(intraday, update_schedule=False)
            schedule_state = store.load_agent_schedule_state("dummy", "2026-04-24")

            self.assertTrue(phase_path.exists())
            self.assertEqual(schedule_state["current_phase"], "review")
            self.assertEqual(schedule_state["next_phase"], "close_review")
            self.assertEqual(schedule_state["next_run_at"], "2026-04-24T14:50:00+08:00")


if __name__ == "__main__":
    unittest.main()
