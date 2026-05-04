from __future__ import annotations

import re
from typing import Any

import requests

from .base import BaseIntelProvider


PIZZA_INDEX_URL = "https://www.pizzint.watch/"
PIZZA_VALUE_PATTERN = re.compile(r"(?<!\d)(\d{1,2}(?:\.\d+)?)(?!\d)")
PIZZA_KEYWORDS = ("pizza", "index", "gauge", "score", "value", "needle")


class PizzaIndexProvider(BaseIntelProvider):
    source_name = "pizza_index"
    referer = PIZZA_INDEX_URL

    def fetch(self) -> dict[str, Any]:
        try:
            cached = self.load_cache(max_age_minutes=30)
            if cached is not None:
                return cached

            html = self._get_text(PIZZA_INDEX_URL, referer=PIZZA_INDEX_URL)
            value = self._extract_value(html)
            payload = {
                "source": self.source_name,
                "value": value,
                "fetched_at": self._now_iso(),
                "interpretation": self._interpretation(value),
                "source_url": PIZZA_INDEX_URL,
                "source_note": "PizzINT 的 Pentagon Pizza Index，监控五角大楼附近披萨店热度",
                "monitored_area": "五角大楼附近披萨店",
            }
            self.save_cache(payload)
            return payload
        except (
            ModuleNotFoundError,
            OSError,
            TypeError,
            ValueError,
            requests.RequestException,
        ) as exc:
            return self._error_result(str(exc))

    def _extract_value(self, html: str) -> float:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for text in self._candidate_texts(soup):
            value = self._first_numeric_value(text)
            if value is not None:
                return value
        raise ValueError("未在披萨指数页面中解析到数值")

    def _candidate_texts(self, soup: Any) -> list[str]:
        candidates: list[str] = []
        for tag in soup.find_all(["main", "section", "article", "div", "span", "p", "h1", "h2"]):
            text = tag.get_text(" ", strip=True)
            if not text:
                continue
            attr_tokens = [text.lower()]
            for attr_name in ("id", "class", "aria-label", "data-testid"):
                attr_value = tag.get(attr_name)
                if isinstance(attr_value, list):
                    attr_tokens.extend(str(item).lower() for item in attr_value)
                elif attr_value:
                    attr_tokens.append(str(attr_value).lower())
            combined = " ".join(attr_tokens)
            if any(keyword in combined for keyword in PIZZA_KEYWORDS):
                candidates.append(text)
        candidates.append(soup.get_text(" ", strip=True))
        return candidates

    def _first_numeric_value(self, text: str) -> float | None:
        for match in PIZZA_VALUE_PATTERN.findall(text):
            value = float(match)
            if 0.0 <= value <= 15.0:
                return round(value, 2)
        return None

    def _interpretation(self, value: float) -> str:
        if value > 5:
            return "elevated"
        if value < 3:
            return "low"
        return "normal"
