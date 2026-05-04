import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

from wyckoff_quant.core.agent_league import AgentLeague
from wyckoff_quant.interfaces.group_portfolio_card import AgentPortfolioCardReporter, GroupPortfolioCardReporter


class FakePortfolioEngine:
    def handle_command(self, command: dict[str, Any]) -> dict[str, Any]:
        action = command.get("action")
        strategy_id = command.get("strategy_id")
        if action != "status":
            return {}
        if not strategy_id:
            return {
                "summary": {
                    "strategy_count": 2,
                    "cash": 181000.0,
                    "market_value": 25200.0,
                    "equity": 206200.0,
                    "total_pnl": 6200.0,
                },
                "leaderboard": [
                    {
                        "strategy_id": "wyckoff",
                        "display_name": "wyckoff",
                        "mechanism": "wyckoff",
                        "equity": 103000.0,
                        "total_pnl": 3000.0,
                        "positions_count": 1,
                    },
                    {
                        "strategy_id": "chan",
                        "display_name": "chan",
                        "mechanism": "chan",
                        "equity": 103200.0,
                        "total_pnl": 3200.0,
                        "positions_count": 1,
                    },
                ],
            }
        if strategy_id == "wyckoff":
            return {
                "strategy": {
                    "strategy_id": "wyckoff",
                    "display_name": "wyckoff",
                    "mechanism": "wyckoff",
                    "positions": [
                        {
                            "symbol": "600056.SH",
                            "name": "中国医药",
                            "quantity": 300,
                            "sellable_quantity": 200,
                            "t1_blocked_quantity": 100,
                            "avg_cost": 10.2,
                            "latest_price": 10.8,
                            "unrealized_pnl": 180.0,
                            "unrealized_return_pct": 5.8824,
                        }
                    ],
                    "totals": {
                        "initial_cash": 100000.0,
                        "cash": 91000.0,
                        "market_value": 12000.0,
                        "equity": 103000.0,
                        "realized_pnl": 1200.0,
                        "unrealized_pnl": 1800.0,
                        "total_pnl": 3000.0,
                    },
                }
            }
        return {
            "strategy": {
                "strategy_id": "chan",
                "display_name": "chan",
                "mechanism": "chan",
                "positions": [
                    {
                        "symbol": "600488.SH",
                        "name": "津药药业",
                        "quantity": 500,
                        "sellable_quantity": 500,
                        "t1_blocked_quantity": 0,
                        "avg_cost": 6.5,
                        "latest_price": 6.9,
                        "unrealized_pnl": 200.0,
                        "unrealized_return_pct": 6.1538,
                    }
                ],
                "totals": {
                    "initial_cash": 100000.0,
                    "cash": 90000.0,
                    "market_value": 13200.0,
                    "equity": 103200.0,
                    "realized_pnl": 1000.0,
                    "unrealized_pnl": 2200.0,
                    "total_pnl": 3200.0,
                },
            }
        }


class GroupPortfolioCardReporterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.performance_root = self.root / "performance"
        self.reports_root = self.root / "reports"
        self.performance_root.mkdir(parents=True, exist_ok=True)
        (self.performance_root / "wyckoff").mkdir(parents=True, exist_ok=True)
        (self.performance_root / "wyckoff" / "daily_returns.jsonl").write_text(
            json.dumps(
                {
                    "trade_date": "2026-04-06",
                    "equity": 101500.0,
                    "agent_id": "wyckoff",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_generate_creates_png_and_manifest(self) -> None:
        reporter = GroupPortfolioCardReporter(
            engine=FakePortfolioEngine(),
            performance_root=self.performance_root,
            reports_root=self.reports_root,
        )
        report = reporter.generate(trade_date="2026-04-07", phase="review")
        self.assertTrue(Path(report["image_path"]).exists())
        self.assertTrue(Path(report["manifest_path"]).exists())
        self.assertGreater(Path(report["image_path"]).stat().st_size, 0)
        manifest = json.loads(Path(report["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["phase"], "review")
        strategies = {item["agent_id"]: item for item in manifest["strategies"]}
        self.assertAlmostEqual(strategies["wyckoff"]["daily_pnl"], 1500.0)
        self.assertEqual(strategies["chan"]["daily_pnl_note"], "首日/无昨收基线")
        self.assertIn("相对本金", manifest["summary_text"])

    def test_agent_portfolio_card_includes_exploration_snapshot(self) -> None:
        league = AgentLeague(runtime_root=self.root)
        league.ensure_registered("wyckoff", "主策一号·维科夫")
        league.record_exploration_claim("wyckoff", "method-alpha", "测试方法")
        league.mark_experimental_buy("wyckoff", "600056.SH", 10.5, 200, "2026-04-07")

        reporter = AgentPortfolioCardReporter(
            engine=FakePortfolioEngine(),
            performance_root=self.performance_root,
            reports_root=self.reports_root,
            league=league,
        )
        report = reporter.generate(
            trade_date="2026-04-07",
            phase="review",
            agent_id="wyckoff",
            actions=[
                {
                    "op": "buy",
                    "status": "ok",
                    "order": {
                        "symbol": "600056.SH",
                        "code": "600056",
                        "name": "中国医药",
                        "quantity": 300,
                        "fill_price": 10.8,
                    },
                }
            ],
        )
        self.assertTrue(Path(report["image_path"]).exists())
        manifest = json.loads(Path(report["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["agent_id"], "wyckoff")
        self.assertEqual(manifest["actions"][0]["code"], "600056")
        self.assertEqual(manifest["exploration"]["last_claim_method_id"], "method-alpha")
        self.assertEqual(manifest["exploration"]["positions"][0]["symbol"], "600056.SH")
        svg_text = reporter._build_svg(manifest)
        width, height = _read_svg_canvas_size(svg_text)
        self.assertGreaterEqual(height, width)


def _read_svg_canvas_size(svg_text: str) -> tuple[int, int]:
    match = re.search(r'<svg[^>]+width="(\d+)"[^>]+height="(\d+)"', svg_text)
    if not match:
        raise AssertionError("svg canvas size missing")
    return int(match.group(1)), int(match.group(2))


if __name__ == "__main__":
    unittest.main()
