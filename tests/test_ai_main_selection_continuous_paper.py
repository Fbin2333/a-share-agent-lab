from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider
from wyckoff_quant.interfaces.ai_main_selection import (
    CONTINUOUS_PAPER_ACTIONS,
    CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
    run_ai_main_selection_command,
)
from wyckoff_quant.interfaces.ai_main_selection_continuous_paper import (
    CONTINUOUS_PAPER_ACTION_EXECUTE,
    CONTINUOUS_PAPER_ACTION_MIGRATE,
    CONTINUOUS_PAPER_ACTION_PLAN,
    run_ai_main_selection_continuous_paper_command,
)


FORMAL_AGENT_COUNT = sum(1 for spec in AGENT_REGISTRY if spec.generation == 0)


def _legacy_state() -> dict[str, object]:
    return {
        "store_version": "paper-trading-store/v1",
        "created_at": "2026-04-01T09:00:00+08:00",
        "updated_at": "2026-04-30T15:00:00+08:00",
        "strategies": {
            "wyckoff": {
                "strategy_id": "wyckoff",
                "display_name": "维科夫主策",
                "mechanism": "wyckoff",
                "initial_cash": 100000.0,
                "cash": 100000.0,
                "realized_pnl": 0.0,
                "fees_paid": 0.0,
                "positions": {},
                "orders": [],
                "metadata": {},
                "constraints": {},
                "pricing": {},
                "created_at": "2026-04-01T09:00:00+08:00",
                "updated_at": "2026-04-30T15:00:00+08:00",
            }
        },
    }


