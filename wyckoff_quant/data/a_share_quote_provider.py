"""
A 股按需实时行情提供层。

默认使用腾讯公开行情接口，在下单或估值时临时拉取一遍最新价，
避免本地常驻轮询，也方便模拟盘按需估值。
"""

from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Iterable, Protocol


MARKET_PREFIXES = {
    "SH": "sh",
    "SZ": "sz",
    "BJ": "bj",
}
QUOTE_LINE_RE = re.compile(r'^v_(?P<market_code>[a-z]{2}\d+)="(?P<body>.*)";$')


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_timestamp(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y%m%d%H%M%S").astimezone().isoformat(
            timespec="seconds"
        )
    except ValueError:
        return None


def infer_a_share_exchange(code: str) -> str:
    normalized = str(code).strip()
    if not normalized.isdigit():
        raise ValueError(f"无法识别证券代码: {code}")
    if normalized.startswith(("5", "6", "9")):
        return "SH"
    if normalized.startswith(("0", "1", "2", "3")):
        return "SZ"
    if normalized.startswith(("4", "8")):
        return "BJ"
    raise ValueError(f"无法自动推断交易所: {code}")


def normalize_a_share_symbol(value: str) -> tuple[str, str, str]:
    raw = str(value or "").strip().upper()
    if not raw:
        raise ValueError("symbol 不能为空")

    exchange: str
    code: str
    if "." in raw:
        code, exchange = raw.split(".", 1)
    elif len(raw) > 2 and raw[:2] in MARKET_PREFIXES and raw[2:].isdigit():
        exchange = raw[:2]
        code = raw[2:]
    else:
        code = raw
        exchange = infer_a_share_exchange(code)

    exchange = exchange.upper()
    if exchange not in MARKET_PREFIXES:
        raise ValueError(f"暂不支持的交易所: {exchange}")
    if not code.isdigit():
        raise ValueError(f"证券代码格式不合法: {value}")
    return code, exchange, f"{code}.{exchange}"


@dataclass
class QuoteSnapshot:
    symbol: str
    code: str
    exchange: str
    price: float
    name: str | None = None
    previous_close: float | None = None
    open_price: float | None = None
    high: float | None = None
    low: float | None = None
    percent_change: float | None = None
    as_of: str | None = None
    currency: str = "CNY"
    source: str = "realtime_quote"

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "code": self.code,
            "exchange": self.exchange,
            "name": self.name,
            "price": round(self.price, 4),
            "previous_close": (
                round(self.previous_close, 4)
                if self.previous_close is not None
                else None
            ),
            "open_price": (
                round(self.open_price, 4) if self.open_price is not None else None
            ),
            "high": round(self.high, 4) if self.high is not None else None,
            "low": round(self.low, 4) if self.low is not None else None,
            "percent_change": (
                round(self.percent_change, 4)
                if self.percent_change is not None
                else None
            ),
            "as_of": self.as_of,
            "currency": self.currency,
            "source": self.source,
        }


