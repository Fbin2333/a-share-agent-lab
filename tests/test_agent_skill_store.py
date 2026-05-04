import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_agents import (
    AgentRuntimeStore,
    FormalRecommendationAgent,
    MainSelectionAgentRegistry,
    MainSelectionOrchestrator,
)
from wyckoff_quant.core.agent_skill_store import AgentPattern, AgentSkillStore
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider


def fake_recommendation_runner(**_: object) -> dict[str, object]:
    return {
        "interface_version": "fake-recommendation/v1",
        "pipeline": {"base_queries": ["Q1"]},
        "candidates": [
            {
                "rank": 1,
                "role": "main",
                "symbol": "600519.SH",
                "code": "600519",
                "ranking_score": 52.0,
                "base_hit_count": 4,
                "extra_hit_count": 1,
                "local_context_score": 3.5,
                "selection_logic": "主筛交集较强",
            },
            {
                "rank": 2,
                "role": "backup",
                "symbol": "000001.SZ",
                "code": "000001",
                "ranking_score": 46.0,
                "base_hit_count": 3,
                "extra_hit_count": 1,
                "local_context_score": 1.0,
                "selection_logic": "强化条件匹配",
            },
        ],
    }


def fake_stock_context_getter(
    code: str,
    *,
    refresh_ui: bool = False,
    include_probe_result: bool = False,
) -> dict[str, object]:
    del refresh_ui
    del include_probe_result
    return {
        "signals": {
            "bullish_tags": [{"name": "偏多"}] if code == "600519" else [],
            "watch_tags": [],
            "risk_tags": [{"name": "风险"}] if code == "000001" else [],
        },
        "latest_news": [{"title": "测试新闻"}],
        "latest_notices": [],
    }


def fake_macro_intel_getter(_max_age_minutes: int) -> dict[str, object]:
    return {
        "generated_at": "2026-04-05T14:00:00+08:00",
        "pizza_index": {
            "source": "pizza_index",
            "value": 4.0,
            "fetched_at": "2026-04-05T13:59:00+08:00",
            "interpretation": "normal",
        },
        "treasury_yield": {
            "source": "treasury_yield",
            "symbol": "US10Y",
            "value": 4.28,
            "unit": "%",
            "fetched_at": "2026-04-05T13:59:00+08:00",
            "signal": "bullish_tech",
            "interpretation": "科技股获支撑，可关注A股科技",
        },
    }


def fake_etf_snapshot_getter(*, trade_date: str | None = None) -> dict[str, object]:
    return {
        "source": "sse_etf_tracker",
        "stat_date": trade_date or "2026-04-05",
        "previous_stat_date": "2026-04-04",
        "fetched_at": "2026-04-05T16:10:00+08:00",
        "signal": "national_team_inflow",
        "total_volume": 1000000.0,
        "total_delta": 12000.0,
        "by_code": [],
    }


class AgentSkillStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name) / "runtime"
        self.store = AgentSkillStore(self.root / "agent_skills")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_save_and_load_patterns(self) -> None:
        patterns = [
            AgentPattern(
                pattern_id="p1",
                agent_id="wyckoff",
                created_at="2026-04-12T10:00:00+08:00",
                signal_type="open_volume_spike",
                condition="intel_posture=aggressive;market_condition=牛市",
                outcome="profit",
                outcome_pct=2.3,
                sample_count=4,
                confidence=0.8,
                status="confirmed",
                notes="test",
            )
        ]
        self.store.save_patterns("wyckoff", patterns)
        loaded = self.store.load_patterns("wyckoff")
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].condition, patterns[0].condition)

    def test_session_counter_and_nudge_log(self) -> None:
        self.assertEqual(self.store.get_sessions_since_nudge("wyckoff"), 0)
        self.store.increment_session_counter("wyckoff")
        self.store.increment_session_counter("wyckoff")
        self.assertEqual(self.store.get_sessions_since_nudge("wyckoff"), 2)
        self.store.append_nudge_log("wyckoff", {"hello": "world"})
        log_path = self.root / "agent_skills" / "wyckoff" / "nudge_log.jsonl"
        self.assertTrue(log_path.exists())
        self.store.reset_session_counter("wyckoff")
        self.assertEqual(self.store.get_sessions_since_nudge("wyckoff"), 0)

    def test_base_capability_decisions_round_trip(self) -> None:
        payload = {
            "agent_id": "wyckoff",
            "trade_date": "2026-04-23",
            "decision_counts": {"adopt": 2, "observe": 1},
            "decisions": [
                {
                    "capability_id": "market_regime",
                    "decision": "adopt",
                }
            ],
        }
        self.store.save_base_capability_decisions("wyckoff", payload)
        self.store.append_base_capability_decision_log("wyckoff", payload)

        loaded = self.store.load_base_capability_decisions("wyckoff")
        self.assertEqual(loaded["decision_counts"]["adopt"], 2)
        log_path = self.root / "agent_skills" / "wyckoff" / "base_capability_decisions.jsonl"
        self.assertTrue(log_path.exists())


class AgentPeriodicNudgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tempdir.name) / "runtime" / "selection_agents"
        self.store = AgentRuntimeStore(self.runtime_root)
        self.quote_provider = StaticQuoteProvider(
            {
                "600519.SH": {
                    "price": 101.0,
                    "percent_change": -1.2,
                    "name": "贵州茅台",
                    "as_of": "2026-04-05T10:00:00+08:00",
                },
                "000001.SZ": {
                    "price": 9.0,
                    "percent_change": -4.2,
                    "name": "平安银行",
                    "as_of": "2026-04-05T10:00:00+08:00",
                },
            }
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_reflection_nudge_writes_patterns_after_five_sessions(self) -> None:
        registry = MainSelectionAgentRegistry()
        registry.register(
            FormalRecommendationAgent(
                recommendation_runner=fake_recommendation_runner,
                quote_provider=self.quote_provider,
                stock_context_getter=fake_stock_context_getter,
                macro_intel_getter=fake_macro_intel_getter,
                etf_snapshot_getter=fake_etf_snapshot_getter,
            )
        )
        orchestrator = MainSelectionOrchestrator(registry=registry, store=self.store)

        for day in range(1, 6):
            trade_date = f"2026-04-0{day}"
            orchestrator.run_phase("selection", trade_date=trade_date)
            orchestrator.run_phase("review", trade_date=trade_date)
            orchestrator.run_phase("reflection", trade_date=trade_date)

        skill_root = self.runtime_root.parent / "agent_skills" / "wyckoff"
        patterns_path = skill_root / "patterns.json"
        nudge_log_path = skill_root / "nudge_log.jsonl"
        counter_path = skill_root / "session_counter.json"
        decisions_path = skill_root / "base_capability_decisions.json"
        self.assertTrue(patterns_path.exists())
        self.assertTrue(nudge_log_path.exists())
        self.assertTrue(decisions_path.exists())
        payload = json.loads(patterns_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(payload.get("patterns") or []), 1)
        counter = json.loads(counter_path.read_text(encoding="utf-8"))
        self.assertEqual(counter["sessions_since_nudge"], 0)

        notebook_path = (
            self.runtime_root.parent
            / "shared_notebook"
            / "entries"
            / "2026-04-05"
            / "wyckoff.json"
        )
        notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
        self.assertIn("base_capability_self_review", notebook)


if __name__ == "__main__":
    unittest.main()
