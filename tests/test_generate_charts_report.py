from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.scripts.generate_charts_report import (
    generate_reports,
    load_agent_metadata,
)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class GenerateChartsReportTests(unittest.TestCase):
    def test_generate_reports_groups_main_shadow_and_unclassified(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            daily_path = root / "runtime" / "reports" / "daily_screener" / "latest.json"
            state_path = root / "runtime" / "paper_trading" / "state.json"
            output_dir = root / "runtime" / "reports" / "charts"

            _write_json(
                daily_path,
                {
                    "trade_date": "2026-04-10",
                    "market_breadth": {"up": 3709, "down": 1362, "flat": 119, "total": 5190},
                    "market_ok": True,
                    "warnings": ["方法二资金流暂未接入，本页使用 mock K 线占位。"],
                    "candidate_a": [
                        {
                            "code": "600001",
                            "close": 12.34,
                            "change_pct": 2.1,
                            "score_a": 85.1234,
                            "stars": ["⭐ 强承接", "⭐ 无下影"],
                            "trigger_method": "一",
                        }
                    ],
                    "combined": [
                        {
                            "code": "600001",
                            "close": 12.34,
                            "change_pct": 2.1,
                            "score_a": 85.1234,
                            "stars": ["⭐ 强承接", "⭐ 无下影"],
                            "trigger_method": "一",
                        },
                        {
                            "code": "300001",
                            "close": 9.88,
                            "change_pct": -1.2,
                            "score_a": None,
                            "stars": [],
                            "method": "二",
                        },
                    ],
                },
            )
            _write_json(
                state_path,
                {
                    "created_at": "2026-04-10T20:01:00+08:00",
                    "updated_at": "2026-04-10T20:05:00+08:00",
                    "strategies": {
                        "alpha": {
                            "display_name": "Alpha From State",
                            "mechanism": "alpha",
                            "initial_cash": 100000,
                            "cash": 88000,
                            "realized_pnl": 345.67,
                            "positions": {
                                "600001.SH": {
                                    "symbol": "600001.SH",
                                    "code": "600001",
                                    "name": "浦发样本",
                                    "quantity": 200,
                                    "avg_cost": 12.0,
                                    "last_price": 12.34,
                                    "opened_at": "2026-04-09T09:31:00+08:00",
                                }
                            },
                            "orders": [
                                {
                                    "filled_at": "2026-04-09T09:31:00+08:00",
                                    "side": "buy",
                                    "symbol": "600001.SH",
                                    "code": "600001",
                                    "name": "浦发样本",
                                    "fill_price": 12.0,
                                    "quantity": 200,
                                    "realized_pnl": 0,
                                    "note": "alpha buy",
                                },
                                {
                                    "filled_at": "2026-04-10T14:55:00+08:00",
                                    "side": "sell",
                                    "symbol": "600001.SH",
                                    "code": "600001",
                                    "name": "浦发样本",
                                    "fill_price": 12.34,
                                    "quantity": 200,
                                    "realized_pnl": 68.0,
                                    "note": "alpha trim",
                                },
                            ],
                        },
                        "beta_new": {
                            "display_name": "Beta State",
                            "mechanism": "beta",
                            "initial_cash": 100000,
                            "cash": 76000,
                            "realized_pnl": 0,
                            "positions": [
                                {
                                    "symbol": "300001.SZ",
                                    "code": "300001",
                                    "name": "特锐样本",
                                    "quantity": 300,
                                    "avg_cost": 9.5,
                                    "last_price": 9.88,
                                    "opened_at": "2026-04-10T09:45:00+08:00",
                                }
                            ],
                            "orders": [],
                        },
                        "alpha_shadow": {
                            "display_name": "Alpha Shadow State",
                            "mechanism": "alpha",
                            "initial_cash": 100000,
                            "cash": 54000,
                            "realized_pnl": -23.5,
                            "positions": [
                                {
                                    "symbol": "300002.SZ",
                                    "code": "300002",
                                    "name": "神州样本",
                                    "quantity": 100,
                                    "avg_cost": 18.2,
                                    "last_price": 17.9,
                                    "opened_at": "2026-04-08T10:00:00+08:00",
                                }
                            ],
                            "orders": [
                                {
                                    "filled_at": "2026-04-08T10:00:00+08:00",
                                    "side": "buy",
                                    "symbol": "300002.SZ",
                                    "code": "300002",
                                    "name": "神州样本",
                                    "fill_price": 18.2,
                                    "quantity": 100,
                                    "realized_pnl": 0,
                                    "note": "shadow buy",
                                }
                            ],
                        },
                        "orphan": {
                            "display_name": "Orphan Strategy",
                            "mechanism": "orphan",
                            "initial_cash": 50000,
                            "cash": 50000,
                            "realized_pnl": 0,
                            "positions": {},
                            "orders": [],
                        },
                    },
                },
            )

            def registry_loader(_: Path) -> list[dict]:
                return [
                    {
                        "agent_id": "alpha",
                        "display_name": "Alpha Main",
                        "parent_agent_id": None,
                        "is_shadow": False,
                        "mechanism": "alpha",
                    },
                    {
                        "agent_id": "beta_new",
                        "display_name": "Beta New",
                        "parent_agent_id": None,
                        "is_shadow": False,
                        "mechanism": "beta",
                    },
                    {
                        "agent_id": "alpha_shadow",
                        "display_name": "Alpha Shadow",
                        "parent_agent_id": "alpha",
                        "is_shadow": True,
                        "mechanism": "alpha",
                    },
                ]

            outputs = generate_reports(
                daily_report_path=daily_path,
                state_path=state_path,
                output_dir=output_dir,
                selection_runtime_root=root / "runtime" / "selection_agents",
                registry_loader=registry_loader,
            )

            self.assertEqual(
                [path.name for path in outputs],
                [
                    "daily_screener_2026-04-10.html",
                    "portfolio_2026-04-10.html",
                    "orders_2026-04-10.html",
                ],
            )

            daily_html = (output_dir / "daily_screener_2026-04-10.html").read_text(encoding="utf-8")
            self.assertIn("2026-04-10 选股复盘", daily_html)
            self.assertIn("Candidate A", daily_html)
            self.assertIn("Combined", daily_html)
            self.assertIn("600001", daily_html)
            self.assertIn("未命名", daily_html)
            self.assertIn("⭐ 强承接 / ⭐ 无下影", daily_html)
            self.assertIn("LightweightCharts", daily_html)

            portfolio_html = (output_dir / "portfolio_2026-04-10.html").read_text(encoding="utf-8")
            self.assertIn("主策", portfolio_html)
            self.assertIn("Shadow 与实验策略", portfolio_html)
            self.assertIn("未分类策略", portfolio_html)
            self.assertIn("Alpha Main", portfolio_html)
            self.assertIn("Beta New", portfolio_html)
            self.assertIn("Alpha Shadow", portfolio_html)
            self.assertIn("Orphan Strategy", portfolio_html)
            self.assertIn("元数据来源: registry", portfolio_html)
            self.assertLess(portfolio_html.find("Alpha Main"), portfolio_html.find("Beta New"))

            orders_html = (output_dir / "orders_2026-04-10.html").read_text(encoding="utf-8")
            self.assertIn("累计已实现盈亏曲线", orders_html)
            self.assertIn("Alpha Shadow", orders_html)
            self.assertIn("主策", orders_html)
            self.assertIn("买", orders_html)
            self.assertIn("卖", orders_html)
            self.assertIn("orders-cumulative-chart", orders_html)

    def test_load_agent_metadata_falls_back_to_runtime_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            selection_root = Path(tmpdir) / "runtime" / "selection_agents"
            _write_json(
                selection_root / "agents" / "alpha" / "active_experiments.json",
                {
                    "experiments": [
                        {
                            "shadow_agent_id": "alpha_shadow",
                            "base_agent_id": "alpha",
                            "retired": False,
                        }
                    ]
                },
            )
            _write_json(
                selection_root / "league" / "registry.json",
                {
                    "alpha": {"display_name": "Alpha League"},
                    "alpha_shadow": {"display_name": "Alpha Shadow League"},
                    "gamma": {"display_name": "Gamma League"},
                },
            )

            metadata, source = load_agent_metadata(
                selection_root,
                registry_loader=lambda _: (_ for _ in ()).throw(RuntimeError("boom")),
            )

            self.assertEqual(source, "runtime-fallback")
            self.assertEqual(metadata["alpha"]["display_name"], "Alpha League")
            self.assertFalse(metadata["alpha"]["is_shadow"])
            self.assertTrue(metadata["alpha_shadow"]["is_shadow"])
            self.assertEqual(metadata["alpha_shadow"]["parent_agent_id"], "alpha")
            self.assertEqual(metadata["gamma"]["display_name"], "Gamma League")


if __name__ == "__main__":
    unittest.main()
