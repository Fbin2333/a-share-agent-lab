import unittest
from unittest.mock import Mock

from wyckoff_quant.data.tonghuashun_fuyao_quote_provider import (
    FuyaoAuthConfig,
    TonghuashunFuyaoQuoteProvider,
    discover_fuyao_auth_config,
    extract_fuyao_auth_config_from_bundle,
    parse_fuyao_snapshot_item,
    parse_fuyao_trend_item,
    parse_order_queue_payload,
)


class TonghuashunFuyaoQuoteProviderTests(unittest.TestCase):
    def test_extract_fuyao_auth_config_from_bundle_handles_concat_token(self) -> None:
        bundle = """
        const t="token-left";
        const e="token-right";
        const n={id:"hxkline-F10_StockInfoF10_page",token:t+e};
        gn["verifyProjectPermission"](n);
        gn["setProjectMode"]("ChinaCache");
        """

        result = extract_fuyao_auth_config_from_bundle(
            bundle,
            bundle_url="https://s.thsi.cn/mock/briefinfo.js",
        )

        self.assertEqual(result.project_id, "hxkline-F10_StockInfoF10_page")
        self.assertEqual(result.token, "token-lefttoken-right")
        self.assertEqual(result.source_mode, "ChinaCache")
        self.assertEqual(result.discovered_from, "bundle_concat")

    def test_discover_fuyao_auth_config_handles_protocol_relative_bundle(self) -> None:
        html = '<script src="//s.thsi.cn/cd/mock/briefinfo.abc.js"></script>'
        bundle = """
        const t="token-left";
        const e="token-right";
        const n={id:"hxkline-F10_StockInfoF10_page",token:t+e};
        gn["verifyProjectPermission"](n);
        gn["setProjectMode"]("ChinaCache");
        """

        def fetch_text(url: str) -> str:
            if "briefinfo" in url:
                return bundle
            return html

        result = discover_fuyao_auth_config(fetch_text=fetch_text)

        self.assertEqual(result.bundle_url, "https://s.thsi.cn/cd/mock/briefinfo.abc.js")
        self.assertEqual(result.token, "token-lefttoken-right")
        self.assertEqual(result.discovered_from, "bundle_concat")

    def test_parse_fuyao_snapshot_item_maps_common_fields(self) -> None:
        item = {
            "market": "17",
            "code": "600519",
            "delay": False,
            "65541": "intraday",
            "data_fields": ["55", "6", "7", "8", "9", "10", "13", "19", "199112"],
            "value": [[
                "贵州茅台",
                1467.5,
                1467.45,
                1477.41,
                1460.0,
                1462.84,
                2451284,
                3597294800.0,
                -0.3175,
            ]],
        }

        result = parse_fuyao_snapshot_item(item, captured_at="2026-04-16T22:20:00+08:00")

        self.assertEqual(result["symbol"], "600519.SH")
        self.assertEqual(result["name"], "贵州茅台")
        self.assertAlmostEqual(result["price"], 1462.84)
        self.assertAlmostEqual(result["previous_close"], 1467.5)
        self.assertEqual(result["trade_class"], "intraday")

    def test_parse_fuyao_trend_item_computes_incremental_volume(self) -> None:
        item = {
            "market": "17",
            "code": "600519",
            "delay": False,
            "base_price": 1467.5,
            "trade_class": "intraday",
            "data_fields": ["1", "10", "13", "19"],
            "value": [
                [1776303000000, 1467.45, 13100, 19223595],
                [1776303060000, 1464.03, 54200, 79411291],
            ],
        }

        result = parse_fuyao_trend_item(item)

        self.assertEqual(result["symbol"], "600519.SH")
        self.assertEqual(result["point_count"], 2)
        self.assertAlmostEqual(result["points"][0]["minute_volume"], 13100.0)
        self.assertAlmostEqual(result["points"][1]["minute_volume"], 41100.0)
        self.assertAlmostEqual(result["points"][1]["minute_turnover"], 60187696.0)

    def test_parse_order_queue_payload_summarizes_levels(self) -> None:
        payload = {
            "market": "17",
            "code": "600519",
            "orderside": 1,
            "orderlevels": [
                {"orderlevel": 1, "price": 1462.84, "ordersque": [100, 200, 300]},
                {"orderlevel": 2, "price": 1462.83, "ordersque": [500]},
            ],
        }

        result = parse_order_queue_payload(payload, exchange="SH")

        self.assertEqual(result["symbol"], "600519.SH")
        self.assertEqual(result["levels"][0]["order_count"], 3)
        self.assertEqual(result["levels"][0]["queued_volume"], 600)
        self.assertEqual(result["levels"][1]["queued_volume"], 500)

    def test_get_quotes_uses_snapshot_batch(self) -> None:
        provider = TonghuashunFuyaoQuoteProvider(
            auth_config=FuyaoAuthConfig(
                project_id="hxkline-F10_StockInfoF10_page",
                token="mock-token",
            ),
            auto_discover_auth=False,
        )
        provider._post_json = Mock(
            return_value={
                "status_code": 0,
                "data": {
                    "quote_data": [
                        {
                            "market": "17",
                            "code": "600519",
                            "delay": False,
                            "65541": "intraday",
                            "data_fields": [
                                "55",
                                "6",
                                "7",
                                "8",
                                "9",
                                "10",
                                "13",
                                "19",
                                "199112",
                                "264648",
                            ],
                            "value": [[
                                "贵州茅台",
                                1467.5,
                                1467.45,
                                1477.41,
                                1460.0,
                                1462.84,
                                2451284,
                                3597294800.0,
                                -0.3175,
                                -4.66,
                            ]],
                        }
                    ]
                },
            }
        )

        quotes = provider.get_quotes(["600519"])

        self.assertIn("600519.SH", quotes)
        self.assertEqual(quotes["600519.SH"]["name"], "贵州茅台")
        self.assertAlmostEqual(quotes["600519.SH"]["price"], 1462.84)
        self.assertAlmostEqual(quotes["600519.SH"]["change_amount"], -4.66)


if __name__ == "__main__":
    unittest.main()
