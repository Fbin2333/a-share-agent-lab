import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from wyckoff_quant.data.a_share_quote_provider import StaticQuoteProvider
from wyckoff_quant.interfaces.ai_stock_context import get_ai_stock_context


class FakeTonghuashunLocalProvider:
    def probe(self, code: str, **_: object) -> dict:
        return {
            "code": code,
            "captured_at": "2026-04-16T23:30:00+08:00",
            "resolved_stock": {
                "name": "贵州茅台",
                "market": "USHA",
                "market_label": "沪市A股",
                "source": "search_history",
            },
            "highlight_tags": [
                {
                    "tag_name": "强势突破",
                    "type": "shape",
                    "is_bull": 3,
                    "query": "涨停后放量",
                    "abstract": "走势偏强",
                }
            ],
            "latest_news": [
                {
                    "title": "测试新闻",
                    "tag": "新闻",
                    "local_time": "2026-04-16 14:00",
                    "abstract": "摘要",
                    "url": "https://example.com/news",
                }
            ],
            "latest_notices": [],
            "meta": {
                "provider": "tonghuashun_local",
                "refresh_ui": False,
                "segment": None,
                "cache_entry_count": 3,
            },
        }


class FakeIntradayQuoteProvider:
    def capture_intraday_bundle(self, symbol: str, *, include_order_queue: bool = True) -> dict:
        self.last_symbol = symbol
        self.last_include_order_queue = include_order_queue
        return {
            "symbol": symbol,
            "source": "tonghuashun_fuyao_bundle",
            "auth": {
                "source_mode": "ChinaCache",
                "discovered_from": "bundle_concat",
                "bundle_url": "https://s.thsi.cn/mock/briefinfo.js",
            },
            "snapshot": {
                "items": [
                    {
                        "symbol": symbol,
                        "name": "贵州茅台",
                        "price": 1462.84,
                        "previous_close": 1467.5,
                        "open_price": 1467.45,
                        "high": 1477.41,
                        "low": 1460.0,
                        "percent_change": -0.3175,
                        "source": "tonghuashun_fuyao_snapshot",
                    }
                ]
            },
            "trend": {
                "point_count": 3,
                "base_price": 1467.5,
                "points": [
                    {
                        "as_of": "2026-04-16T09:30:00+08:00",
                        "price": 1467.45,
                        "minute_volume": 13100.0,
                        "minute_turnover": 19223595.0,
                        "cumulative_volume": 13100.0,
                        "cumulative_turnover": 19223595.0,
                    },
                    {
                        "as_of": "2026-04-16T09:31:00+08:00",
                        "price": 1464.03,
                        "minute_volume": 41100.0,
                        "minute_turnover": 60187696.0,
                        "cumulative_volume": 54200.0,
                        "cumulative_turnover": 79411291.0,
                    },
                    {
                        "as_of": "2026-04-16T15:00:00+08:00",
                        "price": 1462.84,
                        "minute_volume": 64130.0,
                        "minute_turnover": 9381190.0,
                        "cumulative_volume": 2451284.0,
                        "cumulative_turnover": 3597294800.0,
                    },
                ],
            },
            "buy_queue": {
                "side": "buy",
                "levels": [
                    {
                        "level": 1,
                        "price": 1462.84,
                        "order_count": 1,
                        "queued_volume": 134218298,
                    }
                ],
            },
            "sell_queue": {
                "side": "sell",
                "levels": [
                    {
                        "level": 1,
                        "price": 1463.0,
                        "order_count": 1,
                        "queued_volume": 200,
                    }
                ],
            },
            "price_queue": {
                "price": 1462.84,
                "exact_order_count": 1,
                "exact_queued_volume": 134218298,
            },
        }


