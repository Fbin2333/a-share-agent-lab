import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from threading import Barrier, Thread

from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider


class PaperTradingEngineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tempdir.name) / "state.json"
        self.current_time = datetime.fromisoformat("2026-04-03T09:30:00+08:00")
        self.now_provider = lambda: self.current_time
        self.quote_provider = StaticQuoteProvider(
            {
                "600519.SH": {
                    "price": 100.0,
                    "name": "贵州茅台",
                    "as_of": "2026-04-03T09:30:00+08:00",
                },
                "000001.SZ": {
                    "price": 10.0,
                    "name": "平安银行",
                    "as_of": "2026-04-03T09:30:00+08:00",
                },
            }
        )
        self.engine = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            now_provider=self.now_provider,
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    @staticmethod
    def _stable_order_snapshot(order: dict) -> dict:
        return {
            "side": order["side"],
            "symbol": order["symbol"],
            "market_price": order["market_price"],
            "fill_price": order["fill_price"],
            "quantity": order["quantity"],
            "gross_amount": order["gross_amount"],
            "fees": order["fees"],
            "net_cash_flow": order["net_cash_flow"],
            "cash_before": order["cash_before"],
            "cash_after": order["cash_after"],
            "realized_pnl": order["realized_pnl"],
            "position_before_quantity": order["position_before_quantity"],
            "position_after_quantity": order["position_after_quantity"],
        }

    def test_buy_sell_and_mark_to_market(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "breakout_v1",
                "display_name": "突破策略",
                "mechanism": "breakout",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )

        buy_result = self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "breakout_v1",
                "symbol": "600519",
                "budget": 20_000,
            }
        )
        self.assertEqual(buy_result["order"]["quantity"], 200)
        self.assertEqual(buy_result["strategy"]["totals"]["cash"], 80_000.0)

        self.quote_provider.set_quote(
            "600519.SH",
            price=110.0,
            name="贵州茅台",
            as_of="2026-04-03T14:30:00+08:00",
        )
        status = self.engine.handle_command(
            {
                "action": "status",
                "strategy_id": "breakout_v1",
            }
        )
        self.assertEqual(status["strategy"]["totals"]["unrealized_pnl"], 2_000.0)

        self.current_time = datetime.fromisoformat("2026-04-06T09:31:00+08:00")
        self.quote_provider.set_quote(
            "600519.SH",
            price=110.0,
            name="贵州茅台",
            as_of="2026-04-06T09:31:00+08:00",
        )

        sell_result = self.engine.handle_command(
            {
                "action": "sell",
                "strategy_id": "breakout_v1",
                "symbol": "600519",
                "quantity": 100,
            }
        )
        self.assertEqual(sell_result["order"]["realized_pnl"], 1_000.0)
        self.assertEqual(sell_result["strategy"]["positions"][0]["quantity"], 100)

    def test_buy_sell_fee_ledger_snapshot(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "fee_snapshot",
                "slippage_bps": 10,
                "buy_commission_rate": 0.001,
                "sell_commission_rate": 0.001,
                "stamp_tax_rate": 0.001,
                "min_commission": 0,
            }
        )

        buy_result = self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "fee_snapshot",
                "symbol": "600519",
                "quantity": 200,
            }
        )
        self.assertEqual(
            self._stable_order_snapshot(buy_result["order"]),
            {
                "side": "buy",
                "symbol": "600519.SH",
                "market_price": 100.0,
                "fill_price": 100.1,
                "quantity": 200,
                "gross_amount": 20020.0,
                "fees": {"commission": 20.02, "stamp_tax": 0.0, "total": 20.02},
                "net_cash_flow": -20040.02,
                "cash_before": 100000.0,
                "cash_after": 79959.98,
                "realized_pnl": 0.0,
                "position_before_quantity": 0,
                "position_after_quantity": 200,
            },
        )

        self.current_time = datetime.fromisoformat("2026-04-06T09:31:00+08:00")
        self.quote_provider.set_quote(
            "600519.SH",
            price=110.0,
            name="贵州茅台",
            as_of="2026-04-06T09:31:00+08:00",
        )

        sell_result = self.engine.handle_command(
            {
                "action": "sell",
                "strategy_id": "fee_snapshot",
                "symbol": "600519",
                "quantity": 100,
            }
        )
        self.assertEqual(
            self._stable_order_snapshot(sell_result["order"]),
            {
                "side": "sell",
                "symbol": "600519.SH",
                "market_price": 110.0,
                "fill_price": 109.89,
                "quantity": 100,
                "gross_amount": 10989.0,
                "fees": {"commission": 10.99, "stamp_tax": 10.99, "total": 21.98},
                "net_cash_flow": 10967.02,
                "cash_before": 79959.98,
                "cash_after": 90927.0,
                "realized_pnl": 947.01,
                "position_before_quantity": 200,
                "position_after_quantity": 100,
            },
        )
        strategy = sell_result["strategy"]
        self.assertEqual(
            strategy["totals"],
            {
                "initial_cash": 100000.0,
                "cash": 90927.0,
                "market_value": 11000.0,
                "equity": 101927.0,
                "realized_pnl": 947.01,
                "unrealized_pnl": 979.99,
                "total_pnl": 1927.0,
                "total_return_pct": 1.927,
                "fees_paid": 42.0,
                "positions_count": 1,
            },
        )
        self.assertEqual(
            {
                key: strategy["positions"][0][key]
                for key in (
                    "symbol",
                    "quantity",
                    "sellable_quantity",
                    "t1_blocked_quantity",
                    "avg_cost",
                    "cost_basis",
                    "latest_price",
                    "market_value",
                    "unrealized_pnl",
                )
            },
            {
                "symbol": "600519.SH",
                "quantity": 100,
                "sellable_quantity": 100,
                "t1_blocked_quantity": 0,
                "avg_cost": 100.2001,
                "cost_basis": 10020.01,
                "latest_price": 110.0,
                "market_value": 11000.0,
                "unrealized_pnl": 979.99,
            },
        )

    def test_t1_blocks_same_day_sell(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "t1_case",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "t1_case",
                "symbol": "600519",
                "quantity": 200,
            }
        )
        with self.assertRaisesRegex(ValueError, "T\\+1 限制"):
            self.engine.handle_command(
                {
                    "action": "sell",
                    "strategy_id": "t1_case",
                    "symbol": "600519",
                    "quantity": 100,
                }
            )

    def test_t1_allows_selling_old_position_but_not_same_day_add_on(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "t1_mix",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "t1_mix",
                "symbol": "600519",
                "quantity": 200,
            }
        )

        self.current_time = datetime.fromisoformat("2026-04-06T09:35:00+08:00")
        self.quote_provider.set_quote(
            "600519.SH",
            price=105.0,
            name="贵州茅台",
            as_of="2026-04-06T09:35:00+08:00",
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "t1_mix",
                "symbol": "600519",
                "quantity": 100,
            }
        )

        sell_result = self.engine.handle_command(
            {
                "action": "sell",
                "strategy_id": "t1_mix",
                "symbol": "600519",
                "quantity": 200,
            }
        )
        positions = {
            item["symbol"]: item
            for item in sell_result["strategy"]["positions"]
        }
        self.assertEqual(positions["600519.SH"]["quantity"], 100)
        self.assertEqual(positions["600519.SH"]["sellable_quantity"], 0)
        self.assertEqual(positions["600519.SH"]["t1_blocked_quantity"], 100)
        with self.assertRaisesRegex(ValueError, "T\\+1 限制"):
            self.engine.handle_command(
                {
                    "action": "sell",
                    "strategy_id": "t1_mix",
                    "symbol": "600519",
                    "quantity": 100,
                }
            )

    def test_t1_scale_in_partial_sell_ledger_snapshot(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "t1_snapshot",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "t1_snapshot",
                "symbol": "600519",
                "quantity": 200,
            }
        )

        self.current_time = datetime.fromisoformat("2026-04-06T09:35:00+08:00")
        self.quote_provider.set_quote(
            "600519.SH",
            price=105.0,
            name="贵州茅台",
            as_of="2026-04-06T09:35:00+08:00",
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "t1_snapshot",
                "symbol": "600519",
                "quantity": 100,
            }
        )

        sell_result = self.engine.handle_command(
            {
                "action": "sell",
                "strategy_id": "t1_snapshot",
                "symbol": "600519",
                "quantity": 200,
            }
        )

        self.assertEqual(
            self._stable_order_snapshot(sell_result["order"]),
            {
                "side": "sell",
                "symbol": "600519.SH",
                "market_price": 105.0,
                "fill_price": 105.0,
                "quantity": 200,
                "gross_amount": 21000.0,
                "fees": {"commission": 0.0, "stamp_tax": 0.0, "total": 0.0},
                "net_cash_flow": 21000.0,
                "cash_before": 69500.0,
                "cash_after": 90500.0,
                "realized_pnl": 666.66,
                "position_before_quantity": 300,
                "position_after_quantity": 100,
            },
        )
        strategy = sell_result["strategy"]
        self.assertEqual(
            strategy["totals"],
            {
                "initial_cash": 100000.0,
                "cash": 90500.0,
                "market_value": 10500.0,
                "equity": 101000.0,
                "realized_pnl": 666.66,
                "unrealized_pnl": 333.34,
                "total_pnl": 1000.0,
                "total_return_pct": 1.0,
                "fees_paid": 0.0,
                "positions_count": 1,
            },
        )
        self.assertEqual(
            {
                key: strategy["positions"][0][key]
                for key in (
                    "symbol",
                    "quantity",
                    "sellable_quantity",
                    "t1_blocked_quantity",
                    "avg_cost",
                    "cost_basis",
                    "latest_price",
                    "market_value",
                    "unrealized_pnl",
                )
            },
            {
                "symbol": "600519.SH",
                "quantity": 100,
                "sellable_quantity": 0,
                "t1_blocked_quantity": 100,
                "avg_cost": 101.6666,
                "cost_basis": 10166.66,
                "latest_price": 105.0,
                "market_value": 10500.0,
                "unrealized_pnl": 333.34,
            },
        )

    def test_position_limit_blocks_second_symbol(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "single_slot",
                "max_positions": 1,
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "single_slot",
                "symbol": "600519",
                "quantity": 100,
            }
        )

        with self.assertRaisesRegex(ValueError, "持仓上限"):
            self.engine.handle_command(
                {
                    "action": "buy",
                    "strategy_id": "single_slot",
                    "symbol": "000001",
                    "quantity": 100,
                }
            )

    def test_default_no_position_limit_allows_multiple_symbols(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "multi_slot",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "multi_slot",
                "symbol": "600519",
                "quantity": 100,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "multi_slot",
                "symbol": "000001",
                "quantity": 100,
            }
        )
        status = self.engine.handle_command(
            {
                "action": "status",
                "strategy_id": "multi_slot",
            }
        )
        self.assertEqual(status["strategy"]["totals"]["positions_count"], 2)
        self.assertIsNone(status["strategy"]["constraints"]["max_positions"])

    def test_reconfigure_migrates_legacy_default_position_limit(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "legacy_limit",
                "max_positions": 5,
            }
        )
        refreshed = self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "legacy_limit",
            }
        )
        self.assertIsNone(refreshed["strategy"]["constraints"]["max_positions"])

    def test_buy_requires_existing_strategy(self) -> None:
        with self.assertRaisesRegex(ValueError, "未找到策略账户"):
            self.engine.handle_command(
                {
                    "action": "buy",
                    "strategy_id": "typo_strategy",
                    "symbol": "000001",
                    "quantity": 100,
                }
            )

    def test_concurrent_updates_preserve_both_orders(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "s1",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "s2",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )

        engine1 = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            now_provider=self.now_provider,
        )
        engine2 = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            now_provider=self.now_provider,
        )
        barrier = Barrier(2)
        errors: list[Exception] = []

        def run(engine: PaperTradingEngine, command: dict[str, object]) -> None:
            try:
                barrier.wait()
                engine.handle_command(command)
            except Exception as exc:
                errors.append(exc)

        threads = [
            Thread(
                target=run,
                args=(
                    engine1,
                    {
                        "action": "buy",
                        "strategy_id": "s1",
                        "symbol": "000001",
                        "quantity": 100,
                    },
                ),
            ),
            Thread(
                target=run,
                args=(
                    engine2,
                    {
                        "action": "buy",
                        "strategy_id": "s2",
                        "symbol": "600519",
                        "quantity": 100,
                    },
                ),
            ),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        status = self.engine.handle_command({"action": "status"})
        leaderboard = {
            item["strategy_id"]: item
            for item in status["leaderboard"]
        }
        self.assertEqual(leaderboard["s1"]["positions_count"], 1)
        self.assertEqual(leaderboard["s2"]["positions_count"], 1)

    def test_missing_quote_degrades_status_and_allows_other_trade(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "fallback_case",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "fallback_case",
                "symbol": "000001",
                "quantity": 100,
            }
        )

        degraded_engine = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=StaticQuoteProvider(
                {
                    "600519.SH": {
                        "price": 100.0,
                        "name": "贵州茅台",
                        "as_of": "2026-04-03T10:00:00+08:00",
                    }
                }
            ),
            now_provider=self.now_provider,
        )
        status = degraded_engine.handle_command(
            {
                "action": "status",
                "strategy_id": "fallback_case",
            }
        )
        self.assertEqual(status["strategy"]["positions"][0]["quote_status"], "fallback")
        self.assertEqual(
            status["strategy"]["quote_warnings"][0]["symbol"],
            "000001.SZ",
        )

        buy_result = degraded_engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "fallback_case",
                "symbol": "600519",
                "quantity": 100,
            }
        )
        positions = {
            item["symbol"]: item
            for item in buy_result["strategy"]["positions"]
        }
        self.assertIn("000001.SZ", positions)
        self.assertIn("600519.SH", positions)
        self.assertEqual(positions["000001.SZ"]["quote_status"], "fallback")
        self.assertEqual(positions["600519.SH"]["quote_status"], "live")

    def test_buy_rejects_stale_cross_day_quote(self) -> None:
        stale_engine = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=StaticQuoteProvider(
                {
                    "600519.SH": {
                        "price": 100.0,
                        "name": "贵州茅台",
                        "as_of": "2026-04-02T15:00:00+08:00",
                    }
                }
            ),
            now_provider=self.now_provider,
        )
        stale_engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "stale_case",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        with self.assertRaisesRegex(RuntimeError, "行情时间过旧"):
            stale_engine.handle_command(
                {
                    "action": "buy",
                    "strategy_id": "stale_case",
                    "symbol": "600519",
                    "quantity": 100,
                }
            )

    def test_buy_rejects_weekend_trade(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "weekend_case",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.current_time = datetime.fromisoformat("2026-04-04T10:00:00+08:00")
        self.quote_provider.set_quote(
            "600519.SH",
            price=100.0,
            name="贵州茅台",
            as_of="2026-04-04T10:00:00+08:00",
        )

        with self.assertRaisesRegex(RuntimeError, "非交易日"):
            self.engine.handle_command(
                {
                    "action": "buy",
                    "strategy_id": "weekend_case",
                    "symbol": "600519",
                    "quantity": 100,
                }
            )

    def test_buy_rejects_lunch_break_trade(self) -> None:
        self.engine.handle_command(
            {
                "action": "configure_strategy",
                "strategy_id": "lunch_case",
                "slippage_bps": 0,
                "buy_commission_rate": 0,
                "sell_commission_rate": 0,
                "stamp_tax_rate": 0,
                "min_commission": 0,
            }
        )
        self.current_time = datetime.fromisoformat("2026-04-03T12:00:00+08:00")
        self.quote_provider.set_quote(
            "600519.SH",
            price=100.0,
            name="贵州茅台",
            as_of="2026-04-03T12:00:00+08:00",
        )

        with self.assertRaisesRegex(RuntimeError, "A 股交易时段"):
            self.engine.handle_command(
                {
                    "action": "buy",
                    "strategy_id": "lunch_case",
                    "symbol": "600519",
                    "quantity": 100,
                }
            )


if __name__ == "__main__":
    unittest.main()
