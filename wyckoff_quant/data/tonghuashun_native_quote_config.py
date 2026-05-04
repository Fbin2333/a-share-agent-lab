"""
同花顺原生行情配置提取器。

从 Mac 客户端偏好设置中的 ``HXPassport`` 提取：
- 原生行情/功能服务器配置
- Level2 与 realorder 能力线索
- 与盘口/分时相关的本地模块提示

这层只做本地配置取证，不尝试还原 proprietary 行情协议。
"""

from __future__ import annotations

import plistlib
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_PREFERENCES_PATH = (
    Path.home()
    / "Library/Containers/cn.com.10jqka.macstockPro/"
    "Data/Library/Preferences/cn.com.10jqka.macstockPro.plist"
)

MODULE_HINT_KEYWORDS = (
    "PanKou",
    "FenShi",
    "Trend",
    "TradeDetail",
    "CapitalPieChart",
    "TradeStallsState",
)


def parse_hxpassport(raw: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for chunk in raw.split("|"):
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        key = key.strip()
        if key:
            fields[key] = value.strip()
    return fields


def _split_capabilities(raw: str) -> list[str]:
    return [item for item in raw.split(";") if item]


def _coerce_int(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_backup_nodes(raw: str) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    if not raw:
        return nodes

    for item in raw.split("#"):
        if not item:
            continue
        parts = item.split("-", 2)
        host = parts[0] if parts else None
        port = _coerce_int(parts[1]) if len(parts) > 1 else None
        label = parts[2] if len(parts) > 2 else None
        nodes.append(
            {
                "raw": item,
                "host": host,
                "port": port,
                "label": label,
            }
        )
    return nodes


def parse_server_clusters(raw: str) -> list[dict[str, Any]]:
    clusters: list[dict[str, Any]] = []
    if not raw:
        return clusters

    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(":")
        if len(parts) < 3:
            clusters.append({"raw": chunk})
            continue

        backup_blob = parts[3] if len(parts) > 3 else ""
        label = parts[4] if len(parts) > 4 else None
        route_slot = parts[5] if len(parts) > 5 else None
        route_bucket = parts[6] if len(parts) > 6 else None
        clusters.append(
            {
                "raw": chunk,
                "primary_host": parts[0],
                "port": _coerce_int(parts[1]),
                "capabilities": _split_capabilities(parts[2]),
                "backup_nodes": _parse_backup_nodes(backup_blob),
                "label": label or None,
                "route_slot": route_slot or None,
                "route_bucket": route_bucket or None,
            }
        )
    return clusters


def _parse_search_history(values: list[str]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for raw in values:
        parts = raw.split("|")
        if len(parts) < 3:
            continue
        items.append(
            {
                "raw": raw,
                "code": parts[0],
                "name": parts[1],
                "market": parts[2],
            }
        )
    return items


def _extract_module_hints(preferences: dict[str, Any]) -> list[dict[str, Any]]:
    hints: list[dict[str, Any]] = []
    for key, value in preferences.items():
        if not any(keyword in key for keyword in MODULE_HINT_KEYWORDS):
            continue
        hints.append({"key": key, "value": value})
    return sorted(hints, key=lambda item: item["key"])


def _looks_like_named_service(token: str) -> bool:
    return any(char.islower() for char in token)


def build_tonghuashun_native_quote_config(
    preferences: dict[str, Any],
) -> dict[str, Any]:
    passport_raw = str(preferences.get("HXPassport", "") or "")
    passport = parse_hxpassport(passport_raw)

    hq_clusters = parse_server_clusters(passport.get("M_hq", ""))
    hqdns_clusters = parse_server_clusters(passport.get("M_hqdns", ""))
    wg_clusters = parse_server_clusters(passport.get("M_wg", ""))

    discovered_capabilities = {
        capability
        for cluster in (hqdns_clusters + wg_clusters)
        for capability in cluster.get("capabilities", [])
    }
    discovered_services = sorted(
        capability
        for capability in discovered_capabilities
        if _looks_like_named_service(capability)
    )
    discovered_quote_channels = sorted(
        capability
        for capability in discovered_capabilities
        if not _looks_like_named_service(capability)
    )

    return {
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "tonghuashun_native_quote_config",
        "app_version": preferences.get("AppVersion"),
        "app_launch_time": preferences.get("AppLaunchTime"),
        "account": passport.get("account"),
        "product": passport.get("pro"),
        "client_version": passport.get("ver"),
        "user_level2": passport.get("level2"),
        "has_level2_entitlement": passport.get("level2") not in (None, "", "0"),
        "market_codes": _split_capabilities(passport.get("MarketCode", "")),
        "discovered_quote_channels": discovered_quote_channels,
        "discovered_services": discovered_services,
        "supports_realorder": "realorder" in discovered_services,
        "supports_calcprice": "calcprice" in discovered_services,
        "supports_calcext": "calcext" in discovered_services,
        "supports_search": "search" in discovered_services,
        "supports_block": "block" in discovered_services,
        "quote_preferences": {
            "trade_stalls_state": preferences.get("TradeStallsState"),
            "trade_stalls_state_hongkong": preferences.get("TradeStallsState_HongKong"),
            "trade_stalls_state_shen": preferences.get("TradeStallsState_Shen"),
            "call_auction_open": preferences.get("IsCallAuctionOpen"),
            "drawline_fenshi_open": preferences.get(
                "HX_MAC_USERDEFAULTS_KEY_DRAWLINEOPEN_FENSHI"
            ),
            "drawline_kline_open": preferences.get(
                "HX_MAC_USERDEFAULTS_KEY_DRAWLINEOPEN_KLINE"
            ),
        },
        "hq_clusters": hq_clusters,
        "hqdns_clusters": hqdns_clusters,
        "wg_clusters": wg_clusters,
        "simple_endpoints": {
            key: passport.get(key)
            for key in (
                "select",
                "download",
                "UpdateSvr",
                "UploadSelfStock",
                "DownloadSelfStock",
                "Foss_url",
            )
            if passport.get(key)
        },
        "module_hints": _extract_module_hints(preferences),
        "search_history": _parse_search_history(
            list(preferences.get("searchHistoryArrayKey", []))
        ),
    }


def read_tonghuashun_native_quote_config(
    preferences_path: str | Path = DEFAULT_PREFERENCES_PATH,
) -> dict[str, Any]:
    preferences_file = Path(preferences_path)
    with preferences_file.open("rb") as handle:
        preferences = plistlib.load(handle)
    result = build_tonghuashun_native_quote_config(preferences)
    result["preferences_path"] = str(preferences_file)
    return result


__all__ = [
    "build_tonghuashun_native_quote_config",
    "parse_hxpassport",
    "parse_server_clusters",
    "read_tonghuashun_native_quote_config",
]
