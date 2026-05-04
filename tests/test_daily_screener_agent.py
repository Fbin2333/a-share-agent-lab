from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from wyckoff_quant.agents.daily_screener_agent import (
    DailyScreenerAgent,
    LIMIT_UP_DAYS,
    TDX_LOOKBACK_BARS,
)


class DailyScreenerAgentBootstrapTests(unittest.TestCase):
    def test_ensure_tdx_klines_bootstraps_when_cache_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir)
            agent = DailyScreenerAgent(runtime_root=runtime_root)
            sample_bars = [
                {
                    "date": "2026-04-08",
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.8,
                    "close": 10.2,
                    "volume": 123456,
                    "amount": 1234567.0,
                }
            ]

            def fake_bootstrap() -> None:
                kline_dir = runtime_root / "market_cache" / "tdx" / "kline"
                kline_dir.mkdir(parents=True, exist_ok=True)
                (kline_dir / "600000.json").write_text(
                    json.dumps({"bars": sample_bars}),
                    encoding="utf-8",
                )

            with patch.object(agent, "_bootstrap_tdx_cache", side_effect=fake_bootstrap) as mocked:
                all_bars = agent._ensure_tdx_klines()

            self.assertEqual(sample_bars, all_bars["600000"])
            mocked.assert_called_once()

    def test_ensure_tdx_klines_respects_disabled_bootstrap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DailyScreenerAgent(runtime_root=tmpdir, auto_bootstrap_tdx=False)

            with patch.object(agent, "_bootstrap_tdx_cache") as mocked:
                all_bars = agent._ensure_tdx_klines()

            self.assertEqual({}, all_bars)
            mocked.assert_not_called()

    def test_bootstrap_failure_surfaces_subprocess_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DailyScreenerAgent(runtime_root=tmpdir)
            proc = MagicMock(returncode=1, stdout="", stderr="下载失败: timeout")

            with patch("wyckoff_quant.agents.daily_screener_agent.subprocess.run", return_value=proc):
                with self.assertRaisesRegex(RuntimeError, "下载失败: timeout"):
                    agent._bootstrap_tdx_cache()

    def test_load_tdx_klines_keeps_recent_window_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir)
            kline_dir = runtime_root / "market_cache" / "tdx" / "kline"
            kline_dir.mkdir(parents=True, exist_ok=True)
            bars = [
                {
                    "date": f"2026-01-{idx + 1:02d}",
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.8,
                    "close": 10.2,
                    "volume": idx,
                    "amount": 1000.0,
                }
                for idx in range(240)
            ]
            (kline_dir / "600000.json").write_text(
                json.dumps({"bars": bars}),
                encoding="utf-8",
            )

            agent = DailyScreenerAgent(runtime_root=runtime_root)
            all_bars = agent._load_tdx_klines()

            self.assertEqual(TDX_LOOKBACK_BARS, len(all_bars["600000"]))
            self.assertEqual(bars[-TDX_LOOKBACK_BARS:][0]["date"], all_bars["600000"][0]["date"])

    def test_load_tdx_klines_prefers_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir)
            snapshot_path = runtime_root / "market_cache" / "tdx" / "screener_snapshot.json"
            snapshot_path.parent.mkdir(parents=True, exist_ok=True)
            snapshot_path.write_text(
                json.dumps(
                    {
                        "symbols": {
                            "301309": [
                                {
                                    "date": "2026-04-08",
                                    "open": 10.0,
                                    "high": 10.5,
                                    "low": 9.8,
                                    "close": 10.2,
                                    "volume": 123456,
                                }
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )

            agent = DailyScreenerAgent(runtime_root=runtime_root)
            all_bars = agent._load_tdx_klines()

            self.assertEqual(["301309"], list(all_bars.keys()))


class DailyScreenerAgentFundFlowCacheTests(unittest.TestCase):
    def test_load_or_fetch_method_b_fund_flows_prefers_disk_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DailyScreenerAgent(runtime_root=tmpdir)
            trade_date = "2026-04-08"
            agent._write_cached_method_b_fund_flow(
                "301309",
                trade_date,
                [{"date": trade_date, "main_net_inflow": 1.0}],
            )

            class FakeProvider:
                def __init__(self) -> None:
                    self.calls: list[str] = []
                    self.timeout = 1.0

                def get_stock_fund_flow(self, symbol: str, days: int) -> list[dict]:
                    self.calls.append(f"{symbol}:{days}")
                    return [{"date": trade_date, "main_net_inflow": 2.0}]

            provider = FakeProvider()
            rows, stats = agent._load_or_fetch_method_b_fund_flows(
                ["301309", "000720"],
                trade_date,
                provider,
            )

            self.assertEqual(["000720:15"], provider.calls)
            self.assertEqual(1, stats["fund_flow_cache_hits"])
            self.assertEqual(1, stats["fund_flow_network_fetches"])
            self.assertEqual(0, stats["fund_flow_failures"])
            self.assertIn("301309", rows)
            self.assertIn("000720", rows)

    def test_load_or_fetch_method_b_fund_flows_tracks_network_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DailyScreenerAgent(runtime_root=tmpdir)
            trade_date = "2026-04-08"

            class FakeProvider:
                timeout = 1.0

                def get_stock_fund_flow(self, symbol: str, days: int) -> list[dict]:
                    if symbol == "000720":
                        raise RuntimeError("timeout")
                    return [{"date": trade_date, "main_net_inflow": 2.0}]

            rows, stats = agent._load_or_fetch_method_b_fund_flows(
                ["301309", "000720"],
                trade_date,
                FakeProvider(),
            )

            self.assertIn("301309", rows)
            self.assertNotIn("000720", rows)
            self.assertEqual(0, stats["fund_flow_cache_hits"])
            self.assertEqual(1, stats["fund_flow_network_fetches"])
            self.assertEqual(1, stats["fund_flow_failures"])

    def test_screen_method_b_keeps_eligible_count_when_fund_flow_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DailyScreenerAgent(runtime_root=tmpdir)
            bars = []
            close = 10.0
            for idx in range(LIMIT_UP_DAYS + 6):
                trade_date = f"2026-03-{idx + 1:02d}"
                prev_close = close
                if idx == LIMIT_UP_DAYS - 2:
                    close = round(prev_close * 1.1, 2)
                    low = round(prev_close * 1.04, 2)
                    high = round(close * 1.01, 2)
                    volume = 300.0
                else:
                    close = round(close * 1.01, 2)
                    low = round(close * 0.995, 2)
                    high = round(close * 1.01, 2)
                    volume = 100.0
                bars.append(
                    {
                        "date": trade_date,
                        "open": round(close * 0.99, 2),
                        "high": high,
                        "low": low,
                        "close": close,
                        "volume": volume,
                    }
                )

            with patch.object(
                agent,
                "_load_or_fetch_method_b_fund_flows",
                return_value=(
                    {},
                    {
                        "fund_flow_cache_hits": 0,
                        "fund_flow_network_fetches": 0,
                        "fund_flow_failures": 1,
                    },
                ),
            ):
                result, stats = agent._screen_method_b(
                    {"000001": bars},
                    bars[-1]["date"],
                    {"000001": 50.0},
                    object(),
                )

            self.assertEqual(1, stats["eligible_count"])
            self.assertEqual(1, stats["fund_flow_failures"])
            self.assertEqual(1, len(result))
            self.assertFalse(result[0]["fund_flow_verified"])


class DailyScreenerAgentRefinementTests(unittest.TestCase):
    def test_score_candidate_refinement_uses_ths_internal_risk_signals(self) -> None:
        agent = DailyScreenerAgent(runtime_root="/tmp")

        refinement = agent._score_candidate_refinement(
            {
                "code": "000001",
                "trigger_method": "一+二",
                "star_count": 2,
                "fire_count": 2,
                "change_pct": 9.91,
            },
            {
                "base_hits": ["平台突破"],
                "extra_hits": ["近5日跑赢大盘5%"],
                "shape_hits": [],
                "base_rank_bonus": 3.0,
                "extra_rank_bonus": 2.0,
                "shape_rank_bonus": 0.0,
            },
            {
                "score": -5.0,
                "summary": {
                    "score": -5.0,
                    "bullish_tags": [],
                    "watch_tags": [],
                    "risk_tags": ["高位放量"],
                    "latest_news_titles": [],
                    "latest_notice_titles": [],
                },
            },
        )

        self.assertEqual("observe", refinement["action_hint"])
        self.assertEqual("watch", refinement["distribution_risk"])
        self.assertIn("本地风险标签 高位放量", refinement["risk_flags"])
        self.assertEqual(2, refinement["ths_total_hit_count"])

    def test_refine_candidates_sorts_by_action_then_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            agent = DailyScreenerAgent(runtime_root=tmpdir)
            candidates = [
                {"code": "300001", "trigger_method": "一", "star_count": 1, "fire_count": 0},
                {"code": "300002", "trigger_method": "二", "star_count": 0, "fire_count": 1},
                {"code": "300003", "trigger_method": "一+二", "star_count": 2, "fire_count": 2},
            ]

            score_map = {
                "300001": {
                    "refined_score": 55.0,
                    "action_hint": "review_at_1000",
                    "action_label": "10点复看",
                    "selection_reason": "THS主筛 2 项",
                    "refined_reasons": ["THS主筛 2 项"],
                    "risk_flags": [],
                    "distribution_risk": "safe",
                    "ths_total_hit_count": 2,
                    "local_context_score": 0.0,
                    "local_context_summary": None,
                    "evidence_snapshot": {"refinement_source": "ths_internal"},
                },
                "300002": {
                    "refined_score": 49.0,
                    "action_hint": "observe",
                    "action_label": "仅观察",
                    "selection_reason": "等待更多确认",
                    "refined_reasons": [],
                    "risk_flags": [],
                    "distribution_risk": "safe",
                    "ths_total_hit_count": 1,
                    "local_context_score": 0.0,
                    "local_context_summary": None,
                    "evidence_snapshot": {"refinement_source": "ths_internal"},
                },
                "300003": {
                    "refined_score": 74.0,
                    "action_hint": "buy_at_open",
                    "action_label": "开盘优先",
                    "selection_reason": "双规则共振",
                    "refined_reasons": ["双规则共振"],
                    "risk_flags": [],
                    "distribution_risk": "safe",
                    "ths_total_hit_count": 4,
                    "local_context_score": 0.0,
                    "local_context_summary": None,
                    "evidence_snapshot": {"refinement_source": "ths_internal"},
                },
            }

            with patch.object(agent, "_collect_ths_hit_map", return_value={}):
                with patch.object(agent, "_collect_ths_local_context", return_value={}):
                    with patch.object(
                        agent,
                        "_score_candidate_refinement",
                        side_effect=lambda candidate, ths_evidence, local_context: score_map[candidate["code"]],
                    ):
                        refined = agent._refine_candidates(candidates, {})

            self.assertEqual(["300003", "300001", "300002"], [item["code"] for item in refined])
            self.assertEqual("开盘优先", refined[0]["action_label"])


if __name__ == "__main__":
    unittest.main()
