from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from io import StringIO
from typing import Any, Sequence

import requests

from .base import BaseIntelProvider


TREASURY_XML_URL = "https://home.treasury.gov/sites/default/files/interest-rates/yield.xml"
YAHOO_TNX_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX"
FRED_DGS10_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"

TREASURY_TIMEOUT_SECONDS = 8.0
YAHOO_TIMEOUT_SECONDS = 12.0
FRED_TIMEOUT_SECONDS = 18.0


def treasury_yield_interpretation(value: float) -> str:
    if value >= 4.4:
        return "bearish_tech"
    if value < 4.3:
        return "bullish_tech"
    return "neutral"


def treasury_yield_message(signal: str) -> str:
    if signal == "bearish_tech":
        return "A股科技承压，考虑防守资产"
    if signal == "bullish_tech":
        return "科技股获支撑，可关注A股科技"
    return "中性区间，无明显方向"


class TreasuryYieldProvider(BaseIntelProvider):
    source_name = "treasury_yield"
    referer = "https://home.treasury.gov/"

    def fetch(self) -> dict[str, Any]:
        try:
            cached = self.load_cache(max_age_minutes=60)
            if cached is not None:
                return cached

            errors: list[str] = []
            value: float | None = None
            as_of_date = ""
            resolved_via = ""
            for loader in (
                self._fetch_from_treasury_xml,
                self._fetch_from_fred_csv,
                self._fetch_from_yahoo_chart,
            ):
                try:
                    value, as_of_date, resolved_via = loader()
                    break
                except (
                    OSError,
                    TypeError,
                    ValueError,
                    KeyError,
                    IndexError,
                    ET.ParseError,
                    csv.Error,
                    json.JSONDecodeError,
                    requests.RequestException,
                ) as exc:
                    loader_name = getattr(loader, "__name__", loader.__class__.__name__)
                    errors.append(f"{loader_name}: {exc}")

            if value is None or not resolved_via:
                stale = self.load_cache(max_age_minutes=None)
                if stale is not None:
                    stale_payload = dict(stale)
                    stale_payload["stale"] = True
                    stale_payload["stale_reason"] = "; ".join(errors)
                    return stale_payload
                raise ValueError("; ".join(errors) or "没有可用的美债 10 年期数据源")

            signal = treasury_yield_interpretation(value)
            payload = {
                "source": self.source_name,
                "symbol": "US10Y",
                "value": value,
                "unit": "%",
                "resolved_via": resolved_via,
                "as_of_date": as_of_date,
                "fetched_at": self._now_iso(),
                "signal": signal,
                "interpretation": treasury_yield_message(signal),
            }
            self.save_cache(payload)
            return payload
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            IndexError,
            ET.ParseError,
            csv.Error,
            json.JSONDecodeError,
            requests.RequestException,
        ) as exc:
            return self._error_result(str(exc))

    def _fetch_from_treasury_xml(self) -> tuple[float, str, str]:
        xml_text = self._get_text(
            TREASURY_XML_URL,
            referer=self.referer,
            timeout=TREASURY_TIMEOUT_SECONDS,
        )
        value, as_of_date = self._parse_treasury_xml(xml_text)
        return value, as_of_date, "treasury_xml"

    def _fetch_from_yahoo_chart(self) -> tuple[float, str, str]:
        self._sleep_before_fetch()
        last_error: Exception | None = None
        for _attempt in range(2):
            try:
                response = self.session.get(
                    YAHOO_TNX_CHART_URL,
                    params={"interval": "1d", "range": "10d"},
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Accept": "application/json,text/plain,*/*",
                        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                        "Referer": "https://finance.yahoo.com/",
                    },
                    timeout=YAHOO_TIMEOUT_SECONDS,
                )
                if response.status_code == 429:
                    last_error = requests.HTTPError(
                        f"429 Client Error: Too Many Requests for url: {response.url}",
                        response=response,
                    )
                    self.sleep_func(1.0)
                    continue
                response.raise_for_status()
                payload = response.json()
                value, as_of_date = self._parse_yahoo_chart(payload)
                return value, as_of_date, "yahoo_chart"
            except (
                OSError,
                TypeError,
                ValueError,
                KeyError,
                IndexError,
                json.JSONDecodeError,
                requests.RequestException,
            ) as exc:
                last_error = exc
        if last_error is None:
            raise ValueError("Yahoo chart 没有返回可用数据")
        raise last_error

    def _fetch_from_fred_csv(self) -> tuple[float, str, str]:
        csv_content = self._get_text(
            FRED_DGS10_CSV_URL,
            referer="https://fred.stlouisfed.org/",
            timeout=FRED_TIMEOUT_SECONDS,
        )
        value = self._parse_fred_csv(csv_content)
        return value, "", "fred_csv"

    def _parse_treasury_xml(self, content: str) -> tuple[float, str]:
        if not content.strip():
            raise ValueError("Treasury XML 为空")
        root = ET.fromstring(content)
        records: list[tuple[str, float]] = []
        for entry in root.iter():
            date_value: str | None = None
            yield_value: float | None = None
            for child in entry.iter():
                tag = child.tag.rsplit("}", 1)[-1]
                text = (child.text or "").strip()
                if not text:
                    continue
                normalized = tag.upper()
                if normalized in {"NEW_DATE", "DATE", "BC_DATE"}:
                    date_value = text[:10]
                elif normalized in {"BC_10YEAR", "TC_10YEAR"}:
                    try:
                        yield_value = round(float(text), 2)
                    except ValueError:
                        continue
            if date_value and yield_value is not None:
                records.append((date_value, yield_value))
        if not records:
            raise ValueError("Treasury XML 中没有可用的 10 年期收益率")
        records.sort(key=lambda item: item[0])
        latest_date, latest_value = records[-1]
        return latest_value, latest_date

    def _parse_yahoo_chart(self, payload: Any) -> tuple[float, str]:
        if not isinstance(payload, dict):
            raise ValueError("Yahoo 返回格式异常")
        chart = payload.get("chart")
        if not isinstance(chart, dict):
            raise ValueError("Yahoo chart 缺失")
        result = chart.get("result")
        if not isinstance(result, Sequence) or not result:
            raise ValueError("Yahoo chart 没有结果")
        series = result[0]
        if not isinstance(series, dict):
            raise ValueError("Yahoo chart 结果异常")

        timestamps = list(series.get("timestamp") or [])
        indicators = series.get("indicators")
        if not isinstance(indicators, dict):
            raise ValueError("Yahoo indicators 缺失")
        quotes = list(indicators.get("quote") or [])
        if not quotes or not isinstance(quotes[0], dict):
            raise ValueError("Yahoo quote 缺失")
        closes = list(quotes[0].get("close") or [])
        if not closes:
            raise ValueError("Yahoo close 缺失")

        latest_index = -1
        latest_value: float | None = None
        for index, close in enumerate(closes):
            if close in ("", None):
                continue
            try:
                latest_value = round(float(close), 3)
                latest_index = index
            except (TypeError, ValueError):
                continue
        if latest_value is None:
            raise ValueError("Yahoo close 没有可用值")

        as_of_date = ""
        if 0 <= latest_index < len(timestamps):
            try:
                timestamp = int(timestamps[latest_index])
                as_of_date = datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%d")
            except (TypeError, ValueError, OSError, OverflowError, AttributeError):
                as_of_date = ""

        return latest_value, as_of_date

    def _parse_fred_csv(self, content: str) -> float:
        reader = csv.DictReader(StringIO(content))
        latest_value: float | None = None
        for row in reader:
            raw_value = str(row.get("DGS10") or "").strip()
            if raw_value in {"", "."}:
                continue
            try:
                latest_value = round(float(raw_value), 2)
            except ValueError:
                continue
        if latest_value is None:
            raise ValueError("FRED CSV 中没有可用的 DGS10 数值")
        return latest_value
