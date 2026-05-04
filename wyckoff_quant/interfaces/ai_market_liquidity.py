"""
第二层流动性与资金强弱稳定接口。
"""

from __future__ import annotations

import copy
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.core.market_liquidity_engine import (
    FIXED_QUERY_LIBRARY,
    generate_market_liquidity_report,
)
from wyckoff_quant.core.sector_sentiment_cycle import SectorSentimentCycleDetector
from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider
from wyckoff_quant.data.tonghuashun_screener_provider import TonghuashunScreenerProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
MARKET_LIQUIDITY_CACHE_DIRNAME = "market_liquidity"
MARKET_LIQUIDITY_CACHE_LATEST = "latest.json"


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_market_liquidity_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / MARKET_LIQUIDITY_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_market_liquidity_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_market_liquidity_cache_dir(runtime_root) / MARKET_LIQUIDITY_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def load_cached_market_liquidity(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_market_liquidity_context(payload)


def write_cached_market_liquidity(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 market liquidity 缓存")
    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_market_liquidity_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / MARKET_LIQUIDITY_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def _find_previous_trade_date(runtime_root: str | Path | None, current_trade_date: str) -> str | None:
    cache_dir = get_market_liquidity_cache_dir(runtime_root)
    if not cache_dir.exists():
        return None
    try:
        current = date.fromisoformat(current_trade_date)
    except ValueError:
        return None
    candidates: list[date] = []
    for path in cache_dir.glob("*.json"):
        if path.name == MARKET_LIQUIDITY_CACHE_LATEST:
            continue
        try:
            parsed = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if parsed < current:
            candidates.append(parsed)
    if not candidates:
        return None
    return max(candidates).isoformat()


def collect_market_liquidity_query_results(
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


def _format_ratio(value: Any) -> str:
    if value in ("", None):
        return "N/A"
    return f"{float(value):.2%}"


def build_ai_market_liquidity_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    assessment = payload.get("liquidity_assessment") or {}
    sector_view = payload.get("sector_view") or {}
    strongest_sector = sector_view.get("strongest_sector") or {}
    second_sector = sector_view.get("second_sector") or {}
    sample_pools = payload.get("sample_pools") or {}
    core_liquidity = payload.get("core_liquidity") or {}
    data_quality = payload.get("data_quality") or {}

    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        f"采集时点: {payload.get('check_time') or '未知'}",
        (
            "流动性结论: "
            f"{assessment.get('capital_permission_label') or assessment.get('capital_permission_hint') or '未知'} | "
            f"置信度 {assessment.get('confidence_label') or assessment.get('confidence') or '未知'} | "
            f"得分 {assessment.get('liquidity_score') if assessment.get('liquidity_score') is not None else 'N/A'}"
        ),
        "板块层:",
        (
            f"- 最强板块: {strongest_sector.get('sector_name') or '未知'} | "
            f"涨跌 {float(strongest_sector.get('change_pct') or 0.0):+.2f}% | "
            f"热度 {strongest_sector.get('heat_score') or 0} | "
            f"涨停 {strongest_sector.get('limit_up_count') or 0}"
        ),
    ]
    if second_sector:
        lines.append(
            f"- 次强板块: {second_sector.get('sector_name') or '未知'} | "
            f"领先差 {sector_view.get('sector_lead_gap') if sector_view.get('sector_lead_gap') is not None else 'N/A'} | "
            f"资金差 {sector_view.get('sector_inflow_lead_gap') if sector_view.get('sector_inflow_lead_gap') is not None else 'N/A'}"
        )
    lines.extend(
        [
            "样本池:",
            f"- 大成交样本池: {sample_pools.get('active_turnover_pool_count') if sample_pools.get('active_turnover_pool_count') is not None else 'N/A'}",
            f"- 持续流入样本池: {sample_pools.get('persistent_inflow_pool_count') if sample_pools.get('persistent_inflow_pool_count') is not None else 'N/A'}",
            f"- 日内流入样本池: {sample_pools.get('intraday_inflow_pool_count') if sample_pools.get('intraday_inflow_pool_count') is not None else 'N/A'}",
            "核心集中:",
            f"- 核心标的: {', '.join(core_liquidity.get('core_symbols') or []) or 'N/A'}",
            f"- 集中度: {_format_ratio(core_liquidity.get('core_turnover_concentration_ratio'))} ({core_liquidity.get('core_turnover_mode') or 'unknown'})",
        ]
    )
    reason = assessment.get("reason") or []
    if reason:
        lines.append("核心证据:")
        lines.extend(f"- {item}" for item in reason)
    risk_flags = assessment.get("risk_flags") or []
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

    payload["interface_version"] = "market-liquidity/v1"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def collect_market_liquidity(
    *,
    screener_provider: TonghuashunScreenerProvider | None = None,
    sector_provider: EastmoneyProvider | None = None,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    symbol_metrics: Mapping[str, Mapping[str, Any]] | None = None,
    limit: int = 200,
    persist: bool = True,
) -> dict[str, Any]:
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    screener_provider = screener_provider or TonghuashunScreenerProvider()
    sector_provider = sector_provider or EastmoneyProvider()

    query_results = collect_market_liquidity_query_results(
        provider=screener_provider,
        limit=limit,
    )
    sector_snapshots = sector_provider.get_sector_snapshot(sector_type="both")
    sector_analysis = SectorSentimentCycleDetector().analyze_batch(sector_snapshots) if sector_snapshots else []

    report = generate_market_liquidity_report(
        query_results,
        sector_snapshots=sector_snapshots,
        sector_analysis=sector_analysis,
        symbol_metrics=symbol_metrics,
        trade_date=resolved_trade_date,
    )
    context = build_ai_market_liquidity_context(report)
    if persist:
        write_cached_market_liquidity(context, runtime_root=runtime_root)
    return context


__all__ = [
    "MARKET_LIQUIDITY_CACHE_DIRNAME",
    "MARKET_LIQUIDITY_CACHE_LATEST",
    "build_ai_market_liquidity_context",
    "collect_market_liquidity",
    "collect_market_liquidity_query_results",
    "get_market_liquidity_cache_dir",
    "load_cached_market_liquidity",
    "write_cached_market_liquidity",
]
