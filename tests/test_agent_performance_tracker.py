"""
AgentPerformanceTracker 单元测试。

覆盖：
- 空记录 → summary 全为 None
- 单条记录（insufficient_data）
- 多日记录 → win_rate / avg_return / worst_day 计算正确
- 同一日多条记录只保留最后一条
- status != ok 的记录被忽略
- get_summary 读缓存，refresh_summary 强制重算
- summary.json 落盘格式正确

Shadow 淘汰机制测试（_prune_retired_experiments）：
- 试验期未满不淘汰
- 数据不足不淘汰
- 胜率达标不淘汰
- 胜率不达标且满试验期 → 标记 retired=True
- 已退役的 shadow 不再被 _load_shadow_specs 返回
"""

import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.core.agent_performance_tracker import (
    AgentPerformanceTracker,
    MIN_DATA_DAYS,
    ROLLING_WINDOW,
)


# ------------------------------------------------------------------ #
# 辅助：向 daily_returns.jsonl 写记录                                  #
# ------------------------------------------------------------------ #

def _write_records(
    performance_root: Path,
    agent_id: str,
    records: list[dict],
) -> None:
    path = performance_root / agent_id / "daily_returns.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def _ok_record(trade_date: str, equity: float) -> dict:
    return {
        "trade_date": trade_date,
        "agent_id": "wyckoff",
        "equity": equity,
        "total_pnl": equity - 100_000.0,
        "total_return_pct": (equity - 100_000.0) / 100_000.0 * 100,
        "position_count": 2,
        "status": "ok",
    }


# ------------------------------------------------------------------ #
# 基础计算                                                              #
# ------------------------------------------------------------------ #

