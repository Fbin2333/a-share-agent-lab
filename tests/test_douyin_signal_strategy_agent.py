from __future__ import annotations

import tempfile
import unittest

from wyckoff_quant.agents.douyin_signal_strategy_agent import DouyinEliteSignalAgent
from wyckoff_quant.agents.main_selection_agents import AgentRuntimeStore
from wyckoff_quant.core.douyin_recommendation_signal import (
    DouyinRecommendationSignal,
    DouyinSignalStrategyConfig,
)


class StaticQuoteProvider:
    def __init__(self, quotes: dict[str, dict[str, object]]) -> None:
        self.quotes = quotes

    def get_quotes(self, symbols):
        return {
            symbol: dict(self.quotes.get(symbol) or {})
            for symbol in symbols
        }


def _signal() -> DouyinRecommendationSignal:
    return DouyinRecommendationSignal(
        signal_id=101,
        symbol="000001.SZ",
        code="000001",
        exchange="SZ",
        stock_name="平安银行",
        signal_date="2026-04-30",
        signal_time=1776000000,
        account_id="along",
        user_nickname="高手",
        user_completed_mentions=3,
        user_win_rate=0.8,
        user_avg_return_pct=6.2,
        user_tier="elite",
        eval_status="pending",
        baseline_date="2026-05-04",
        baseline_open=10.0,
        score=88.0,
        confidence=0.82,
        reason_code="fresh_baseline_match",
        mention_text="平安银行",
        comment_text="平安银行可以看看",
    )


class DouyinSignalStrategyAgentTest(unittest.TestCase):
    def test_selection_creates_sanitized_buy_at_open_candidate(self) -> None:
        agent = DouyinEliteSignalAgent(
            signal_loader=lambda **_kwargs: [_signal()],
            quote_provider=StaticQuoteProvider({}),
            stock_context_getter=lambda *_args, **_kwargs: {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            result = agent.run_selection(
                trade_date="2026-05-04",
                store=AgentRuntimeStore(tmp),
            )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.candidates[0].entry_plan, "buy_at_open")
        self.assertEqual(result.candidates[0].suggested_position_pct, 0.05)
        public = result.candidates[0].to_public_dict()
        self.assertEqual(public["metadata"]["source"], "douyin_stock_signal_tracker")
        self.assertEqual(public["metadata"]["source_signal_ref"], "douyin:000001-SZ:20260430")
        self.assertNotIn("source_signal_id", public["metadata"])
        self.assertNotIn("signal_id", public["metadata"])
        self.assertNotIn("comment_text", public["metadata"])
        self.assertNotIn("user_stable_id", public["metadata"])
        self.assertIn("comment=平安银行可以看看", result.candidates[0].private_thesis)

    def test_review_respects_chase_and_stop_bounds(self) -> None:
        config = DouyinSignalStrategyConfig(review_chase_limit_pct=4.0, stop_loss_pct=-7.0)
        agent = DouyinEliteSignalAgent(
            signal_loader=lambda **_kwargs: [_signal()],
            quote_provider=StaticQuoteProvider(
                {
                    "000001.SZ": {
                        "symbol": "000001.SZ",
                        "price": 10.2,
                        "name": "平安银行",
                    }
                }
            ),
            stock_context_getter=lambda *_args, **_kwargs: {},
            signal_config=config,
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(tmp)
            selection = agent.run_selection(trade_date="2026-05-04", store=store)
            review = agent.run_review(
                trade_date="2026-05-04",
                selection_result=selection,
                store=store,
            )
        self.assertEqual(review.candidates[0].entry_plan, "buy_now")
        self.assertEqual(review.candidates[0].metadata["gap_pct"], 2.0)

    def test_review_blocks_over_chase_limit(self) -> None:
        agent = DouyinEliteSignalAgent(
            signal_loader=lambda **_kwargs: [_signal()],
            quote_provider=StaticQuoteProvider(
                {
                    "000001.SZ": {
                        "symbol": "000001.SZ",
                        "price": 10.8,
                        "name": "平安银行",
                    }
                }
            ),
            stock_context_getter=lambda *_args, **_kwargs: {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(tmp)
            selection = agent.run_selection(trade_date="2026-05-04", store=store)
            review = agent.run_review(
                trade_date="2026-05-04",
                selection_result=selection,
                store=store,
            )
        self.assertEqual(review.candidates[0].entry_plan, "keep_waiting")
        self.assertIn("超过追价门槛", review.candidates[0].public_summary)


if __name__ == "__main__":
    unittest.main()
