"""
联赛状态 CLI — 打印当前 Agent 联赛排名。

用法::

    python scripts/league_status.py
    python scripts/league_status.py --runtime-root runtime/agents

输出示例::

    联赛排名（截至 2026-05-01）
    ─────────────────────────────────────────────────────
    排名  Agent ID       状态      资金配额     胜率(30d)  月收益(估)
      1   wyckoff        active   ¥108,000     0.65       +8.5%
      2   wkfnew         rookie   ¥100,000     -          保护期
      3   chan            active   ¥100,000     0.45       -2.1%
    ─────────────────────────────────────────────────────
    上次结算: 2026-04-30   下次结算约: 2026-05-30
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

# 确保项目根目录在 sys.path 里（直接运行脚本时）
_script_dir = Path(__file__).resolve().parent
_project_root = _script_dir.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.agent_league import AgentLeague


def _status_label(status: str) -> str:
    labels = {
        "rookie": "rookie",
        "active": "active",
        "elite": "elite",
        "retiring": "retiring",
    }
    return labels.get(status, status)


def main() -> None:
    parser = argparse.ArgumentParser(description="查看 Agent 联赛当前排名")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help=f"runtime 目录（默认: {DEFAULT_RUNTIME_ROOT}）",
    )
    args = parser.parse_args()

    runtime_root = Path(args.runtime_root)
    league = AgentLeague(runtime_root)
    profiles = league.get_all_profiles()
    today = date.today()

    # 尝试读取各 agent 的 30d 性能数据
    performance_root = runtime_root.parent / "performance"
    try:
        from wyckoff_quant.core.agent_performance_tracker import AgentPerformanceTracker
        tracker = AgentPerformanceTracker(performance_root)
    except Exception:
        tracker = None

    print(f"\n联赛排名（截至 {today.isoformat()}）")
    sep = "─" * 65
    print(sep)
    print(f"{'排名':>4}  {'Agent ID':<14} {'状态':<10} {'资金配额':>10}   {'胜率(30d)':>9}  {'月收益(估)':>10}")

    # 找出上次结算日期和下次结算日期
    last_settlement_dates = [
        p.get("last_settlement_date")
        for p in profiles
        if p.get("last_settlement_date")
    ]
    last_settlement = max(last_settlement_dates) if last_settlement_dates else None
    if last_settlement:
        next_settlement = (date.fromisoformat(last_settlement) + timedelta(days=30)).isoformat()
    else:
        next_settlement = "首次结算待定"

    if not profiles:
        print("  （暂无注册 agent）")
    else:
        for rank, profile in enumerate(profiles, start=1):
            agent_id = profile.get("agent_id") or ""
            status = _status_label(profile.get("status") or "")
            capital = float(profile.get("current_capital") or 0)
            capital_str = f"¥{capital:,.0f}"

            # 读取性能数据
            win_rate_str = "-"
            monthly_str = "-"
            protection_ends = profile.get("protection_ends")

            if status == "rookie" and protection_ends:
                try:
                    end_date = date.fromisoformat(protection_ends)
                    if end_date >= today:
                        monthly_str = "保护期"
                except Exception:
                    pass

            if tracker is not None:
                try:
                    summary = tracker.get_summary(agent_id)
                    if not summary.get("insufficient_data", True):
                        wr = summary.get("win_rate_30d")
                        if wr is not None:
                            win_rate_str = f"{wr:.2f}"
                        avg_daily = summary.get("avg_daily_return_pct_30d")
                        if avg_daily is not None and monthly_str == "-":
                            monthly_pct = avg_daily * 21
                            monthly_str = f"{monthly_pct:+.1f}%"
                except Exception:
                    pass

            print(
                f"{rank:>4}   {agent_id:<14} {status:<10} {capital_str:>10}   "
                f"{win_rate_str:>9}  {monthly_str:>10}"
            )

    print(sep)
    last_str = last_settlement or "（从未结算）"
    print(f"上次结算: {last_str}   下次结算约: {next_settlement}")
    print()


if __name__ == "__main__":
    main()
