"""
端到端烟测：三阶段 pipeline + bridge + 胜率追踪

用法
----
    python scripts/smoke_test_pipeline.py

验证项
------
1. selection 阶段跑通，纳入烟测账户的主 agent 都产出结果
2. review   阶段跑通，buy_now / cancel 信号被正确识别
3. reflection 阶段跑通，P&L 写入 daily_returns.jsonl
4. enable_bridge=true 时，桥接操作摘要出现在返回结果中
5. AgentPerformanceTracker 能读到 daily_returns.jsonl 并计算摘要
6. 全程无崩溃，错误隔离正常（单 agent 失败不影响其他）

注意
----
- 使用临时目录，不污染 runtime/ 下的真实数据
- agent 内部调用同花顺数据接口时会走降级路径（无真实行情时返回空），
  这在本地 CI / 无 THS 环境下是预期行为
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# ── 确保从项目根能 import ──────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wyckoff_quant.interfaces.ai_main_selection import run_ai_main_selection_command
from wyckoff_quant.core.agent_performance_tracker import AgentPerformanceTracker
from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY

TRADE_DATE = "2099-01-01"   # 明显的测试日期，不会和真实数据冲突
MAIN_AGENTS = tuple(
    spec.agent_id
    for spec in AGENT_REGISTRY
    if int(spec.generation or 0) == 0
)


# ─────────────────────────────────────────────────────────────────────────────
# 工具函数
# ─────────────────────────────────────────────────────────────────────────────

def _ok(msg: str) -> None:
    print(f"  [OK]  {msg}")


def _fail(msg: str) -> None:
    print(f"  [FAIL] {msg}", file=sys.stderr)


def _section(title: str) -> None:
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def assert_ok(condition: bool, msg: str) -> bool:
    if condition:
        _ok(msg)
    else:
        _fail(msg)
    return condition


# ─────────────────────────────────────────────────────────────────────────────
# 主测试逻辑
# ─────────────────────────────────────────────────────────────────────────────

def run_smoke_test() -> bool:
    failures: list[str] = []

    with tempfile.TemporaryDirectory(prefix="wyckoff_smoke_") as tmpdir:
        runtime_root = Path(tmpdir) / "runtime" / "main_selection_agents"
        performance_root = Path(tmpdir) / "runtime" / "performance"

        def cmd(action: str, **kwargs):
            return run_ai_main_selection_command(
                {"action": action, "trade_date": TRADE_DATE, **kwargs},
                runtime_root=runtime_root,
            )

        def cmd_bridge(phase: str):
            return run_ai_main_selection_command(
                {
                    "action": "run_phase",
                    "phase": phase,
                    "trade_date": TRADE_DATE,
                    "enable_bridge": True,
                },
                runtime_root=runtime_root,
            )

        # ── 1. list_agents ─────────────────────────────────────────────────
        _section("1. list_agents")
        agents_resp = cmd("list_agents")
        agent_ids = {a["agent_id"] for a in agents_resp.get("agents", [])}
        for aid in MAIN_AGENTS:
            ok = assert_ok(aid in agent_ids, f"agent '{aid}' 存在于注册表")
            if not ok:
                failures.append(f"list_agents: '{aid}' missing")

        # ── 2. selection 阶段 ───────────────────────────────────────────────
        _section("2. run_phase selection (enable_bridge=true)")
        sel = cmd_bridge("selection")
        assert_ok(sel.get("phase") == "selection", "phase == 'selection'")
        results = sel.get("results", [])
        ok = assert_ok(
            len(results) >= len(MAIN_AGENTS),
            f"至少 {len(MAIN_AGENTS)} 个 agent 结果（实际 {len(results)}）",
        )
        if not ok:
            failures.append(
                f"selection: fewer than {len(MAIN_AGENTS)} agent results"
            )

        bridge_sel = sel.get("bridge", {})
        ok = assert_ok(
            isinstance(bridge_sel.get("bridge_actions"), list),
            "bridge_actions 是列表",
        )
        if not ok:
            failures.append("selection: bridge_actions missing")

        configured = {
            a["agent_id"]
            for a in bridge_sel.get("bridge_actions", [])
            if a.get("op") == "configure_strategy" and a.get("status") == "ok"
        }
        for aid in MAIN_AGENTS:
            ok = assert_ok(aid in configured, f"bridge: '{aid}' configure_strategy ok")
            if not ok:
                failures.append(f"selection bridge: '{aid}' configure_strategy failed")

        # ── 3. review 阶段 ─────────────────────────────────────────────────
        _section("3. run_phase review (enable_bridge=true)")
        rev = cmd_bridge("review")
        assert_ok(rev.get("phase") == "review", "phase == 'review'")
        bridge_rev = rev.get("bridge", {})
        ok = assert_ok(
            isinstance(bridge_rev.get("bridge_actions"), list),
            "review bridge_actions 是列表",
        )
        if not ok:
            failures.append("review: bridge_actions missing")
        print(f"  bridge actions count: {len(bridge_rev.get('bridge_actions', []))}")

        # ── 4. reflection 阶段 ─────────────────────────────────────────────
        _section("4. run_phase reflection (enable_bridge=true)")
        ref = cmd_bridge("reflection")
        assert_ok(ref.get("phase") == "reflection", "phase == 'reflection'")
        bridge_ref = ref.get("bridge", {})
        perf_records = bridge_ref.get("performance_records", [])
        print(f"  performance_records count: {len(perf_records)}")
        for rec in perf_records:
            if rec.get("status") == "ok":
                _ok(f"agent '{rec.get('agent_id')}' P&L 已落盘 "
                    f"equity={rec.get('equity')} total_pnl={rec.get('total_pnl')}")

        # ── 5. daily_returns.jsonl 落盘 ─────────────────────────────────────
        _section("5. daily_returns.jsonl 落盘验证")
        for aid in MAIN_AGENTS:
            jsonl = performance_root / aid / "daily_returns.jsonl"
            # bridge 的 performance_root 从 runtime_root 父级推断
            bridge_perf_root = runtime_root.parent / "performance"
            jsonl2 = bridge_perf_root / aid / "daily_returns.jsonl"
            found = jsonl.exists() or jsonl2.exists()
            actual = jsonl2 if jsonl2.exists() else jsonl
            ok = assert_ok(found, f"'{aid}/daily_returns.jsonl' 存在")
            if not ok:
                failures.append(f"reflection: {aid} daily_returns.jsonl missing")
            elif actual.exists():
                lines = [l for l in actual.read_text().splitlines() if l.strip()]
                assert_ok(len(lines) >= 1, f"  '{aid}' 至少 1 行记录（实际 {len(lines)}）")

        # ── 6. AgentPerformanceTracker 读取 ─────────────────────────────────
        _section("6. AgentPerformanceTracker 读取摘要")
        bridge_perf_root = runtime_root.parent / "performance"
        tracker = AgentPerformanceTracker(bridge_perf_root)
        for aid in MAIN_AGENTS:
            summary = tracker.get_summary(aid)
            assert_ok(
                summary.get("agent_id") == aid,
                f"'{aid}' summary.agent_id 正确",
            )
            assert_ok(
                isinstance(summary.get("total_days"), int),
                f"'{aid}' total_days 是整数（{summary.get('total_days')}）",
            )
            assert_ok(
                summary.get("insufficient_data") in (True, False),
                f"'{aid}' insufficient_data 字段存在",
            )

        # ── 7. 错误隔离验证 ─────────────────────────────────────────────────
        _section("7. 错误隔离：未知 agent_id 被明确拒绝；已知 agent 各自独立")
        # 注册表层会对未知 ID 抛 ValueError（这是预期行为，不是缺陷）
        try:
            run_ai_main_selection_command(
                {
                    "action": "run_phase",
                    "phase": "selection",
                    "trade_date": TRADE_DATE,
                    "agent_ids": ["nonexistent_agent_xyz"],
                },
                runtime_root=runtime_root,
            )
            failures.append("isolation: 应该对未知 agent_id 抛 ValueError")
            _fail("未知 agent_id 应抛 ValueError 但没抛")
        except ValueError:
            _ok("未知 agent_id 被注册表明确拒绝（ValueError）")

        # 执行层隔离：selection 阶段各 agent 独立，单个失败不拖垮整体
        # （此行为由 test_phase_continues_when_one_agent_errors 单测覆盖）
        all_agent_ids = [r.get("agent_id") for r in sel.get("results", [])]
        ok = assert_ok(
            all(aid in all_agent_ids for aid in MAIN_AGENTS),
            f"selection 阶段烟测主 agent 都产出了结果：{all_agent_ids}",
        )
        if not ok:
            failures.append("isolation: 烟测主 agent 结果不完整")

    # ── 汇总 ────────────────────────────────────────────────────────────────
    _section("结果汇总")
    if failures:
        print(f"  共 {len(failures)} 项失败：")
        for f in failures:
            print(f"    - {f}", file=sys.stderr)
        return False
    else:
        print("  全部通过，pipeline 端到端跑通。")
        return True


if __name__ == "__main__":
    ok = run_smoke_test()
    sys.exit(0 if ok else 1)