class AiMainSelectionContinuousPaperCommandTest(unittest.TestCase):
    def test_main_selection_command_routes_before_runtime_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch(
            "wyckoff_quant.interfaces.ai_main_selection.AgentRuntimeStore",
            side_effect=AssertionError("continuous paper must route before runtime store"),
        ):
            result = run_ai_main_selection_command(
                {
                    "action": CONTINUOUS_PAPER_ACTION_PLAN,
                    "legacy_state": _legacy_state(),
                    "scan_historical_data": False,
                    "now": "2026-05-02T12:00:00+08:00",
                },
                runtime_root=Path(tmp) / "selection_agents",
            )
        self.assertEqual(
            result["command_interface_version"],
            CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
        )
        self.assertEqual(result["actor_count"], FORMAL_AGENT_COUNT)
        self.assertEqual(result["history_status"], "disabled")
        self.assertIn(CONTINUOUS_PAPER_ACTION_PLAN, CONTINUOUS_PAPER_ACTIONS)

    def test_migrate_command_persists_isolated_state_without_path_echo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "runtime" / "selection_agents"
            state_path = Path(tmp) / "runtime" / "continuous_paper_trading" / "state.json"
            result = run_ai_main_selection_continuous_paper_command(
                {
                    "action": CONTINUOUS_PAPER_ACTION_MIGRATE,
                    "legacy_state": _legacy_state(),
                    "scan_historical_data": False,
                    "persist": True,
                    "state_path": str(state_path),
                    "now": "2026-05-02T12:00:00+08:00",
                },
                runtime_root=runtime_root,
            )
            self.assertTrue(state_path.exists())
            stored = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertTrue(result["persisted"])
        self.assertEqual(stored["store_version"], "continuous-paper-trading-store/v1")
        self.assertEqual(len(stored["strategies"]), FORMAL_AGENT_COUNT)
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(str(state_path), serialized)
        self.assertNotIn("/tmp", serialized)

    def test_migrate_command_rejects_legacy_paper_state_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy_state_path = Path(tmp) / "runtime" / "paper_trading" / "state.json"
            with self.assertRaisesRegex(
                ValueError,
                "continuous paper state_path 必须指向隔离连续模拟盘 state",
            ):
                run_ai_main_selection_continuous_paper_command(
                    {
                        "action": CONTINUOUS_PAPER_ACTION_MIGRATE,
                        "legacy_state": _legacy_state(),
                        "state_path": str(legacy_state_path),
                        "persist": True,
                    },
                    runtime_root=Path(tmp) / "runtime" / "selection_agents",
                )

    def test_execute_command_rejects_legacy_paper_state_path_without_injected_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy_state_path = Path(tmp) / "runtime" / "paper_trading" / "state.json"
            with self.assertRaisesRegex(
                ValueError,
                "continuous paper state_path 必须指向隔离连续模拟盘 state",
            ):
                run_ai_main_selection_continuous_paper_command(
                    {
                        "action": CONTINUOUS_PAPER_ACTION_EXECUTE,
                        "state_path": str(legacy_state_path),
                        "order_request": {
                            "account_id": "wyckoff",
                            "agent_id": "wyckoff",
                            "symbol": "600000.SH",
                            "side": "buy",
                            "entry_plan": "buy_now",
                            "budget": 5000,
                            "source_decision_ref": "proposal:1",
                            "decision_revision": "1",
                            "trade_date": "2026-05-04",
                            "time_bucket": "0931",
                        },
                    },
                    runtime_root=Path(tmp) / "runtime" / "selection_agents",
                )

    def test_execute_command_uses_injected_engine_and_strips_store_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "continuous" / "state.json"
            idempotency_path = Path(tmp) / "continuous" / "idempotency.json"
            now = datetime.fromisoformat("2026-05-04T09:31:00+08:00")
            quote_provider = StaticQuoteProvider(
                {
                    "600000.SH": {
                        "price": 10.0,
                        "name": "浦发银行",
                        "as_of": "2026-05-04T09:31:00+08:00",
                    }
                }
            )
            engine = PaperTradingEngine(
                state_path=state_path,
                quote_provider=quote_provider,
                now_provider=lambda: now,
            )
            engine.handle_command(
                {
                    "action": "configure_strategy",
                    "strategy_id": "wyckoff",
                    "slippage_bps": 0,
                    "buy_commission_rate": 0,
                    "sell_commission_rate": 0,
                    "stamp_tax_rate": 0,
                    "min_commission": 0,
                }
            )
            result = run_ai_main_selection_continuous_paper_command(
                {
                    "action": CONTINUOUS_PAPER_ACTION_EXECUTE,
                    "order_request": {
                        "account_id": "wyckoff",
                        "agent_id": "wyckoff",
                        "symbol": "600000.SH",
                        "side": "buy",
                        "entry_plan": "buy_now",
                        "budget": 5000,
                        "source_decision_ref": "proposal:1",
                        "decision_revision": "1",
                        "trade_date": "2026-05-04",
                        "time_bucket": "0931",
                    },
                    "idempotency_path": str(idempotency_path),
                },
                continuous_paper_engine=engine,
            )
        self.assertEqual(result["status"], "executed")
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("store_path", serialized)
        self.assertNotIn(str(state_path), serialized)

    def test_missing_legacy_state_file_error_does_not_echo_path(self) -> None:
        missing = "/tmp/private/legacy-state.json"
        with self.assertRaisesRegex(ValueError, "legacy_state 文件不存在或不可读取"):
            run_ai_main_selection_continuous_paper_command(
                {
                    "action": CONTINUOUS_PAPER_ACTION_PLAN,
                    "legacy_state_file": missing,
                }
            )

    def test_archive_command_uses_path_free_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            backup = base / "backups"
            result = run_ai_main_selection_continuous_paper_command(
                {
                    "action": "create_legacy_project_archive",
                    "backup_root": str(backup),
                    "include_runtime": False,
                    "include_git": False,
                    "include_venv": False,
                    "now": "2026-05-02T12:00:00+08:00",
                }
            )
            self.assertTrue((backup / result["archive_ref"]).exists())
        self.assertEqual(result["status"], "archived")
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/tmp", serialized)


if __name__ == "__main__":
    unittest.main()
