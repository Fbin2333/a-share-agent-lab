from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


DEFAULT_TENCENT_NEWS_CLI = Path.home() / ".tencent-news-cli" / "bin" / "tencent-news-cli"
DEFAULT_MARKET_SEARCH_QUERIES = (
    "算力",
    "光伏",
    "储能",
    "机器人",
    "半导体",
    "固态电池",
    "低空经济",
    "铜缆",
    "脑机接口",
)
DEFAULT_MARKET_BUNDLE_FEEDS = ("hot",)


@dataclass
class TencentNewsItem:
    title: str
    summary: str
    source: str
    publish_time: str
    url: str
    feed: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "summary": self.summary,
            "source": self.source,
            "publish_time": self.publish_time,
            "url": self.url,
            "feed": self.feed,
        }

    def render_text(self) -> str:
        parts = [self.title.strip()]
        if self.summary.strip():
            parts.append(self.summary.strip())
        if self.source.strip():
            parts.append(f"来源:{self.source.strip()}")
        return " | ".join(parts)


class TencentNewsCLI:
    def __init__(self, cli_path: str | Path | None = None, timeout: int = 25) -> None:
        self.cli_path = Path(cli_path) if cli_path else DEFAULT_TENCENT_NEWS_CLI
        self.timeout = int(timeout)

    def is_available(self) -> bool:
        return self.cli_path.exists() and self.cli_path.is_file()

    def fetch_bundle(
        self,
        *,
        include_search_queries: Iterable[str] | None = None,
        search_limit: int = 3,
        feeds: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        if not self.is_available():
            return {
                "status": "missing",
                "items": [],
                "feeds": [],
                "error": f"CLI not found: {self.cli_path}",
            }

        items: list[TencentNewsItem] = []
        feeds: list[str] = []
        errors: list[str] = []
        for feed in tuple(feeds or ("hot", "evening")):
            try:
                output = self._run(feed)
                parsed = self._parse_feed(output, feed=feed)
                items.extend(parsed)
                feeds.append(feed)
            except Exception as exc:
                errors.append(f"{feed}: {exc}")

        for query in include_search_queries or ():
            keyword = str(query or "").strip()
            if not keyword:
                continue
            try:
                output = self._run_search(keyword, limit=search_limit)
                parsed = self._parse_feed(output, feed=f"search:{keyword}")
                items.extend(parsed)
                feeds.append(f"search:{keyword}")
            except Exception as exc:
                errors.append(f"search:{keyword}: {exc}")

        deduped = self._dedup_items(items)
        payload = {
            "status": "ok" if deduped else ("error" if errors else "empty"),
            "items": [item.to_dict() for item in deduped],
            "feeds": feeds,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        if errors:
            payload["error"] = "; ".join(errors)
        return payload

    def fetch_market_bundle(self, search_limit: int = 3) -> dict[str, Any]:
        return self.fetch_bundle(
            include_search_queries=DEFAULT_MARKET_SEARCH_QUERIES,
            search_limit=search_limit,
            feeds=DEFAULT_MARKET_BUNDLE_FEEDS,
        )

    def _run(self, subcommand: str) -> str:
        result = subprocess.run(
            [str(self.cli_path), subcommand],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=True,
        )
        return result.stdout

    def _run_search(self, keyword: str, *, limit: int = 3) -> str:
        result = subprocess.run(
            [str(self.cli_path), "search", keyword, "--limit", str(max(1, int(limit)))],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=True,
        )
        return result.stdout

    def _parse_feed(self, output: str, *, feed: str) -> list[TencentNewsItem]:
        lines = [line.rstrip() for line in output.splitlines()]
        items: list[TencentNewsItem] = []
        current: dict[str, str] | None = None
        item_start = re.compile(r"^\d+\.\s+标题[:：]\s*(.+)$")
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            m = item_start.match(line)
            if m:
                if current and current.get("title"):
                    items.append(self._build_item(current, feed=feed))
                current = {
                    "title": m.group(1).strip(),
                    "summary": "",
                    "source": "",
                    "publish_time": "",
                    "url": "",
                }
                continue
            if current is None:
                continue
            if line.startswith("摘要"):
                current["summary"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif line.startswith("来源"):
                current["source"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif line.startswith("发布时间"):
                current["publish_time"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif line.startswith("链接"):
                current["url"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif current.get("summary") and not current.get("url"):
                current["summary"] = f"{current['summary']} {line}".strip()
        if current and current.get("title"):
            items.append(self._build_item(current, feed=feed))
        return items

    def _build_item(self, payload: dict[str, str], *, feed: str) -> TencentNewsItem:
        return TencentNewsItem(
            title=str(payload.get("title") or "").strip(),
            summary=str(payload.get("summary") or "").strip(),
            source=str(payload.get("source") or "").strip(),
            publish_time=str(payload.get("publish_time") or "").strip(),
            url=str(payload.get("url") or "").strip(),
            feed=feed,
        )

    def _dedup_items(self, items: Iterable[TencentNewsItem]) -> list[TencentNewsItem]:
        seen: set[str] = set()
        ordered: list[TencentNewsItem] = []
        for item in items:
            key = json.dumps([item.title, item.source, item.publish_time], ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            ordered.append(item)
        return ordered