class TestAgentPerformanceTrackerBasic(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.perf_root = Path(self.tempdir.name)
        self.tracker = AgentPerformanceTracker(self.perf_root)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_empty_records_returns_none_stats(self) -> None:
        summary = self.tracker.compute_summary("wyckoff")
        self.assertEqual(summary["total_days"], 0)
        self.assertTrue(summary["insufficient_data"])
        self.assertIsNone(summary["win_rate_30d"])
        self.assertIsNone(summary["win_rate_all"])

    def test_single_record_insufficient_data(self) -> None:
        _write_records(self.perf_root, "wyckoff", [_ok_record("2026-04-05", 101_000.0)])
        summary = self.tracker.compute_summary("wyckoff")
        self.assertEqual(summary["total_days"], 1)
        self.assertTrue(summary["insufficient_data"])
        self.assertIsNone(summary["win_rate_all"])

    def test_four_records_still_insufficient(self) -> None:
        records = [_ok_record(f"2026-04-0{i}", 100_000.0 + i * 500) for i in range(1, 5)]
        _write_records(self.perf_root, "wyckoff", records)
        summary = self.tracker.compute_summary("wyckoff")
        self.assertEqual(summary["total_days"], 4)
        self.assertTrue(summary["insufficient_data"])

    def test_win_rate_computation(self) -> None:
        # equity: 100000 → 101000 (win) → 100500 (loss) → 101500 (win) → 102000 (win) → 101800 (loss)
        equities = [100_000.0, 101_000.0, 100_500.0, 101_500.0, 102_000.0, 101_800.0]
        records = [_ok_record(f"2026-04-0{i+1}", eq) for i, eq in enumerate(equities)]
        _write_records(self.perf_root, "wyckoff", records)
        summary = self.tracker.compute_summary("wyckoff")
        # 5 daily changes: +1%, -0.5%, +1%, +0.5%, -0.2%  → 3 wins / 5 = 0.6
        self.assertFalse(summary["insufficient_data"])
        self.assertAlmostEqual(summary["win_rate_all"], 0.6, places=3)
        self.assertAlmostEqual(summary["win_rate_30d"], 0.6, places=3)

    def test_worst_day(self) -> None:
        equities = [100_000.0, 101_000.0, 98_000.0, 99_000.0, 100_000.0, 101_000.0]
        records = [_ok_record(f"2026-04-0{i+1}", eq) for i, eq in enumerate(equities)]
        _write_records(self.perf_root, "wyckoff", records)
        summary = self.tracker.compute_summary("wyckoff")
        # Day 2→3: (98000-101000)/101000 ≈ -2.97%
        self.assertIsNotNone(summary["worst_day_pct_30d"])
        self.assertLess(summary["worst_day_pct_30d"], 0)

    def test_duplicate_dates_keep_last(self) -> None:
        records = [
            _ok_record("2026-04-05", 101_000.0),
            _ok_record("2026-04-05", 102_000.0),  # same date, higher equity
            _ok_record("2026-04-06", 103_000.0),
            _ok_record("2026-04-07", 104_000.0),
            _ok_record("2026-04-08", 105_000.0),
            _ok_record("2026-04-09", 106_000.0),
        ]
        _write_records(self.perf_root, "wyckoff", records)
        loaded = self.tracker.load_records("wyckoff")
        # 重复日只保留最后一条，共 5 个不同日期
        self.assertEqual(len(loaded), 5)
        # 2026-04-05 保留 equity=102000
        self.assertEqual(loaded[0]["equity"], 102_000.0)

    def test_error_status_records_ignored(self) -> None:
        records = [
            _ok_record("2026-04-05", 101_000.0),
            {"trade_date": "2026-04-06", "equity": 99_000.0, "status": "error"},
            _ok_record("2026-04-07", 102_000.0),
            _ok_record("2026-04-08", 103_000.0),
            _ok_record("2026-04-09", 104_000.0),
            _ok_record("2026-04-10", 105_000.0),
        ]
        _write_records(self.perf_root, "wyckoff", records)
        loaded = self.tracker.load_records("wyckoff")
        dates = [r["trade_date"] for r in loaded]
        self.assertNotIn("2026-04-06", dates)

    def test_records_missing_equity_ignored(self) -> None:
        records = [
            _ok_record("2026-04-05", 101_000.0),
            {"trade_date": "2026-04-06", "status": "ok"},  # equity 缺失
            _ok_record("2026-04-07", 102_000.0),
            _ok_record("2026-04-08", 103_000.0),
            _ok_record("2026-04-09", 104_000.0),
            _ok_record("2026-04-10", 105_000.0),
        ]
        _write_records(self.perf_root, "wyckoff", records)
        loaded = self.tracker.load_records("wyckoff")
        self.assertNotIn("2026-04-06", [r["trade_date"] for r in loaded])


# ------------------------------------------------------------------ #
# 缓存行为                                                              #
# ------------------------------------------------------------------ #

class TestAgentPerformanceTrackerCache(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.perf_root = Path(self.tempdir.name)
        self.tracker = AgentPerformanceTracker(self.perf_root)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_summary_json_created(self) -> None:
        records = [_ok_record(f"2026-04-0{i+1}", 100_000.0 + i * 1000) for i in range(6)]
        _write_records(self.perf_root, "wyckoff", records)
        self.tracker.compute_summary("wyckoff")
        self.assertTrue(self.tracker.summary_path("wyckoff").exists())

    def test_get_summary_reads_cache(self) -> None:
        records = [_ok_record(f"2026-04-0{i+1}", 100_000.0 + i * 1000) for i in range(6)]
        _write_records(self.perf_root, "wyckoff", records)
        first = self.tracker.compute_summary("wyckoff")
        # 追加一条新记录
        records.append(_ok_record("2026-04-07", 107_000.0))
        _write_records(self.perf_root, "wyckoff", records)
        # get_summary 应读缓存，total_days 仍为旧值
        cached = self.tracker.get_summary("wyckoff")
        self.assertEqual(cached["total_days"], first["total_days"])

    def test_refresh_summary_recomputes(self) -> None:
        records = [_ok_record(f"2026-04-0{i+1}", 100_000.0 + i * 1000) for i in range(6)]
        _write_records(self.perf_root, "wyckoff", records)
        self.tracker.compute_summary("wyckoff")
        records.append(_ok_record("2026-04-07", 107_000.0))
        _write_records(self.perf_root, "wyckoff", records)
        refreshed = self.tracker.refresh_summary("wyckoff")
        self.assertEqual(refreshed["total_days"], 7)


# ------------------------------------------------------------------ #
# Shadow 淘汰机制                                                       #
# ------------------------------------------------------------------ #

class TestPruneRetiredExperiments(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tempdir.name) / "selection_agents"
        self.perf_root = Path(self.tempdir.name) / "performance"
        from wyckoff_quant.agents.main_selection_agents import AgentRuntimeStore
        self.store = AgentRuntimeStore(self.runtime_root)
        self.tracker = AgentPerformanceTracker(self.perf_root)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _write_shadow_perf(
        self,
        shadow_id: str,
        equities: list[float],
    ) -> None:
        records = [
            _ok_record(f"2026-04-{i+1:02d}", eq)
            for i, eq in enumerate(equities)
        ]
        _write_records(self.perf_root, shadow_id, records)
        self.tracker.refresh_summary(shadow_id)

    def _register_spec(self, base_id: str, shadow_id: str, **overrides: object) -> None:
        spec = {
            "shadow_agent_id": shadow_id,
            "base_agent_id": base_id,
            "started_at": "2026-04-01",
            "trial_days_required": overrides.get("trial_days_required", 14),
            "retire_if_win_rate_below": overrides.get("retire_if_win_rate_below", 0.35),
            "retired": False,
            "config_overrides": {},
        }
        self.store.save_active_experiments(base_id, [spec])

    def test_not_pruned_before_trial_period(self) -> None:
        shadow_id = "wyckoff_shadow_test"
        self._register_spec("wyckoff", shadow_id, trial_days_required=14)
        # 只有 5 天数据（< 14）
        self._write_shadow_perf(shadow_id, [100_000.0 - i * 200 for i in range(5)])

        from wyckoff_quant.agents.main_selection_agents import _prune_retired_experiments
        _prune_retired_experiments(self.store, "wyckoff", self.tracker)

        specs = self.store.load_active_experiments("wyckoff")
        self.assertFalse(specs[0].get("retired"))

    def test_not_pruned_if_win_rate_ok(self) -> None:
        shadow_id = "wyckoff_shadow_good"
        self._register_spec("wyckoff", shadow_id, trial_days_required=5, retire_if_win_rate_below=0.35)
        # 每天涨，胜率 100%
        self._write_shadow_perf(shadow_id, [100_000.0 + i * 500 for i in range(7)])

        from wyckoff_quant.agents.main_selection_agents import _prune_retired_experiments
        _prune_retired_experiments(self.store, "wyckoff", self.tracker)

        specs = self.store.load_active_experiments("wyckoff")
        self.assertFalse(specs[0].get("retired"))

    def test_pruned_when_win_rate_too_low(self) -> None:
        shadow_id = "wyckoff_shadow_bad"
        self._register_spec("wyckoff", shadow_id, trial_days_required=5, retire_if_win_rate_below=0.35)
        # 连续 16 天下跌，胜率 0%
        self._write_shadow_perf(shadow_id, [100_000.0 - i * 300 for i in range(16)])

        from wyckoff_quant.agents.main_selection_agents import _prune_retired_experiments
        _prune_retired_experiments(self.store, "wyckoff", self.tracker)

        specs = self.store.load_active_experiments("wyckoff")
        self.assertTrue(specs[0].get("retired"))

    def test_retired_shadow_not_loaded_by_load_shadow_specs(self) -> None:
        shadow_id = "wyckoff_shadow_retired"
        # 直接写一个已退役的 spec
        self.store.save_active_experiments("wyckoff", [
            {
                "shadow_agent_id": shadow_id,
                "base_agent_id": "wyckoff",
                "retired": True,
                "config_overrides": {},
            }
        ])
        from wyckoff_quant.agents.main_selection_agents import _load_shadow_specs
        specs = _load_shadow_specs(self.store, "wyckoff")
        shadow_ids = {s["shadow_agent_id"] for s in specs}
        self.assertNotIn(shadow_id, shadow_ids)

    def test_prune_does_nothing_without_tracker(self) -> None:
        shadow_id = "wyckoff_shadow_noop"
        self._register_spec("wyckoff", shadow_id, trial_days_required=5)
        self._write_shadow_perf(shadow_id, [100_000.0 - i * 300 for i in range(20)])

        from wyckoff_quant.agents.main_selection_agents import _prune_retired_experiments
        _prune_retired_experiments(self.store, "wyckoff", None)  # tracker=None

        specs = self.store.load_active_experiments("wyckoff")
        self.assertFalse(specs[0].get("retired"))


# ------------------------------------------------------------------ #
# 数据驱动 shadow 孵化                                                  #
# ------------------------------------------------------------------ #

class TestDataDrivenEvolution(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tempdir.name) / "selection_agents"
        self.perf_root = Path(self.tempdir.name) / "performance"
        from wyckoff_quant.agents.main_selection_agents import AgentRuntimeStore
        self.store = AgentRuntimeStore(self.runtime_root)
        self.tracker = AgentPerformanceTracker(self.perf_root)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _write_agent_perf(self, agent_id: str, equities: list[float]) -> None:
        records = [
            _ok_record(f"2026-04-{i+1:02d}", eq)
            for i, eq in enumerate(equities)
        ]
        _write_records(self.perf_root, agent_id, records)
        self.tracker.refresh_summary(agent_id)

    def test_high_win_rate_lowers_threshold(self) -> None:
        """胜率 > 0.55 时，wyckoff shadow 的阈值应下调（更激进）。"""
        # 连续 8 天上涨，胜率约 100%
        self._write_agent_perf("wyckoff", [100_000.0 + i * 1000 for i in range(8)])

        from wyckoff_quant.agents.main_selection_agents import FormalRecommendationAgent
        agent = FormalRecommendationAgent(
            performance_tracker=self.tracker,
            open_local_score_threshold=2.0,
        )
        evolution = agent._build_wyckoff_evolution("2026-04-09")
        shadow_overrides = evolution["shadow_agents"][0]["config_overrides"]
        # 高胜率 → 阈值应 < 2.0
        self.assertLess(shadow_overrides["open_local_score_threshold"], 2.0)

    def test_low_win_rate_raises_threshold(self) -> None:
        """胜率 < 0.40 时，wyckoff shadow 的阈值应上调（更保守）。"""
        # 连续 8 天下跌，胜率 0%
        self._write_agent_perf("wyckoff", [100_000.0 - i * 800 for i in range(8)])

        from wyckoff_quant.agents.main_selection_agents import FormalRecommendationAgent
        agent = FormalRecommendationAgent(
            performance_tracker=self.tracker,
            open_local_score_threshold=2.0,
        )
        evolution = agent._build_wyckoff_evolution("2026-04-09")
        shadow_overrides = evolution["shadow_agents"][0]["config_overrides"]
        # 低胜率 → 阈值应 > 2.0
        self.assertGreater(shadow_overrides["open_local_score_threshold"], 2.0)

    def test_no_tracker_uses_default_conservative(self) -> None:
        """无 tracker 时，应使用默认保守阈值（+1.5）。"""
        from wyckoff_quant.agents.main_selection_agents import FormalRecommendationAgent
        agent = FormalRecommendationAgent(
            performance_tracker=None,
            open_local_score_threshold=2.0,
        )
        evolution = agent._build_wyckoff_evolution("2026-04-09")
        shadow_overrides = evolution["shadow_agents"][0]["config_overrides"]
        self.assertAlmostEqual(shadow_overrides["open_local_score_threshold"], 3.5, places=2)

    def test_started_at_preserved_across_reflections(self) -> None:
        """第一次 reflection 写入 started_at，后续 reflection 保留该时间戳。"""
        from wyckoff_quant.agents.main_selection_agents import (
            FormalRecommendationAgent,
            AgentPhaseResult,
            SELECTION_PHASE,
            REFLECTION_PHASE,
        )
        agent = FormalRecommendationAgent(performance_tracker=None)
        # 手动构造一个包含 shadow spec 的 evolution
        dummy_result = AgentPhaseResult(
            agent_id="wyckoff",
            agent_name="wyckoff",
            phase=REFLECTION_PHASE,
            trade_date="2026-04-05",
            generated_at="2026-04-05T20:00:00+08:00",
            status="ok",
            public_summary="test",
            evolution={
                "shadow_agents": [
                    {
                        "shadow_agent_id": "wyckoff_shadow_strict_open",
                        "base_agent_id": "wyckoff",
                        "config_overrides": {"open_local_score_threshold": 3.5},
                    }
                ]
            },
        )
        self.store.save_agent_result(dummy_result)
        first_specs = self.store.load_active_experiments("wyckoff")
        self.assertEqual(len(first_specs), 1)
        started_at_first = first_specs[0]["started_at"]
        self.assertEqual(started_at_first, "2026-04-05")

        # 第二次 reflection（不同日期），保存相同 shadow ID
        dummy_result2 = AgentPhaseResult(
            agent_id="wyckoff",
            agent_name="wyckoff",
            phase=REFLECTION_PHASE,
            trade_date="2026-04-06",
            generated_at="2026-04-06T20:00:00+08:00",
            status="ok",
            public_summary="test2",
            evolution={
                "shadow_agents": [
                    {
                        "shadow_agent_id": "wyckoff_shadow_strict_open",
                        "base_agent_id": "wyckoff",
                        "config_overrides": {"open_local_score_threshold": 4.0},
                    }
                ]
            },
        )
        self.store.save_agent_result(dummy_result2)
        second_specs = self.store.load_active_experiments("wyckoff")
        self.assertEqual(len(second_specs), 1)
        # started_at 应保留第一次的值
        self.assertEqual(second_specs[0]["started_at"], started_at_first)
        # config_overrides 应更新到新值
        self.assertAlmostEqual(
            second_specs[0]["config_overrides"]["open_local_score_threshold"], 4.0
        )


if __name__ == "__main__":
    unittest.main()