class QuoteProvider(Protocol):
    def get_quotes(self, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
        ...


class HybridAshareQuoteProvider:
    """
    项目级默认行情源。

    优先走同花顺 Fuyao（当前已验证可稳定拿到沪深 A 的实时价），
    失败或不支持时自动回退到腾讯公开行情，避免让上层 agent 自己分支判断。
    """

    def __init__(
        self,
        *,
        primary_provider: QuoteProvider | None = None,
        fallback_provider: QuoteProvider | None = None,
        primary_exchanges: Iterable[str] = ("SH", "SZ"),
    ) -> None:
        self.primary_exchanges = {
            str(item or "").strip().upper() for item in primary_exchanges if str(item or "").strip()
        }
        self.primary_provider = primary_provider or self._build_primary_provider()
        self.fallback_provider = fallback_provider or TencentAshareQuoteProvider()

    def get_quotes(self, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
        normalized_symbols = [normalize_a_share_symbol(symbol)[2] for symbol in symbols]
        if not normalized_symbols:
            return {}

        primary_targets: list[str] = []
        fallback_targets: list[str] = []
        for symbol in normalized_symbols:
            _, exchange, _ = normalize_a_share_symbol(symbol)
            if self.primary_provider is not None and exchange in self.primary_exchanges:
                primary_targets.append(symbol)
            else:
                fallback_targets.append(symbol)

        quotes: dict[str, dict[str, Any]] = {}
        provider_errors: list[str] = []

        if primary_targets and self.primary_provider is not None:
            try:
                primary_quotes = self.primary_provider.get_quotes(primary_targets)
            except Exception as exc:
                provider_errors.append(f"fuyao={exc}")
                fallback_targets.extend(primary_targets)
            else:
                quotes.update(primary_quotes)
                fallback_targets.extend(
                    symbol for symbol in primary_targets if symbol not in primary_quotes
                )

        dedup_fallback_targets = list(dict.fromkeys(fallback_targets))
        if dedup_fallback_targets:
            try:
                quotes.update(self.fallback_provider.get_quotes(dedup_fallback_targets))
            except Exception as exc:
                provider_errors.append(f"fallback={exc}")

        missing = [symbol for symbol in normalized_symbols if symbol not in quotes]
        if missing:
            detail = "; ".join(provider_errors) if provider_errors else "unknown"
            raise RuntimeError(
                f"未获取到实时行情: {', '.join(missing)} | provider_errors={detail}"
            )

        return {symbol: quotes[symbol] for symbol in normalized_symbols}

    def _build_primary_provider(self) -> QuoteProvider | None:
        try:
            from .tonghuashun_fuyao_quote_provider import TonghuashunFuyaoQuoteProvider
        except Exception:
            return None
        return TonghuashunFuyaoQuoteProvider()


@lru_cache(maxsize=1)
def build_default_quote_provider() -> QuoteProvider:
    """返回项目默认行情源，给主策/模拟盘/接口层统一复用。"""

    return HybridAshareQuoteProvider()


class TencentAshareQuoteProvider:
    QUOTE_URLS = (
        "https://qt.gtimg.cn/q={query}",
        "http://qt.gtimg.cn/q={query}",
    )

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        user_agent: str = "Mozilla/5.0",
        referer: str = "https://gu.qq.com",
    ) -> None:
        self.timeout = timeout
        self.user_agent = user_agent
        self.referer = referer

    def get_quotes(self, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
        normalized_symbols = [normalize_a_share_symbol(symbol)[2] for symbol in symbols]
        if not normalized_symbols:
            return {}

        query = ",".join(self._to_provider_code(symbol) for symbol in normalized_symbols)
        payload = self._fetch_payload(query)

        parsed: dict[str, dict[str, Any]] = {}
        for line in payload.splitlines():
            result = self._parse_line(line)
            if not result:
                continue
            symbol, snapshot = result
            parsed[symbol] = snapshot

        missing = [symbol for symbol in normalized_symbols if symbol not in parsed]
        if missing:
            raise RuntimeError(f"未获取到实时行情: {', '.join(missing)}")

        return {symbol: parsed[symbol] for symbol in normalized_symbols}

    def _fetch_payload(self, query: str) -> str:
        last_error: Exception | None = None
        for url_template in self.QUOTE_URLS:
            request = urllib.request.Request(
                url_template.format(query=query),
                headers={
                    "User-Agent": self.user_agent,
                    "Referer": self.referer,
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return response.read().decode("gbk", errors="ignore")
            except Exception as exc:
                last_error = exc
        raise RuntimeError(f"实时行情请求失败: {last_error}")

    def _to_provider_code(self, symbol: str) -> str:
        code, exchange, _ = normalize_a_share_symbol(symbol)
        return f"{MARKET_PREFIXES[exchange]}{code}"

    def _parse_line(self, line: str) -> tuple[str, dict[str, Any]] | None:
        content = line.strip()
        if not content:
            return None

        match = QUOTE_LINE_RE.match(content)
        if not match:
            return None

        market_code = match.group("market_code")
        exchange = market_code[:2].upper()
        code = market_code[2:]
        symbol = f"{code}.{exchange}"
        parts = match.group("body").split("~")

        price = _safe_float(parts[3] if len(parts) > 3 else None)
        if not price or price <= 0:
            return None

        snapshot = QuoteSnapshot(
            symbol=symbol,
            code=code,
            exchange=exchange,
            name=parts[1] if len(parts) > 1 else None,
            price=price,
            previous_close=_safe_float(parts[4] if len(parts) > 4 else None),
            open_price=_safe_float(parts[5] if len(parts) > 5 else None),
            as_of=_parse_timestamp(parts[30] if len(parts) > 30 else None),
            percent_change=_safe_float(parts[32] if len(parts) > 32 else None),
            high=_safe_float(parts[33] if len(parts) > 33 else None),
            low=_safe_float(parts[34] if len(parts) > 34 else None),
            source="tencent_realtime_quote",
        )
        return symbol, snapshot.to_dict()


class StaticQuoteProvider:
    """给测试或离线演示使用的固定行情源。"""

    def __init__(
        self,
        quotes: dict[str, float | dict[str, Any]] | None = None,
    ) -> None:
        self._quotes: dict[str, dict[str, Any]] = {}
        for symbol, value in (quotes or {}).items():
            if isinstance(value, dict):
                self.set_quote(symbol, **value)
            else:
                self.set_quote(symbol, price=value)

    def set_quote(
        self,
        symbol: str,
        *,
        price: float,
        name: str | None = None,
        previous_close: float | None = None,
        open_price: float | None = None,
        high: float | None = None,
        low: float | None = None,
        percent_change: float | None = None,
        as_of: str | None = None,
        source: str = "static_quote",
    ) -> None:
        code, exchange, normalized_symbol = normalize_a_share_symbol(symbol)
        snapshot = QuoteSnapshot(
            symbol=normalized_symbol,
            code=code,
            exchange=exchange,
            name=name,
            price=float(price),
            previous_close=previous_close,
            open_price=open_price,
            high=high,
            low=low,
            percent_change=percent_change,
            as_of=as_of,
            source=source,
        )
        self._quotes[normalized_symbol] = snapshot.to_dict()

    def get_quotes(self, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
        normalized_symbols = [normalize_a_share_symbol(symbol)[2] for symbol in symbols]
        missing = [symbol for symbol in normalized_symbols if symbol not in self._quotes]
        if missing:
            raise RuntimeError(f"静态行情缺失: {', '.join(missing)}")
        return {symbol: dict(self._quotes[symbol]) for symbol in normalized_symbols}


__all__ = [
    "build_default_quote_provider",
    "HybridAshareQuoteProvider",
    "QuoteProvider",
    "QuoteSnapshot",
    "StaticQuoteProvider",
    "TencentAshareQuoteProvider",
    "infer_a_share_exchange",
    "normalize_a_share_symbol",
]
