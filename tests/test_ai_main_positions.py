from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider
from wyckoff_quant.interfaces.ai_main_positions import (
    SCOPE_ALL,
    SCOPE_MAIN,
    build_ai_main_positions_context,
)


def fake_list_agents(*, runtime_root: str | Path, include_shadow: bool = True) -> dict[str, object]:
    del runtime_root
    agents = [
        {
            "agent_id": "wyckoff",
            "display_name": "wyckoff",
            "mechanism": "wyckoff",
            "is_shadow": False,
        },
        {
            "agent_id": "chan",
            "display_name": "chan",
            "mechanism": "chan",
            "is_shadow": False,
        },
        {
            "agent_id": "wkfnew",
            "display_name": "wkfnew",
            "mechanism": "wkfnew",
            "is_shadow": False,
        },
        {
            "agent_id": "duanxian-king",
            "display_name": "duanxian-king",
            "mechanism": "duanxian_king",
            "is_shadow": False,
        },
        {
            "agent_id": "chain",
            "display_name": "资讯流主策",
            "mechanism": "chain",
            "is_shadow": False,
        },
        {
            "agent_id": "pankou",
            "display_name": "盘口解密主策",
            "mechanism": "pankou",
            "is_shadow": False,
        },
        {
            "agent_id": "zihan",
            "display_name": "子涵主策",
            "mechanism": "zihan_reversal",
            "is_shadow": False,
        },
        {
            "agent_id": "oversold-hammer",
            "display_name": "超跌锤子主策",
            "mechanism": "oversold_hammer_reversal",
            "is_shadow": False,
        },
        {
            "agent_id": "oversold-engulf",
            "display_name": "超跌吞没主策",
            "mechanism": "oversold_engulf_reversal",
            "is_shadow": False,
        },
        {
            "agent_id": "stopping-volume-reversal",
            "display_name": "止跌放量主策",
            "mechanism": "stopping_volume_reversal",
            "is_shadow": False,
        },
        {
            "agent_id": "ma5-reclaim-reversal",
            "display_name": "五日线收复主策",
            "mechanism": "ma5_reclaim_reversal",
            "is_shadow": False,
        },
        {
            "agent_id": "oversold-gap-reversal",
            "display_name": "跳空反包主策",
            "mechanism": "oversold_gap_reversal",
            "is_shadow": False,
        },
        {
            "agent_id": "nirvana",
            "display_name": "涅槃主策",
            "mechanism": "nirvana_master_strategy_auto_v1",
            "is_shadow": False,
        },
        {
            "agent_id": "douyin-elite-signal",
            "display_name": "抖音高手信号主策",
            "mechanism": "douyin_elite_signal_v1",
            "is_shadow": False,
        },
        {
            "agent_id": "wyckoff_shadow_strict_open",
            "display_name": "wyckoff_shadow_strict_open",
            "mechanism": "wyckoff_shadow_strict_open",
            "is_shadow": True,
        },
    ]
    if not include_shadow:
        agents = [item for item in agents if not item["is_shadow"]]
    return {"agents": agents}


class AiMainPositionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tempdir.name) / "state.json"
        self.runtime_root = Path(self.tempdir.name) / "selection_agents"
        self.current_time = datetime.fromisoformat("2026-04-17T10:00:00+08:00")
        self.quote_provider = StaticQuoteProvider(
            {
                "600519.SH": {
                    "price": 110.0,
                    "name": "贵州茅台",
                    "as_of": "2026-04-17T10:00:00+08:00",
                },
                "000001.SZ": {
                    "price": 12.0,
                    "name": "平安银行",
                    "as_of": "2026-04-17T10:00:00+08:00",
                },
            }
        )
        self.engine = PaperTradingEngine(
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            now_provider=lambda: self.current_time,
            enforce_fresh_quotes=False,
        )
        for strategy_id in ("wyckoff", "chain", "manual_v1"):
            self.engine.handle_command(
                {
                    "action": "configure_strategy",
                    "strategy_id": strategy_id,
                    "display_name": strategy_id,
                    "mechanism": strategy_id,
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
                "strategy_id": "wyckoff",
                "symbol": "600519",
                "quantity": 100,
            }
        )
        self.engine.handle_command(
            {
                "action": "buy",
                "strategy_id": "chain",
                "symbol": "000001",
                "quantity": 100,
            }
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_main_scope_includes_missing_registered_strategies(self) -> None:
        result = build_ai_main_positions_context(
            scope=SCOPE_MAIN,
            state_path=self.state_path,
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )
        self.assertEqual(result["summary"]["requested_strategy_count"], 14)
        self.assertEqual(result["summary"]["configured_strategy_count"], 2)
        self.assertEqual(result["summary"]["missing_strategy_count"], 12)
        self.assertIn("duanxian-king", result["summary"]["missing_strategy_ids"])
        self.assertIn("pankou", result["summary"]["missing_strategy_ids"])
        self.assertIn("zihan", result["summary"]["missing_strategy_ids"])
        self.assertIn("oversold-hammer", result["summary"]["missing_strategy_ids"])
        self.assertIn("nirvana", result["summary"]["missing_strategy_ids"])
        self.assertIn("douyin-elite-signal", result["summary"]["missing_strategy_ids"])
        self.assertEqual(len(result["strategies"]), 14)
        self.assertIn("未建账户", result["delivery_text"])
        self.assertIn("主策五号·短线王 (duanxian-king) | 未建模拟盘账户", result["formatted_text"])
        self.assertIn("主策六号·盘口解密 (pankou) | 未建模拟盘账户", result["formatted_text"])
        self.assertIn("主策七号·子涵反转 (zihan) | 未建模拟盘账户", result["formatted_text"])
        self.assertIn("主策八号·超跌锤子 (oversold-hammer) | 未建模拟盘账户", result["formatted_text"])
        self.assertIn("主策十三号·涅槃 (nirvana) | 未建模拟盘账户", result["formatted_text"])
        self.assertIn("主策十四号·抖音高手 (douyin-elite-signal) | 未建模拟盘账户", result["formatted_text"])

    def test_missing_state_path_read_does_not_create_lock_or_parent(self) -> None:
        missing_state_path = Path(self.tempdir.name) / "missing" / "state.json"

        result = build_ai_main_positions_context(
            scope=SCOPE_MAIN,
            state_path=missing_state_path,
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(result["summary"]["configured_strategy_count"], 0)
        self.assertFalse(missing_state_path.exists())
        self.assertFalse(missing_state_path.with_name("state.json.lock").exists())
        self.assertFalse(missing_state_path.parent.exists())

    def test_malformed_state_read_degrades_without_locking(self) -> None:
        malformed_state_path = Path(self.tempdir.name) / "malformed-state.json"
        malformed_state_path.write_text("{", encoding="utf-8")

        result = build_ai_main_positions_context(
            scope=SCOPE_MAIN,
            state_path=malformed_state_path,
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(result["summary"]["configured_strategy_count"], 0)
        self.assertFalse(malformed_state_path.with_name("malformed-state.json.lock").exists())

    def test_all_scope_shows_existing_state_only_accounts(self) -> None:
        result = build_ai_main_positions_context(
            scope=SCOPE_ALL,
            state_path=self.state_path,
            runtime_root=self.runtime_root,
            quote_provider=self.quote_provider,
            list_agents_fn=fake_list_agents,
        )
        self.assertEqual(result["summary"]["requested_strategy_count"], 3)
        strategy_ids = [item["strategy_id"] for item in result["strategies"]]
        self.assertIn("manual_v1", strategy_ids)
        manual_entry = next(item for item in result["strategies"] if item["strategy_id"] == "manual_v1")
        self.assertEqual(manual_entry["registration_status"], "state_only")
        self.assertTrue(manual_entry["exists"])
        self.assertIn("当前全部模拟盘账户", result["delivery_text"])


if __name__ == "__main__":
    unittest.main()
