from __future__ import annotations

import inspect
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.data import TonghuashunScreenerProvider
from wyckoff_quant.data.a_share_quote_provider import normalize_a_share_symbol
from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider
from wyckoff_quant.data.tdx_day_parser import parse_day_file
from wyckoff_quant.interfaces.ai_main_selection import run_ai_main_selection_command
from wyckoff_quant.interfaces.ai_stock_context import get_ai_stock_context


class CrossProjectDependencyContractTest(unittest.TestCase):
    def test_ai_hedge_fund_public_imports_remain_available(self) -> None:
        self.assertTrue(callable(TonghuashunScreenerProvider))
        self.assertTrue(callable(EastmoneyProvider))
        self.assertTrue(callable(get_ai_stock_context))
        self.assertTrue(callable(run_ai_main_selection_command))
        self.assertTrue(Path(DEFAULT_RUNTIME_ROOT).parts[-2:] == ("runtime", "selection_agents"))

    def test_normalize_a_share_symbol_keeps_three_value_contract(self) -> None:
        code, exchange, symbol = normalize_a_share_symbol("600519")

        self.assertEqual(code, "600519")
        self.assertEqual(exchange, "SH")
        self.assertEqual(symbol, "600519.SH")

        code, exchange, symbol = normalize_a_share_symbol("BJ430047")
        self.assertEqual((code, exchange, symbol), ("430047", "BJ", "430047.BJ"))

    def test_eastmoney_daily_kline_shape_matches_external_backend_contract(self) -> None:
        provider = EastmoneyProvider()
        payload = {
            "data": {
                "klines": [
                    "2026-04-30,10.00,10.20,10.50,9.80,123456,1000000.00,7.00,2.00,0.20,1.23"
                ]
            }
        }

        with patch.object(provider, "_fetch_json", return_value=payload):
            rows = provider.get_daily_kline("600519.SH", days=1)

        self.assertEqual(
            rows,
            [
                {
                    "date": "2026-04-30",
                    "open": 10.0,
                    "close": 10.2,
                    "high": 10.5,
                    "low": 9.8,
                    "volume": 123456.0,
                    "turnover_rate": 1.23,
                    "change_pct": 2.0,
                }
            ],
        )

    def test_tonghuashun_lookup_codes_keeps_candidate_shape(self) -> None:
        provider = TonghuashunScreenerProvider(max_retries=1, retry_delay=0.0)
        payload = {
            "errorcode": 0,
            "result": {
                "total": 1,
                "data": ["600519.17"],
            },
        }

        with patch.object(provider, "_fetch_json", return_value=payload):
            result = provider.lookup_codes("贵州茅台")

        self.assertEqual(result["interface_version"], "ths-screener/v1")
        self.assertEqual(result["source"], "tonghuashun_code_lookup")
        self.assertEqual(result["total"], 1)
        self.assertEqual(
            result["candidates"][0],
            {
                "rank": 1,
                "code": "600519",
                "market_raw": "17",
                "market_label": "沪市A股",
                "exchange": "SH",
                "symbol": "600519.SH",
                "name": None,
                "query": "贵州茅台",
            },
        )

    def test_ai_stock_context_accepts_external_keyword_contract(self) -> None:
        signature = inspect.signature(get_ai_stock_context)

        self.assertIn("refresh_ui", signature.parameters)
        self.assertIn("include_probe_result", signature.parameters)
        self.assertIn("runtime_root", signature.parameters)

    def test_analyze_single_stock_action_dispatch_keeps_external_payload_shape(self) -> None:
        class DummyOrchestrator:
            def analyze_single_stock(self, **kwargs):  # type: ignore[no-untyped-def]
                self.kwargs = kwargs
                return {
                    "interface_version": "selection-agents-single-stock/v1",
                    "stock": {"code": "600519", "name": "贵州茅台"},
                    "summary": {"stance": "watch"},
                    "results": [],
                }

        orchestrator = DummyOrchestrator()

        result = run_ai_main_selection_command(
            {
                "action": "analyze_single_stock",
                "stock": {"code": "600519", "name": "贵州茅台"},
                "trade_date": "2026-04-30",
                "agent_ids": ["wyckoff", "chan", "wkfnew", "chain"],
            },
            runtime_root=DEFAULT_RUNTIME_ROOT,
            orchestrator=orchestrator,  # type: ignore[arg-type]
        )

        self.assertEqual(result["action"], "analyze_single_stock")
        self.assertEqual(result["stock"]["code"], "600519")
        self.assertEqual(result["summary"], {"stance": "watch"})
        self.assertEqual(result["results"], [])
        self.assertEqual(orchestrator.kwargs["trade_date"], "2026-04-30")
        self.assertEqual(orchestrator.kwargs["agent_ids"], ["wyckoff", "chan", "wkfnew", "chain"])

    def test_tdx_day_parser_keeps_cache_bar_schema_for_external_readers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            day_path = Path(tmp) / "sh600519.DAY"
            day_path.write_bytes(
                struct.pack(
                    "<iiiiifii",
                    20260430,
                    1000,
                    1050,
                    980,
                    1020,
                    123456.0,
                    100,
                    0,
                )
            )

            bars = parse_day_file(day_path)

        self.assertEqual(
            bars,
            [
                {
                    "date": "2026-04-30",
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.8,
                    "close": 10.2,
                    "volume": 100,
                    "amount": 123456.0,
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