class AiStockContextTests(unittest.TestCase):
    def test_get_ai_stock_context_includes_realtime_quote(self) -> None:
        realtime_provider = StaticQuoteProvider(
            {
                "600519.SH": {
                    "price": 1462.84,
                    "previous_close": 1467.5,
                    "open_price": 1467.45,
                    "high": 1477.41,
                    "low": 1460.0,
                    "percent_change": -0.3175,
                    "source": "fuyao_mock",
                }
            }
        )

        context = get_ai_stock_context(
            "600519",
            provider=FakeTonghuashunLocalProvider(),
            refresh_ui=False,
            include_intraday_quote=False,
            include_realtime_quote=True,
            realtime_quote_provider=realtime_provider,
        )

        self.assertEqual(context["realtime_quote"]["price"], 1462.84)
        self.assertEqual(context["realtime_quote"]["source"], "fuyao_mock")
        self.assertIn("实时行情:", context["prompt_context"])
        self.assertIn("现价 1462.84", context["prompt_context"])

    def test_get_ai_stock_context_includes_intraday_quote(self) -> None:
        intraday_provider = FakeIntradayQuoteProvider()

        context = get_ai_stock_context(
            "600519",
            provider=FakeTonghuashunLocalProvider(),
            refresh_ui=False,
            intraday_quote_provider=intraday_provider,
            include_intraday_quote=True,
        )

        self.assertEqual(intraday_provider.last_symbol, "600519.SH")
        self.assertTrue(intraday_provider.last_include_order_queue)
        self.assertEqual(context["realtime_quote"]["source"], "tonghuashun_fuyao_snapshot")
        self.assertEqual(context["intraday_quote"]["trend"]["point_count"], 3)
        self.assertEqual(context["intraday_quote"]["buy_queue"]["best_price"], 1462.84)
        self.assertEqual(context["intraday_quote"]["sell_queue"]["best_price"], 1463.0)
        self.assertIn("盘中结构:", context["prompt_context"])
        self.assertIn("买一 1462.84", context["prompt_context"])

    def test_runtime_indicators_are_added_to_context(self) -> None:
        def make_bars(start_close: float) -> list[dict]:
            bars: list[dict] = []
            previous = start_close
            for idx in range(65):
                close = round(previous * (1.01 if idx % 4 != 0 else 0.997), 2)
                high = round(close * 1.02, 2)
                low = round(close * 0.98, 2)
                open_price = round((high + low) / 2, 2)
                bars.append(
                    {
                        "date": f"2026-03-{idx + 1:02d}",
                        "open": open_price,
                        "close": close,
                        "high": high,
                        "low": low,
                        "volume": 100_000 + idx * 5_000,
                        "turnover_rate": 0.03 + idx * 0.002,
                        "change_pct": round((close / previous - 1.0) * 100.0, 4),
                    }
                )
                previous = close
            return bars

        stock_bars = make_bars(10.0)
        fund_flow = [
            {"date": bar["date"], "main_net_inflow": 1_000_000 + index * 50_000}
            for index, bar in enumerate(stock_bars)
        ]
        benchmark_bars = make_bars(9.5)

        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir)
            benchmark_path = runtime_root / "market_cache" / "tdx" / "kline" / "000001.json"
            benchmark_path.parent.mkdir(parents=True, exist_ok=True)
            benchmark_path.write_text(
                __import__("json").dumps({"bars": benchmark_bars}, ensure_ascii=False),
                encoding="utf-8",
            )

            with patch(
                "wyckoff_quant.core.operator_behavior_detector.OperatorBehaviorDetector.load_from_cache",
                return_value=(stock_bars, fund_flow),
            ), patch(
                "wyckoff_quant.core.sector_sentiment_cycle.SectorSentimentCycleDetector.load_from_cache",
                return_value=[{"sector_name": "军工"}],
            ), patch(
                "wyckoff_quant.core.sector_sentiment_cycle.SectorSentimentCycleDetector.analyze_batch",
                return_value=[
                    {
                        "sector_name": "军工",
                        "sector_type": "concept",
                        "current_stage": "AWAKENING",
                        "heat_score": 88,
                        "limit_up_count": 3,
                        "change_pct": 2.1,
                    }
                ],
            ):
                context = get_ai_stock_context(
                    "600519",
                    provider=FakeTonghuashunLocalProvider(),
                    refresh_ui=False,
                    include_intraday_quote=False,
                    include_realtime_quote=False,
                    runtime_root=runtime_root,
                )

        self.assertIsNotNone(context["turnover_cost"])
        self.assertIsNotNone(context["volume_price"])
        self.assertIsNotNone(context["distribution_warning"])
        self.assertIsNotNone(context["relative_strength"])
        self.assertIn("换手成本迁移:", context["prompt_context"])
        self.assertIn("量价确认:", context["prompt_context"])
        self.assertIn("出货预警:", context["prompt_context"])
        self.assertIn("相对强弱:", context["prompt_context"])


if __name__ == "__main__":
    unittest.main()
