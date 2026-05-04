from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_agents import (
    AgentCandidate,
    AgentPhaseResult,
    AgentRuntimeStore,
    FormalRecommendationAgent,
)
from wyckoff_quant.core.creative_strategy_store import CreativeStrategyStore


class CreativeStrategyStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tmp.name) / "runtime" / "selection_agents"
        self.store = CreativeStrategyStore(self.runtime_root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ensure_strategy_writes_base_and_agent_copy(self) -> None:
        strategy = self.store.ensure_strategy(
            "wyckoff",
            agent_name="主策一号",
            mechanism="wyckoff",
        )

        self.assertEqual(strategy["style"], "aggressive")
        self.assertEqual(strategy["agent_id"], "wyckoff")
        self.assertTrue(self.store.base_path.exists())
        self.assertTrue(self.store.agent_strategy_path("wyckoff").exists())

        base = json.loads(self.store.base_path.read_text(encoding="utf-8"))
        self.assertEqual(
            base["strategies"]["wyckoff"]["method_id"],
            "wyckoff_creative_breakout_chase_v1",
        )

    def test_review_strategy_writes_daily_review(self) -> None:
        strategy = self.store.ensure_strategy("chan", agent_name="chan", mechanism="chan")
        review = self.store.review_strategy(
            "chan",
            trade_date="2026-04-21",
            phase_status="ok",
            performance={"total_pnl": -120.0, "total_return_pct": -0.3},
            strategy=strategy,
            source="bridge_performance",
        )

        self.assertEqual(review["decision"], "watch_for_change")
        reviews_path = self.store.agent_reviews_path("chan")
        rows = [
            json.loads(line)
            for line in reviews_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(rows[0]["source"], "bridge_performance")
        self.assertTrue(rows[0]["can_replace_anytime"])


class CreativeSelectionOverlayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tmp.name) / "runtime" / "selection_agents"
        self.runtime_store = AgentRuntimeStore(self.runtime_root)
        self.agent = FormalRecommendationAgent(agent_id="wyckoff", agent_name="主策一号")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_selection_gets_experimental_creative_candidate(self) -> None:
        result = AgentPhaseResult(
            agent_id="wyckoff",
            agent_name="主策一号",
            phase="selection",
            trade_date="2026-04-21",
            generated_at="2026-04-21T03:00:00+08:00",
            status="ok",
            public_summary="test",
            candidates=[
                AgentCandidate(
                    rank=1,
                    symbol="600519.SH",
                    code="600519",
                    name="贵州茅台",
                    score=80,
                    confidence=0.8,
                    entry_plan="buy_at_open",
                    suggested_position_pct=0.12,
                    risk_level="medium",
                    public_summary="main buy",
                    private_thesis="main",
                    metadata={"quote": {"price": 100.0}},
                ),
                AgentCandidate(
                    rank=2,
                    symbol="000001.SZ",
                    code="000001",
                    name="平安银行",
                    score=70,
                    confidence=0.7,
                    entry_plan="review_at_1000",
                    suggested_position_pct=0.08,
                    risk_level="medium",
                    public_summary="review",
                    private_thesis="review",
                    metadata={"quote": {"price": 10.0}},
                ),
            ],
        )

        enriched = self.agent._apply_creative_strategy_to_selection(
            result,
            store=self.runtime_store,
        )

        self.assertEqual(len(enriched.candidates), 3)
        creative = enriched.candidates[-1]
        self.assertTrue(creative.metadata["experimental"])
        self.assertEqual(creative.symbol, "000001.SZ")
        self.assertEqual(creative.entry_plan, "buy_at_open")
        public = creative.to_public_dict()
        self.assertTrue(public["experimental"])

        base_path = self.runtime_root.parent / "creative_strategies" / "base.json"
        self.assertTrue(base_path.exists())
        claims_path = (
            self.runtime_root
            / "league"
            / "exploration"
            / "wyckoff"
            / "claims.jsonl"
        )
        self.assertTrue(claims_path.exists())


if __name__ == "__main__":
    unittest.main()
