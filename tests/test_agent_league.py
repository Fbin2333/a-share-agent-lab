"""
AgentLeague 单元测试。

覆盖：
1. test_ensure_registered_new_agent     — 新 agent 自动注册，capital=100_000，status=rookie
2. test_ensure_registered_existing_agent — 已注册 agent 再次调用不变
3. test_get_capital_unregistered        — 未注册返回 100_000.0
4. test_no_settlement_before_30_days    — 未满30天返回 None
5. test_settlement_winner_gets_bonus    — 第一名获得奖励，资金增加
6. test_settlement_loser_penalty        — 亏损 > -5% 且排名末位受罚
7. test_settlement_floor_protection     — 资金不低于 capital_floor
8. test_rookie_protected_from_penalty   — 保护期内不受罚
9. test_consecutive_bad_months_retiring — 连续3月亏损 → retiring
10. test_settlement_record_saved        — settlement 文件正确写入
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from wyckoff_quant.core.agent_league import (
    AgentLeague,
    DEFAULT_INITIAL_CAPITAL,
    DEFAULT_CAPITAL_FLOOR,
    EXPLORATION_BASE,
    EXPLORATION_GRADUATION_THRESHOLD,
)


# ------------------------------------------------------------------ #
# 工具：构造 fake 性能 summary                                         #
# ------------------------------------------------------------------ #

def _write_fake_summary(performance_root: Path, agent_id: str, avg_daily: float | None, days: int = 10) -> None:
    """在 performance_root/<agent_id>/summary.json 写入伪造的 summary。"""
    path = performance_root / agent_id / "summary.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "agent_id": agent_id,
        "total_days": days,
        "insufficient_data": days < 5,
        "win_rate_30d": 0.6 if avg_daily and avg_daily > 0 else 0.4,
        "win_rate_all": 0.55,
        "avg_daily_return_pct_30d": avg_daily,
        "avg_daily_return_pct_all": avg_daily,
        "worst_day_pct_30d": (avg_daily or 0) - 1.0,
        "last_equity": 100000,
        "last_trade_date": "2026-04-07",
        "last_updated": "2026-04-07T20:00:00+08:00",
    }
    path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")


def _register_agent(league: AgentLeague, agent_id: str, status: str = "active",
                    last_settlement_date: str | None = None,
                    capital: float = 100_000.0,
                    consecutive_bad_months: int = 0,
                    protection_ends: str | None = None) -> None:
    """直接写 registry 来设置 agent 的初始状态（绕过注册流程）。"""
    registry = league._load_registry()
    registry[agent_id] = {
        "agent_id": agent_id,
        "display_name": agent_id,
        "status": status,
        "joined_date": "2026-01-01",
        "current_capital": capital,
        "capital_floor": DEFAULT_CAPITAL_FLOOR,
        "capital_ceiling": 250_000.0,
        "protection_ends": protection_ends,
        "consecutive_bad_months": consecutive_bad_months,
        "last_settlement_date": last_settlement_date,
        "total_settlements": 0,
    }
    league._save_registry(registry)


# ------------------------------------------------------------------ #
# 测试类                                                               #
# ------------------------------------------------------------------ #

class TestAgentLeague(unittest.TestCase):

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp()
        self.runtime_root = Path(self.tmpdir) / "runtime" / "agents"
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.performance_root = Path(self.tmpdir) / "performance"
        self.performance_root.mkdir(parents=True, exist_ok=True)
        self.league = AgentLeague(self.runtime_root)

    # 1. 新 agent 自动注册
    def test_ensure_registered_new_agent(self) -> None:
        profile = self.league.ensure_registered("wyckoff", "主策一号·维科夫")
        self.assertEqual(profile["agent_id"], "wyckoff")
        self.assertEqual(profile["status"], "rookie")
        self.assertAlmostEqual(profile["current_capital"], 100_000.0)
        self.assertEqual(profile["display_name"], "主策一号·维科夫")
        self.assertIsNotNone(profile["protection_ends"])
        self.assertIsNone(profile["last_settlement_date"])
        # 保护期应是今天 + 28 天
        today = date.today()
        expected_ends = (today + timedelta(days=28)).isoformat()
        self.assertEqual(profile["protection_ends"], expected_ends)

    # 2. 已注册 agent 再次调用不变
    def test_ensure_registered_existing_agent(self) -> None:
        self.league.ensure_registered("wyckoff", "主策一号·维科夫")
        # 修改 registry 中的 capital
        registry = self.league._load_registry()
        registry["wyckoff"]["current_capital"] = 120_000.0
        self.league._save_registry(registry)
        # 再次调用，不应覆盖
        profile = self.league.ensure_registered("wyckoff", "另一个名字")
        self.assertAlmostEqual(profile["current_capital"], 120_000.0)
        self.assertEqual(profile["display_name"], "主策一号·维科夫")

    # 3. 未注册返回 100_000.0
    def test_get_capital_unregistered(self) -> None:
        capital = self.league.get_capital("nonexistent_agent")
        self.assertAlmostEqual(capital, DEFAULT_INITIAL_CAPITAL)

    # 4. 未满30天返回 None
    def test_no_settlement_before_30_days(self) -> None:
        # last_settlement_date = 20天前
        twenty_days_ago = (date.today() - timedelta(days=20)).isoformat()
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=twenty_days_ago)
        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNone(result)

    # 5. 第一名获得奖励，资金增加
    def test_settlement_winner_gets_bonus(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date, capital=100_000.0)
        # avg_daily = 0.5% → monthly ≈ 10.5% > 0
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        adj = result["adjustments"][0]
        self.assertEqual(adj["agent_id"], "wyckoff")
        self.assertGreater(adj["capital_after"], adj["capital_before"])
        self.assertGreater(adj["adjustment"], 0)

    # 6. 亏损 > -5% 且排名末位受罚
    def test_settlement_loser_penalty(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date, capital=100_000.0)
        _register_agent(self.league, "chan", status="active",
                        last_settlement_date=old_date, capital=100_000.0)
        # wyckoff 盈利，chan 亏损
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)
        _write_fake_summary(self.performance_root, "chan", avg_daily=-0.35, days=10)
        # avg_daily=-0.35 → monthly ≈ -7.35% < -5%

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        chan_adj = next(a for a in result["adjustments"] if a["agent_id"] == "chan")
        self.assertLess(chan_adj["adjustment"], 0)  # 受罚
        self.assertLess(chan_adj["capital_after"], chan_adj["capital_before"])

    # 7. 资金不低于 capital_floor
    def test_settlement_floor_protection(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        # capital 已经很低，设为 35_000（低于 80_000 档，penalty=0）
        # 改成接近 floor 的 active agent，手动设置 penalty
        _register_agent(self.league, "chan", status="active",
                        last_settlement_date=old_date, capital=32_000.0)
        # 设置一个赢家
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date, capital=100_000.0)
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)
        # chan 亏损，但 capital <= 80_000 → penalty=0
        _write_fake_summary(self.performance_root, "chan", avg_daily=-0.35, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        chan_adj = next(a for a in result["adjustments"] if a["agent_id"] == "chan")
        # penalty=0（低档），所以资金不变，且不低于 floor
        self.assertGreaterEqual(chan_adj["capital_after"], DEFAULT_CAPITAL_FLOOR)

    # 7b. floor 限制：retiring agent 受额外惩罚但不低于 floor
    def test_settlement_floor_protection_retiring(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        # retiring agent，capital 接近 floor
        _register_agent(self.league, "chan", status="retiring",
                        last_settlement_date=old_date, capital=35_000.0)
        _write_fake_summary(self.performance_root, "chan", avg_daily=-0.35, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        chan_adj = next(a for a in result["adjustments"] if a["agent_id"] == "chan")
        self.assertGreaterEqual(chan_adj["capital_after"], DEFAULT_CAPITAL_FLOOR)

    # 8. 保护期内不受罚
    def test_rookie_protected_from_penalty(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        future_protection = (date.today() + timedelta(days=10)).isoformat()
        # rookie 处于保护期，但 status 仍为 rookie（未参与惩罚评估）
        # 改成 active 但有 protection_ends 在未来（测试保护期逻辑）
        _register_agent(self.league, "rookie_agent", status="active",
                        last_settlement_date=old_date, capital=100_000.0,
                        protection_ends=future_protection)
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date, capital=100_000.0)

        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)
        _write_fake_summary(self.performance_root, "rookie_agent", avg_daily=-0.35, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        rookie_adj = next(
            (a for a in result["adjustments"] if a["agent_id"] == "rookie_agent"), None
        )
        if rookie_adj is not None:
            # 保护期内：末位不受罚
            self.assertGreaterEqual(rookie_adj["adjustment"], 0)

    # 9. 连续3月亏损 → retiring
    def test_consecutive_bad_months_retiring(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        # consecutive_bad_months 已经是 2，再亏一次 → 3 → retiring
        _register_agent(self.league, "chan", status="active",
                        last_settlement_date=old_date, capital=100_000.0,
                        consecutive_bad_months=2)
        _write_fake_summary(self.performance_root, "chan", avg_daily=-0.35, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        # 检查 registry 更新
        registry = self.league._load_registry()
        self.assertEqual(registry["chan"]["status"], "retiring")
        self.assertEqual(registry["chan"]["consecutive_bad_months"], 3)

    # 10. settlement 文件正确写入
    def test_settlement_record_saved(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date, capital=100_000.0)
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)
        assert result is not None

        today_str = date.today().isoformat()
        settlement_path = self.league.settlements_dir / f"{today_str}.json"
        self.assertTrue(settlement_path.exists(), f"结算文件不存在: {settlement_path}")

        saved = json.loads(settlement_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["settlement_date"], today_str)
        self.assertIn("adjustments", saved)
        self.assertGreater(len(saved["adjustments"]), 0)

    # 附加：get_all_profiles 返回降序列表
    def test_get_all_profiles_sorted(self) -> None:
        self.league.ensure_registered("agent_a")
        self.league.ensure_registered("agent_b")
        registry = self.league._load_registry()
        registry["agent_a"]["current_capital"] = 150_000.0
        registry["agent_b"]["current_capital"] = 80_000.0
        self.league._save_registry(registry)

        profiles = self.league.get_all_profiles()
        capitals = [p["current_capital"] for p in profiles]
        self.assertEqual(capitals, sorted(capitals, reverse=True))

    # 附加：从未结算时立即触发
    def test_settlement_triggers_when_never_settled(self) -> None:
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=None, capital=100_000.0)
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)

        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)

    # 附加：insufficient_data 的 agent 被跳过
    def test_insufficient_data_agent_skipped(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date)
        # 写入 insufficient_data=True 的 summary
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=2)  # days < 5

        result = self.league.check_and_settle(self.performance_root)
        # 唯一的 agent 数据不足，应被跳过，仍然触发结算但 agents_evaluated=0
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["agents_evaluated"], 0)
        self.assertIn("wyckoff", result["skipped"])


class TestExplorationPool(unittest.TestCase):
    """Step 2 探索资金池测试。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp()
        self.runtime_root = Path(self.tmpdir) / "runtime" / "agents"
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.performance_root = Path(self.tmpdir) / "performance"
        self.performance_root.mkdir(parents=True, exist_ok=True)
        self.league = AgentLeague(self.runtime_root)

    # 11. record_exploration_claim — 声明写入 claims.jsonl，ledger 初始化
    def test_record_exploration_claim(self) -> None:
        self.league.record_exploration_claim(
            "wyckoff",
            method_id="sector_v1",
            description="板块情绪周期",
            hypothesis="板块轮动假设",
        )
        # claims.jsonl 应存在
        claims_path = self.league._claims_path("wyckoff")
        self.assertTrue(claims_path.exists(), "claims.jsonl 应被创建")
        line = claims_path.read_text(encoding="utf-8").strip()
        claim = json.loads(line)
        self.assertEqual(claim["method_id"], "sector_v1")
        self.assertEqual(claim["agent_id"], "wyckoff")

        # ledger 应存在且字段正确
        ledger = self.league.get_exploration_ledger("wyckoff")
        self.assertEqual(ledger["last_claim_method_id"], "sector_v1")
        self.assertIsNotNone(ledger["last_claim_date"])
        self.assertAlmostEqual(ledger["exploration_base"], 50_000.0)
        self.assertAlmostEqual(ledger["realized_pnl"], 0.0)

    # 12. mark_experimental_buy_and_get_symbols — buy 后 get_experimental_symbols 返回该 symbol
    def test_mark_experimental_buy_and_get_symbols(self) -> None:
        self.league.mark_experimental_buy(
            "wyckoff", symbol="300750", buy_price=85.20, shares=100, buy_date="2026-05-01"
        )
        syms = self.league.get_experimental_symbols("wyckoff")
        self.assertIn("300750", syms)

        # 再次买入同一 symbol（加仓），份额应累加
        self.league.mark_experimental_buy(
            "wyckoff", symbol="300750", buy_price=87.00, shares=100, buy_date="2026-05-02"
        )
        positions = self.league._load_positions("wyckoff")
        pos = next(p for p in positions if p["symbol"] == "300750")
        self.assertEqual(pos["shares"], 200)
        # 加权平均价格应在 85.20 和 87.00 之间
        self.assertGreater(pos["buy_price"], 85.20)
        self.assertLess(pos["buy_price"], 87.00)

    # 13. mark_experimental_sell_realizes_pnl — sell 后 realized_pnl 正确累积
    def test_mark_experimental_sell_realizes_pnl(self) -> None:
        self.league.mark_experimental_buy(
            "wyckoff", symbol="000001", buy_price=10.00, shares=200, buy_date="2026-05-01"
        )
        result = self.league.mark_experimental_sell(
            "wyckoff", symbol="000001", sell_price=11.50, shares=200
        )
        expected_pnl = (11.50 - 10.00) * 200  # = 300.0
        self.assertAlmostEqual(result["realized_pnl"], expected_pnl)

        ledger = self.league.get_exploration_ledger("wyckoff")
        self.assertAlmostEqual(ledger["realized_pnl"], expected_pnl)

        # 仓位应已清空
        syms = self.league.get_experimental_symbols("wyckoff")
        self.assertNotIn("000001", syms)

    # 14. test_exploration_graduation_transfers_to_main — 累积超2万时 current_capital 增加，realized_pnl 归零
    def test_exploration_graduation_transfers_to_main(self) -> None:
        # 先注册 agent 到主池
        _register_agent(self.league, "wyckoff", status="active", capital=100_000.0)

        # 手动将 realized_pnl 设置为超过 20_000
        ledger = self.league.get_exploration_ledger("wyckoff")
        ledger["realized_pnl"] = 25_000.0
        ledger["last_claim_method_id"] = "test_method"
        self.league._save_ledger("wyckoff", ledger)

        grad = self.league.check_exploration_graduation("wyckoff", {})
        self.assertIsNotNone(grad)
        assert grad is not None

        # 毕业奖励应为 20_000
        self.assertAlmostEqual(grad["graduation_bonus"], 20_000.0)
        # 主池资金应增加 20_000
        self.assertAlmostEqual(grad["capital_after"], 120_000.0)
        self.assertAlmostEqual(grad["capital_before"], 100_000.0)

        # realized_pnl 应归零
        updated_ledger = self.league.get_exploration_ledger("wyckoff")
        self.assertAlmostEqual(updated_ledger["realized_pnl"], 0.0)
        self.assertEqual(updated_ledger["total_graduations"], 1)
        self.assertIsNotNone(updated_ledger["last_graduation_date"])

        # 注册表资金应更新
        new_capital = self.league.get_capital("wyckoff")
        self.assertAlmostEqual(new_capital, 120_000.0)

    # 15. test_exploration_no_graduation_below_threshold — 未达2万不毕业
    def test_exploration_no_graduation_below_threshold(self) -> None:
        _register_agent(self.league, "wyckoff", status="active", capital=100_000.0)

        # realized_pnl 设为 15_000（低于阈值）
        ledger = self.league.get_exploration_ledger("wyckoff")
        ledger["realized_pnl"] = 15_000.0
        self.league._save_ledger("wyckoff", ledger)

        grad = self.league.check_exploration_graduation("wyckoff", {})
        self.assertIsNone(grad)

        # 主池资金不变
        capital = self.league.get_capital("wyckoff")
        self.assertAlmostEqual(capital, 100_000.0)

        # ledger 不被修改
        updated_ledger = self.league.get_exploration_ledger("wyckoff")
        self.assertAlmostEqual(updated_ledger["realized_pnl"], 15_000.0)
        self.assertEqual(updated_ledger["total_graduations"], 0)

    # 16. test_reset_exploration_if_negative — 亏损时 realized_pnl 归零
    def test_reset_exploration_if_negative(self) -> None:
        # 设置 realized_pnl 为负值
        ledger = self.league.get_exploration_ledger("wyckoff")
        ledger["realized_pnl"] = -3_000.0
        self.league._save_ledger("wyckoff", ledger)

        reset = self.league.reset_exploration_if_negative("wyckoff")
        self.assertTrue(reset, "realized_pnl < 0 应触发重置")

        updated = self.league.get_exploration_ledger("wyckoff")
        self.assertAlmostEqual(updated["realized_pnl"], 0.0)
        self.assertIsNotNone(updated["last_reset_date"])

    # 16b. 盈利时不重置
    def test_reset_exploration_if_positive_no_reset(self) -> None:
        ledger = self.league.get_exploration_ledger("wyckoff")
        ledger["realized_pnl"] = 5_000.0
        self.league._save_ledger("wyckoff", ledger)

        reset = self.league.reset_exploration_if_negative("wyckoff")
        self.assertFalse(reset, "realized_pnl >= 0 不应重置")

        updated = self.league.get_exploration_ledger("wyckoff")
        self.assertAlmostEqual(updated["realized_pnl"], 5_000.0)

    # 17. test_settlement_resets_negative_exploration — check_and_settle 调用时触发探索池重置
    def test_settlement_resets_negative_exploration(self) -> None:
        old_date = (date.today() - timedelta(days=31)).isoformat()
        _register_agent(self.league, "wyckoff", status="active",
                        last_settlement_date=old_date, capital=100_000.0)
        _write_fake_summary(self.performance_root, "wyckoff", avg_daily=0.5, days=10)

        # 给 wyckoff 设置负的 realized_pnl
        ledger = self.league.get_exploration_ledger("wyckoff")
        ledger["realized_pnl"] = -2_500.0
        self.league._save_ledger("wyckoff", ledger)

        # 执行结算
        result = self.league.check_and_settle(self.performance_root)
        self.assertIsNotNone(result)

        # 结算后探索池的 realized_pnl 应归零
        updated = self.league.get_exploration_ledger("wyckoff")
        self.assertAlmostEqual(updated["realized_pnl"], 0.0)
        self.assertIsNotNone(updated["last_reset_date"])


if __name__ == "__main__":
    unittest.main()
