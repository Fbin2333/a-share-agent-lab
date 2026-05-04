from __future__ import annotations

import unittest
from unittest.mock import patch

from wyckoff_quant.core.news_sentiment_analyzer import NewsItem, NewsSentimentAnalyzer


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200) -> None:
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")


class NewsSentimentAnalyzerFallbackTest(unittest.TestCase):
    def test_search_news_uses_gnews_when_available(self) -> None:
        analyzer = NewsSentimentAnalyzer(search_provider="gnews")

        with patch.object(
            analyzer,
            "_search_news_via_gnews",
            return_value=[
                NewsItem(
                    title="GNews 新闻",
                    url="https://example.com/gnews",
                    content="gnews result",
                    source="GNews",
                )
            ],
        ) as mocked_gnews, patch.object(
            analyzer,
            "_search_news_via_google_rss",
        ) as mocked_google, patch.object(
            analyzer,
            "_search_news_via_bing_rss",
        ) as mocked_bing:
            results = analyzer.search_news("贵州茅台", num_results=1, time_range="week")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].title, "GNews 新闻")
        mocked_gnews.assert_called_once()
        mocked_google.assert_not_called()
        mocked_bing.assert_not_called()

    def test_search_news_falls_back_to_google_rss_when_gnews_unavailable(self) -> None:
        analyzer = NewsSentimentAnalyzer(search_provider="gnews")

        rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <item>
      <title>测试新闻A</title>
      <link>https://example.com/a</link>
      <description>这是一条利好消息</description>
      <pubDate>Tue, 07 Apr 2026 09:00:00 GMT</pubDate>
      <source url="https://example.com">测试来源</source>
    </item>
    <item>
      <title>测试新闻B</title>
      <link>https://example.com/b</link>
      <description>这是一条中性消息</description>
      <pubDate>Tue, 07 Apr 2026 10:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>"""

        with patch.object(
            analyzer,
            "_search_news_via_gnews",
            side_effect=RuntimeError("gnews unavailable"),
        ), patch("requests.get", return_value=_FakeResponse(rss)) as mocked_get:
            results = analyzer.search_news("贵州茅台", num_results=2, time_range="week")

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].title, "测试新闻A")
        self.assertEqual(results[0].source, "测试来源")
        self.assertIn("news.google.com/rss/search", mocked_get.call_args.args[0])

    def test_search_news_falls_back_to_bing_after_google_error(self) -> None:
        analyzer = NewsSentimentAnalyzer(search_provider="gnews")

        rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <item>
      <title>补救新闻</title>
      <link>https://example.com/fallback</link>
      <description>fallback success</description>
    </item>
  </channel>
</rss>"""

        def fake_get(url, *args, **kwargs):  # type: ignore[no-untyped-def]
            del args
            del kwargs
            if "news.google.com" in url:
                raise RuntimeError("google rss failed")
            return _FakeResponse(rss)

        with patch.object(
            analyzer,
            "_search_news_via_gnews",
            side_effect=RuntimeError("gnews unavailable"),
        ), patch("requests.get", side_effect=fake_get):
            results = analyzer.search_news("平安银行", num_results=1, time_range="week")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].title, "补救新闻")
        self.assertEqual(results[0].source, "Bing News RSS")

    def test_search_stock_news_deduplicates_across_queries(self) -> None:
        analyzer = NewsSentimentAnalyzer(search_provider="gnews")

        duplicate = NewsItem(
            title="重复新闻",
            url="https://example.com/dup",
            content="same",
            source="GNews",
        )
        unique = NewsItem(
            title="独立新闻",
            url="https://example.com/unique",
            content="unique",
            source="GNews",
        )

        with patch.object(
            analyzer,
            "search_news",
            side_effect=[
                [duplicate],
                [duplicate],
                [unique],
            ],
        ):
            results = analyzer.search_stock_news(
                "600519",
                "贵州茅台",
                extra_topics=[],
                num_results=3,
            )

        self.assertEqual(len(results), 2)
        self.assertEqual([item.title for item in results], ["重复新闻", "独立新闻"])

    def test_analyze_stock_strips_exchange_suffix_from_queries(self) -> None:
        analyzer = NewsSentimentAnalyzer(search_provider="gnews")

        with patch.object(
            analyzer,
            "search_news",
            side_effect=[[], [], []],
        ) as mocked_search:
            result = analyzer.analyze_stock("600519.SH", "贵州茅台")

        self.assertEqual(result.news_count, 0)
        self.assertEqual(
            [call.args[0] for call in mocked_search.call_args_list],
            [
                "贵州茅台 600519 股票 利好",
                "贵州茅台 600519 股票 利空",
                "贵州茅台 600519 业绩 订单",
            ],
        )

    def test_analyze_stock_drops_symbol_like_name_from_queries(self) -> None:
        analyzer = NewsSentimentAnalyzer(search_provider="gnews")

        with patch.object(
            analyzer,
            "search_news",
            side_effect=[[], [], []],
        ) as mocked_search:
            result = analyzer.analyze_stock("600519.SH", "600519.SH")

        self.assertEqual(result.news_count, 0)
        self.assertEqual(
            [call.args[0] for call in mocked_search.call_args_list],
            [
                "600519 股票 利好",
                "600519 股票 利空",
                "600519 业绩 订单",
            ],
        )


if __name__ == "__main__":
    unittest.main()
