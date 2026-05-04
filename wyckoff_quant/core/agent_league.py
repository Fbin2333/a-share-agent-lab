"""
Agent 联赛主池系统 — Step 1 & 2：主池联赛 + 探索资金池。

每个 agent 拥有一个资金配额（初始 100_000 元），通过月度结算机制进行奖惩。

结算规则
--------
- 月度第一名：获得奖励金额（按当前资金档位）
- 月度末位 且 当月亏损 > -5%：扣除惩罚金额
- 资金不得低于 capital_floor（30_000），不得高于 capital_ceiling（250_000）
- rookie 保护期内：不受惩罚，可以获奖
- 连续 3 个月亏损 > -5% → 状态变为 retiring
- retiring agent：额外扣除 20% 资金

探索池规则（Step 2）
-------------------
- 每个 agent 独立持有 50_000 探索资金（不影响主池）
- 探索收益累积 >= 20_000 → 毕业，20_000 转入主池
- 探索亏损时结算重置（归零记账，不清仓）
- 通过 claims.jsonl 记录 agent 声明的探索方法

数据持久化
----------
- runtime/league/registry.json                    : 所有 agent 的联赛档案
- runtime/league/settlements/*.json               : 每次结算记录
- runtime/league/exploration/<agent_id>/ledger.json         : 探索池账本
- runtime/league/exploration/<agent_id>/active_positions.json : 探索持仓
- runtime/league/exploration/<agent_id>/claims.jsonl        : 探索方法声明
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any


# ------------------------------------------------------------------ #
# 常量                                                                 #
# ------------------------------------------------------------------ #

DEFAULT_INITIAL_CAPITAL = 100_000.0
DEFAULT_CAPITAL_FLOOR = 30_000.0
DEFAULT_CAPITAL_CEILING = 250_000.0

# rookie 保护期：28个自然日（近似20个交易日）
ROOKIE_PROTECTION_DAYS = 28

# 结算周期：30个自然日
SETTLEMENT_CYCLE_DAYS = 30

# 月度收益亏损阈值（连续亏损判定）
BAD_MONTH_THRESHOLD_PCT = -5.0

# 连续亏损月数达到此值 → retiring
RETIRING_THRESHOLD = 3

# retiring 额外惩罚比例
RETIRING_EXTRA_PENALTY_RATE = 0.20

# ------------------------------------------------------------------ #
# 探索池常量                                                            #
# ------------------------------------------------------------------ #

# 探索资金池初始金额（不从主池扣除，仅用于记账）
EXPLORATION_BASE = 50_000.0

# 探索收益达到此值 → 触发毕业，将此金额转入主池
EXPLORATION_GRADUATION_THRESHOLD = 20_000.0


# ------------------------------------------------------------------ #
# 分档奖惩金额                                                          #
# ------------------------------------------------------------------ #

def _adjustment_amounts(current_capital: float) -> tuple[int, int]:
    """
    根据当前资金返回 (penalty, bonus)，单位元。

    档位划分：
    - <= 80_000  : 接近底部不惩罚，小奖 5_000
    - <= 150_000 : 惩罚 5_000，奖励 8_000
    - <= 250_000 : 惩罚 8_000，奖励 10_000
    - > 250_000  : 惩罚 10_000，不再奖励（已到顶）
    """
    if current_capital <= 80_000:
        return 0, 5_000
    elif current_capital <= 150_000:
        return 5_000, 8_000
    elif current_capital <= 250_000:
        return 8_000, 10_000
    else:
        return 10_000, 0


# ------------------------------------------------------------------ #
# AgentLeague                                                          #
# ------------------------------------------------------------------ #

class AgentLeague:
    """
    Agent 联赛主池管理器。

    负责 agent 注册、资金配额管理和月度结算。

    用法::

        league = AgentLeague("runtime")
        profile = league.ensure_registered("wyckoff", "主策一号·维科夫")
        capital = league.get_capital("wyckoff")
        settlement = league.check_and_settle(performance_root)
    """

    def __init__(self, runtime_root: str | Path) -> None:
        self.runtime_root = Path(runtime_root)
        self.league_root = self.runtime_root / "league"
        self.registry_path = self.league_root / "registry.json"
        self.settlements_dir = self.league_root / "settlements"

    # ------------------------------------------------------------------ #
    # 公开 API                                                             #
    # ------------------------------------------------------------------ #

    def ensure_registered(self, agent_id: str, display_name: str | None = None) -> dict[str, Any]:
        """
        如果 agent_id 不在联赛注册表，自动注册。

        新注册 agent 默认：
        - status = "rookie"
        - current_capital = 100_000
        - protection_ends = 今天 + 28 个自然日
        - consecutive_bad_months = 0

        如果已注册，直接返回现有 profile（不修改）。
        """
        registry = self._load_registry()
        if agent_id in registry:
            return dict(registry[agent_id])

        today = date.today().isoformat()
        protection_ends = (date.today() + timedelta(days=ROOKIE_PROTECTION_DAYS)).isoformat()

        profile: dict[str, Any] = {
            "agent_id": agent_id,
            "display_name": display_name or agent_id,
            "status": "rookie",
            "joined_date": today,
            "current_capital": DEFAULT_INITIAL_CAPITAL,
            "capital_floor": DEFAULT_CAPITAL_FLOOR,
            "capital_ceiling": DEFAULT_CAPITAL_CEILING,
            "protection_ends": protection_ends,
            "consecutive_bad_months": 0,
            "last_settlement_date": None,
            "total_settlements": 0,
        }
        registry[agent_id] = profile
        self._save_registry(registry)
        return dict(profile)

    def get_capital(self, agent_id: str) -> float:
        """
        返回 agent 的当前资金配额。
        未注册时返回默认初始资金 100_000.0。
        """
        registry = self._load_registry()
        if agent_id not in registry:
            return DEFAULT_INITIAL_CAPITAL
        return float(registry[agent_id].get("current_capital") or DEFAULT_INITIAL_CAPITAL)

    def get_all_profiles(self) -> list[dict[str, Any]]:
        """
        返回所有 agent profile 列表，按 current_capital 降序排列。
        """
        registry = self._load_registry()
        profiles = list(registry.values())
        profiles.sort(key=lambda p: float(p.get("current_capital") or 0), reverse=True)
        return profiles

    def apply_discussion_award(self, agent_id: str, amount: int = 2000) -> None:
        """Add discussion participation award to agent's capital in registry."""
        registry = self._load_registry()
        if agent_id not in registry:
            return
        profile = registry[agent_id]
        capital_before = float(profile.get("current_capital") or DEFAULT_INITIAL_CAPITAL)
        capital_ceiling = float(profile.get("capital_ceiling") or DEFAULT_CAPITAL_CEILING)
        profile["current_capital"] = min(capital_ceiling, capital_before + amount)
        self._save_registry(registry)

    def check_and_settle(
        self,
        performance_root: str | Path,
    ) -> dict[str, Any] | None:
        """
        检查是否需要进行月度结算，如需要则执行并返回结算记录。

        触发条件：
        - 存在 active/elite/retiring agent
        - 其中最早的 last_settlement_date 距今 >= 30 自然日

        返回 settlement_record dict 或 None（不需要结算）。
        """
        try:
            return self._do_check_and_settle(Path(performance_root))
        except Exception:
            # 联赛逻辑异常不能影响主流程
            return None

    # ------------------------------------------------------------------ #
    # 内部结算实现                                                          #
    # ------------------------------------------------------------------ #

    def _do_check_and_settle(self, performance_root: Path) -> dict[str, Any] | None:
        registry = self._load_registry()
        today = date.today()

        # 找出需要参与结算检查的 agent（active / elite / retiring）
        settleable_ids = [
            aid for aid, p in registry.items()
            if p.get("status") in ("active", "elite", "retiring")
        ]
        if not settleable_ids:
            return None

        # 找最早的 last_settlement_date
        earliest: date | None = None
        for aid in settleable_ids:
            last_str = registry[aid].get("last_settlement_date")
            if last_str is None:
                # 从未结算过，立刻触发
                earliest = date(2000, 1, 1)
                break
            last_date = date.fromisoformat(last_str)
            if earliest is None or last_date < earliest:
                earliest = last_date

        if earliest is None:
            return None

        days_since = (today - earliest).days
        if days_since < SETTLEMENT_CYCLE_DAYS:
            return None

        # ---- 开始结算 ----
        return self._execute_settlement(registry, performance_root, today)

    def _execute_settlement(
        self,
        registry: dict[str, dict[str, Any]],
        performance_root: Path,
        today: date,
    ) -> dict[str, Any]:
        """执行月度结算，更新 registry，保存结算文件，返回结算记录。"""
        # 延迟导入，避免循环依赖
        from wyckoff_quant.core.agent_performance_tracker import AgentPerformanceTracker

        tracker = AgentPerformanceTracker(performance_root)
        today_str = today.isoformat()

        # 收集所有 active/elite/retiring agent 的表现数据
        evaluated: list[dict[str, Any]] = []
        skipped: list[str] = []
        skipped_reason: dict[str, str] = {}

        all_ids = [
            aid for aid, p in registry.items()
            if p.get("status") in ("active", "elite", "retiring")
        ]

        for aid in all_ids:
            try:
                summary = tracker.get_summary(aid)
            except Exception:
                skipped.append(aid)
                skipped_reason[aid] = "tracker_error"
                continue

            if summary.get("insufficient_data", True):
                skipped.append(aid)
                skipped_reason[aid] = "insufficient_data"
                continue

            avg_daily = summary.get("avg_daily_return_pct_30d")
            monthly_return_pct = (avg_daily * 21) if avg_daily is not None else None

            evaluated.append({
                "agent_id": aid,
                "avg_daily_return_pct_30d": avg_daily,
                "monthly_return_pct": monthly_return_pct,
                "win_rate_30d": summary.get("win_rate_30d"),
            })

        # 按月收益排序（None 排最后）
        evaluated.sort(
            key=lambda x: x["monthly_return_pct"] if x["monthly_return_pct"] is not None else float("-inf"),
            reverse=True,
        )

        adjustments: list[dict[str, Any]] = []

        for rank, item in enumerate(evaluated, start=1):
            aid = item["agent_id"]
            profile = registry[aid]
            monthly_pct = item["monthly_return_pct"]
            capital_before = float(profile.get("current_capital") or DEFAULT_INITIAL_CAPITAL)
            capital_floor = float(profile.get("capital_floor") or DEFAULT_CAPITAL_FLOOR)
            capital_ceiling = float(profile.get("capital_ceiling") or DEFAULT_CAPITAL_CEILING)
            penalty, bonus = _adjustment_amounts(capital_before)

            adjustment = 0
            reason = "无调整"

            # ---- 第一名：给奖励（+10% 当前资金，上限 15000） ----
            if rank == 1:
                proportional_bonus = min(int(capital_before * 0.10), 15_000)
                if proportional_bonus > 0:
                    adjustment = proportional_bonus
                    reason = "月度第一名"

            # ---- 末位：判断是否受罚（-20% 当前资金） ----
            is_last = (rank == len(evaluated))
            if is_last and monthly_pct is not None and monthly_pct < BAD_MONTH_THRESHOLD_PCT:
                # rookie 保护期内免罚
                protection_ends_str = profile.get("protection_ends")
                in_protection = (
                    protection_ends_str is not None
                    and date.fromisoformat(protection_ends_str) >= today
                )
                if not in_protection:
                    proportional_penalty = int(capital_before * 0.20)
                    if adjustment > 0:
                        # 极端情况：只有1个agent，既是第一也是末位，奖励优先
                        pass
                    elif proportional_penalty > 0:
                        adjustment = -proportional_penalty
                        reason = f"月度末位且亏损 {monthly_pct:.1f}%"

            # ---- 连续亏损月计数 ----
            if monthly_pct is not None and monthly_pct < BAD_MONTH_THRESHOLD_PCT:
                profile["consecutive_bad_months"] = int(profile.get("consecutive_bad_months") or 0) + 1
            else:
                profile["consecutive_bad_months"] = 0

            # ---- retiring 额外扣款 ----
            retiring_extra = 0
            if profile.get("status") == "retiring":
                retiring_extra = int(capital_before * RETIRING_EXTRA_PENALTY_RATE)
                adjustment -= retiring_extra
                reason = reason + f"（retiring 额外 -{retiring_extra} 元）" if retiring_extra else reason

            # ---- 状态转换：连续3月亏损 → retiring ----
            if (
                int(profile.get("consecutive_bad_months") or 0) >= RETIRING_THRESHOLD
                and profile.get("status") == "active"
            ):
                profile["status"] = "retiring"

            # ---- 保护期毕业：rookie → active ----
            protection_ends_str = profile.get("protection_ends")
            if (
                profile.get("status") == "rookie"
                and protection_ends_str is not None
                and date.fromisoformat(protection_ends_str) < today
            ):
                profile["status"] = "active"

            # ---- 更新资金配额（clamp） ----
            capital_after = max(
                capital_floor,
                min(capital_ceiling, capital_before + adjustment),
            )
            profile["current_capital"] = capital_after
            profile["last_settlement_date"] = today_str
            profile["total_settlements"] = int(profile.get("total_settlements") or 0) + 1

            display_name = profile.get("display_name") or aid
            adjustments.append({
                "agent_id": aid,
                "display_name": display_name,
                "monthly_return_pct": round(monthly_pct, 4) if monthly_pct is not None else None,
                "win_rate_30d": item.get("win_rate_30d"),
                "rank": rank,
                "capital_before": capital_before,
                "capital_after": capital_after,
                "adjustment": adjustment,
                "reason": reason,
            })

        # ---- 处理 rookie 的保护期毕业（未参与评估的） ----
        for aid, profile in registry.items():
            if profile.get("status") == "rookie":
                protection_ends_str = profile.get("protection_ends")
                if (
                    protection_ends_str is not None
                    and date.fromisoformat(protection_ends_str) < today
                ):
                    profile["status"] = "active"

        # ---- 保存 registry ----
        self._save_registry(registry)

        # ---- 探索池：结算时重置亏损 agent ----
        for aid in all_ids:
            try:
                self.reset_exploration_if_negative(aid)
            except Exception:
                pass

        # ---- 构建结算记录 ----
        settlement_record: dict[str, Any] = {
            "settlement_date": today_str,
            "agents_evaluated": len(evaluated),
            "adjustments": adjustments,
            "skipped": skipped,
            "skipped_reason": skipped_reason,
        }

        # ---- 保存结算文件 ----
        settlement_path = self._settlement_path(today_str)
        settlement_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(settlement_path, settlement_record)

        return settlement_record

    # ------------------------------------------------------------------ #
    # registry 读写（原子） #
    # ------------------------------------------------------------------ #

    def _load_registry(self) -> dict[str, dict[str, Any]]:
        """读取 registry.json，返回 {agent_id: profile} dict。"""
        if not self.registry_path.exists():
            return {}
        try:
            text = self.registry_path.read_text(encoding="utf-8")
            data = json.loads(text)
            # 支持两种格式：list 或 dict
            if isinstance(data, list):
                return {item["agent_id"]: item for item in data if item.get("agent_id")}
            if isinstance(data, dict):
                return data
            return {}
        except Exception:
            return {}

    def _save_registry(self, registry: dict[str, dict[str, Any]]) -> None:
        """原子写入 registry.json（先写临时文件再 rename）。"""
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(self.registry_path, registry)

    def _settlement_path(self, date_str: str) -> Path:
        """返回 settlements/<date_str>.json 路径。"""
        return self.settlements_dir / f"{date_str}.json"

    # ------------------------------------------------------------------ #
    # 探索池：路径工具                                                      #
    # ------------------------------------------------------------------ #

    def _explore_dir(self, agent_id: str) -> Path:
        """探索池目录：league/exploration/<agent_id>/"""
        return self.league_root / "exploration" / agent_id

    def _ledger_path(self, agent_id: str) -> Path:
        """探索池账本路径。"""
        return self._explore_dir(agent_id) / "ledger.json"

    def _positions_path(self, agent_id: str) -> Path:
        """探索活跃持仓路径。"""
        return self._explore_dir(agent_id) / "active_positions.json"

    def _claims_path(self, agent_id: str) -> Path:
        """探索方法声明日志路径。"""
        return self._explore_dir(agent_id) / "claims.jsonl"

    # ------------------------------------------------------------------ #
    # 探索池：账本读写                                                      #
    # ------------------------------------------------------------------ #

    def _default_ledger(self, agent_id: str) -> dict[str, Any]:
        """返回探索账本默认结构。"""
        return {
            "agent_id": agent_id,
            "exploration_base": EXPLORATION_BASE,
            "realized_pnl": 0.0,
            "total_graduations": 0,
            "last_graduation_date": None,
            "last_reset_date": None,
            "last_claim_method_id": None,
            "last_claim_date": None,
        }

    def get_exploration_ledger(self, agent_id: str) -> dict[str, Any]:
        """读取 ledger.json，不存在时返回默认结构。"""
        path = self._ledger_path(agent_id)
        if not path.exists():
            return self._default_ledger(agent_id)
        try:
            return dict(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            return self._default_ledger(agent_id)

    def _save_ledger(self, agent_id: str, ledger: dict[str, Any]) -> None:
        """原子写入 ledger.json。"""
        path = self._ledger_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(path, ledger)

    # ------------------------------------------------------------------ #
    # 探索池：持仓读写                                                      #
    # ------------------------------------------------------------------ #

    def _load_positions(self, agent_id: str) -> list[dict[str, Any]]:
        """读取活跃持仓列表，不存在或解析失败时返回空列表。"""
        path = self._positions_path(agent_id)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return list(data) if isinstance(data, list) else []
        except Exception:
            return []

    def _save_positions(self, agent_id: str, positions: list[dict[str, Any]]) -> None:
        """原子写入 active_positions.json。"""
        path = self._positions_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(path, positions)

    # ------------------------------------------------------------------ #
    # 探索池：公开 API                                                      #
    # ------------------------------------------------------------------ #

    def record_exploration_claim(
        self,
        agent_id: str,
        method_id: str,
        description: str,
        hypothesis: str = "",
    ) -> None:
        """
        记录 agent 声明的探索方法。
        追加到 claims.jsonl，同时更新 ledger 的 last_claim_* 字段。
        如果 ledger 不存在则初始化。
        """
        today_str = date.today().isoformat()
        # 确保 ledger 存在
        ledger = self.get_exploration_ledger(agent_id)
        ledger["last_claim_method_id"] = method_id
        ledger["last_claim_date"] = today_str
        self._save_ledger(agent_id, ledger)

        # 追加到 claims.jsonl
        claim = {
            "agent_id": agent_id,
            "method_id": method_id,
            "description": description,
            "hypothesis": hypothesis,
            "claimed_date": today_str,
        }
        claims_path = self._claims_path(agent_id)
        claims_path.parent.mkdir(parents=True, exist_ok=True)
        with claims_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(claim, ensure_ascii=False) + "\n")

    def mark_experimental_buy(
        self,
        agent_id: str,
        symbol: str,
        buy_price: float,
        shares: int,
        buy_date: str,
    ) -> None:
        """
        在 active_positions.json 里记录一笔实验性买入。
        若 symbol 已存在则更新（处理加仓）。
        """
        positions = self._load_positions(agent_id)
        # 查找是否已有该 symbol 仓位
        existing = next((p for p in positions if p.get("symbol") == symbol), None)
        if existing is not None:
            # 加仓：加权平均买入价
            old_shares = int(existing.get("shares") or 0)
            old_price = float(existing.get("buy_price") or 0)
            new_total_shares = old_shares + shares
            if new_total_shares > 0:
                new_avg_price = (old_shares * old_price + shares * buy_price) / new_total_shares
            else:
                new_avg_price = buy_price
            existing["shares"] = new_total_shares
            existing["buy_price"] = round(new_avg_price, 4)
            existing["buy_date"] = buy_date  # 更新为最新买入日期
        else:
            positions.append({
                "symbol": symbol,
                "buy_price": buy_price,
                "shares": shares,
                "buy_date": buy_date,
            })
        self._save_positions(agent_id, positions)

    def mark_experimental_sell(
        self,
        agent_id: str,
        symbol: str,
        sell_price: float,
        shares: int,
    ) -> dict[str, Any]:
        """
        记录实验性卖出：
        1. 从 active_positions.json 里找到该 symbol
        2. 计算 realized_pnl = (sell_price - buy_price) * min(shares, held_shares)
        3. 更新 ledger.realized_pnl += realized_pnl
        4. 从 active_positions.json 移除（全卖）或减少份额（部分卖）
        5. 检查毕业：如果 get_total_exploration_pnl >= 20_000 → 触发毕业
        6. 返回 {"realized_pnl": float, "graduated": bool, "graduation_bonus": float}
        """
        positions = self._load_positions(agent_id)
        existing = next((p for p in positions if p.get("symbol") == symbol), None)
        if existing is None:
            return {"realized_pnl": 0.0, "graduated": False, "graduation_bonus": 0.0}

        held_shares = int(existing.get("shares") or 0)
        buy_price = float(existing.get("buy_price") or 0)
        sell_shares = min(shares, held_shares)
        realized_pnl = (sell_price - buy_price) * sell_shares

        # 更新持仓
        remaining = held_shares - sell_shares
        if remaining <= 0:
            positions = [p for p in positions if p.get("symbol") != symbol]
        else:
            existing["shares"] = remaining
        self._save_positions(agent_id, positions)

        # 更新账本
        ledger = self.get_exploration_ledger(agent_id)
        ledger["realized_pnl"] = float(ledger.get("realized_pnl") or 0) + realized_pnl
        self._save_ledger(agent_id, ledger)

        # 检查毕业（卖后使用空 current_prices 计算，只看 realized）
        total_pnl = self.get_total_exploration_pnl(agent_id, {})
        graduated = False
        graduation_bonus = 0.0
        if total_pnl >= EXPLORATION_GRADUATION_THRESHOLD:
            grad = self.check_exploration_graduation(agent_id, {})
            if grad:
                graduated = True
                graduation_bonus = float(grad.get("graduation_bonus") or 0)

        return {
            "realized_pnl": realized_pnl,
            "graduated": graduated,
            "graduation_bonus": graduation_bonus,
        }

    def get_total_exploration_pnl(
        self,
        agent_id: str,
        current_prices: dict[str, float],
    ) -> float:
        """
        返回总探索收益 = realized_pnl + 当前持仓未实现收益。
        current_prices: {symbol: current_price}，可以为空（此时只算 realized）。
        """
        ledger = self.get_exploration_ledger(agent_id)
        realized = float(ledger.get("realized_pnl") or 0)
        if not current_prices:
            return realized

        # 计算未实现收益
        positions = self._load_positions(agent_id)
        unrealized = 0.0
        for pos in positions:
            symbol = str(pos.get("symbol") or "")
            if symbol in current_prices:
                buy_price = float(pos.get("buy_price") or 0)
                pos_shares = int(pos.get("shares") or 0)
                unrealized += (current_prices[symbol] - buy_price) * pos_shares
        return realized + unrealized

    def check_exploration_graduation(
        self,
        agent_id: str,
        current_prices: dict[str, float],
    ) -> dict[str, Any] | None:
        """
        检查是否达到毕业门槛（>= 20_000 总收益）。
        若是：
          1. 主池资金 += 20_000（更新 registry）
          2. ledger.realized_pnl = 0（清零）
          3. active_positions.json 不动（仓位继续持有）
          4. ledger.total_graduations += 1
          5. ledger.last_graduation_date = today
        返回毕业信息 dict 或 None。
        """
        total_pnl = self.get_total_exploration_pnl(agent_id, current_prices)
        if total_pnl < EXPLORATION_GRADUATION_THRESHOLD:
            return None

        today_str = date.today().isoformat()

        # 读取 registry，更新主池资金
        registry = self._load_registry()
        profile = registry.get(agent_id)
        capital_before = float(
            profile.get("current_capital") if profile else 0
        ) if profile else 0.0
        capital_after = capital_before + EXPLORATION_GRADUATION_THRESHOLD

        if profile is not None:
            profile["current_capital"] = capital_after
            self._save_registry(registry)

        # 更新账本
        ledger = self.get_exploration_ledger(agent_id)
        ledger["realized_pnl"] = 0.0  # 清零，从新基准出发
        ledger["total_graduations"] = int(ledger.get("total_graduations") or 0) + 1
        ledger["last_graduation_date"] = today_str
        self._save_ledger(agent_id, ledger)

        display_name = (profile.get("display_name") if profile else None) or agent_id
        method_id = str(ledger.get("last_claim_method_id") or "")

        return {
            "agent_id": agent_id,
            "display_name": display_name,
            "method_id": method_id,
            "total_pnl_at_graduation": round(total_pnl, 2),
            "graduation_bonus": EXPLORATION_GRADUATION_THRESHOLD,
            "capital_before": capital_before,
            "capital_after": capital_after,
            "graduation_date": today_str,
        }

    def reset_exploration_if_negative(self, agent_id: str) -> bool:
        """
        结算时调用：若 realized_pnl < 0 且无未实现盈利，则重置 realized_pnl = 0。
        返回 True 表示发生了重置，False 表示无需重置。
        注意：active_positions 不清仓，只是归零记账。
        """
        ledger = self.get_exploration_ledger(agent_id)
        realized = float(ledger.get("realized_pnl") or 0)
        if realized >= 0:
            return False

        # 检查未实现盈利（不传 current_prices，只看 realized）
        # 保守判断：只要 realized < 0 就归零（仓位继续持有，未实现部分另算）
        today_str = date.today().isoformat()
        ledger["realized_pnl"] = 0.0
        ledger["last_reset_date"] = today_str
        self._save_ledger(agent_id, ledger)
        return True

    def get_experimental_symbols(self, agent_id: str) -> set[str]:
        """返回当前活跃实验仓位的股票代码集合。"""
        positions = self._load_positions(agent_id)
        return {str(p.get("symbol") or "") for p in positions if p.get("symbol")}


# ------------------------------------------------------------------ #
# 工具函数                                                              #
# ------------------------------------------------------------------ #

def _atomic_write_json(path: Path, data: Any) -> None:
    """原子写入 JSON 文件（临时文件 + rename，避免写入中断导致文件损坏）。"""
    content = json.dumps(data, ensure_ascii=False, indent=2)
    dir_ = path.parent
    fd, tmp_path = tempfile.mkstemp(dir=dir_, suffix=".tmp", prefix=path.stem + "_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


__all__ = [
    "AgentLeague",
    "DEFAULT_INITIAL_CAPITAL",
    "DEFAULT_CAPITAL_FLOOR",
    "DEFAULT_CAPITAL_CEILING",
    "EXPLORATION_BASE",
    "EXPLORATION_GRADUATION_THRESHOLD",
]
