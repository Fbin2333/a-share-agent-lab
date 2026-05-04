"""
同花顺选股工具数据提供层。

支持：
- 条件选股/一句话选股
- 形态选股策略列表
- 按形态策略获取候选股票
- 为项目逻辑生成统一候选池
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Any


MARKET_HINTS = {
    "17": ("SH", "沪市A股"),
    "22": ("SH", "沪市"),
    "33": ("SZ", "深市A股"),
    "48": ("BJ", "北交所"),
}


class TonghuashunScreenerProvider:
    CONDITION_CONFIG_URL = (
        "https://ai.iwencai.com/gateway/robotmeta/getconfig"
        "?config_type=normal&config_name=mac_wencai_condition"
    )
    CONDITION_SELECT_URL = (
        "http://apigate.10jqka.com.cn/d/platform/dynamicplate/stocks/self/v3/select"
    )
    SHAPE_STRATEGY_LIST_URL = "http://ai.10jqka.com.cn/igroup/strategy/getshape/"
    SHAPE_STOCK_LIST_URL = (
        "http://ai.10jqka.com.cn/igroup/stock/getshape/?stock_suffix=1&strategyid={strategy_id}"
    )
    CODE_LOOKUP_URL = (
        "http://zx.10jqka.com.cn/i/index/index/app/19/?stock_suffix=number&query={query}"
    )

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        user_agent: str = "Mozilla/5.0",
        max_retries: int = 3,
        retry_delay: float = 0.4,
    ) -> None:
        self.timeout = timeout
        self.user_agent = user_agent
        self.max_retries = max(1, int(max_retries))
        self.retry_delay = max(0.0, float(retry_delay))

    def search_by_query(self, query: str, *, limit: int = 100) -> dict[str, Any]:
        params = urllib.parse.urlencode({"num": limit, "query": query})
        payload = self._fetch_json(f"{self.CONDITION_SELECT_URL}?{params}")
        if payload.get("status_code") != 0:
            raise RuntimeError(f"同花顺条件选股失败: {payload}")

        candidates = [
            self._normalize_code_candidate(
                item,
                rank=index + 1,
                query=query,
                source="condition_query",
            )
            for index, item in enumerate(payload.get("data", {}).get("codes", []))
        ]

        return {
            "interface_version": "ths-screener/v1",
            "source": "tonghuashun_condition_screener",
            "query": query,
            "total": payload.get("data", {}).get("total", len(candidates)),
            "candidates": candidates,
        }

    def get_condition_config(self) -> dict[str, Any]:
        payload = self._fetch_json(self.CONDITION_CONFIG_URL)
        return payload.get("data", {})

    def list_condition_templates(
        self,
        *,
        flatten: bool = False,
        include_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        tree = self.get_condition_config().get("tree", [])
        if not flatten:
            return tree

        flattened: list[dict[str, Any]] = []
        for group in tree:
            group_label = group.get("label")
            for item in group.get("children", []):
                if item.get("not_show") and not include_hidden:
                    continue
                flattened.append(
                    {
                        "group": group_label,
                        "label": item.get("label"),
                        "type": item.get("type"),
                        "value": item.get("value"),
                        "recommend": item.get("recommend"),
                        "remark": item.get("remark"),
                        "trackpoint": item.get("trackpoint"),
                    }
                )
        return flattened

    def list_shape_strategies(
        self,
        *,
        label: str | None = None,
        keyword: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        payload = self._fetch_json(self.SHAPE_STRATEGY_LIST_URL)
        if payload.get("errorcode") != 0:
            raise RuntimeError(f"同花顺形态策略列表获取失败: {payload}")

        strategies: list[dict[str, Any]] = []
        for item in payload.get("result", []):
            if not item.get("isvalid"):
                continue
            normalized = {
                "strategy_id": item.get("wstrategy_id") or item.get("id"),
                "name": item.get("name"),
                "label": item.get("label"),
                "summary": item.get("summ"),
                "user_count": item.get("user_count"),
                "image_url": item.get("img"),
            }
            if label and normalized["label"] != label:
                continue
            if keyword and keyword not in (normalized["name"] or "") and keyword not in (
                normalized["summary"] or ""
            ):
                continue
            strategies.append(normalized)

        if limit is not None:
            strategies = strategies[:limit]
        return strategies

    def search_by_shape(self, strategy_id: int, *, limit: int | None = None) -> dict[str, Any]:
        payload = self._fetch_json(
            self.SHAPE_STOCK_LIST_URL.format(strategy_id=int(strategy_id))
        )
        if payload.get("errorcode") != 0:
            raise RuntimeError(f"同花顺形态选股失败: {payload}")

        strategy_meta = self._get_shape_strategy_meta(strategy_id)
        raw_items = payload.get("result", [])
        if limit is not None:
            raw_items = raw_items[:limit]

        candidates = [
            self._normalize_shape_candidate(
                item,
                rank=index + 1,
                strategy_meta=strategy_meta,
            )
            for index, item in enumerate(raw_items)
        ]

        return {
            "interface_version": "ths-screener/v1",
            "source": "tonghuashun_shape_screener",
            "strategy": strategy_meta,
            "total": len(payload.get("result", [])),
            "candidates": candidates,
        }

    def search_by_shape_name(self, name: str, *, limit: int | None = None) -> dict[str, Any]:
        strategies = self.list_shape_strategies()
        exact = [item for item in strategies if item["name"] == name]
        if exact:
            return self.search_by_shape(exact[0]["strategy_id"], limit=limit)

        fuzzy = [item for item in strategies if name in (item["name"] or "")]
        if not fuzzy:
            raise ValueError(f"未找到形态策略: {name}")
        if len(fuzzy) > 1:
            names = ", ".join(item["name"] for item in fuzzy[:5])
            raise ValueError(f"形态策略匹配到多个结果，请更具体一些: {names}")
        return self.search_by_shape(fuzzy[0]["strategy_id"], limit=limit)

    def lookup_codes(self, query: str) -> dict[str, Any]:
        url = self.CODE_LOOKUP_URL.format(query=urllib.parse.quote(query))
        payload = self._fetch_json(url)
        if payload.get("errorcode") != 0:
            raise RuntimeError(f"同花顺代码搜索失败: {payload}")
        data = payload.get("result", {}).get("data", [])
        normalized = [
            self._normalize_code_market_string(item, rank=index + 1, query=query)
            for index, item in enumerate(data)
        ]
        return {
            "interface_version": "ths-screener/v1",
            "source": "tonghuashun_code_lookup",
            "query": query,
            "total": payload.get("result", {}).get("total", len(normalized)),
            "candidates": normalized,
        }

    def to_project_candidates(
        self,
        screener_result: dict[str, Any],
        *,
        default_technical_score: float = 50.0,
    ) -> list[dict[str, Any]]:
        project_candidates: list[dict[str, Any]] = []
        for candidate in screener_result.get("candidates", []):
            selection_logic = self._selection_logic_for_candidate(screener_result, candidate)
            display_name = (
                candidate.get("name")
                or candidate.get("symbol")
                or candidate.get("code")
            )
            project_candidates.append(
                {
                    "code": candidate.get("code"),
                    "name": display_name,
                    "technical_score": default_technical_score,
                    "selection_logic": selection_logic,
                    "market_label": candidate.get("market_label"),
                    "symbol": candidate.get("symbol"),
                    "ths_candidate": candidate,
                }
            )
        return project_candidates

    def _selection_logic_for_candidate(
        self,
        screener_result: dict[str, Any],
        candidate: dict[str, Any],
    ) -> str:
        if screener_result.get("source") == "tonghuashun_condition_screener":
            return f"同花顺条件选股: {screener_result.get('query')}"

        strategy = screener_result.get("strategy") or {}
        if strategy:
            similar = ""
            if candidate.get("similar_start") and candidate.get("similar_end"):
                similar = f"；相似区间 {candidate['similar_start']} - {candidate['similar_end']}"
            return f"同花顺形态选股: {strategy.get('name')}{similar}"

        return "同花顺选股工具候选"

    def _get_shape_strategy_meta(self, strategy_id: int) -> dict[str, Any]:
        strategies = self.list_shape_strategies()
        for item in strategies:
            if int(item["strategy_id"]) == int(strategy_id):
                return item
        return {"strategy_id": int(strategy_id), "name": None, "label": None, "summary": None}

    def _fetch_json(self, url: str) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                request = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8", errors="replace").strip()
                if not raw:
                    raise ValueError("empty response body")
                return json.loads(raw)
            except Exception as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                if self.retry_delay > 0:
                    time.sleep(self.retry_delay * attempt)
        raise RuntimeError(f"同花顺接口返回异常: {url} | {last_error}") from last_error

    def _normalize_code_candidate(
        self,
        item: dict[str, Any],
        *,
        rank: int,
        query: str,
        source: str,
    ) -> dict[str, Any]:
        code = str(item.get("code", ""))
        market_raw = str(item.get("market", ""))
        exchange, market_label = self._normalize_exchange(code, market_raw)
        return {
            "rank": rank,
            "code": code,
            "market_raw": market_raw,
            "market_label": market_label,
            "exchange": exchange,
            "symbol": f"{code}.{exchange}" if exchange else code,
            "name": None,
            "query": query,
            "source": source,
        }

    def _normalize_shape_candidate(
        self,
        item: dict[str, Any],
        *,
        rank: int,
        strategy_meta: dict[str, Any],
    ) -> dict[str, Any]:
        stock_value = str(item.get("stock", ""))
        return {
            **self._normalize_code_market_string(
                stock_value,
                rank=rank,
                query=strategy_meta.get("name") or str(strategy_meta.get("strategy_id")),
            ),
            "source": "shape_strategy",
            "strategy_id": strategy_meta.get("strategy_id"),
            "strategy_name": strategy_meta.get("name"),
            "date": item.get("date"),
            "similar_start": item.get("similar_start"),
            "similar_end": item.get("similar_end"),
        }

    def _normalize_code_market_string(
        self,
        value: str,
        *,
        rank: int,
        query: str,
    ) -> dict[str, Any]:
        code, market_raw = (value.split(".", 1) + [""])[:2]
        exchange, market_label = self._normalize_exchange(code, market_raw)
        return {
            "rank": rank,
            "code": code,
            "market_raw": market_raw,
            "market_label": market_label,
            "exchange": exchange,
            "symbol": f"{code}.{exchange}" if exchange else code,
            "name": None,
            "query": query,
        }

    def _normalize_exchange(self, code: str, market_raw: str) -> tuple[str | None, str | None]:
        if market_raw in MARKET_HINTS:
            return MARKET_HINTS[market_raw]

        if code.startswith(("60", "68", "50", "51", "56", "58", "90", "11")):
            return "SH", "沪市"
        if code.startswith(("00", "20", "30", "12", "15", "16", "18")):
            return "SZ", "深市"
        if code.startswith(("4", "8")):
            return "BJ", "北交所"
        return None, None
