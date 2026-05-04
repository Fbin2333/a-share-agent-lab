"""
第三层主线识别稳定接口。
"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from wyckoff_quant.core.mainline_router import (
    FIXED_QUERY_LIBRARY,
    generate_mainline_router_report,
)
from wyckoff_quant.core.sector_sentiment_cycle import SectorSentimentCycleDetector
from wyckoff_quant.core.sector_strength import merge_and_rank_sector_snapshots
from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider
from wyckoff_quant.data.tonghuashun_screener_provider import TonghuashunScreenerProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
MAINLINE_ROUTER_CACHE_DIRNAME = "mainline_router"
MAINLINE_ROUTER_CACHE_LATEST = "latest.json"


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_mainline_router_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / MAINLINE_ROUTER_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_mainline_router_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_mainline_router_cache_dir(runtime_root) / MAINLINE_ROUTER_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def load_cached_mainline_router(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_mainline_router_context(payload)


def write_cached_mainline_router(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 mainline router 缓存")
    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_mainline_router_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / MAINLINE_ROUTER_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def collect_mainline_query_results(
    *,
    provider: TonghuashunScreenerProvider | None = None,
    limit: int = 200,
) -> dict[str, dict[str, Any]]:
    provider = provider or TonghuashunScreenerProvider()
    results: dict[str, dict[str, Any]] = {}
    for key, query in FIXED_QUERY_LIBRARY:
        payload = provider.search_by_query(query, limit=limit)
        candidates = list(payload.get("candidates") or [])
        results[key] = {
            "query": query,
            "count": payload.get("total", len(candidates)),
            "symbols": [
                str(item.get("symbol") or item.get("code") or "").strip().upper()
                for item in candidates
                if str(item.get("symbol") or item.get("code") or "").strip()
            ],
        }
    return results


def collect_mainline_sector_components(
    *,
    provider: TonghuashunScreenerProvider,
    ranked_sectors: list[dict[str, Any]],
    limit: int = 120,
    topn: int = 8,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    components: dict[str, dict[str, Any]] = {}
    collection_meta = {
        "source": "ths_sector_name_query",
        "queried_sectors": [],
        "errors": [],
    }
    for sector in ranked_sectors[: max(1, int(topn))]:
        sector_name = str(sector.get("sector_name") or "").strip()
        sector_code = str(sector.get("sector_code") or sector_name).strip()
        if not sector_name:
            continue
        try:
            payload = provider.search_by_query(sector_name, limit=limit)
            symbols = [
                str(item.get("symbol") or item.get("code") or "").strip().upper()
                for item in payload.get("candidates") or []
                if str(item.get("symbol") or item.get("code") or "").strip()
            ]
            components[sector_code] = {
                "sector_code": sector_code,
                "sector_name": sector_name,
                "sector_type": sector.get("sector_type"),
                "query": sector_name,
                "count": payload.get("total", len(symbols)),
                "symbols": symbols,
            }
            collection_meta["queried_sectors"].append(
                {
                    "sector_code": sector_code,
                    "sector_name": sector_name,
                    "symbol_count": len(symbols),
                }
            )
        except Exception as exc:
            collection_meta["errors"].append(
                {
                    "sector_code": sector_code,
                    "sector_name": sector_name,
                    "error": str(exc),
                }
            )
    return components, collection_meta


def build_ai_mainline_router_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    decision = payload.get("mainline_decision") or {}
    mainline = payload.get("mainline") or {}
    secondary = payload.get("secondary_mainline") or {}
    data_quality = payload.get("data_quality") or {}

    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        f"采集时点: {payload.get('check_time') or '未知'}",
        (
            "主线结论: "
            f"{mainline.get('sector_name') or '未知'} | "
            f"{decision.get('mainline_status_label') or decision.get('mainline_status') or '未知'} | "
            f"{decision.get('clarity_label') or decision.get('clarity') or '未知'} | "
            f"{decision.get('tradability_label') or decision.get('tradability') or '未知'}"
        ),
        f"映射状态: {decision.get('mapping_status_label') or decision.get('mapping_status') or '未知'}",
    ]
    if secondary:
        lines.append(
            f"次主线: {secondary.get('sector_name') or '未知'} | 领先差 "
            f"{decision.get('lead_gap') if decision.get('lead_gap') is not None else 'N/A'}"
        )
    lines.extend(
        [
            "核心股:",
            f"- 主线核心: {', '.join(mainline.get('core_symbols') or []) or 'N/A'}",
            f"- 主线助攻: {', '.join(mainline.get('supporting_symbols') or []) or 'N/A'}",
            "关键指标:",
            f"- 涨停命中: {mainline.get('limit_up_hits') if mainline.get('limit_up_hits') is not None else 'N/A'}",
            (
                "- 连板命中: "
                f"{int(mainline.get('two_board_hits') or 0) + int(mainline.get('three_board_hits') or 0) + int(mainline.get('four_board_hits') or 0)}"
            ),
            f"- 大成交命中: {mainline.get('turnover_hits') if mainline.get('turnover_hits') is not None else 'N/A'}",
            f"- 资金流命中: {mainline.get('inflow_hits') if mainline.get('inflow_hits') is not None else 'N/A'}",
            f"- 昨日强股延续: {mainline.get('carry_hits') if mainline.get('carry_hits') is not None else 'N/A'}",
        ]
    )
    reason = decision.get("reason") or []
    if reason:
        lines.append("核心证据:")
        lines.extend(f"- {item}" for item in reason)
    risk_flags = decision.get("risk_flags") or []
    if risk_flags:
        lines.append("风险标记:")
        lines.extend(f"- {item}" for item in risk_flags)
    missing_fields = data_quality.get("missing_fields") or []
    assumptions = data_quality.get("assumptions") or []
    if missing_fields or assumptions:
        lines.append("数据质量:")
        if missing_fields:
            lines.append(f"- 缺失字段: {', '.join(str(item) for item in missing_fields)}")
        if assumptions:
            lines.append(f"- 使用假设: {', '.join(str(item) for item in assumptions)}")

    payload["interface_version"] = "mainline-router/v1"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def collect_mainline_router(
    *,
    screener_provider: TonghuashunScreenerProvider | None = None,
    sector_provider: EastmoneyProvider | None = None,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    sector_component_map: dict[str, Any] | None = None,
    auto_collect_components: bool = True,
    top_sector_count: int = 8,
    component_limit: int = 120,
    limit: int = 200,
    persist: bool = True,
) -> dict[str, Any]:
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    screener_provider = screener_provider or TonghuashunScreenerProvider()
    sector_provider = sector_provider or EastmoneyProvider()

    query_results = collect_mainline_query_results(
        provider=screener_provider,
        limit=limit,
    )
    sector_snapshots = sector_provider.get_sector_snapshot(sector_type="both")
    sector_analysis = SectorSentimentCycleDetector().analyze_batch(sector_snapshots) if sector_snapshots else []
    ranked_sectors = merge_and_rank_sector_snapshots(
        sector_snapshots,
        sector_analysis=sector_analysis,
    )

    sector_component_samples = None
    effective_sector_component_map = sector_component_map
    if effective_sector_component_map is None and auto_collect_components and ranked_sectors:
        effective_sector_component_map, sector_component_samples = collect_mainline_sector_components(
            provider=screener_provider,
            ranked_sectors=ranked_sectors,
            limit=component_limit,
            topn=top_sector_count,
        )

    report = generate_mainline_router_report(
        query_results,
        sector_snapshots=sector_snapshots,
        sector_analysis=sector_analysis,
        sector_component_map=effective_sector_component_map,
        trade_date=resolved_trade_date,
    )
    if sector_component_samples:
        report["sector_component_samples"] = sector_component_samples
        data_quality = dict(report.get("data_quality") or {})
        assumptions = list(data_quality.get("assumptions") or [])
        assumptions.append("sector_components_sampled_via_ths_sector_name_query")
        data_quality["assumptions"] = assumptions
        report["data_quality"] = data_quality

    context = build_ai_mainline_router_context(report)
    if persist:
        write_cached_mainline_router(context, runtime_root=runtime_root)
    return context


__all__ = [
    "MAINLINE_ROUTER_CACHE_DIRNAME",
    "MAINLINE_ROUTER_CACHE_LATEST",
    "build_ai_mainline_router_context",
    "collect_mainline_query_results",
    "collect_mainline_router",
    "collect_mainline_sector_components",
    "get_mainline_router_cache_dir",
    "load_cached_mainline_router",
    "write_cached_mainline_router",
]
