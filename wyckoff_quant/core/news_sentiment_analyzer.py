"""
Wyckoff Quant - 新闻情绪分析器 (News Sentiment Analyzer)
集成 GNews + RSS fallback + LLM/规则情绪分析，为选股提供情绪面维度。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

try:
    from gnews import GNews
except Exception:  # pragma: no cover - handled at runtime and in tests via mocks
    GNews = None

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


GOOGLE_RSS_URL = "https://news.google.com/rss/search"
BING_RSS_URL = "https://www.bing.com/news/search"
DEFAULT_NEWS_PROVIDER = "gnews"
DEFAULT_GNEWS_LANGUAGE = "zh"
DEFAULT_GNEWS_COUNTRY = "CN"
DEFAULT_TIMEOUT_SECONDS = 8.0
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0 Safari/537.36"
)


@dataclass
class NewsItem:
    """新闻条目"""

    title: str
    url: str
    content: str
    published_date: Optional[str] = None
    source: str = ""


@dataclass
class SentimentResult:
    """情绪分析结果"""

    stock_code: str
    stock_name: str
    sentiment_score: float
    sentiment_label: str
    confidence: float
    summary: str
    key_points: List[str]
    risk_signals: List[str]
    opportunity_signals: List[str]
    news_count: int
    analyzed_at: str


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _time_range_to_days(time_range: str) -> int | None:
    mapping = {"day": 1, "week": 7, "month": 30, "year": 365}
    return mapping.get((time_range or "").strip().lower())


def _strip_html(text: str) -> str:
    if not text:
        return ""
    return BeautifulSoup(text, "html.parser").get_text(" ", strip=True)


def _normalize_stock_code_for_search(stock_code: str) -> str:
    text = str(stock_code or "").strip().upper()
    if not text:
        return ""
    if "." in text:
        text = text.split(".", 1)[0]
    digits = "".join(ch for ch in text if ch.isdigit())
    return digits or text


def _normalize_stock_name_for_search(stock_name: str, stock_code: str) -> str:
    name = str(stock_name or "").strip()
    if not name:
        return ""
    normalized_code = _normalize_stock_code_for_search(stock_code)
    normalized_name_code = _normalize_stock_code_for_search(name)
    upper_name = name.upper()
    if upper_name.endswith((".SH", ".SZ")):
        return ""
    if normalized_name_code and normalized_name_code == normalized_code and name != normalized_code:
        return ""
    return name


class NewsSentimentAnalyzer:
    """
    新闻情绪分析器

    第一性原则下，这里真正需要的是“稳定的新闻搜索接口”，而不是本地搜索服务本身。
    所以默认改为：
    1. GNews（GitHub: ranahaani/GNews）
    2. Google News RSS fallback
    3. Bing News RSS fallback
    """

    def __init__(
        self,
        llm_provider: str = "kimi",
        search_provider: str | None = None,
        gnews_language: str | None = None,
        gnews_country: str | None = None,
        timeout: float | None = None,
    ):
        """
        Args:
            llm_provider: LLM提供商 (kimi/openai/deepseek)
            search_provider: gnews/google_rss/bing_rss/rss/auto
            gnews_language: GNews 语言，例如 zh / en
            gnews_country: GNews 国家，例如 CN / US
            timeout: 搜索请求超时秒数
        """
        self.llm_provider = llm_provider
        self.search_provider = (
            search_provider or os.getenv("NEWS_SEARCH_PROVIDER", DEFAULT_NEWS_PROVIDER)
        ).strip().lower()
        self.gnews_language = gnews_language or os.getenv(
            "GNEWS_LANGUAGE",
            DEFAULT_GNEWS_LANGUAGE,
        )
        self.gnews_country = gnews_country or os.getenv(
            "GNEWS_COUNTRY",
            DEFAULT_GNEWS_COUNTRY,
        )
        self.timeout = float(os.getenv("NEWS_SEARCH_TIMEOUT", timeout or DEFAULT_TIMEOUT_SECONDS))
        self.verify_tls = _env_bool("NEWS_SEARCH_VERIFY_TLS", True)
        self.user_agent = os.getenv("NEWS_SEARCH_USER_AGENT", DEFAULT_USER_AGENT)
        self._gnews_available = GNews is not None
        if self._gnews_available:
            logger.info(
                "新闻搜索使用 GNews: language=%s country=%s",
                self.gnews_language,
                self.gnews_country,
            )
        else:
            logger.warning("未检测到 gnews，新闻搜索将直接回退到 RSS。")

    def search_news(
        self,
        query: str,
        num_results: int = 10,
        time_range: str = "week",
    ) -> List[NewsItem]:
        """
        搜索新闻。

        默认先走 GNews；失败后依次回退到 Google News RSS、Bing News RSS。
        """
        query = str(query or "").strip()
        if not query:
            return []

        providers = self._build_provider_chain()
        errors: list[str] = []
        for provider_name, provider in providers:
            try:
                results = provider(query, num_results=num_results, time_range=time_range)
            except Exception as exc:
                errors.append(f"{provider_name}: {exc}")
                logger.warning("新闻搜索 provider=%s 失败: %s", provider_name, exc)
                continue
            if results:
                logger.info(
                    "搜索 '%s' 获得 %s 条新闻，provider=%s",
                    query,
                    len(results),
                    provider_name,
                )
                return self._dedupe_news_items(results)[:num_results]
        if errors:
            logger.warning("搜索 '%s' 全部 provider 失败: %s", query, " | ".join(errors))
        return []

    def search_stock_news(
        self,
        stock_code: str,
        stock_name: str,
        *,
        extra_topics: Optional[List[str]] = None,
        num_results: int = 10,
        time_range: str = "week",
    ) -> List[NewsItem]:
        """按股票名、代码和可选主题聚合搜索新闻。"""
        normalized_code = _normalize_stock_code_for_search(stock_code)
        normalized_name = _normalize_stock_name_for_search(stock_name, stock_code)
        search_target = " ".join(
            part for part in [normalized_name, normalized_code] if part
        ).strip()
        queries = [
            f"{search_target} 股票".strip(),
            f"{search_target} 公告".strip(),
            f"{search_target} 业绩".strip(),
        ]
        for topic in extra_topics or []:
            topic_text = str(topic or "").strip()
            if topic_text:
                queries.append(f"{search_target} {topic_text}".strip())

        all_news: list[NewsItem] = []
        for query in queries:
            remaining = max(1, min(4, num_results - len(all_news)))
            all_news.extend(
                self.search_news(query, num_results=remaining, time_range=time_range)
            )
            deduped = self._dedupe_news_items(all_news)
            all_news = deduped
            if len(all_news) >= num_results:
                break
        return all_news[:num_results]

    def analyze_sentiment(
        self,
        stock_code: str,
        stock_name: str,
        news_list: List[NewsItem],
    ) -> SentimentResult:
        """
        分析新闻情绪。
        """
        if not news_list:
            return SentimentResult(
                stock_code=stock_code,
                stock_name=stock_name,
                sentiment_score=0.0,
                sentiment_label="无数据",
                confidence=0.0,
                summary="未找到相关新闻",
                key_points=[],
                risk_signals=[],
                opportunity_signals=[],
                news_count=0,
                analyzed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )

        news_text = "\n\n".join(
            f"{index + 1}. {news.title}\n{news.content[:200]}..."
            for index, news in enumerate(news_list[:10])
        )

        sentiment_score, sentiment_label, summary, key_points, risks, opportunities = (
            self._llm_analyze(stock_name, news_text)
        )

        return SentimentResult(
            stock_code=stock_code,
            stock_name=stock_name,
            sentiment_score=sentiment_score,
            sentiment_label=sentiment_label,
            confidence=0.75,
            summary=summary,
            key_points=key_points,
            risk_signals=risks,
            opportunity_signals=opportunities,
            news_count=len(news_list),
            analyzed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    def _llm_analyze(self, stock_name: str, news_text: str) -> Tuple:
        """
        LLM情绪分析（简化版，实际应调用模型 API）。
        """
        positive_words = [
            "利好",
            "增长",
            "盈利",
            "突破",
            "上涨",
            "增持",
            "回购",
            "订单",
            "合作",
            "中标",
            "扩张",
            "创新",
            "领先",
            "优势",
            "强劲",
            "超预期",
        ]
        negative_words = [
            "利空",
            "亏损",
            "下跌",
            "减持",
            "退市",
            "违规",
            "调查",
            "风险",
            "下滑",
            "萎缩",
            "违约",
            "裁员",
            "停产",
            "不及预期",
        ]

        pos_count = sum(1 for word in positive_words if word in news_text)
        neg_count = sum(1 for word in negative_words if word in news_text)
        total = pos_count + neg_count

        if total == 0:
            sentiment_score = 0.0
            sentiment_label = "中性"
        else:
            sentiment_score = (pos_count - neg_count) / total
            if sentiment_score > 0.5:
                sentiment_label = "强烈利好"
            elif sentiment_score > 0.2:
                sentiment_label = "利好"
            elif sentiment_score < -0.5:
                sentiment_label = "强烈利空"
            elif sentiment_score < -0.2:
                sentiment_label = "利空"
            else:
                sentiment_label = "中性"

        summary = f"近一周关于{stock_name}的新闻中，"
        if pos_count > neg_count:
            summary += f"正面消息({pos_count}处)多于负面({neg_count}处)，整体偏向积极。"
        elif neg_count > pos_count:
            summary += f"负面消息({neg_count}处)多于正面({pos_count}处)，需谨慎关注。"
        else:
            summary += "正负面消息平衡，市场情绪中性。"

        key_points = []
        for line in news_text.split("\n")[:3]:
            if line.strip() and not line.startswith("http"):
                key_points.append(line.strip()[:50])

        risks = [word for word in negative_words if word in news_text][:3]
        opportunities = [word for word in positive_words if word in news_text][:3]

        return sentiment_score, sentiment_label, summary, key_points, risks, opportunities

    def analyze_stock(
        self,
        stock_code: str,
        stock_name: str,
        time_range: str = "week",
    ) -> SentimentResult:
        """分析单只股票的新闻情绪（一站式）。"""
        normalized_code = _normalize_stock_code_for_search(stock_code)
        normalized_name = _normalize_stock_name_for_search(stock_name, stock_code)
        search_target = " ".join(
            part for part in [normalized_name, normalized_code] if part
        ).strip()
        queries = [
            f"{search_target} 股票 利好".strip(),
            f"{search_target} 股票 利空".strip(),
            f"{search_target} 业绩 订单".strip(),
        ]

        all_news: list[NewsItem] = []
        for query in queries:
            all_news.extend(self.search_news(query, num_results=5, time_range=time_range))

        unique_news = self._dedupe_news_items(all_news)
        return self.analyze_sentiment(stock_code, stock_name, unique_news)

    def get_sentiment_score_for_screening(self, stock_code: str, stock_name: str) -> float:
        """为选股系统提供的情绪评分接口。"""
        result = self.analyze_stock(stock_code, stock_name)
        return result.sentiment_score

    def _build_provider_chain(self):
        gnews = ("gnews", self._search_news_via_gnews)
        google = ("google_rss", self._search_news_via_google_rss)
        bing = ("bing_rss", self._search_news_via_bing_rss)
        if self.search_provider == "gnews":
            return [gnews, google, bing]
        if self.search_provider == "google_rss":
            return [google, bing]
        if self.search_provider == "bing_rss":
            return [bing]
        if self.search_provider == "rss":
            return [google, bing]
        return [gnews, google, bing]

    def _search_news_via_gnews(
        self,
        query: str,
        *,
        num_results: int,
        time_range: str,
    ) -> List[NewsItem]:
        if not self._gnews_available or GNews is None:
            raise RuntimeError("gnews not available")
        client = GNews(
            language=self.gnews_language,
            country=self.gnews_country,
            period=self._time_range_to_gnews(time_range),
            max_results=num_results,
        )
        results = client.get_news(query)
        return [
            NewsItem(
                title=str(item.get("title") or ""),
                url=str(item.get("url") or ""),
                content=str(item.get("description") or ""),
                published_date=str(item.get("published date") or "") or None,
                source=str((item.get("publisher") or {}).get("title") or "GNews"),
            )
            for item in results
            if item.get("title") and item.get("url")
        ]

    def _search_news_via_google_rss(
        self,
        query: str,
        *,
        num_results: int,
        time_range: str,
    ) -> List[NewsItem]:
        days = _time_range_to_days(time_range)
        scoped_query = f"{query} when:{days}d" if days is not None else query
        response = requests.get(
            GOOGLE_RSS_URL,
            params={
                "q": scoped_query,
                "hl": "zh-CN",
                "gl": "CN",
                "ceid": "CN:zh-Hans",
            },
            timeout=self.timeout,
            verify=self.verify_tls,
            headers={"User-Agent": self.user_agent},
        )
        response.raise_for_status()
        return self._parse_rss_items(
            response.text,
            default_source="Google News RSS",
            num_results=num_results,
        )

    def _search_news_via_bing_rss(
        self,
        query: str,
        *,
        num_results: int,
        time_range: str,
    ) -> List[NewsItem]:
        del time_range
        response = requests.get(
            BING_RSS_URL,
            params={"q": query, "format": "RSS", "setlang": "zh-hans", "mkt": "zh-CN"},
            timeout=self.timeout,
            verify=self.verify_tls,
            headers={"User-Agent": self.user_agent},
        )
        response.raise_for_status()
        return self._parse_rss_items(
            response.text,
            default_source="Bing News RSS",
            num_results=num_results,
        )

    def _parse_rss_items(
        self,
        rss_text: str,
        *,
        default_source: str,
        num_results: int,
    ) -> List[NewsItem]:
        soup = BeautifulSoup(rss_text, "xml")
        results: list[NewsItem] = []
        for item in soup.find_all("item")[:num_results]:
            title = item.title.get_text(strip=True) if item.title else ""
            link = item.link.get_text(strip=True) if item.link else ""
            description = item.description.decode_contents() if item.description else ""
            published_date = item.pubDate.get_text(strip=True) if item.pubDate else None
            source_tag = item.find("source")
            source = source_tag.get_text(strip=True) if source_tag else default_source
            if not title or not link:
                continue
            results.append(
                NewsItem(
                    title=title,
                    url=link,
                    content=_strip_html(description),
                    published_date=published_date,
                    source=source,
                )
            )
        return results

    def _time_range_to_gnews(self, time_range: str) -> str:
        mapping = {"day": "1d", "week": "7d", "month": "30d", "year": "365d"}
        return mapping.get((time_range or "").strip().lower(), "7d")

    def _dedupe_news_items(self, items: List[NewsItem]) -> List[NewsItem]:
        unique: list[NewsItem] = []
        seen_keys: set[tuple[str, str]] = set()
        for item in items:
            key = (item.url.strip(), item.title.strip())
            if key in seen_keys:
                continue
            seen_keys.add(key)
            unique.append(item)
        return unique


class ScreeningWithSentiment:
    """
    融合新闻情绪的选股器
    """

    def __init__(self):
        self.sentiment_analyzer = NewsSentimentAnalyzer()

    def screen_with_sentiment(self, candidates: List[Dict]) -> List[Dict]:
        """
        对候选股票进行情绪分析并评分。
        """
        results = []

        for stock in candidates:
            code = stock.get("code")
            name = stock.get("name")
            technical_score = stock.get("technical_score", 50)

            print(f"分析 {code} {name} 的新闻情绪...")

            sentiment_score = self.sentiment_analyzer.get_sentiment_score_for_screening(
                code,
                name,
            )

            sentiment_normalized = (sentiment_score + 1) * 50
            total_score = technical_score * 0.6 + sentiment_normalized * 0.4

            stock_result = {
                **stock,
                "sentiment_score": round(sentiment_score, 2),
                "sentiment_normalized": round(sentiment_normalized, 1),
                "total_score": round(total_score, 1),
            }
            results.append(stock_result)

            print(f"  情绪: {sentiment_score:+.2f} ({sentiment_normalized:.1f}/100)")
            print(f"  综合: {total_score:.1f}/100")
            print()

        results.sort(key=lambda item: item["total_score"], reverse=True)
        return results


if __name__ == "__main__":
    print("=" * 70)
    print("新闻情绪分析器测试")
    print("=" * 70)

    analyzer = NewsSentimentAnalyzer()
    test_stocks = [
        ("000988", "华工科技"),
        ("002173", "创新医疗"),
        ("300502", "新易盛"),
    ]

    for code, name in test_stocks:
        print(f"\n{'=' * 70}")
        print(f"分析: {code} {name}")
        print("=" * 70)

        result = analyzer.analyze_stock(code, name)

        print(f"情绪分数: {result.sentiment_score:+.2f}")
        print(f"情绪标签: {result.sentiment_label}")
        print(f"置信度: {result.confidence}")
        print(f"分析摘要: {result.summary}")
        print(f"新闻数量: {result.news_count}")
        print(f"关键要点: {result.key_points[:3]}")
        print(f"风险信号: {result.risk_signals}")
        print(f"机会信号: {result.opportunity_signals}")
