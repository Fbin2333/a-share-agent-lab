"""
手动预注册 Agent 到联赛系统，或查看当前注册列表。

用法::

    # 注册新 agent（默认初始资金 100_000）
    python scripts/register_agent.py --agent-id alpha --display-name "主策四号·阿尔法"

    # 注册并指定初始资金
    python scripts/register_agent.py --agent-id alpha --display-name "主策四号" --capital 80000

    # 列出当前所有注册 agent
    python scripts/register_agent.py --list

输出示例（--list）::

    联赛排名（截至 2026-05-01）
    ─────────────────────────────────────────────────────────────────
    排名  Agent ID       状态      资金配额     胜率(30d)  月收益(估)
      1   wyckoff        active   ¥108,000         -          -
      2   alpha          rookie   ¥80,000          -      保护期
    ─────────────────────────────────────────────────────────────────
    上次结算: （从未结算）   下次结算约: 首次结算待定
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

from wyckoff_quant.core.agent_league import AgentLeague

# runtime_root 自动推断为脚本所在目录的 ../runtime
_DEFAULT_RUNTIME_ROOT = _script_dir.parent / "runtime" / "selection_agents"


def _status_label(status: str) -> str:
    labels = {
        "rookie": "rookie",
        "active": "active",
        "elite": "elite",
        "retiring": "retiring",
    }
    return labels.get(status, status)


def _print_list(league: AgentLeague, performance_root: Path) -> None:
    """以表格格式打印当前所有注册 agent，风格与 league_status.py 一致。"""
    profiles = league.get_all_profiles()
    today = date.today()

    # 尝试读取各 agent 的 30d 性能数据
    tracker = None
    try:
        from wyckoff_quant.core.agent_performance_tracker import AgentPerformanceTracker
        tracker = AgentPerformanceTracker(performance_root)
    except Exception:
        pass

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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="手动预注册 Agent 到联赛系统，或查看当前注册列表"
    )
    parser.add_argument(
        "--agent-id",
        dest="agent_id",
        default=None,
        help="Agent ID（注册时必填）",
    )
    parser.add_argument(
        "--display-name",
        dest="display_name",
        default=None,
        help="Agent 显示名称（注册时可选，默认与 agent-id 相同）",
    )
    parser.add_argument(
        "--capital",
        dest="capital",
        type=float,
        default=None,
        help="注册后覆写 current_capital（元，可选）",
    )
    parser.add_argument(
        "--list",
        dest="list_agents",
        action="store_true",
        default=False,
        help="显示当前所有注册 agent",
    )
    parser.add_argument(
        "--runtime-root",
        dest="runtime_root",
        default=str(_DEFAULT_RUNTIME_ROOT),
        help=f"runtime 目录（默认: {_DEFAULT_RUNTIME_ROOT}）",
    )
    args = parser.parse_args()

    runtime_root = Path(args.runtime_root)
    league = AgentLeague(runtime_root)
    performance_root = runtime_root.parent / "performance"

    if args.list_agents:
        _print_list(league, performance_root)
        return

    # 注册模式
    if not args.agent_id:
        parser.error("注册时必须提供 --agent-id")

    agent_id = str(args.agent_id).strip()
    display_name = str(args.display_name).strip() if args.display_name else agent_id

    # 注册 agent（已存在则不覆盖）
    profile = league.ensure_registered(agent_id, display_name)

    # 如果传入了 --capital，覆写资金
    if args.capital is not None:
        registry = league._load_registry()
        if agent_id in registry:
            registry[agent_id]["current_capital"] = float(args.capital)
            league._save_registry(registry)
            profile["current_capital"] = float(args.capital)
            print(f"已更新 {agent_id} 的资金配额为 ¥{args.capital:,.0f}")

    action = "已注册" if "joined_date" in profile else "已更新"
    capital = float(profile.get("current_capital") or 0)
    status = profile.get("status") or "unknown"
    protection_ends = profile.get("protection_ends") or "（无保护期）"

    print(f"\n{action} Agent: {agent_id}")
    print(f"  显示名称 : {profile.get('display_name') or display_name}")
    print(f"  状态     : {status}")
    print(f"  资金配额 : ¥{capital:,.0f}")
    print(f"  保护期   : {protection_ends}")
    print()

    # 顺便打印当前列表
    _print_list(league, performance_root)


if __name__ == "__main__":
    main()
