import unittest

from wyckoff_quant.data.tonghuashun_native_quote_config import (
    build_tonghuashun_native_quote_config,
    parse_hxpassport,
    parse_server_clusters,
)


class TonghuashunNativeQuoteConfigTests(unittest.TestCase):
    def test_parse_hxpassport_extracts_fields(self) -> None:
        raw = (
            "account=mx_453900762|level2=255|ver=macpro_5.2.2|"
            "M_hqdns=maczhuhq1.123ths.com:9602:16;32;144;:,"
            "macfunction1.123ths.com:9605:search;wencai;block;realorder;:|"
            "M_wg=106.14.65.90:9601:calcprice;calcext;realorder;:"
            "122.9.184.31-9601-hwy-ag-elb1:aly-ag-elb2:1:310000|"
        )

        fields = parse_hxpassport(raw)

        self.assertEqual(fields["account"], "mx_453900762")
        self.assertEqual(fields["level2"], "255")
        self.assertEqual(fields["ver"], "macpro_5.2.2")
        self.assertIn("realorder", fields["M_hqdns"])

    def test_parse_server_clusters_handles_backups(self) -> None:
        raw = (
            "macfunction1.123ths.com:9605:search;wencai;block;realorder;:"
            "112.17.10.236-8602-sqyd236-push#121.52.252.36-8602-sqlt190-push:"
            "function-node:1:310000"
        )

        clusters = parse_server_clusters(raw)

        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(cluster["primary_host"], "macfunction1.123ths.com")
        self.assertEqual(cluster["port"], 9605)
        self.assertEqual(
            cluster["capabilities"],
            ["search", "wencai", "block", "realorder"],
        )
        self.assertEqual(cluster["label"], "function-node")
        self.assertEqual(len(cluster["backup_nodes"]), 2)
        self.assertEqual(cluster["backup_nodes"][0]["host"], "112.17.10.236")

    def test_build_config_flags_native_quote_capabilities(self) -> None:
        preferences = {
            "AppVersion": "5.2.2",
            "TradeStallsState": 5,
            "HX_MAC_USERDEFAULTS_KEY_DRAWLINEOPEN_FENSHI": 0,
            "HXPassport": (
                "account=mx_453900762|level2=255|pro=同花顺Mac至尊版|ver=macpro_5.2.2|"
                "MarketCode=16;32;144;96;|"
                "M_hq=121.52.252.93:8601:16;32;144;:60.204.185.3-8601-hwy-e:quote:1:11|"
                "M_hqdns=maczhuhq1.123ths.com:9602:16;32;144;:,"
                "macfunction1.123ths.com:9605:search;wencai;block;realorder;:|"
                "M_wg=106.14.65.90:9601:calcprice;calcext;realorder;:"
                "122.9.184.31-9601-hwy-ag-elb1:wg-quote:1:310000|"
            ),
            "searchHistoryArrayKey": ["600519|贵州茅台|USHA|"],
            "个股PanKouHangQingViewController": "{{0, 0}, {341, 88}}",
            "个股MiniTrendChartContainerController": "{{0, 0}, {311, 434}}",
        }

        result = build_tonghuashun_native_quote_config(preferences)

        self.assertTrue(result["has_level2_entitlement"])
        self.assertTrue(result["supports_realorder"])
        self.assertTrue(result["supports_calcprice"])
        self.assertIn("search", result["discovered_services"])
        self.assertEqual(result["hq_clusters"][0]["port"], 8601)
        self.assertEqual(result["search_history"][0]["code"], "600519")
        self.assertGreaterEqual(len(result["module_hints"]), 2)


if __name__ == "__main__":
    unittest.main()
