import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from wyckoff_quant.interfaces.ai_master_strategy_auto import (
    checkpoint_for_time,
    execution_phase_for_time,
    run_master_strategy_auto,
)


class MasterStrategyAutoTest(unittest.TestCase):
    def _runner(self, *, now: str, execution_runner=None, liquidity_raises: bool = False):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        runtime_root = Path(tempdir.name) / "runtime"
        calls: list[tuple[str, dict]] = []

        def collect_market_regime(**kwargs):
            calls.append(("market_regime", kwargs))
            return {"interface_version": "market-regime/v1", "trade_date": kwargs["trade_date"]}

        def collect_market_liquidity(**kwargs):
            calls.append(("market_liquidity", kwargs))
            if liquidity_raises:
                raise RuntimeError("eastmoney unavailable")
            return {"interface_version": "market-liquidity/v1", "trade_date": kwargs["trade_date"]}

        def load_market_regime(**kwargs):
            calls.append(("load_market_regime", kwargs))
            return {"interface_version": "market-regime/v1", "trade_date": kwargs.get("trade_date")}

        def load_market_liquidity(**kwargs):
            calls.append(("load_market_liquidity", kwargs))
            return {"interface_version": "market-liquidity/v1", "trade_date": kwargs.get("trade_date")}

        def load_mainline_router(**kwargs):
            calls.append(("load_mainline_router", kwargs))
            return {"interface_version": "mainline-router/v1", "trade_date": kwargs.get("trade_date")}

        def collect_mainline_router(**kwargs):
            calls.append(("mainline_router", kwargs))
            return {"interface_version": "mainline-router/v1", "trade_date": kwargs["trade_date"]}

        def collect_intraday_confirmation(**kwargs):
            calls.append(("intraday_confirmation", kwargs))
            return {
                "interface_version": "intraday-confirmation/v1",
                "trade_date": kwargs["trade_date"],
                "checkpoint": kwargs["checkpoint"],
                "decision": "confirm_attack",
                "snapshots": {kwargs["checkpoint"]: {}},
            }

        def load_intraday_confirmation(**kwargs):
            calls.append(("load_intraday_confirmation", kwargs))
            return {
                "interface_version": "intraday-confirmation/v1",
                "trade_date": kwargs["trade_date"],
                "checkpoint": "10:00",
                "decision": "confirm_attack",
            }

        def collect_symbol_roles(**kwargs):
            calls.append(("symbol_role_classifier", kwargs))
            return {
                "interface_version": "symbol-role-classifier/v1",
                "trade_date": kwargs["trade_date"],
                "symbol_roles": [{"symbol": "600519.SH", "assigned_role": "leader"}],
            }

        def collect_structure_entries(**kwargs):
            calls.append(("structure_entry", kwargs))
            return {
                "interface_version": "structure-entry/v1",
                "trade_date": kwargs["trade_date"],
                "entries": [{"symbol": "600519.SH", "execution_mode": "breakout_buy"}],
            }

        def collect_execution_bridge(**kwargs):
            calls.append(("execution_bridge", kwargs))
            return {
                "interface_version": "execution-bridge/v0",
                "trade_date": kwargs["trade_date"],
                "entries": [{"symbol": "600519.SH", "buy_action": "buy_now"}],
            }

        def configure_strategy(**kwargs):
            calls.append(("configure_strategy", kwargs))
            return {"status": "ok"}

        def default_execution_runner(**kwargs):
            calls.append(("execute_paper", kwargs))
            return {"bridge": {"bridge_actions": [{"op": "buy", "status": "ok"}]}}

        result = run_master_strategy_auto(
            runtime_root=runtime_root,
            trade_date="2026-04-24",
            now=datetime.fromisoformat(now),
            collect_market_regime_fn=collect_market_regime,
            load_market_regime_fn=load_market_regime,
            collect_market_liquidity_fn=collect_market_liquidity,
            load_market_liquidity_fn=load_market_liquidity,
            collect_mainline_router_fn=collect_mainline_router,
            load_mainline_router_fn=load_mainline_router,
            collect_intraday_confirmation_fn=collect_intraday_confirmation,
            load_intraday_confirmation_fn=load_intraday_confirmation,
            collect_symbol_roles_fn=collect_symbol_roles,
            collect_structure_entries_fn=collect_structure_entries,
            collect_execution_bridge_fn=collect_execution_bridge,
            strategy_configurator=configure_strategy,
            execution_runner=execution_runner or default_execution_runner,
            use_codex_referees=True,
            persist=True,
        )
        return result, calls, runtime_root

    def test_time_mapping(self) -> None:
        self.assertEqual(checkpoint_for_time(datetime.fromisoformat("2026-04-24T09:35:00+08:00").time()), "09:35")
        self.assertEqual(checkpoint_for_time(datetime.fromisoformat("2026-04-24T10:00:00+08:00").time()), "10:00")
        self.assertIsNone(checkpoint_for_time(datetime.fromisoformat("2026-04-24T10:45:00+08:00").time()))
        self.assertEqual(
            execution_phase_for_time(datetime.fromisoformat("2026-04-24T10:00:00+08:00").time()),
            "review",
        )
        self.assertIsNone(execution_phase_for_time(datetime.fromisoformat("2026-04-24T10:45:00+08:00").time()))

    def test_runs_all_layers_and_executes_during_review_window(self) -> None:
        result, calls, runtime_root = self._runner(now="2026-04-24T10:00:00+08:00")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["checkpoint"], "10:00")
        self.assertEqual(result["execution_phase"], "review")
        self.assertIsNotNone(result["paper_execution"])
        call_names = [name for name, _ in calls]
        self.assertEqual(
            call_names,
            [
                "market_regime",
                "market_liquidity",
                "mainline_router",
                "intraday_confirmation",
                "symbol_role_classifier",
                "structure_entry",
                "execution_bridge",
                "configure_strategy",
                "execute_paper",
            ],
        )
        role_kwargs = dict(calls[4][1])
        structure_kwargs = dict(calls[5][1])
        self.assertTrue(role_kwargs["use_codex_mini_referee"])
        self.assertTrue(structure_kwargs["use_codex_54_referee"])
        configure_kwargs = dict(calls[7][1])
        self.assertEqual(configure_kwargs["agent_id"], "nirvana")
        self.assertEqual(configure_kwargs["display_name"], "涅槃主策")
        self.assertEqual(configure_kwargs["mechanism"], "nirvana_master_strategy_auto_v1")
        self.assertTrue((runtime_root / "master_strategy_auto" / "2026-04-24.json").exists())
        cached = json.loads((runtime_root / "master_strategy_auto" / "latest.json").read_text())
        self.assertEqual(cached["execution_phase"], "review")
        self.assertEqual(cached["agent_id"], "nirvana")

    def test_refreshes_layers_but_skips_paper_outside_execution_window(self) -> None:
        result, calls, _runtime_root = self._runner(now="2026-04-24T10:45:00+08:00")

        self.assertEqual(result["status"], "ok")
        self.assertIsNone(result["checkpoint"])
        self.assertIsNone(result["execution_phase"])
        self.assertEqual(result["execution_skip_reason"], "outside_execution_phase_window")
        self.assertNotIn("execute_paper", [name for name, _ in calls])
        self.assertIn("load_intraday_confirmation", [name for name, _ in calls])

    def test_foundation_layer_failure_uses_cached_context_and_continues(self) -> None:
        result, calls, _runtime_root = self._runner(
            now="2026-04-24T10:00:00+08:00",
            liquidity_raises=True,
        )

        self.assertEqual(result["status"], "degraded")
        liquidity_layer = [
            layer for layer in result["layers"]
            if layer["name"] == "market_liquidity"
        ][0]
        self.assertEqual(liquidity_layer["status"], "fallback")
        self.assertEqual(liquidity_layer["fallback_source"], "same_trade_date_cache")
        self.assertIn("load_market_liquidity", [name for name, _ in calls])
        self.assertIn("execute_paper", [name for name, _ in calls])

    def test_realtime_failure_uses_runtime_snapshot_but_blocks_paper(self) -> None:
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        runtime_root = Path(tempdir.name) / "runtime"
        sectors_root = runtime_root / "market_cache" / "sectors"
        sectors_root.mkdir(parents=True)
        (sectors_root / "concept.json").write_text(
            json.dumps(
                {
                    "sector_type": "concept",
                    "bars": [
                        {
                            "code": "BK1001",
                            "name": "测试主线",
                            "sector_type": "concept",
                            "change_pct": 4.2,
                            "main_net_inflow": 120000000.0,
                            "rise_count": 20,
                            "fall_count": 3,
                            "limit_up_count": 2,
                            "member_count": 30,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        agent_root = runtime_root / "selection_agents" / "agents" / "nirvana"
        agent_root.mkdir(parents=True)
        (agent_root / "latest_review.json").write_text(
            json.dumps(
                {
                    "candidates": [
                        {"symbol": "600519.SH", "entry_plan": "buy_now"},
                        {"symbol": "000001.SZ", "entry_plan": "keep_waiting"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        calls: list[str] = []

        def collect_market_regime(**kwargs):
            calls.append("market_regime")
            return {"interface_version": "market-regime/v1", "trade_date": kwargs["trade_date"]}

        def collect_fails(**_kwargs):
            raise RuntimeError("eastmoney unavailable")

        def load_none(**_kwargs):
            return None

        def collect_intraday_confirmation(**kwargs):
            calls.append("intraday_confirmation")
            return {
                "interface_version": "intraday-confirmation/v1",
                "trade_date": kwargs["trade_date"],
                "checkpoint": kwargs["checkpoint"],
                "decision": "confirm_attack",
            }

        def collect_symbol_roles(**kwargs):
            calls.append("symbol_role_classifier")
            return {
                "interface_version": "symbol-role-classifier/v1",
                "trade_date": kwargs["trade_date"],
                "symbol_roles": [{"symbol": "600519.SH", "assigned_role": "leader"}],
            }

        def collect_structure_entries(**kwargs):
            calls.append("structure_entry")
            return {
                "interface_version": "structure-entry/v1",
                "trade_date": kwargs["trade_date"],
                "entries": [{"symbol": "600519.SH", "execution_mode": "breakout_buy"}],
            }

        def collect_execution_bridge(**kwargs):
            calls.append("execution_bridge")
            return {
                "interface_version": "execution-bridge/v0",
                "trade_date": kwargs["trade_date"],
                "entries": [{"symbol": "600519.SH", "buy_action": "buy_now"}],
            }

        def execute_paper(**_kwargs):
            calls.append("execute_paper")
            return {"bridge": {"bridge_actions": [{"op": "buy", "status": "ok"}]}}

        result = run_master_strategy_auto(
            runtime_root=runtime_root,
            trade_date="2026-04-24",
            now=datetime.fromisoformat("2026-04-24T10:00:00+08:00"),
            collect_market_regime_fn=collect_market_regime,
            collect_market_liquidity_fn=collect_fails,
            load_market_liquidity_fn=load_none,
            collect_mainline_router_fn=collect_fails,
            load_mainline_router_fn=load_none,
            collect_intraday_confirmation_fn=collect_intraday_confirmation,
            collect_symbol_roles_fn=collect_symbol_roles,
            collect_structure_entries_fn=collect_structure_entries,
            collect_execution_bridge_fn=collect_execution_bridge,
            execution_runner=execute_paper,
            use_codex_referees=False,
            persist=True,
        )

        self.assertEqual(result["status"], "degraded")
        fallback_sources = {
            layer["name"]: layer.get("fallback_source")
            for layer in result["layers"]
            if layer.get("status") == "fallback"
        }
        self.assertEqual(fallback_sources["market_liquidity"], "runtime_local_snapshot")
        self.assertEqual(fallback_sources["mainline_router"], "runtime_local_snapshot")
        self.assertEqual(result["execution_skip_reason"], "fallback_context_not_current_for_paper_execution")
        self.assertIn("execution_bridge", calls)
        self.assertNotIn("execute_paper", calls)

    def test_outside_market_hours_skips_without_collecting_layers(self) -> None:
        result, calls, _runtime_root = self._runner(now="2026-04-24T20:00:00+08:00")

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "outside_market_hours")
        self.assertEqual(calls, [])

    def test_weekend_skips_without_collecting_layers(self) -> None:
        result, calls, _runtime_root = self._runner(now="2026-04-25T10:00:00+08:00")

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "non_trade_day")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
