from __future__ import annotations

import unittest

from wyckoff_quant.agents.main_selection_dashboard import DASHBOARD_SNAPSHOT_INTERFACE_VERSION
from wyckoff_quant.agents.main_selection_dashboard_html import (
    DASHBOARD_HTML_INTERFACE_VERSION,
    build_main_selection_agent_detail_pages,
    render_main_selection_agent_detail_html,
    render_main_selection_dashboard_html,
)
from wyckoff_quant.agents.main_selection_read_model import (
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
)


class MainSelectionDashboardHtmlTest(unittest.TestCase):
    def _snapshot(self) -> dict[str, object]:
        return {
            "interface_version": DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:20:00+08:00",
            "private_thesis": "hidden",
            "state_path": "/tmp/wyckoff-private/private/state.json",
            "health": {
                "latest_activity_at": "2026-04-30T10:19:00+08:00",
                "activity_count": 5,
                "proposal_count": 1,
                "scheduler_summary_count": 1,
                "position_count": 1,
                "total_pnl": -125.5,
                "total_return_pct": -0.13,
            },
            "activity_timeline": [
                {
                    "stream": "events",
                    "type": "strategy_actor_observation_recorded",
                    "activity_kind": "phase_observation",
                    "generated_at": "2026-04-30T10:00:00+08:00",
                    "agent_id": "agent_a",
                    "phase": "review",
                    "status": "ok",
                    "symbol": "600000.SH",
                    "summary": "<script>alert(1)</script>",
                    "raw_snapshot": {"hidden": True},
                },
                {
                    "stream": "events",
                    "type": CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
                    "activity_kind": "continuous_execution_proposal",
                    "generated_at": "2026-04-30T10:01:00+08:00",
                    "agent_id": "agent_a",
                    "phase": "continuous_execution",
                    "status": "ok",
                    "symbol": "600000.SH",
                    "proposal_candidate_count": 2,
                    "proposal_actionable_candidate_count": 1,
                },
                {
                    "stream": "events",
                    "type": CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
                    "activity_kind": "continuous_execution_scheduler",
                    "generated_at": "2026-04-30T10:02:00+08:00",
                    "scheduler_request_source": "manual_preview",
                    "scheduled_count": 1,
                    "proposal_count": 1,
                    "skipped_count": 0,
                },
                {
                    "stream": "intents",
                    "type": "strategy_actor_intent_observed",
                    "generated_at": "2026-04-30T10:03:00+08:00",
                    "agent_id": "agent_a",
                    "phase": "review",
                    "symbol": "600000.SH",
                    "side": "buy",
                    "entry_plan": "buy_now",
                },
                {
                    "stream": "rejections",
                    "type": "trading_intent_rejected",
                    "generated_at": "2026-04-30T10:04:00+08:00",
                    "agent_id": "agent_a",
                    "phase": "review",
                    "reason_code": "phase_window_skip",
                    "reason": "outside window",
                },
            ],
            "scheduler": {
                "summary_count": 1,
                "scheduled_count": 1,
                "proposal_count": 1,
                "skipped_count": 0,
                "items": [
                    {
                        "generated_at": "2026-04-30T10:02:00+08:00",
                        "scheduler_request_source": "manual_preview",
                        "scheduled_count": 1,
                        "proposal_count": 1,
                        "skipped_count": 1,
                        "agent_ids": ["agent_a"],
                        "symbols": ["600000.SH"],
                        "skip_reason_counts": {"empty_candidates": 1},
                    }
                ],
            },
            "proposals": {
                "record_count": 1,
                "candidate_count": 2,
                "actionable_candidate_count": 1,
                "items": [
                    {
                        "generated_at": "2026-04-30T10:01:00+08:00",
                        "agent_id": "agent_a",
                        "request_source": "manual_preview",
                        "proposal_candidate_count": 2,
                        "proposal_actionable_candidate_count": 1,
                        "candidates": [
                            {
                                "symbol": "600000.SH",
                                "entry_plan": "buy_now",
                                "score": 91.2,
                                "private_thesis": "hidden",
                            }
                        ],
                    }
                ],
            },
            "weekly_discussion": {
                "status": "ok",
                "date": "2026-04-30",
                "participant_count": 2,
                "consensus_count": 2,
                "dispute_count": 1,
                "memory_synced_count": 1,
                "memory_sync_status": "partial",
                "consensus": [
                    "弱势环境先降低开盘冲动",
                    "公共基座只作为参考，不直接改主策",
                ],
                "disputes": ["是否放宽情绪阈值仍有分歧"],
                "graduation_candidates": ["agent_a_shadow"],
            },
            "readiness": {
                "source_version": "main-selection-continuous-execution-readiness/v1",
                "candidate_count": 2,
                "status_counts": {
                    "executable": 1,
                    "queued": 0,
                    "blocked": 1,
                    "skipped": 0,
                },
                "reason_counts": {"ready": 1, "budget_below_minimum": 1},
                "recent_reasons": [
                    {
                        "status": "blocked",
                        "agent_id": "agent_b",
                        "symbol": "000001.SZ",
                        "reason_code": "budget_below_minimum",
                        "reason": "<b>cash low</b>",
                        "private_notes": "hidden",
                        "state_path": "/tmp/wyckoff-private/private/state.json",
                    }
                ],
                "raw_snapshot": {"hidden": True},
            },
            "intent_rejection_counts": {
                "event_count": 3,
                "intent_count": 1,
                "rejection_count": 1,
                "by_agent": {},
            },
            "agents": [
                {
                    "agent_id": "agent_a",
                    "agent_name": "A main strategy",
                    "activity_count": 3,
                    "intent_count": 1,
                    "rejection_count": 1,
                    "positions_count": 1,
                    "last_status": "ok",
                    "last_operation": {
                        "filled_at": "2026-04-30T10:03:00+08:00",
                        "side": "buy",
                        "symbol": "600000.SH",
                        "name": "Pufa Bank",
                        "quantity": 100,
                    },
                    "last_decision": {
                        "source": "tdx_kline_cache",
                        "explanation_kind": "public_kline_context",
                        "data_state": "real_kline",
                        "operation": {
                            "filled_at": "2026-04-30T10:03:00+08:00",
                            "side": "buy",
                            "symbol": "600000.SH",
                            "name": "Pufa Bank",
                            "quantity": 100,
                        },
                        "bars": [
                            {
                                "date": f"2026-04-{day:02d}",
                                "open": 9.0 + index * 0.05,
                                "high": 9.3 + index * 0.05,
                                "low": 8.8 + index * 0.04,
                                "close": 9.1 + index * 0.05,
                                "volume": 100000 + index * 1000,
                            }
                            for index, day in enumerate(range(1, 22))
                        ],
                        "levels": {
                            "latest_close": 10.1,
                            "support": 8.8,
                            "resistance": 10.3,
                            "volume_ratio": 1.72,
                        },
                        "strategy_logic": {
                            "state": "matched_strategy_runtime",
                            "source": "strategy_logic_translator_readonly",
                            "matched_symbol": "600000.SH",
                            "source_refs": [
                                {
                                    "phase": "review",
                                    "trade_date": "2026-04-30",
                                }
                            ],
                            "notes": [
                                "主策判断：量能到位，回踩支撑后继续观察",
                                "理由拆解：量能到位、触及支撑、试探买入",
                            ],
                        },
                        "notes": [
                            "最近一次操作：买入 600000.SH Pufa Bank 100股。",
                            "价格贴近近20日压力位 10.3，买入后重点看是否有效突破。",
                            "量能约为近20日均量 1.72 倍，明显放大。",
                        ],
                    },
                },
                {
                    "agent_id": "agent_a_shadow_test",
                    "agent_name": "A shadow strategy",
                    "activity_count": 1,
                    "intent_count": 0,
                    "rejection_count": 0,
                    "positions_count": 0,
                    "is_shadow": True,
                }
            ],
            "positions": {
                "scope": "main",
                "count": 1,
                "items": [
                    {
                        "strategy_id": "agent_a",
                        "symbol": "600000.SH",
                        "name": "Pufa <Bank>",
                        "quantity": 100,
                        "latest_price": 10.2,
                        "market_value": 1020,
                        "unrealized_pnl": -125.5,
                    }
                ],
            },
            "pnl_totals": {
                "cash": 98980,
                "market_value": 1020,
                "equity": 100000,
                "total_pnl": -125.5,
                "total_return_pct": -0.13,
            },
        }

    def test_renderer_outputs_static_operational_dashboard(self) -> None:
        html_text = render_main_selection_dashboard_html(self._snapshot())

        self.assertIn("<!doctype html>", html_text)
        self.assertIn(DASHBOARD_HTML_INTERFACE_VERSION, html_text)
        self.assertIn("activity-health", html_text)
        self.assertIn("scheduler-proposals", html_text)
        self.assertIn("readiness-summary", html_text)
        self.assertIn('data-section="weekly-discussion"', html_text)
        self.assertIn('data-section="positions-summary"', html_text)
        self.assertIn("Wyckoff Quant 主策控制台", html_text)
        self.assertIn("Read-only / no execution", html_text)
        self.assertIn("主策卡片", html_text)
        self.assertNotIn("latest-operations", html_text)
        self.assertIn('data-section="agent-detail"', html_text)
        self.assertNotIn("账户摘要", html_text)
        self.assertNotIn('id="scheduler"', html_text)
        self.assertNotIn('id="proposals"', html_text)
        self.assertNotIn('id="readiness"', html_text)
        self.assertNotIn('id="rehearsal"', html_text)
        self.assertNotIn('id="positions"', html_text)
        self.assertIn('data-dashboard-version="main-selection-dashboard-html/v1"', html_text)

    def test_renderer_exposes_stable_console_sections_and_rows(self) -> None:
        html_text = render_main_selection_dashboard_html(self._snapshot())

        for section in (
            "agent-cards",
            "agent-detail",
            "agent-chart",
            "logic-translation",
        ):
            self.assertIn(f'data-section="{section}"', html_text)
        for row in (
            "agent-card",
            "agent-latest-operation",
            "kline-bar",
            "logic-note",
            "agent-detail-link",
        ):
            self.assertIn(f'data-row="{row}"', html_text)
        self.assertIn("市场许可", html_text)
        self.assertIn("流动性评分", html_text)
        self.assertIn("持仓</strong><span>600000.SH Pufa &lt;Bank&gt; 100股", html_text)
        self.assertIn("操作</strong><span>买入 600000.SH Pufa Bank 100股", html_text)
        self.assertIn('href="#agent-detail-agent-a"', html_text)
        self.assertIn('href="agents/agent-agent-a.html"', html_text)
        self.assertIn("查看最近操作", html_text)
        self.assertIn("查看完整详情", html_text)
        self.assertIn("每周开会", html_text)
        self.assertIn("弱势环境先降低开盘冲动", html_text)
        self.assertIn("记忆同步", html_text)
        self.assertIn("晋升观察：agent_a_shadow", html_text)
        self.assertIn("最近一次操作：买入 600000.SH Pufa Bank 100股。", html_text)
        self.assertIn("为什么这样操作", html_text)
        self.assertIn("行情证据", html_text)
        self.assertIn("买入原因", html_text)
        self.assertNotIn('data-section="logic-flow"', html_text)
        self.assertNotIn("全部操作", html_text)
        self.assertNotIn("全部持仓", html_text)
        self.assertNotIn('data-row="agent-card" data-agent-id="agent_a_shadow_test"', html_text)

    def test_agent_detail_page_exposes_operations_holdings_and_kline(self) -> None:
        html_text = render_main_selection_agent_detail_html(self._snapshot(), "agent_a")

        for section in (
            "agent-detail",
            "agent-chart",
            "logic-translation",
            "agent-operations",
            "agent-operation-detail",
            "agent-position-summary",
            "agent-positions",
        ):
            self.assertIn(f'data-section="{section}"', html_text)
        for row in (
            "agent-latest-operation",
            "kline-bar",
            "logic-note",
            "agent-operation",
            "agent-operation-focus",
            "agent-position-summary",
            "agent-position",
        ):
            self.assertIn(f'data-row="{row}"', html_text)
        self.assertIn("最近一次操作：买入 600000.SH Pufa Bank 100股。", html_text)
        self.assertIn("主策判断", html_text)
        self.assertIn("主策判断：量能到位，回踩支撑后继续观察", html_text)
        self.assertIn("理由拆解：量能到位、触及支撑、试探买入", html_text)
        self.assertIn("为什么这样操作", html_text)
        self.assertNotIn("主策内部理由摘要", html_text)
        self.assertNotIn("主筛命中", html_text)
        self.assertIn("行情证据", html_text)
        self.assertIn("压力 10.3", html_text)
        self.assertIn("量能 1.72x", html_text)
        self.assertIn("买入原因", html_text)
        self.assertNotIn('data-section="logic-flow"', html_text)
        self.assertIn("全部操作", html_text)
        self.assertIn("全部持仓", html_text)
        self.assertIn("总持仓", html_text)
        self.assertIn("1 只", html_text)
        self.assertIn("总股数", html_text)
        self.assertIn("100股", html_text)
        self.assertIn("总市值", html_text)
        self.assertIn("1,020", html_text)
        self.assertIn("总浮盈", html_text)
        self.assertIn("-125.5", html_text)
        self.assertIn("返回主策列表", html_text)
        self.assertNotIn("暂无公开行情细节", html_text)
        self.assertNotIn("agent_a_shadow_test", html_text)

    def test_builds_static_agent_detail_pages(self) -> None:
        pages = build_main_selection_agent_detail_pages(self._snapshot())

        self.assertIn("agents/agent-agent-a.html", pages)
        self.assertIn("全部操作", pages["agents/agent-agent-a.html"])
        self.assertNotIn("agent_a_shadow_test", "".join(pages.values()))

    def test_strategy_card_switches_home_detail_and_detail_link_goes_to_page(self) -> None:
        snapshot = self._snapshot()
        agents = list(snapshot["agents"])  # type: ignore[index]
        agents.append(
            {
                "agent_id": "agent_b",
                "agent_name": "B main strategy",
                "activity_count": 0,
                "intent_count": 0,
                "rejection_count": 0,
                "positions_count": 0,
                "last_status": "ok",
            }
        )
        snapshot["agents"] = agents

        html_text = render_main_selection_dashboard_html(snapshot)

        self.assertNotIn("strategy-card--selected", html_text)
        self.assertIn('href="#agent-detail-agent-b"', html_text)
        self.assertIn('href="agents/agent-agent-b.html"', html_text)
        self.assertIn(
            '.strategy-layout:has(#agent-detail-agent-b:target) '
            '.strategy-card[href="#agent-detail-agent-b"]',
            html_text,
        )
        self.assertNotIn("; }}", html_text)

    def test_renderer_escapes_dynamic_text_and_ignores_unknown_private_fields(self) -> None:
        html_text = (
            render_main_selection_dashboard_html(self._snapshot())
            + render_main_selection_agent_detail_html(self._snapshot(), "agent_a")
        )

        self.assertNotIn("<script>", html_text)
        self.assertNotIn("</script>", html_text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)
        self.assertNotIn("cash low", html_text)
        self.assertIn("Pufa &lt;Bank&gt;", html_text)
        self.assertNotIn("private_thesis", html_text)
        self.assertNotIn("private_notes", html_text)
        self.assertNotIn("/tmp/wyckoff-private/private", html_text)
        self.assertNotIn("raw_snapshot", html_text)
        self.assertNotIn("http://", html_text)
        self.assertNotIn("https://", html_text)

    def test_renderer_shows_empty_stale_and_error_states(self) -> None:
        snapshot = self._snapshot()
        health = dict(snapshot.get("health", {}))
        health["latest_activity_at"] = "2026-04-29T10:19:00+08:00"
        health["activity_count"] = 1
        snapshot["health"] = health
        snapshot["activity_timeline"] = []
        snapshot["scheduler"] = {
            "status": "error",
            "summary_count": 0,
            "scheduled_count": 0,
            "proposal_count": 0,
            "skipped_count": 0,
            "items": [],
        }
        snapshot["proposals"] = {
            "record_count": 0,
            "candidate_count": 0,
            "actionable_candidate_count": 0,
            "items": [],
        }
        snapshot["readiness"] = {}
        snapshot["positions"] = {"scope": "main", "count": 0, "items": []}

        html_text = render_main_selection_dashboard_html(snapshot)

        self.assertIn('data-section="scheduler-summary" data-state="error"', html_text)
        self.assertIn('data-section="readiness-summary" data-state="empty"', html_text)
        self.assertIn('data-section="positions-summary" data-state="empty"', html_text)
        self.assertNotIn("最新活动时间不在当前交易日", html_text)
        self.assertNotIn('data-row="activity-empty"', html_text)

    def test_activity_rows_have_stable_kind_classes(self) -> None:
        html_text = render_main_selection_agent_detail_html(self._snapshot(), "agent_a")

        for kind in ("observation", "proposal", "intent", "rejection"):
            self.assertIn(f"activity-label activity-label--{kind}", html_text)
        self.assertIn("activity-label--scheduler", html_text)


if __name__ == "__main__":
    unittest.main()
