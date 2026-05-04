from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any, Iterable
from urllib.request import Request, urlopen

from wyckoff_quant.core.tencent_news_cli import TencentNewsCLI


DEFAULT_TIMEOUT_SECONDS = 12
DEFAULT_FETCH_BUDGET_SECONDS = 4
DEFAULT_NEWSNOW_SOURCES = (
    "wallstreetcn-live",
    "wallstreetcn-hot",
)
PRIMARY_MARKET_KEYWORDS = (
    "算力", "服务器", "光模块", "机器人", "半导体", "芯片", "光伏", "储能", "低空", "无人机",
    "铜缆", "连接器", "固态电池", "脑机", "脑机接口", "BCI", "脑电", "AI4S", "AIDC", "HBM",
    "石英砂", "逆变器", "减速器", "伺服", "丝杠", "先进封装", "eVTOL",
)
DENY_KEYWORDS = (
    "乌军", "导弹", "袭击", "冲突", "地震", "外交部", "总统", "克里米亚", "航班", "共享单车",
    "过户", "汽车被盗", "事故", "文旅", "明星", "演唱会", "体育", "海关", "零关税", "非洲建交国",
)


class SharedNewsBriefing:
    def __init__(self, *, tencent_cli: TencentNewsCLI | None = None, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.tencent_cli = tencent_cli or TencentNewsCLI()
        self.timeout = int(timeout)

    def fetch(self) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        errors: list[str] = []
        used_sources: list[str] = []

        try:
            tencent = self.tencent_cli.fetch_market_bundle(search_limit=3)
            tencent_items = [
                self._normalize_item(item, provider="tencent_cli", source=str(item.get("feed") or "tencent_cli"))
                for item in tencent.get("items", []) or []
            ]
            items.extend(tencent_items)
            if tencent_items:
                used_sources.append("tencent_news_cli")
            if tencent.get("error"):
                errors.append(f"tencent: {tencent['error']}")
        except Exception as exc:
            errors.append(f"tencent: {exc}")

        for source_id in DEFAULT_NEWSNOW_SOURCES:
            try:
                fetched = self._fetch_newsnow_source(source_id)
                items.extend(fetched)
                if fetched:
                    used_sources.append(f"newsnow:{source_id}")
            except Exception as exc:
                errors.append(f"newsnow:{source_id}: {exc}")

        deduped = self._dedup_items(items)
        filtered = [item for item in deduped if self.is_market_relevant(item)]
        return {
            "source": "shared_news_briefing",
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "items": filtered[:30],
            "used": used_sources,
            "status": "ok" if filtered else ("partial" if used_sources else "unavailable"),
            "error": "; ".join(errors) if errors else None,
        }

    def fetch_with_budget(self, *, budget_seconds: int = DEFAULT_FETCH_BUDGET_SECONDS) -> dict[str, Any]:
        budget = max(1, int(budget_seconds))
        result: dict[str, Any] = {}
        error: dict[str, str] = {}

        def _runner() -> None:
            try:
                result["payload"] = self.fetch()
            except Exception as exc:
                error["message"] = str(exc)

        worker = threading.Thread(target=_runner, name="shared-news-briefing-fetch", daemon=True)
        worker.start()
        worker.join(timeout=budget)
        if worker.is_alive():
            return {
                "source": "shared_news_briefing",
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "items": [],
                "used": [],
                "status": "timeout",
                "error": f"shared_news_briefing timeout after {budget}s",
            }
        if error:
            raise RuntimeError(error["message"])
        return dict(result.get("payload") or {})

    def _fetch_newsnow_source(self, source_id: str) -> list[dict[str, Any]]:
        if source_id == "wallstreetcn-live":
            url = "https://api-one.wallstcn.com/apiv1/content/lives?channel=global-channel&limit=20"
            payload = self._get_json(url)
            items = (((payload or {}).get("data") or {}).get("items") or [])
            return [
                self._normalize_item(
                    {
                        "title": item.get("title") or item.get("content_text") or "",
                        "summary": item.get("content_short") or item.get("content_text") or "",
                        "publish_time": item.get("display_time"),
                        "url": item.get("uri") or "",
                    },
                    provider="newsnow",
                    source=source_id,
                )
                for item in items
            ]
        if source_id == "wallstreetcn-hot":
            url = "https://api-one.wallstcn.com/apiv1/content/articles/hot?period=all"
            payload = self._get_json(url)
            items = (((payload or {}).get("data") or {}).get("day_items") or [])
            return [
                self._normalize_item(
                    {
                        "title": item.get("title") or "",
                        "summary": item.get("content_short") or item.get("title") or "",
                        "publish_time": item.get("display_time"),
                        "url": item.get("uri") or "",
                    },
                    provider="newsnow",
                    source=source_id,
                )
                for item in items
            ]
        return []

    def _get_json(self, url: str) -> dict[str, Any]:
        request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json, text/plain, */*"})
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8", errors="ignore"))

    def _normalize_item(self, payload: dict[str, Any], *, provider: str, source: str) -> dict[str, Any]:
        publish_time = payload.get("publish_time")
        if isinstance(publish_time, (int, float)):
            publish_time = datetime.fromtimestamp(float(publish_time), tz=datetime.now().astimezone().tzinfo).isoformat(timespec="seconds")
        return {
            "provider": provider,
            "source": source,
            "title": str(payload.get("title") or "").strip(),
            "summary": str(payload.get("summary") or "").strip(),
            "publish_time": str(publish_time or "").strip(),
            "url": str(payload.get("url") or "").strip(),
        }

    def _dedup_items(self, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        ordered: list[dict[str, Any]] = []
        for item in items:
            key = json.dumps([item.get("title"), item.get("source"), item.get("url")], ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            ordered.append(item)
        return ordered

    def is_market_relevant(self, item: dict[str, Any]) -> bool:
        text = self.render_item(item)
        if not text:
            return False
        if any(keyword in text for keyword in DENY_KEYWORDS):
            return False
        return any(keyword in text for keyword in PRIMARY_MARKET_KEYWORDS)

    def render_item(self, item: dict[str, Any]) -> str:
        title = str(item.get("title") or "").strip()
        summary = str(item.get("summary") or "").strip()
        source = str(item.get("source") or "").strip()
        return " | ".join(part for part in [title, summary, f"来源:{source}" if source else ""] if part)

    def to_observations(self, payload: dict[str, Any], *, max_items: int = 8) -> list[dict[str, Any]]:
        observations: list[dict[str, Any]] = []
        for item in (payload.get("items") or [])[:max_items]:
            observations.append(
                {
                    "source": f"news:{item.get('provider')}:{item.get('source')}",
                    "freshness": item.get("publish_time"),
                    "summary": self.render_item(item)[:240],
                    "bias": 0.25,
                }
            )
        return observations
