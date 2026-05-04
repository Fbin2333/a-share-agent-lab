"""
第一层市场许可稳定接口。

提供：
- collect_market_regime(): 运行固定 query 词库并生成 market regime 报告
- load_cached_market_regime(): 读取 runtime/market_regime/ 缓存
- write_cached_market_regime(): 按交易日落盘并刷新 latest
- build_ai_market_regime_context(): 生成适合 AI / shell 复用的 prompt_context
"""

from __future__ import annotations

import copy
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from wyckoff_quant.core.market_regime_engine import (
    FIXED_QUERY_LIBRARY,
    SUPPLEMENTAL_QUERY_LIBRARY,
    generate_market_regime_report,
)
from wyckoff_quant.data.tonghuashun_screener_provider import TonghuashunScreenerProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
MARKET_REGIME_CACHE_DIRNAME = "market_regime"
MARKET_REGIME_CACHE_LATEST = "latest.json"


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_market_regime_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / MARKET_REGIME_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_market_regime_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_market_regime_cache_dir(runtime_root) / MARKET_REGIME_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def load_cached_market_regime(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_market_regime_context(payload)


def write_cached_market_regime(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 market regime 缓存")

    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_market_regime_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / MARKET_REGIME_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def _find_previous_trade_date(
    runtime_root: str | Path | None,
    current_trade_date: str,
) -> str | None:
    cache_dir = get_market_regime_cache_dir(runtime_root)
    if not cache_dir.exists():
        return None
    try:
        current = date.fromisoformat(current_trade_date)
    except ValueError:
        return None

    candidates: list[date] = []
    for path in cache_dir.glob("*.json"):
        if path.name == MARKET_REGIME_CACHE_LATEST:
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


def collect_market_regime_query_results(
    *,
    provider: TonghuashunScreenerProvider | None = None,
    limit: int = 200,
    include_supplemental: bool = True,
) -> dict[str, dict[str, Any]]:
    provider = provider or TonghuashunScreenerProvider()
    query_library = list(FIXED_QUERY_LIBRARY)
    if include_supplemental:
        query_library.extend(SUPPLEMENTAL_QUERY_LIBRARY)

    results: dict[str, dict[str, Any]] = {}
    for key, query in query_library:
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


def _format_reason_line(lines: list[str], result: dict[str, Any]) -> None:
    permission = result.get("market_permission") or {}
    reason = permission.get("reason") or []
    if not reason:
        lines.append("- 核心原因: 当前没有高信号说明。")
        return
    for item in reason:
        lines.append(f"- {item}")


def build_ai_market_regime_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    market_permission = payload.get("market_permission") or {}
    metrics = payload.get("evidence_metrics") or {}
    data_quality = payload.get("data_quality") or {}

    attack_permission = "允许" if market_permission.get("attack_permission") else "不允许"
    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        f"采集时点: {payload.get('check_time') or '未知'}",
        (
            "市场许可: "
            f"{attack_permission} | "
            f"{market_permission.get('attack_level_label') or market_permission.get('attack_level') or '未知'} | "
            f"{market_permission.get('cycle_state_label') or market_permission.get('cycle_state') or '未知'} | "
            f"置信度 {market_permission.get('confidence_label') or market_permission.get('confidence') or '未知'}"
        ),
        "核心证据:",
    ]
    _format_reason_line(lines, payload)
    lines.extend(
        [
            "关键指标:",
            f"- 2进3 晋级率: {_format_ratio(metrics.get('two_to_three_promotion_ratio'))}",
            f"- 3进4 晋级率: {_format_ratio(metrics.get('three_to_four_promotion_ratio'))}",
            f"- 高位存活率: {_format_ratio(metrics.get('high_level_survival_ratio'))}",
            f"- 炸板率: {_format_ratio(metrics.get('broken_limit_up_ratio'))}",
            f"- 昨日强股红盘率: {_format_ratio(metrics.get('prev_limit_up_red_ratio'))}",
            f"- 昨日强股大面率: {_format_ratio(metrics.get('prev_limit_up_drop_gt_3_ratio'))}",
            f"- 昨日龙头高开溢价率: {_format_ratio(metrics.get('leader_open_premium_ratio'))}",
            f"- 高位池集体走弱: {'是' if metrics.get('collective_weakness_flag') else '否'}",
        ]
    )
    risk_flags = market_permission.get("risk_flags") or []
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
    payload["interface_version"] = "market-regime/v1"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def collect_market_regime(
    *,
    provider: TonghuashunScreenerProvider | None = None,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    previous_snapshot: dict[str, Any] | None = None,
    leader_symbols: list[str] | None = None,
    extra_metrics: dict[str, Any] | None = None,
    limit: int = 200,
    persist: bool = True,
    include_supplemental: bool = True,
) -> dict[str, Any]:
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    if previous_snapshot is None:
        previous_trade_date = _find_previous_trade_date(runtime_root, resolved_trade_date)
        if previous_trade_date:
            previous_snapshot = _load_json(_dated_cache_path(runtime_root, previous_trade_date))

    query_results = collect_market_regime_query_results(
        provider=provider,
        limit=limit,
        include_supplemental=include_supplemental,
    )
    report = generate_market_regime_report(
        query_results,
        trade_date=resolved_trade_date,
        previous_snapshot=previous_snapshot,
        leader_symbols=leader_symbols,
        extra_metrics=extra_metrics,
    )
    context = build_ai_market_regime_context(report)
    if persist:
        write_cached_market_regime(context, runtime_root=runtime_root)
    return context


__all__ = [
    "MARKET_REGIME_CACHE_DIRNAME",
    "MARKET_REGIME_CACHE_LATEST",
    "build_ai_market_regime_context",
    "collect_market_regime",
    "collect_market_regime_query_results",
    "get_market_regime_cache_dir",
    "load_cached_market_regime",
    "write_cached_market_regime",
]
