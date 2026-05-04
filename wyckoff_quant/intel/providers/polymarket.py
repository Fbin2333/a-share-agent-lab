from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

import requests

from .base import BaseIntelProvider


POLYMARKET_EVENTS_URL = "https://gamma-api.polymarket.com/events"
POLYMARKET_KEYWORDS = (
    "fed",
    "rate",
    "rates",
    "treasury",
    "bond",
    "inflation",
    "cpi",
    "recession",
    "economy",
    "economic",
    "china",
    "tariff",
    "nasdaq",
    "s&p",
    "stock",
)


class PolymarketProvider(BaseIntelProvider):
    source_name = "polymarket"
    referer = "https://polymarket.com/"

    def fetch(self) -> dict[str, Any]:
        try:
            cached = self.load_cache(max_age_minutes=15)
            if cached is not None:
                return cached

            payload = self._fetch_events_payload()
            markets = self._extract_markets(payload)
            result = {
                "source": self.source_name,
                "markets": markets[:5],
                "fetched_at": self._now_iso(),
            }
            self.save_cache(result)
            return result
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            IndexError,
            json.JSONDecodeError,
            requests.RequestException,
        ) as exc:
            stale = self.load_cache(max_age_minutes=None)
            if stale is not None:
                stale_payload = dict(stale)
                stale_payload["stale"] = True
                stale_payload["stale_reason"] = str(exc)
                return stale_payload
            return self._error_result(str(exc))

    def _fetch_events_payload(self) -> Any:
        self._sleep_before_fetch()
        response = self.session.get(
            POLYMARKET_EVENTS_URL,
            params={
                "active": "true",
                "closed": "false",
                "limit": 50,
                "order": "volume",
                "ascending": "false",
            },
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/json,text/plain,*/*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip, deflate",
                "Referer": self.referer,
            },
            timeout=15.0,
        )
        response.raise_for_status()
        if not response.text.strip():
            raise ValueError("Polymarket 返回空响应")
        return response.json()

    def _extract_markets(self, payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, Mapping):
            raw_items = payload.get("data", [])
        elif isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
            raw_items = payload
        else:
            raise ValueError("Polymarket 返回格式异常")

        results: list[dict[str, Any]] = []
        for event in raw_items:
            if not isinstance(event, Mapping):
                continue
            event_title = str(event.get("title") or "").strip()
            event_description = str(event.get("description") or "").strip()
            event_slug = str(event.get("slug") or event_title or "").strip()
            event_volume = self._first_float(
                event.get("volume"),
                event.get("volume24hr"),
                event.get("openInterest"),
                event.get("liquidity"),
            )
            for market in self._coerce_sequence(event.get("markets")):
                if not isinstance(market, Mapping):
                    continue
                question = str(market.get("question") or market.get("title") or event_title).strip()
                if not question:
                    continue
                search_text = " ".join(
                    part
                    for part in (
                        event_title,
                        event_description,
                        question,
                    )
                    if part
                ).lower()
                if not any(keyword in search_text for keyword in POLYMARKET_KEYWORDS):
                    continue

                probability = self._extract_yes_probability(market)
                volume = self._first_float(
                    market.get("volume"),
                    market.get("volumeNum"),
                    market.get("volume24hr"),
                    event_volume,
                )
                if probability is None or volume is None:
                    continue

                results.append(
                    {
                        "question": question,
                        "event_title": event_title or question,
                        "yes_probability": probability,
                        "volume_usd": round(volume, 2),
                        "slug": str(market.get("slug") or market.get("conditionId") or event_slug or question),
                    }
                )

        results.sort(key=lambda market: market["volume_usd"], reverse=True)
        return results

    def _extract_yes_probability(self, payload: Mapping[str, Any]) -> float | None:
        direct = self._first_float(
            payload.get("yes_probability"),
            payload.get("probability"),
            payload.get("probYes"),
            payload.get("yesPrice"),
            payload.get("lastTradePrice"),
        )
        normalized = self._normalize_probability(direct)
        if normalized is not None:
            return normalized

        outcomes = self._coerce_sequence(payload.get("outcomes"))
        prices = self._coerce_sequence(payload.get("outcomePrices"))
        if outcomes and prices:
            for outcome, price in zip(outcomes, prices):
                if str(outcome).strip().lower() != "yes":
                    continue
                return self._normalize_probability(self._first_float(price))
        return None

    def _coerce_sequence(self, value: Any) -> list[Any]:
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                return []
            if isinstance(parsed, list):
                return parsed
        return []

    def _normalize_probability(self, value: float | None) -> float | None:
        if value is None:
            return None
        if value > 1:
            if value > 100:
                return None
            value = value / 100.0
        return round(value, 4)

    def _first_float(self, *values: Any) -> float | None:
        for value in values:
            if value in ("", None):
                continue
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
        return None
