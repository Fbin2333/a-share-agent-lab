import unittest

from wyckoff_quant.data.tonghuashun_intraday_probe import (
    analyze_intraday_payload,
)


class TonghuashunIntradayProbeTest(unittest.TestCase):
    def test_analyze_intraday_payload_detects_minute_series(self) -> None:
        result = analyze_intraday_payload(
            entry_id=1,
            request_key="https://mock.10jqka.com.cn/quote/minute/trend?code=600519",
            payload={
                "data": [
                    {"time": "09:31", "price": 1520.0, "volume": 1200},
                    {"time": "09:32", "price": 1521.0, "volume": 800},
                ]
            },
            payload_type="json",
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "minute")
        self.assertIn("minute", result["matched_terms"])

    def test_analyze_intraday_payload_detects_orderbook(self) -> None:
        result = analyze_intraday_payload(
            entry_id=2,
            request_key="https://mock.10jqka.com.cn/quote/depth?code=600519",
            payload={
                "bids": [[1520.0, 800], [1519.5, 1200]],
                "asks": [[1520.5, 600], [1521.0, 900]],
                "buy1": 1520.0,
                "sell1": 1520.5,
            },
            payload_type="json",
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "orderbook")
        self.assertIn(result["confidence"], {"medium", "high"})

    def test_analyze_intraday_payload_detects_ticks(self) -> None:
        result = analyze_intraday_payload(
            entry_id=3,
            request_key="https://mock.10jqka.com.cn/quote/trade/deal?code=600519",
            payload={
                "deals": [
                    {"time": "09:31:03", "price": 1520.0, "volume": 300},
                    {"time": "09:31:06", "price": 1520.2, "volume": 100},
                ]
            },
            payload_type="json",
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "ticks")
        self.assertIn("deal", result["matched_terms"])

    def test_analyze_intraday_payload_ignores_unrelated_payload(self) -> None:
        result = analyze_intraday_payload(
            entry_id=4,
            request_key="https://mock.10jqka.com.cn/base/news/list?code=600519",
            payload={
                "data": [
                    {"title": "测试新闻", "abstract": "只是新闻，不是盘口"},
                ]
            },
            payload_type="json",
        )
        self.assertIsNone(result)

    def test_analyze_intraday_payload_excludes_timeline_news_endpoint(self) -> None:
        result = analyze_intraday_payload(
            entry_id=5,
            request_key="https://flow.10jqka.com.cn/pc/timeline/v1/base/news/17/600519/first/1",
            payload={
                "data": [
                    {"title": "测试新闻", "abstract": "时间线新闻流，不是分时图"},
                ]
            },
            payload_type="json",
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
