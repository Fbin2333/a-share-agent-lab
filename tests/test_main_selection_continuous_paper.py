from __future__ import annotations

import json
import tarfile
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from wyckoff_quant.agents.main_selection_continuous_paper import (
    CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
    CONTINUOUS_PAPER_STATE_VERSION,
    ContinuousPaperExecutionEntry,
    build_continuous_paper_migration_plan,
    build_continuous_paper_state_from_legacy,
    build_deferred_live_execution_record,
    build_historical_data_manifest,
    build_main_strategy_actor_manifest,
    create_legacy_project_archive,
)
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider
from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY


FORMAL_AGENT_COUNT = sum(1 for item in AGENT_REGISTRY if int(item.generation or 0) == 0)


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
                "cash": 80000.0,
                "realized_pnl": 1234.0,
                "fees_paid": 12.0,
                "positions": {
                    "600000.SH": {
                        "symbol": "600000.SH",
                        "code": "600000",
                        "exchange": "SH",
                        "quantity": 200,
                        "cost_basis": 2000.0,
                        "avg_cost": 10.0,
                        "opened_at": "2026-04-29T09:31:00+08:00",
                        "updated_at": "2026-04-30T15:00:00+08:00",
                        "t1_blocked_quantity": 0,
                        "t1_blocked_trade_date": "2026-04-29",
                    }
                },
                "orders": [
                    {
                        "order_id": "old_order_1",
                        "filled_at": "2026-04-29T09:31:00+08:00",
                        "strategy_id": "wyckoff",
                        "side": "buy",
                        "symbol": "600000.SH",
                        "fill_price": 10.0,
                        "quantity": 200,
                        "gross_amount": 2000.0,
                        "fees": {"commission": 5.0, "stamp_tax": 0.0, "total": 5.0},
                        "net_cash_flow": -2005.0,
                        "cash_before": 82005.0,
                        "cash_after": 80000.0,
                        "realized_pnl": 0.0,
                        "position_before_quantity": 0,
                        "position_after_quantity": 200,
                    }
                ],
                "metadata": {"legacy": True},
                "constraints": {"lot_size": 100, "max_positions": None},
                "pricing": {"slippage_bps": 0, "min_commission": 0},
                "created_at": "2026-04-01T09:00:00+08:00",
                "updated_at": "2026-04-30T15:00:00+08:00",
            },
            "wyckoff_shadow_strict_open": {
                "strategy_id": "wyckoff_shadow_strict_open",
                "display_name": "shadow",
                "mechanism": "shadow",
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
            },
        },
    }


