"""
同花顺 Fuyao 行情提供层。

这层直接复用 macPankou 前端公开使用的接口：
- `single_trend`: 分时分钟序列
- `multi_last_snapshot`: 实时快照
- `500order/ordersque`: 买卖队列

优先目标是适配现有仓库的 QuoteProvider 形态，同时保留更细的
分时与盘口抓取能力，便于后续给 `duanxian-king` 的复看链路接入。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Callable, Iterable

from .a_share_quote_provider import QuoteSnapshot, normalize_a_share_symbol

MAC_PANKOU_URL = "https://eq.10jqka.com.cn/activepage/macPankou.html"
MAC_PANKOU_BRIEFINFO_URL = "https://basic.10jqka.com.cn/mac-company/briefinfo.html"
DEFAULT_SOURCE_MODE = "ChinaCache"
DEFAULT_PROJECT_ID = "hxkline-F10_StockInfoF10_page"
DEFAULT_PROJECT_TOKEN = (
    "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9."
    "eyJhdXRob3JpemVyX25hbWVzcGFjZSI6ImNvbW1vbi1ocS1hZ2dyLWNhY2hlIiwibGljZW5z"
    "ZWVfdHlwZSI6IkZST05UX0FQUCIsImxpY2Vuc2VlX25hbWVzcGFjZSI6Imh4a2xpbmUtRjEw"
    "X1N0b2NrSW5mb0YxMF9wYWdlIn0."
    "PIVy9TLisKlmMr8mat0P9qgYBs2M-HPsFr0hNDNSV-o"
)

_BUNDLE_URL_RE = re.compile(
    r"(?:https:)?//s\.thsi\.cn/[^\"']*briefinfo\.[^\"']+\.js"
)
_STRING_ASSIGN_RE = re.compile(
    r'(?:const|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"([^"]*)"'
)
_PROJECT_LITERAL_RE = re.compile(
    r'id:"([^"]+)",token:"([^"]+)"'
)
_PROJECT_CONCAT_RE = re.compile(
    r'id:"([^"]+)",token:([A-Za-z_$][\w$]*)\+([A-Za-z_$][\w$]*)'
)
_SOURCE_MODE_RE = re.compile(r'setProjectMode(?:\"\])?\("([^"]+)"\)')

_TREND_URLS = {
    "China": "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr/quote/v1/single_trend",
    "ChinaCache": "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr_cache/quote/v1/single_trend",
}
_SNAPSHOT_URLS = {
    "China": "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr/quote/v1/multi_last_snapshot",
    "ChinaCache": "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr_cache/quote/v1/multi_last_snapshot",
}
_AUCTION_URLS = {
    "China": "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr/quote/v1/single_auction_trace",
    "ChinaCache": "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr_cache/quote/v1/single_auction_trace",
}
_ORDER_QUEUE_URL = "https://500order.10jqka.com.cn/ordersque"

_FUYAO_MARKET_IDS = {
    "SH": "17",
    "SZ": "33",
}
_MARKET_ID_TO_EXCHANGE = {value: key for key, value in _FUYAO_MARKET_IDS.items()}

_DEFAULT_SNAPSHOT_FIELDS = [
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
]
_ORDER_BOOK_FIELDS = ["24", "25", "131", "30", "31", "141"]

_FUYAO_FIELD_ALIASES = {
    "1": "timestamp",
    "6": "previous_close",
    "7": "open_price",
    "8": "high",
    "9": "low",
    "10": "price",
    "11": "close",
    "13": "volume",
    "19": "turnover",
    "24": "buy_price_1",
    "25": "buy_volume_1",
    "30": "sell_price_1",
    "31": "sell_volume_1",
    "49": "auction_volume",
    "55": "name",
    "131": "buy_count_1",
    "141": "sell_count_1",
    "287": "auction_unmatch",
    "65541": "trade_class",
    "65558": "trade_date",
    "1968584": "turnover_rate",
    "199112": "percent_change",
    "264648": "change_amount",
}
_NUMERIC_FIELDS = {
    "previous_close",
    "open_price",
    "high",
    "low",
    "price",
    "close",
    "volume",
    "turnover",
    "buy_price_1",
    "buy_volume_1",
    "sell_price_1",
    "sell_volume_1",
    "auction_volume",
    "buy_count_1",
    "sell_count_1",
    "auction_unmatch",
    "turnover_rate",
    "percent_change",
    "change_amount",
}


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        if value in ("", None):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _format_epoch_ms(value: Any) -> str | None:
    raw = _safe_int(value)
    if raw is None:
        return None
    return (
        datetime.fromtimestamp(raw / 1000, tz=timezone.utc)
        .astimezone()
        .isoformat(timespec="seconds")
    )


def _extract_bundle_url(html: str) -> str:
    match = _BUNDLE_URL_RE.search(html)
    if not match:
        raise ValueError("未在 macPankou 页面中找到 briefinfo bundle")
    bundle_url = match.group(0)
    if bundle_url.startswith("//"):
        return f"https:{bundle_url}"
    return bundle_url


@dataclass
class FuyaoAuthConfig:
    project_id: str
    token: str
    source_mode: str = DEFAULT_SOURCE_MODE
    bundle_url: str | None = None
    discovered_from: str = "fallback"

    def to_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-Fuyao-Auth": self.token,
            "Source-Id": self.project_id,
            "Platform": "hxkline",
            "X-Auth-Type": "ths",
            "X-Auth-Version": "1.0",
            "X-Auth-ProgId": "7047",
            "X-Auth-AppName": "AINVEST",
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "token": self.token,
            "source_mode": self.source_mode,
            "bundle_url": self.bundle_url,
            "discovered_from": self.discovered_from,
        }


def extract_fuyao_auth_config_from_bundle(
    bundle_text: str,
    *,
    bundle_url: str | None = None,
) -> FuyaoAuthConfig:
    source_mode_match = _SOURCE_MODE_RE.search(bundle_text)
    source_mode = (
        source_mode_match.group(1) if source_mode_match else DEFAULT_SOURCE_MODE
    )

    literal_match = _PROJECT_LITERAL_RE.search(bundle_text)
    if literal_match:
        return FuyaoAuthConfig(
            project_id=literal_match.group(1),
            token=literal_match.group(2),
            source_mode=source_mode,
            bundle_url=bundle_url,
            discovered_from="bundle_literal",
        )

    string_values = {
        key: value for key, value in _STRING_ASSIGN_RE.findall(bundle_text)
    }
    concat_match = _PROJECT_CONCAT_RE.search(bundle_text)
    if concat_match:
        project_id, left_key, right_key = concat_match.groups()
        left = string_values.get(left_key)
        right = string_values.get(right_key)
        if left is not None and right is not None:
            return FuyaoAuthConfig(
                project_id=project_id,
                token=f"{left}{right}",
                source_mode=source_mode,
                bundle_url=bundle_url,
                discovered_from="bundle_concat",
            )

    raise ValueError("无法从 bundle 中提取 Fuyao 鉴权配置")


def discover_fuyao_auth_config(
    *,
    fetch_text: Callable[[str], str] | None = None,
    fallback: FuyaoAuthConfig | None = None,
) -> FuyaoAuthConfig:
    fallback = fallback or FuyaoAuthConfig(
        project_id=DEFAULT_PROJECT_ID,
        token=DEFAULT_PROJECT_TOKEN,
        source_mode=DEFAULT_SOURCE_MODE,
        discovered_from="fallback",
    )

    if fetch_text is None:
        def _default_fetch_text(url: str) -> str:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://eq.10jqka.com.cn/",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                },
            )
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.read().decode("utf-8", errors="ignore")

        fetch_text = _default_fetch_text

    last_error: Exception | None = None
    for page_url in (MAC_PANKOU_BRIEFINFO_URL, MAC_PANKOU_URL):
        try:
            html = fetch_text(page_url)
            bundle_url = _extract_bundle_url(html)
            bundle_text = fetch_text(bundle_url)
            return extract_fuyao_auth_config_from_bundle(
                bundle_text,
                bundle_url=bundle_url,
            )
        except Exception as exc:
            last_error = exc
    return FuyaoAuthConfig(
        project_id=fallback.project_id,
        token=fallback.token,
        source_mode=fallback.source_mode,
        bundle_url=fallback.bundle_url,
        discovered_from=f"{fallback.discovered_from}:{type(last_error).__name__}" if last_error else fallback.discovered_from,
    )


def _to_market_symbol(symbol: str) -> tuple[str, str, str]:
    code, exchange, normalized = normalize_a_share_symbol(symbol)
    market_id = _FUYAO_MARKET_IDS.get(exchange)
    if market_id is None:
        raise ValueError(f"Fuyao 暂不支持交易所: {exchange}")
    return code, exchange, normalized if "." in normalized else f"{code}.{exchange}"


def _build_code_list(symbols: Iterable[str]) -> list[dict[str, Any]]:
    grouped: dict[str, list[str]] = {}
    for symbol in symbols:
        code, exchange, _ = _to_market_symbol(symbol)
        market_id = _FUYAO_MARKET_IDS[exchange]
        grouped.setdefault(market_id, []).append(code)
    return [
        {"market": market_id, "codes": codes}
        for market_id, codes in grouped.items()
    ]


def _map_fuyao_row(data_fields: list[Any], row: list[Any]) -> dict[str, Any]:
    mapped: dict[str, Any] = {}
    raw_fields: dict[str, Any] = {}

    for field_id, value in zip(data_fields, row):
        field_key = str(field_id)
        alias = _FUYAO_FIELD_ALIASES.get(field_key, f"field_{field_key}")
        raw_fields[field_key] = value
        if alias in _NUMERIC_FIELDS:
            mapped[alias] = _safe_float(value)
        else:
            mapped[alias] = value

    if "timestamp" in mapped:
        mapped["as_of"] = _format_epoch_ms(mapped["timestamp"])
    mapped["raw_fields"] = raw_fields
    return mapped


def parse_fuyao_snapshot_item(
    item: dict[str, Any],
    *,
    captured_at: str | None = None,
) -> dict[str, Any]:
    exchange = _MARKET_ID_TO_EXCHANGE.get(str(item.get("market", "")), "UNKNOWN")
    code = str(item.get("code", "") or "")
    values = item.get("value") or []
    first_row = values[0] if values else []
    mapped = _map_fuyao_row(list(item.get("data_fields") or []), list(first_row))
    trade_class = item.get("65541") or mapped.get("trade_class")
    result = {
        "symbol": f"{code}.{exchange}" if exchange != "UNKNOWN" else code,
        "code": code,
        "exchange": exchange,
        "market": str(item.get("market", "") or ""),
        "delay": bool(item.get("delay", False)),
        "trade_class": trade_class,
        "captured_at": captured_at,
        "source": "tonghuashun_fuyao_snapshot",
    }
    result.update(mapped)
    return result


def parse_fuyao_trend_item(item: dict[str, Any]) -> dict[str, Any]:
    exchange = _MARKET_ID_TO_EXCHANGE.get(str(item.get("market", "")), "UNKNOWN")
    code = str(item.get("code", "") or "")
    base_price = _safe_float(item.get("base_price"))
    cumulative_volume = 0.0
    cumulative_turnover = 0.0
    previous_close = base_price
    points: list[dict[str, Any]] = []

    for row in item.get("value") or []:
        mapped = _map_fuyao_row(list(item.get("data_fields") or []), list(row))
        price = _safe_float(mapped.get("price"))
        current_cumulative_volume = _safe_float(mapped.get("volume")) or 0.0
        current_cumulative_turnover = _safe_float(mapped.get("turnover")) or 0.0
        minute_volume = current_cumulative_volume - cumulative_volume
        minute_turnover = current_cumulative_turnover - cumulative_turnover
        close = price if price is not None else previous_close

        points.append(
            {
                "timestamp": mapped.get("timestamp"),
                "as_of": mapped.get("as_of"),
                "price": price,
                "open_price": previous_close,
                "close_price": close,
                "previous_close": base_price,
                "minute_volume": minute_volume,
                "minute_turnover": minute_turnover,
                "cumulative_volume": current_cumulative_volume,
                "cumulative_turnover": current_cumulative_turnover,
                "raw_fields": mapped.get("raw_fields", {}),
            }
        )
        cumulative_volume = current_cumulative_volume
        cumulative_turnover = current_cumulative_turnover
        previous_close = close

    return {
        "symbol": f"{code}.{exchange}" if exchange != "UNKNOWN" else code,
        "code": code,
        "exchange": exchange,
        "market": str(item.get("market", "") or ""),
        "trade_class": item.get("trade_class"),
        "delay": bool(item.get("delay", False)),
        "base_price": base_price,
        "data_fields": list(item.get("data_fields") or []),
        "point_count": len(points),
        "points": points,
        "source": "tonghuashun_fuyao_trend",
    }


def parse_order_queue_payload(
    payload: dict[str, Any],
    *,
    exchange: str | None = None,
) -> dict[str, Any]:
    market = str(payload.get("market", "") or "")
    inferred_exchange = exchange or _MARKET_ID_TO_EXCHANGE.get(market, "UNKNOWN")
    code = str(payload.get("code", "") or "")
    levels: list[dict[str, Any]] = []

    for item in payload.get("orderlevels") or []:
        queue = list(item.get("ordersque") or [])
        levels.append(
            {
                "level": _safe_int(item.get("orderlevel")),
                "price": _safe_float(item.get("price")),
                "queue": queue,
                "order_count": len(queue),
                "queued_volume": sum(_safe_int(value) or 0 for value in queue),
            }
        )

    exact_queue = list(payload.get("ordersque") or [])
    return {
        "symbol": f"{code}.{inferred_exchange}" if inferred_exchange != "UNKNOWN" else code,
        "code": code,
        "exchange": inferred_exchange,
        "market": market,
        "orderside": payload.get("orderside"),
        "price": _safe_float(payload.get("price")),
        "levels": levels,
        "exact_queue": exact_queue,
        "exact_order_count": len(exact_queue),
        "exact_queued_volume": sum(_safe_int(value) or 0 for value in exact_queue),
        "source": "tonghuashun_500order_queue",
    }


class TonghuashunFuyaoQuoteProvider:
    def __init__(
        self,
        *,
        auth_config: FuyaoAuthConfig | None = None,
        timeout: float = 15.0,
        user_agent: str = "Mozilla/5.0",
        referer: str = MAC_PANKOU_URL,
        auto_discover_auth: bool = True,
        gpid: int = 0,
    ) -> None:
        self._auth_config = auth_config
        self.timeout = timeout
        self.user_agent = user_agent
        self.referer = referer
        self.auto_discover_auth = auto_discover_auth
        self.gpid = gpid

    def get_quotes(self, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
        normalized = [normalize_a_share_symbol(symbol)[2] for symbol in symbols]
        if not normalized:
            return {}

        snapshot = self.get_snapshot(normalized)
        parsed_items = snapshot.get("items", [])
        quotes: dict[str, dict[str, Any]] = {}
        for item in parsed_items:
            quote = self._to_quote_snapshot(item)
            if quote:
                quotes[item["symbol"]] = quote

        missing = [symbol for symbol in normalized if symbol not in quotes]
        if missing:
            raise RuntimeError(f"未获取到 Fuyao 实时行情: {', '.join(missing)}")

        return {symbol: quotes[symbol] for symbol in normalized}

    def get_snapshot(
        self,
        symbols: Iterable[str],
        *,
        data_fields: list[str] | None = None,
        include_order_book: bool = False,
        trade_class: str = "intraday",
    ) -> dict[str, Any]:
        normalized = [normalize_a_share_symbol(symbol)[2] for symbol in symbols]
        if not normalized:
            return {"items": [], "raw": {}, "source": "tonghuashun_fuyao_snapshot"}

        fields = list(data_fields or _DEFAULT_SNAPSHOT_FIELDS)
        if include_order_book:
            fields = _dedupe([*fields, *_ORDER_BOOK_FIELDS])

        payload = {
            "code_list": _build_code_list(normalized),
            "trade_class": trade_class,
            "data_fields": fields,
            "lang": "zh_cn",
            "gpid": self.gpid,
        }
        response = self._post_json(self._snapshot_url(), payload)
        if response.get("status_code") != 0:
            raise RuntimeError(f"Fuyao snapshot 接口异常: {response}")

        captured_at = datetime.now().astimezone().isoformat(timespec="seconds")
        items = [
            parse_fuyao_snapshot_item(item, captured_at=captured_at)
            for item in response.get("data", {}).get("quote_data", [])
        ]
        return {
            "requested_symbols": normalized,
            "captured_at": captured_at,
            "items": items,
            "raw": response,
            "source": "tonghuashun_fuyao_snapshot",
            "auth": self._get_auth_config().to_dict(),
        }

    def get_trend(
        self,
        symbol: str,
        *,
        trade_class: str = "intraday",
        trade_date: int = 0,
    ) -> dict[str, Any]:
        normalized = normalize_a_share_symbol(symbol)[2]
        payload = {
            "code_list": _build_code_list([normalized]),
            "trade_date": trade_date,
            "gpid": self.gpid,
            "trade_class": trade_class,
        }
        response = self._post_json(self._trend_url(), payload)
        if response.get("status_code") != 0:
            raise RuntimeError(f"Fuyao trend 接口异常: {response}")

        quote_data = response.get("data", {}).get("quote_data", [])
        if not quote_data:
            raise RuntimeError(f"未获取到分时数据: {normalized}")
        result = parse_fuyao_trend_item(quote_data[0])
        result["raw"] = response
        result["auth"] = self._get_auth_config().to_dict()
        return result

    def get_auction_trace(
        self,
        symbol: str,
        *,
        phase: str,
        trade_date: int = 0,
    ) -> dict[str, Any]:
        if phase not in {"open", "close"}:
            raise ValueError("phase 仅支持 open 或 close")
        normalized = normalize_a_share_symbol(symbol)[2]
        payload = {
            "code_list": _build_code_list([normalized]),
            "trade_date": trade_date,
            "gpid": self.gpid,
            "trade_phase": phase,
        }
        response = self._post_json(self._auction_url(), payload)
        if response.get("status_code") != 0:
            raise RuntimeError(f"Fuyao auction_trace 接口异常: {response}")
        return {
            "symbol": normalized,
            "phase": phase,
            "raw": response,
            "source": "tonghuashun_fuyao_auction_trace",
            "auth": self._get_auth_config().to_dict(),
        }

    def get_order_queue(
        self,
        symbol: str,
        *,
        side: str,
        levels: str = "1-10",
    ) -> dict[str, Any]:
        normalized = normalize_a_share_symbol(symbol)[2]
        code, exchange, _ = _to_market_symbol(normalized)
        side_value = {"buy": 1, "sell": 2}.get(side.lower())
        if side_value is None:
            raise ValueError("side 仅支持 buy 或 sell")
        query = urllib.parse.urlencode(
            {
                "market": _FUYAO_MARKET_IDS[exchange],
                "code": code,
                "orderside": side_value,
                "orderlevels": levels,
            }
        )
        response = self._get_json(f"{_ORDER_QUEUE_URL}?{query}")
        parsed = parse_order_queue_payload(response, exchange=exchange)
        parsed["side"] = side.lower()
        return parsed

    def get_price_queue(self, symbol: str, price: float) -> dict[str, Any]:
        normalized = normalize_a_share_symbol(symbol)[2]
        code, exchange, _ = _to_market_symbol(normalized)
        query = urllib.parse.urlencode(
            {
                "market": _FUYAO_MARKET_IDS[exchange],
                "code": code,
                "price": f"{price:.2f}",
            }
        )
        response = self._get_json(f"{_ORDER_QUEUE_URL}?{query}")
        return parse_order_queue_payload(response, exchange=exchange)

    def capture_intraday_bundle(
        self,
        symbol: str,
        *,
        include_order_queue: bool = True,
    ) -> dict[str, Any]:
        normalized = normalize_a_share_symbol(symbol)[2]
        snapshot = self.get_snapshot([normalized], include_order_book=True)
        trend = self.get_trend(normalized)
        result = {
            "symbol": normalized,
            "auth": self._get_auth_config().to_dict(),
            "snapshot": snapshot,
            "trend": trend,
            "source": "tonghuashun_fuyao_bundle",
        }

        snapshot_items = snapshot.get("items", [])
        reference_price = (
            _safe_float(snapshot_items[0].get("price")) if snapshot_items else None
        )
        if include_order_queue:
            result["buy_queue"] = self.get_order_queue(normalized, side="buy")
            result["sell_queue"] = self.get_order_queue(normalized, side="sell")
            if reference_price is not None:
                result["price_queue"] = self.get_price_queue(
                    normalized,
                    reference_price,
                )
        return result

    def _to_quote_snapshot(self, item: dict[str, Any]) -> dict[str, Any] | None:
        price = _safe_float(item.get("price"))
        if price is None or price <= 0:
            return None
        snapshot = QuoteSnapshot(
            symbol=item["symbol"],
            code=item["code"],
            exchange=item["exchange"],
            name=item.get("name"),
            price=price,
            previous_close=_safe_float(item.get("previous_close")),
            open_price=_safe_float(item.get("open_price")),
            high=_safe_float(item.get("high")),
            low=_safe_float(item.get("low")),
            percent_change=_safe_float(item.get("percent_change")),
            as_of=item.get("captured_at"),
            source="tonghuashun_fuyao_snapshot",
        )
        quote = snapshot.to_dict()
        quote["change_amount"] = _safe_float(item.get("change_amount"))
        return quote

    def _snapshot_url(self) -> str:
        source_mode = self._get_auth_config().source_mode
        return _SNAPSHOT_URLS.get(source_mode, _SNAPSHOT_URLS[DEFAULT_SOURCE_MODE])

    def _trend_url(self) -> str:
        source_mode = self._get_auth_config().source_mode
        return _TREND_URLS.get(source_mode, _TREND_URLS[DEFAULT_SOURCE_MODE])

    def _auction_url(self) -> str:
        source_mode = self._get_auth_config().source_mode
        return _AUCTION_URLS.get(source_mode, _AUCTION_URLS[DEFAULT_SOURCE_MODE])

    def _get_auth_config(self) -> FuyaoAuthConfig:
        if self._auth_config is None:
            if not self.auto_discover_auth:
                self._auth_config = FuyaoAuthConfig(
                    project_id=DEFAULT_PROJECT_ID,
                    token=DEFAULT_PROJECT_TOKEN,
                    source_mode=DEFAULT_SOURCE_MODE,
                )
            else:
                self._auth_config = discover_fuyao_auth_config()
        return self._auth_config

    def _request(
        self,
        url: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        method: str | None = None,
    ) -> bytes:
        request_headers = {
            "User-Agent": self.user_agent,
            "Referer": self.referer,
        }
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(
            url,
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"请求失败 {exc.code}: {body}") from exc

    def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        headers = self._get_auth_config().to_headers()
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        content = self._request(url, data=body, headers=headers, method="POST")
        return json.loads(content.decode("utf-8", errors="ignore"))

    def _get_json(self, url: str) -> dict[str, Any]:
        content = self._request(url, method="GET")
        return json.loads(content.decode("utf-8", errors="ignore"))


@lru_cache(maxsize=1)
def build_default_intraday_quote_provider() -> TonghuashunFuyaoQuoteProvider:
    """项目级默认分钟线/盘口提供器。"""

    return TonghuashunFuyaoQuoteProvider()


__all__ = [
    "FuyaoAuthConfig",
    "TonghuashunFuyaoQuoteProvider",
    "build_default_intraday_quote_provider",
    "discover_fuyao_auth_config",
    "extract_fuyao_auth_config_from_bundle",
    "parse_fuyao_snapshot_item",
    "parse_fuyao_trend_item",
    "parse_order_queue_payload",
]
