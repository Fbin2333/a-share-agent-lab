"""
按 agent 追踪跨日真实模拟盘表现，汇总胜率与收益统计。

数据来源
--------
- 读取 runtime/performance/<agent_id>/daily_returns.jsonl
  （由 AgentTradingBridge._on_reflection 追加写入）
- 将统计结果缓存到 runtime/performance/<agent_id>/summary.json

胜率定义
--------
  当日 equity > 前一日 equity → 计为「胜」

关键指标
--------
  win_rate_30d / win_rate_all       : 滚动30天 / 全时段胜率
  avg_daily_return_pct_30d / _all   : 日均涨幅
  worst_day_pct_30d                 : 最差单日跌幅
  total_days                        : 有效数据天数
  insufficient_data                 : total_days < MIN_DATA_DAYS
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wyckoff_quant.core.time_utils import now_iso as _now_iso

ROLLING_WINDOW = 30   # 滚动统计窗口（天）
MIN_DATA_DAYS = 5     # 低于此天数视为数据不足，不输出胜率


class AgentPerformanceTracker:
    """
    从 daily_returns.jsonl 读取记录，生成并缓存胜率摘要。

    用法::

        tracker = AgentPerformanceTracker("runtime/performance")
        summary = tracker.refresh_summary("wyckoff")
        # summary["win_rate_30d"] 为 None 时表示数据不足
    """

    def __init__(self, performance_root: str | Path) -> None:
        self.performance_root = Path(performance_root)

    # ------------------------------------------------------------------ #
    # 路径工具                                                              #
    # ------------------------------------------------------------------ #

    def records_path(self, agent_id: str) -> Path:
        return self.performance_root / agent_id / "daily_returns.jsonl"

    def summary_path(self, agent_id: str) -> Path:
        return self.performance_root / agent_id / "summary.json"

    # ------------------------------------------------------------------ #
    # 读取原始记录                                                          #
    # ------------------------------------------------------------------ #

    def load_records(self, agent_id: str) -> list[dict[str, Any]]:
        """
        读取并整理日收益记录。
        - 跳过 status != ok 或 equity 缺失的行
        - 按 trade_date 升序，同一日只保留最后一条
        """
        path = self.records_path(agent_id)
        if not path.exists():
            return []

        by_date: dict[str, dict[str, Any]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("status") != "ok":
                continue
            equity = row.get("equity")
            if equity is None:
                continue
            trade_date = str(row.get("trade_date") or "")
            if not trade_date:
                continue
            by_date[trade_date] = row

        return sorted(by_date.values(), key=lambda r: r["trade_date"])

    # ------------------------------------------------------------------ #
    # 计算摘要                                                              #
    # ------------------------------------------------------------------ #

    def compute_summary(self, agent_id: str) -> dict[str, Any]:
        """从原始记录重新计算摘要并保存到 summary.json。"""
        records = self.load_records(agent_id)
        total_days = len(records)

        summary: dict[str, Any] = {
            "agent_id": agent_id,
            "total_days": total_days,
            "insufficient_data": total_days < MIN_DATA_DAYS,
            "win_rate_30d": None,
            "win_rate_all": None,
            "avg_daily_return_pct_30d": None,
            "avg_daily_return_pct_all": None,
            "worst_day_pct_30d": None,
            "last_equity": float(records[-1]["equity"]) if records else None,
            "last_trade_date": records[-1]["trade_date"] if records else None,
            "last_updated": _now_iso(),
        }

        if total_days >= 2:
            daily_returns = self._compute_daily_returns(records)
            if daily_returns:
                summary.update(self._aggregate_stats(daily_returns))

        path = self.summary_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return summary

    def _compute_daily_returns(
        self, records: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        daily: list[dict[str, Any]] = []
        for i in range(1, len(records)):
            prev_eq = float(records[i - 1]["equity"] or 0)
            curr_eq = float(records[i]["equity"] or 0)
            if prev_eq <= 0:
                continue
            pct = (curr_eq - prev_eq) / prev_eq * 100
            daily.append({
                "trade_date": records[i]["trade_date"],
                "daily_return_pct": round(pct, 4),
                "win": pct > 0,
            })
        return daily

    def _aggregate_stats(
        self, daily_returns: list[dict[str, Any]]
    ) -> dict[str, Any]:
        all_pcts = [r["daily_return_pct"] for r in daily_returns]
        all_wins = [r["win"] for r in daily_returns]
        recent = daily_returns[-ROLLING_WINDOW:]
        recent_pcts = [r["daily_return_pct"] for r in recent]
        recent_wins = [r["win"] for r in recent]

        def _rate(wins: list[bool]) -> float | None:
            return round(sum(wins) / len(wins), 4) if wins else None

        def _avg(pcts: list[float]) -> float | None:
            return round(sum(pcts) / len(pcts), 4) if pcts else None

        return {
            "win_rate_30d": _rate(recent_wins),
            "win_rate_all": _rate(all_wins),
            "avg_daily_return_pct_30d": _avg(recent_pcts),
            "avg_daily_return_pct_all": _avg(all_pcts),
            "worst_day_pct_30d": round(min(recent_pcts), 4) if recent_pcts else None,
        }

    # ------------------------------------------------------------------ #
    # 读摘要（缓存优先）                                                    #
    # ------------------------------------------------------------------ #

    def get_summary(self, agent_id: str) -> dict[str, Any]:
        """返回 summary.json 缓存；不存在时先计算一次。"""
        path = self.summary_path(agent_id)
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return self.compute_summary(agent_id)

    def refresh_summary(self, agent_id: str) -> dict[str, Any]:
        """强制从原始记录重新计算，覆盖缓存。"""
        return self.compute_summary(agent_id)


__all__ = ["AgentPerformanceTracker", "MIN_DATA_DAYS", "ROLLING_WINDOW"]
