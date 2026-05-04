"""
东方财富公开 API 封装（无需登录）。

提供：
- 日线 K 线历史（前复权）
- 个股主力资金流向历史
- 板块（行业/概念）快照
"""

from __future__ import annotations

import concurrent.futures
import json
import math
import time
import urllib.parse
import urllib.request
from typing import Any


class EastmoneyProvider:
    """东方财富公开行情 API 封装。"""

    KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    FUND_FLOW_URL = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
    SECTOR_LIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        user_agent: str = "Mozilla/5.0",
        max_retries: int = 3,
        retry_delay: float = 0.5,
    ) -> None:
        self.timeout = timeout
        self.user_agent = user_agent
        self.max_retries = max(1, int(max_retries))
        self.retry_delay = max(0.0, float(retry_delay))

    def with_overrides(self, **kwargs: Any) -> "EastmoneyProvider":
        """返回一个继承当前配置、带局部覆盖的新 provider。"""
        return type(self)(
            timeout=float(kwargs.get("timeout", self.timeout)),
            user_agent=str(kwargs.get("user_agent", self.user_agent)),
            max_retries=int(kwargs.get("max_retries", self.max_retries)),
            retry_delay=float(kwargs.get("retry_delay", self.retry_delay)),
        )

    # ─────────────────────────────────────────────────────────────────────────
    # 公开接口
    # ─────────────────────────────────────────────────────────────────────────

    def get_daily_kline(self, symbol: str, days: int = 30) -> list[dict[str, Any]]:
        """获取个股日线 K 线历史（前复权）。

        返回每条：{"date","open","high","low","close","volume","turnover_rate","change_pct"}
        按日期升序排列，最后一条为最新交易日。
        """
        secid = self._symbol_to_secid(symbol)
        params = urllib.parse.urlencode(
            {
                "secid": secid,
                "klt": 101,       # 日线
                "fqt": 1,         # 前复权
                "lmt": days,
                "end": "20500101",
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            }
        )
        url = f"{self.KLINE_URL}?{params}"
        payload = self._fetch_json(url)

        klines_raw: list[str] = (
            payload.get("data") or {}
        ).get("klines") or []

        result: list[dict[str, Any]] = []
        for raw in klines_raw:
            parts = raw.split(",")
            if len(parts) < 11:
                continue
            # 字段顺序: date,open,close,high,low,vol,amount,amplitude,change_pct,change,turnover
            # f52=open, f53=close, f54=high, f55=low
            result.append(
                {
                    "date": parts[0],
                    "open": _safe_float(parts[1]),
                    "close": _safe_float(parts[2]),
                    "high": _safe_float(parts[3]),
                    "low": _safe_float(parts[4]),
                    "volume": _safe_float(parts[5]),
                    "turnover_rate": _safe_float(parts[10]),
                    "change_pct": _safe_float(parts[8]),
                }
            )

        return result

    def get_stock_fund_flow(self, symbol: str, days: int = 10) -> list[dict[str, Any]]:
        """获取个股主力资金流向历史。

        返回每条：{"date","main_net_inflow","large_net_inflow","xlarge_net_inflow","main_inflow_pct"}
        按日期升序排列。
        """
        secid = self._symbol_to_secid(symbol)
        params = urllib.parse.urlencode(
            {
                "secid": secid,
                "lmt": days,
                "fields": "f51,f52,f53,f54,f55,f56,f57,f58",
            }
        )
        url = f"{self.FUND_FLOW_URL}?{params}"
        payload = self._fetch_json(url)

        rows_raw: list[str] = (payload.get("data") or {}).get("list") or []

        result: list[dict[str, Any]] = []
        for raw in rows_raw:
            parts = raw.split(",")
            if len(parts) < 5:
                continue
            # f51=date, f52=main_net_inflow, f53=xlarge_net_inflow,
            # f54=large_net_inflow, f55=medium_net_inflow, f56=small_net_inflow,
            # f57=main_inflow_pct, f58=xlarge_inflow_pct
            result.append(
                {
                    "date": parts[0],
                    "main_net_inflow": _safe_float(parts[1]),
                    "xlarge_net_inflow": _safe_float(parts[2]),
                    "large_net_inflow": _safe_float(parts[3]),
                    "main_inflow_pct": _safe_float(parts[6] if len(parts) > 6 else None),
                }
            )

        return result

    def get_a_share_list(self) -> list[dict[str, Any]]:
        """获取全市场 A 股列表（当日快照）。

        返回每条：{"code","name","price","change_pct","market_cap_yi"}
        market_cap_yi 单位：亿元（None 表示停牌/数据缺失）
        change_pct 为当日涨跌幅百分比（如 2.35 表示涨 2.35%）

        可用于：
        - 大盘环境检查（统计上涨/下跌/平盘家数）
        - 获取市值用于规则3筛选
        """
        # A 股全市场 filter：沪主板+科创板+深主板+创业板+北交所
        fs = "m:0+t:6,m:0+t:13,m:0+t:80,m:1+t:2,m:1+t:23,m:1+t:62,m:4+t:4"
        fields = "f2,f3,f12,f14,f20"  # price, change_pct, code, name, market_cap
        page_size = 100
        first_page = self._fetch_json(self._build_a_share_list_url(1, page_size, fs, fields))
        first_data = first_page.get("data") or {}
        first_diff: list[dict[str, Any]] = first_data.get("diff") or []
        if not first_diff:
            raise RuntimeError("东方财富 A 股列表为空，接口可能暂时异常")
        total_count = _safe_int(first_data.get("total")) or len(first_diff)
        result = self._parse_a_share_diff(first_diff)

        total_pages = max(1, math.ceil(total_count / page_size))
        if total_pages <= 1:
            return result

        page_payloads: dict[int, dict[str, Any]] = {}
        max_workers = min(6, total_pages - 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_page = {
                executor.submit(
                    self._fetch_json,
                    self._build_a_share_list_url(pn, page_size, fs, fields),
                ): pn
                for pn in range(2, total_pages + 1)
            }
            for future in concurrent.futures.as_completed(future_to_page):
                page_payloads[future_to_page[future]] = future.result()

        for pn in range(2, total_pages + 1):
            data = (page_payloads.get(pn) or {}).get("data") or {}
            diff_list: list[dict[str, Any]] = data.get("diff") or []
            if not diff_list:
                continue
            result.extend(self._parse_a_share_diff(diff_list))

        if total_count and len(result) < total_count:
            raise RuntimeError(
                f"东方财富 A 股列表不完整，仅拿到 {len(result)}/{total_count} 条"
            )

        return result

    def get_sector_snapshot(self, sector_type: str = "both") -> list[dict[str, Any]]:
        """获取板块（行业/概念）今日快照。

        sector_type: "industry" / "concept" / "both"
        返回每条：{"code","name","sector_type","change_pct","main_net_inflow",
                   "rise_count","fall_count","limit_up_count","member_count"}
        """
        configs: list[tuple[str, str]] = []
        if sector_type in ("industry", "both"):
            configs.append(("m:90+t:2", "industry"))
        if sector_type in ("concept", "both"):
            configs.append(("m:90+t:3", "concept"))

        result: list[dict[str, Any]] = []
        for fs_filter, stype in configs:
            params = urllib.parse.urlencode(
                {
                    "pn": 1,
                    "pz": 500,
                    "po": 1,
                    "np": 1,
                    "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                    "fltt": 2,
                    "invt": 2,
                    "fid": "f3",
                    "fs": fs_filter,
                    "fields": "f12,f14,f3,f62,f104,f105,f128,f140,f141,f136",
                }
            )
            url = f"{self.SECTOR_LIST_URL}?{params}"
            payload = self._fetch_json(url)
            diff_list: list[dict[str, Any]] = (payload.get("data") or {}).get("diff") or []

            for item in diff_list:
                # f128 = 涨停家数，可能为 "-" 或不存在
                limit_up_raw = item.get("f128", "-")
                limit_up_count: int | None
                try:
                    limit_up_count = int(limit_up_raw) if limit_up_raw != "-" else None
                except (TypeError, ValueError):
                    limit_up_count = None

                rise_raw = item.get("f104", 0) or 0
                fall_raw = item.get("f105", 0) or 0

                result.append(
                    {
                        "code": str(item.get("f12", "")),
                        "name": str(item.get("f14", "")),
                        "sector_type": stype,
                        "change_pct": _safe_float(item.get("f3")),
                        "main_net_inflow": _safe_float(item.get("f62")),
                        "rise_count": int(rise_raw),
                        "fall_count": int(fall_raw),
                        "limit_up_count": limit_up_count,
                        "member_count": _safe_int(item.get("f136")),
                    }
                )

        return result

    # ─────────────────────────────────────────────────────────────────────────
    # 内部工具
    # ─────────────────────────────────────────────────────────────────────────

    def _symbol_to_secid(self, symbol: str) -> str:
        """将多种格式的股票代码转换为东方财富 secid 格式。

        600519 / 600519.SH / sh600519 → "1.600519"
        000001 / 000001.SZ / sz000001 → "0.000001"
        北交所 4/8 开头 → "0.xxxxxx"
        """
        raw = str(symbol).strip().upper()

        # 去掉交易所前缀 (sh/sz/bj)
        if raw[:2] in ("SH", "SZ", "BJ") and raw[2:].isdigit():
            exchange = raw[:2]
            code = raw[2:]
        elif "." in raw:
            parts = raw.split(".", 1)
            code = parts[0]
            exchange = parts[1].upper() if len(parts) > 1 else ""
        else:
            code = raw
            exchange = ""

        # 若 exchange 未确定，按代码前缀推断
        if not exchange:
            if code.startswith(("60", "68", "50", "51", "56", "58", "90", "11")):
                exchange = "SH"
            elif code.startswith(("00", "20", "30", "12", "15", "16", "18")):
                exchange = "SZ"
            elif code.startswith(("4", "8")):
                exchange = "BJ"

        market_id = "1" if exchange == "SH" else "0"
        return f"{market_id}.{code}"

    def _fetch_json(self, url: str) -> dict[str, Any]:
        """带退避重试的 JSON 请求，失败时抛 RuntimeError。"""
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                request = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": self.user_agent,
                        "Referer": "https://www.eastmoney.com/",
                    },
                )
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
        raise RuntimeError(
            f"东方财富接口返回异常: {url} | {last_error}"
        ) from last_error

    def _build_a_share_list_url(
        self,
        page_number: int,
        page_size: int,
        fs: str,
        fields: str,
    ) -> str:
        params = urllib.parse.urlencode(
            {
                "pn": page_number,
                "pz": page_size,
                "po": 1,
                "np": 1,
                "ut": "bd1d9ddb04089700cf9c27f6f7426281",
                "fltt": 2,
                "invt": 2,
                "fid": "f20",
                "fs": fs,
                "fields": fields,
            }
        )
        return f"{self.SECTOR_LIST_URL}?{params}"

    def _parse_a_share_diff(self, diff_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in diff_list:
            cap_raw = item.get("f20")
            market_cap_yi: float | None = None
            try:
                if cap_raw not in (None, "-", ""):
                    market_cap_yi = round(float(cap_raw) / 1e8, 2)
            except (TypeError, ValueError):
                pass

            result.append(
                {
                    "code": str(item.get("f12", "")),
                    "name": str(item.get("f14", "")),
                    "price": _safe_float(item.get("f2")),
                    "change_pct": _safe_float(item.get("f3")),
                    "market_cap_yi": market_cap_yi,
                }
            )
        return result


# ─────────────────────────────────────────────────────────────────────────────
# 辅助函数
# ─────────────────────────────────────────────────────────────────────────────


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None, "-"):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int | None:
    try:
        if value in ("", None, "-"):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = ["EastmoneyProvider"]