class ContinuousPaperMigrationTest(unittest.TestCase):
    def test_main_strategy_actor_manifest_keeps_legacy_logic_adapter(self) -> None:
        manifest = build_main_strategy_actor_manifest(now="2026-05-02T12:00:00+08:00")
        self.assertEqual(manifest["actor_count"], FORMAL_AGENT_COUNT)
        actor_ids = {item["actor_id"] for item in manifest["actors"]}
        self.assertIn("wyckoff", actor_ids)
        self.assertIn("nirvana", actor_ids)
        self.assertIn("douyin-elite-signal", actor_ids)
        self.assertTrue(
            all(item["legacy_phase_fallback_enabled"] for item in manifest["actors"])
        )
        self.assertTrue(
            all(item["preserves_legacy_trading_logic"] for item in manifest["actors"])
        )
        self.assertTrue(
            all(item["live_execution_status"] == "record_only" for item in manifest["actors"])
        )

    def test_migration_state_imports_main_accounts_and_skips_shadow(self) -> None:
        state = build_continuous_paper_state_from_legacy(
            _legacy_state(),
            now="2026-05-02T12:00:00+08:00",
        )
        self.assertEqual(state["store_version"], CONTINUOUS_PAPER_STATE_VERSION)
        self.assertFalse(state["live_execution_enabled"])
        self.assertEqual(len(state["strategies"]), FORMAL_AGENT_COUNT)
        self.assertEqual(state["strategies"]["wyckoff"]["orders"][0]["order_id"], "old_order_1")
        self.assertEqual(
            state["strategies"]["wyckoff"]["metadata"]["continuous_paper_migration"]["status"],
            "imported_existing_account",
        )
        self.assertEqual(
            state["strategies"]["chan"]["metadata"]["continuous_paper_migration"]["status"],
            "initialized_empty_account",
        )
        migration = state["migration"]
        self.assertEqual(migration["imported_strategy_count"], 1)
        self.assertEqual(migration["initialized_strategy_count"], FORMAL_AGENT_COUNT - 1)
        self.assertEqual(migration["skipped_legacy_strategy_ids"], ["wyckoff_shadow_strict_open"])

    def test_migration_state_imports_legacy_alias_accounts_to_canonical_ids(self) -> None:
        legacy = {
            "store_version": "paper-trading-store/v1",
            "strategies": {
                "formal_recommendation": {
                    "strategy_id": "formal_recommendation",
                    "display_name": "旧一号",
                    "mechanism": "legacy",
                    "initial_cash": 100000.0,
                    "cash": 90000.0,
                    "realized_pnl": 0.0,
                    "fees_paid": 0.0,
                    "positions": {},
                    "orders": [{"order_id": "legacy_alias_order"}],
                    "metadata": {},
                    "constraints": {},
                    "pricing": {},
                },
                "sentiment_selection": {
                    "strategy_id": "sentiment_selection",
                    "display_name": "旧二号",
                    "mechanism": "legacy",
                    "initial_cash": 100000.0,
                    "cash": 100000.0,
                    "realized_pnl": 0.0,
                    "fees_paid": 0.0,
                    "positions": {},
                    "orders": [],
                    "metadata": {},
                    "constraints": {},
                    "pricing": {},
                },
            },
        }
        state = build_continuous_paper_state_from_legacy(
            legacy,
            now="2026-05-02T12:00:00+08:00",
        )
        self.assertEqual(state["strategies"]["wyckoff"]["strategy_id"], "wyckoff")
        self.assertEqual(
            state["strategies"]["wyckoff"]["orders"][0]["order_id"],
            "legacy_alias_order",
        )
        self.assertEqual(
            state["strategies"]["wyckoff"]["metadata"]["continuous_paper_migration"][
                "legacy_account_id"
            ],
            "formal_recommendation",
        )
        self.assertEqual(
            state["strategies"]["chan"]["metadata"]["continuous_paper_migration"][
                "legacy_account_id"
            ],
            "sentiment_selection",
        )
        self.assertEqual(state["migration"]["imported_strategy_count"], 2)
        self.assertEqual(state["migration"]["skipped_legacy_strategy_ids"], [])

    def test_migration_plan_records_history_and_live_as_record_only(self) -> None:
        history = {
            "status": "loaded",
            "symbols_loaded": 2,
            "bars_loaded": 5,
            "date_range": {"start": "2026-04-01", "end": "2026-04-03"},
        }
        plan = build_continuous_paper_migration_plan(
            _legacy_state(),
            historical_data_manifest=history,
            live_execution_record=build_deferred_live_execution_record(
                now="2026-05-02T12:00:00+08:00"
            ),
            now="2026-05-02T12:00:00+08:00",
        )
        self.assertEqual(plan["actor_count"], FORMAL_AGENT_COUNT)
        self.assertEqual(plan["history_symbols_loaded"], 2)
        self.assertEqual(plan["live_execution_status"], "record_only")
        self.assertFalse(plan["live_execution_enabled"])
        self.assertIn("missing_broker_adapter", plan["live_activation_blockers"])
        self.assertTrue(plan["web_out_of_scope"])

    def test_live_record_is_forced_to_record_only(self) -> None:
        state = build_continuous_paper_state_from_legacy(
            {},
            live_execution_record={
                "status": "enabled",
                "execution_authorized": True,
                "live_execution_enabled": True,
                "broker_adapter": "unsafe",
                "live_state_path": "/tmp/live.json",
                "paper_live_shared_state": True,
                "activation_blockers": ["custom_blocker"],
            },
            now="2026-05-02T12:00:00+08:00",
        )
        record = state["live_execution_record"]
        self.assertEqual(record["status"], "record_only")
        self.assertFalse(record["execution_authorized"])
        self.assertFalse(record["live_execution_enabled"])
        self.assertEqual(record["broker_adapter"], "none")
        self.assertEqual(record["live_state_path"], "not_created")
        self.assertFalse(record["paper_live_shared_state"])
        self.assertTrue(record["kill_switch_required"])
        self.assertIn("account_id", record["idempotency_scope_required"])
        self.assertIn("custom_blocker", record["activation_blockers"])

    def test_historical_data_manifest_scans_tdx_bars_without_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "600000.json").write_text(
                json.dumps(
                    {
                        "bars": [
                            {"date": "2026-04-01", "close": 10},
                            {"date": "2026-04-03", "close": 12},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (root / "000001.json").write_text(
                json.dumps({"bars": [{"date": "2026-04-02", "close": 9}]}),
                encoding="utf-8",
            )
            (root / "bad.json").write_text("{bad", encoding="utf-8")
            manifest = build_historical_data_manifest(
                kline_root=root,
                now="2026-05-02T12:00:00+08:00",
            )

        self.assertEqual(manifest["status"], "loaded")
        self.assertEqual(manifest["symbols_loaded"], 2)
        self.assertEqual(manifest["bars_loaded"], 3)
        self.assertEqual(manifest["invalid_file_count"], 1)
        self.assertEqual(manifest["date_range"], {"start": "2026-04-01", "end": "2026-04-03"})
        serialized = json.dumps(manifest, ensure_ascii=False)
        self.assertNotIn("/tmp", serialized)
        self.assertFalse(manifest["bars_copied_into_ledger"])

    def test_historical_data_manifest_can_be_explicitly_disabled(self) -> None:
        manifest = build_historical_data_manifest(
            disabled=True,
            now="2026-05-02T12:00:00+08:00",
        )
        self.assertEqual(manifest["status"], "disabled")
        self.assertEqual(manifest["symbols_loaded"], 0)
        self.assertFalse(manifest["bars_copied_into_ledger"])

    def test_legacy_project_archive_is_non_destructive_and_path_free(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "wyckoff-quant"
            backup = base / "backups"
            project.mkdir()
            (project / "README.md").write_text("legacy snapshot\n", encoding="utf-8")
            result = create_legacy_project_archive(
                project_root=project,
                backup_root=backup,
                include_runtime=False,
                include_git=False,
                include_venv=False,
                now="2026-05-02T12:00:00+08:00",
            )

            self.assertTrue((project / "README.md").exists())
            self.assertTrue((backup / result["archive_ref"]).exists())
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/tmp", serialized)
        self.assertTrue(result["archive_created"])

    def test_legacy_project_archive_skips_sensitive_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            project = base / "wyckoff-quant"
            backup = base / "backups"
            project.mkdir()
            (project / "README.md").write_text("safe\n", encoding="utf-8")
            (project / ".env").write_text("DUMMY_VALUE=placeholder\n", encoding="utf-8")
            (project / "id_rsa").write_text("secret\n", encoding="utf-8")
            (project / "private.pem").write_text("secret\n", encoding="utf-8")
            (project / "secrets").mkdir()
            (project / "secrets" / "token.txt").write_text("secret\n", encoding="utf-8")
            (project / ".ssh").mkdir()
            (project / ".ssh" / "id_ed25519").write_text("secret\n", encoding="utf-8")
            (project / ".aws").mkdir()
            (project / ".aws" / "credentials").write_text("secret\n", encoding="utf-8")
            (project / ".git").mkdir()
            (project / ".git" / "config").write_text("token\n", encoding="utf-8")
            result = create_legacy_project_archive(
                project_root=project,
                backup_root=backup,
                include_runtime=False,
                include_git=False,
                include_venv=False,
                now="2026-05-02T12:00:00+08:00",
            )
            archive_path = backup / result["archive_ref"]
            with tarfile.open(archive_path, "r:gz") as archive:
                names = archive.getnames()

        self.assertIn("wyckoff-quant/README.md", names)
        self.assertFalse(any(".env" in name for name in names))
        self.assertFalse(any("id_rsa" in name for name in names))
        self.assertFalse(any("private.pem" in name for name in names))
        self.assertFalse(any("secrets" in name for name in names))
        self.assertFalse(any(".ssh" in name for name in names))
        self.assertFalse(any(".aws" in name for name in names))
        self.assertFalse(any(".git/config" in name for name in names))


class ContinuousPaperExecutionEntryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tempdir.name) / "continuous" / "state.json"
        self.idempotency_path = Path(self.tempdir.name) / "continuous" / "idempotency.json"
        self.now = datetime.fromisoformat("2026-05-04T09:31:00+08:00")
        self.quote_provider = StaticQuoteProvider(
            {
                "600000.SH": {
                    "price": 10.0,
                    "name": "浦发银行",
                    "as_of": "2026-05-04T09:31:00+08:00",
                }
            }
        )
        self.engine = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            now_provider=lambda: self.now,
        )
        self.engine.handle_command(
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

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _request(self) -> dict[str, object]:
        return {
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
        }

    def test_execute_order_uses_isolated_engine_and_idempotency(self) -> None:
        entry = ContinuousPaperExecutionEntry(
            engine=self.engine,
            idempotency_path=self.idempotency_path,
        )
        result = entry.execute_order(self._request())
        self.assertEqual(
            result["interface_version"],
            CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
        )
        self.assertEqual(result["status"], "executed")
        self.assertEqual(result["order_ref"]["quantity"], 500)
        duplicate = entry.execute_order(self._request())
        self.assertEqual(duplicate["status"], "duplicate")

        history = self.engine.handle_command(
            {"action": "history", "strategy_id": "wyckoff", "limit": 10}
        )
        self.assertEqual(len(history["orders"]), 1)
        self.assertTrue(self.idempotency_path.exists())

    def test_execute_order_uses_scope_digest_not_client_key(self) -> None:
        entry = ContinuousPaperExecutionEntry(
            engine=self.engine,
            idempotency_path=self.idempotency_path,
        )
        first = dict(self._request(), idempotency_key="client-a")
        second = dict(self._request(), idempotency_key="client-b")
        result = entry.execute_order(first)
        duplicate = entry.execute_order(second)
        self.assertEqual(result["status"], "executed")
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertEqual(result["idempotency_key"], duplicate["idempotency_key"])
        history = self.engine.handle_command(
            {"action": "history", "strategy_id": "wyckoff", "limit": 10}
        )
        self.assertEqual(len(history["orders"]), 1)

    def test_execute_order_serializes_concurrent_duplicate_scope(self) -> None:
        entry = ContinuousPaperExecutionEntry(
            engine=self.engine,
            idempotency_path=self.idempotency_path,
        )
        requests = [dict(self._request(), idempotency_key=f"client-{idx}") for idx in range(2)]
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(entry.execute_order, requests))

        statuses = sorted(result["status"] for result in results)
        self.assertEqual(statuses, ["duplicate", "executed"])
        history = self.engine.handle_command(
            {"action": "history", "strategy_id": "wyckoff", "limit": 10}
        )
        self.assertEqual(len(history["orders"]), 1)

    def test_execute_order_blocks_incomplete_idempotency_scope(self) -> None:
        entry = ContinuousPaperExecutionEntry(
            engine=self.engine,
            idempotency_path=self.idempotency_path,
        )
        result = entry.execute_order({"agent_id": "wyckoff", "symbol": "600000.SH"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason_code"], "idempotency_scope_incomplete")
        self.assertFalse(result["execution_authorized"])

    def test_execute_order_blocks_cancel_entry_plan(self) -> None:
        entry = ContinuousPaperExecutionEntry(
            engine=self.engine,
            idempotency_path=self.idempotency_path,
        )
        result = entry.execute_order(
            dict(self._request(), side="sell", entry_plan="Cancel")
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason_code"], "cancel_not_supported_in_paper_entry")


if __name__ == "__main__":
    unittest.main()
