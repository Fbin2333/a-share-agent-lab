"""
Autonomous orchestration for the seven-layer Wyckoff master strategy.

This module is intentionally thin: each layer keeps its own contract and
cache. The orchestrator only decides what to refresh on each wake-up and
whether the seventh-layer bridge may hand actions to the paper-trading bridge.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, time
from pathlib import Path
from typing import Any, Callable, Mapping

from wyckoff_quant.agents.main_selection_agents import (
    CLOSE_REVIEW_PHASE,
    PHASE_WINDOWS,
    REVIEW_PHASE,
)
from wyckoff_quant.core.mainline_router import (
    FIXED_QUERY_LIBRARY as MAINLINE_QUERY_LIBRARY,
)
from wyckoff_quant.core.mainline_router import generate_mainline_router_report
from wyckoff_quant.core.market_liquidity_engine import (
    FIXED_QUERY_LIBRARY as LIQUIDITY_QUERY_LIBRARY,
)
from wyckoff_quant.core.market_liquidity_engine import generate_market_liquidity_report
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine
from wyckoff_quant.core.time_utils import is_a_share_trade_day
from wyckoff_quant.interfaces.ai_execution_bridge import (
    collect_execution_bridge,
    execute_execution_bridge_with_agent_bridge,
)
from wyckoff_quant.interfaces.ai_intraday_confirmation import (
    collect_intraday_confirmation,
    load_cached_intraday_confirmation,
)
from wyckoff_quant.interfaces.ai_mainline_router import collect_mainline_router
from wyckoff_quant.interfaces.ai_mainline_router import build_ai_mainline_router_context
from wyckoff_quant.interfaces.ai_mainline_router import load_cached_mainline_router
from wyckoff_quant.interfaces.ai_market_liquidity import collect_market_liquidity
from wyckoff_quant.interfaces.ai_market_liquidity import build_ai_market_liquidity_context
from wyckoff_quant.interfaces.ai_market_liquidity import load_cached_market_liquidity
from wyckoff_quant.interfaces.ai_market_regime import collect_market_regime
from wyckoff_quant.interfaces.ai_market_regime import load_cached_market_regime
from wyckoff_quant.interfaces.ai_structure_entry import collect_structure_entries
from wyckoff_quant.interfaces.ai_symbol_role_classifier import collect_symbol_roles

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
MASTER_AUTO_CACHE_DIRNAME = "master_strategy_auto"
MASTER_AUTO_CACHE_LATEST = "latest.json"
DEFAULT_MASTER_AGENT_ID = "nirvana"
DEFAULT_MASTER_DISPLAY_NAME = "涅槃主策"
DEFAULT_MASTER_MECHANISM = "nirvana_master_strategy_auto_v1"

MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(15, 0)

Collector = Callable[..., dict[str, Any]]
Executor = Callable[..., dict[str, Any]]
Loader = Callable[..., dict[str, Any] | None]
SyntheticFallback = Callable[[Exception], tuple[dict[str, Any] | None, str | None]]


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return _resolve_runtime_root(runtime_root) / MASTER_AUTO_CACHE_DIRNAME / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return _resolve_runtime_root(runtime_root) / MASTER_AUTO_CACHE_DIRNAME / MASTER_AUTO_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _in_market_hours(current: time) -> bool:
    return MARKET_OPEN <= current <= MARKET_CLOSE


def checkpoint_for_time(current: time) -> str | None:
    if time(9, 30) <= current <= time(9, 49, 59):
        return "09:35"
    if time(9, 50) <= current <= time(10, 29, 59):
        return "10:00"
    return None


def execution_phase_for_time(current: time, *, allow_off_window_execution: bool = False) -> str | None:
    review_start, review_end = PHASE_WINDOWS[REVIEW_PHASE]
    close_start, close_end = PHASE_WINDOWS[CLOSE_REVIEW_PHASE]
    if review_start <= current <= review_end:
        return REVIEW_PHASE
    if close_start <= current <= close_end:
        return CLOSE_REVIEW_PHASE
    if allow_off_window_execution and _in_market_hours(current):
        return REVIEW_PHASE
    return None


def _context_summary(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if not payload:
        return {}
    summary: dict[str, Any] = {}
    for key in (
        "interface_version",
        "trade_date",
        "generated_at",
        "checkpoint",
        "decision",
        "hard_failure",
    ):
        if key in payload:
            summary[key] = payload.get(key)
    if "entries" in payload:
        summary["entry_count"] = len(payload.get("entries") or [])
    if "symbol_roles" in payload:
        summary["symbol_role_count"] = len(payload.get("symbol_roles") or [])
    if "snapshots" in payload:
        summary["snapshot_checkpoints"] = sorted((payload.get("snapshots") or {}).keys())
    evidence_metrics = payload.get("evidence_metrics")
    if isinstance(evidence_metrics, Mapping):
        board_metric_keys = (
            "limit_up_count",
            "limit_down_count",
            "yesterday_limit_up_count",
            "two_board_count",
            "three_board_count",
            "four_plus_board_count",
            "touch_limit_up_count",
            "broken_limit_up_count",
            "broken_limit_up_ratio",
            "prev_limit_up_red_count",
            "prev_limit_up_red_ratio",
        )
        board_metrics = {
            key: evidence_metrics.get(key)
            for key in board_metric_keys
            if key in evidence_metrics
        }
        if board_metrics:
            summary["board_metrics"] = board_metrics
    query_results = payload.get("query_results")
    if isinstance(query_results, Mapping):
        board_query_keys = (
            "today_limit_up",
            "today_limit_down",
            "yesterday_limit_up",
            "two_board",
            "three_board",
            "four_plus_board",
            "four_board",
            "touch_limit_up",
            "broken_limit_up",
            "prev_limit_up_red",
        )
        board_query_counts = {}
        for key in board_query_keys:
            item = query_results.get(key)
            if isinstance(item, Mapping) and "count" in item:
                board_query_counts[key] = item.get("count")
        if board_query_counts:
            summary["board_query_counts"] = board_query_counts
    mainline = payload.get("mainline")
    if isinstance(mainline, Mapping):
        mainline_board_keys = (
            "limit_up_hits",
            "two_board_hits",
            "three_board_hits",
            "four_board_hits",
            "carry_hits",
            "core_symbols",
            "supporting_symbols",
        )
        mainline_board = {
            key: mainline.get(key)
            for key in mainline_board_keys
            if key in mainline
        }
        if mainline_board:
            summary["mainline_board"] = mainline_board
    prompt_context = str(payload.get("prompt_context") or "").strip()
    if prompt_context:
        summary["prompt_headline"] = prompt_context.splitlines()[0][:160]
    return summary


def _layer_ok(name: str, payload: Mapping[str, Any] | None) -> dict[str, Any]:
    return {
        "name": name,
        "status": "ok",
        "summary": _context_summary(payload),
    }


def _layer_skipped(name: str, reason: str) -> dict[str, Any]:
    return {
        "name": name,
        "status": "skipped",
        "reason": reason,
    }


def _layer_error(name: str, exc: Exception) -> dict[str, Any]:
    return {
        "name": name,
        "status": "error",
        "error": str(exc),
    }


def _layer_fallback(
    name: str,
    payload: Mapping[str, Any],
    *,
    error: Exception,
    source: str,
) -> dict[str, Any]:
    return {
        "name": name,
        "status": "fallback",
        "fallback_source": source,
        "error": str(error),
        "summary": _context_summary(payload),
    }


def _run_layer(
    layers: list[dict[str, Any]],
    name: str,
    fn: Callable[[], dict[str, Any]],
) -> dict[str, Any] | None:
    try:
        payload = fn()
    except Exception as exc:
        layers.append(_layer_error(name, exc))
        return None
    layers.append(_layer_ok(name, payload))
    return payload


def _load_fallback_context(
    *,
    loader: Loader,
    runtime_root: Path,
    trade_date: str,
) -> tuple[dict[str, Any] | None, str | None]:
    same_day = loader(runtime_root=runtime_root, trade_date=trade_date)
    if same_day:
        return same_day, "same_trade_date_cache"
    latest = loader(runtime_root=runtime_root, trade_date=None)
    if latest:
        return latest, "latest_cache"
    return None, None


def _dedup_symbols(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        symbol = str(value or "").strip().upper()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        ordered.append(symbol)
    return ordered


def _dedup_texts(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _load_cached_sector_snapshots(runtime_root: Path) -> list[dict[str, Any]]:
    sectors_root = runtime_root / "market_cache" / "sectors"
    snapshots: list[dict[str, Any]] = []
    for filename in ("concept.json", "industry.json"):
        payload = _load_json(sectors_root / filename) or {}
        for raw in payload.get("bars") or []:
            if isinstance(raw, Mapping):
                snapshots.append(dict(raw))
    return snapshots


def _candidate_symbols_from_payload(payload: Mapping[str, Any] | None) -> list[str]:
    symbols: list[Any] = []
    if not payload:
        return []
    for item in payload.get("candidates") or []:
        if isinstance(item, Mapping):
            symbols.append(item.get("symbol") or item.get("code"))
    for result in payload.get("results") or []:
        if not isinstance(result, Mapping):
            continue
        for item in result.get("candidates") or []:
            if isinstance(item, Mapping):
                symbols.append(item.get("symbol") or item.get("code"))
    return _dedup_symbols(symbols)


def _load_recent_candidate_symbols(
    runtime_root: Path,
    *,
    trade_date: str,
    agent_id: str,
) -> list[str]:
    selection_root = runtime_root / "selection_agents"
    candidates = [
        selection_root / "agents" / agent_id / "latest_review.json",
        selection_root / "agents" / agent_id / "latest_selection.json",
        selection_root / "public" / trade_date / "review.json",
        selection_root / "public" / trade_date / "selection.json",
        selection_root / "public" / "latest_review.json",
        selection_root / "public" / "latest_selection.json",
    ]
    symbols: list[Any] = []
    for path in candidates:
        payload = _load_json(path)
        symbols.extend(_candidate_symbols_from_payload(payload))
    return _dedup_symbols(symbols)[:20]


def _append_fallback_quality(
    payload: dict[str, Any],
    *,
    source: str,
    error: Exception,
) -> dict[str, Any]:
    data_quality = dict(payload.get("data_quality") or {})
    assumptions = list(data_quality.get("assumptions") or [])
    assumptions.extend(
        [
            "runtime_local_snapshot_after_realtime_error",
            source,
        ]
    )
    data_quality["assumptions"] = _dedup_texts(assumptions)
    risk_flags = list(data_quality.get("risk_flags") or [])
    risk_flags.append(f"realtime_collect_error={str(error)[:180]}")
    data_quality["risk_flags"] = risk_flags
    payload["data_quality"] = data_quality
    return payload


def _build_runtime_liquidity_fallback(
    *,
    runtime_root: Path,
    trade_date: str,
    agent_id: str,
    error: Exception,
) -> tuple[dict[str, Any] | None, str | None]:
    sector_snapshots = _load_cached_sector_snapshots(runtime_root)
    symbols = _load_recent_candidate_symbols(runtime_root, trade_date=trade_date, agent_id=agent_id)
    if not sector_snapshots and not symbols:
        return None, None
    query_results = {
        key: {
            "query": query,
            "count": len(symbols),
            "symbols": symbols,
        }
        for key, query in LIQUIDITY_QUERY_LIBRARY
    }
    report = generate_market_liquidity_report(
        query_results,
        sector_snapshots=sector_snapshots,
        sector_analysis=[],
        trade_date=trade_date,
    )
    _append_fallback_quality(
        report,
        source="liquidity_from_market_cache_and_selection_candidates",
        error=error,
    )
    return build_ai_market_liquidity_context(report), "runtime_local_snapshot"


def _build_runtime_mainline_fallback(
    *,
    runtime_root: Path,
    trade_date: str,
    agent_id: str,
    error: Exception,
) -> tuple[dict[str, Any] | None, str | None]:
    sector_snapshots = _load_cached_sector_snapshots(runtime_root)
    symbols = _load_recent_candidate_symbols(runtime_root, trade_date=trade_date, agent_id=agent_id)
    if not sector_snapshots and not symbols:
        return None, None
    query_results = {}
    for key, query in MAINLINE_QUERY_LIBRARY:
        if key == "active_turnover_pool":
            bucket = symbols
        elif key == "intraday_inflow_pool":
            bucket = symbols[:8]
        else:
            bucket = []
        query_results[key] = {
            "query": query,
            "count": len(bucket),
            "symbols": bucket,
        }
    sector_component_map = {}
    for sector in sector_snapshots[:3]:
        sector_code = str(sector.get("code") or sector.get("sector_code") or "").strip()
        sector_name = str(sector.get("name") or sector.get("sector_name") or "").strip()
        if sector_code:
            sector_component_map[sector_code] = symbols
        if sector_name:
            sector_component_map[sector_name] = symbols
    report = generate_mainline_router_report(
        query_results,
        sector_snapshots=sector_snapshots,
        sector_analysis=[],
        sector_component_map=sector_component_map,
        trade_date=trade_date,
    )
    _append_fallback_quality(
        report,
        source="mainline_from_market_cache_and_selection_candidates",
        error=error,
    )
    return build_ai_mainline_router_context(report), "runtime_local_snapshot"


def _run_layer_with_cache_fallback(
    layers: list[dict[str, Any]],
    name: str,
    fn: Callable[[], dict[str, Any]],
    *,
    fallback_loader: Loader,
    runtime_root: Path,
    trade_date: str,
    synthetic_fallback: SyntheticFallback | None = None,
) -> dict[str, Any] | None:
    try:
        payload = fn()
    except Exception as exc:
        try:
            fallback, source = _load_fallback_context(
                loader=fallback_loader,
                runtime_root=runtime_root,
                trade_date=trade_date,
            )
        except Exception:
            fallback, source = None, None
        if fallback and source:
            layers.append(_layer_fallback(name, fallback, error=exc, source=source))
            return fallback
        if synthetic_fallback:
            try:
                fallback, source = synthetic_fallback(exc)
            except Exception:
                fallback, source = None, None
            if fallback and source:
                layers.append(_layer_fallback(name, fallback, error=exc, source=source))
                return fallback
        layers.append(_layer_error(name, exc))
        return None
    layers.append(_layer_ok(name, payload))
    return payload


def _fallback_blocks_paper_execution(layers: list[dict[str, Any]], *, trade_date: str) -> bool:
    for layer in layers:
        if layer.get("status") != "fallback":
            continue
        source = str(layer.get("fallback_source") or "")
        summary = layer.get("summary") or {}
        layer_trade_date = str(summary.get("trade_date") or "")
        if source == "same_trade_date_cache":
            continue
        if source == "latest_cache" and layer_trade_date == trade_date:
            continue
        return True
    return False


def _default_strategy_configurator(
    *,
    agent_id: str,
    display_name: str,
    mechanism: str,
) -> dict[str, Any]:
    return PaperTradingEngine().handle_command(
        {
            "action": "configure_strategy",
            "strategy_id": agent_id,
            "display_name": display_name,
            "mechanism": mechanism,
        }
    )


def _default_execution_runner(**kwargs: Any) -> dict[str, Any]:
    execution_bridge_context = kwargs.pop("execution_bridge_context")
    return execute_execution_bridge_with_agent_bridge(
        execution_bridge_context,
        **kwargs,
    )


def _write_cached_master_auto(result: dict[str, Any], runtime_root: str | Path | None = None) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入主策自动巡检缓存")
    cache_dir = _resolve_runtime_root(runtime_root) / MASTER_AUTO_CACHE_DIRNAME
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / MASTER_AUTO_CACHE_LATEST
    text = json.dumps(result, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def _build_prompt_context(result: Mapping[str, Any]) -> str:
    lines = [
        f"七层主策自动巡检: {result.get('status')}",
        f"- 交易日: {result.get('trade_date')}",
        f"- 唤醒时间: {result.get('generated_at')}",
        f"- 盘中检查点: {result.get('checkpoint') or '无'}",
        f"- 执行阶段: {result.get('execution_phase') or '仅分析'}",
    ]
    for layer in result.get("layers") or []:
        text = f"- {layer.get('name')}: {layer.get('status')}"
        if layer.get("reason"):
            text += f" | {layer.get('reason')}"
        if layer.get("fallback_source"):
            text += f" | fallback={layer.get('fallback_source')}"
        if layer.get("error"):
            text += f" | {layer.get('error')}"
        lines.append(text)
    paper = result.get("paper_execution") or {}
    if paper:
        bridge = paper.get("bridge") or {}
        actions = bridge.get("bridge_actions") or []
        real_actions = [
            item for item in actions
            if item.get("op") in {"buy", "sell"} and item.get("status") == "ok"
        ]
        lines.append(f"- 模拟盘执行: {len(real_actions)} 笔真实动作")
    elif result.get("execution_skip_reason"):
        lines.append(f"- 模拟盘执行: {result.get('execution_skip_reason')}")
    return "\n".join(lines)


def run_master_strategy_auto(
    *,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    now: datetime | None = None,
    agent_id: str | None = None,
    display_name: str | None = None,
    mechanism: str = DEFAULT_MASTER_MECHANISM,
    execute_paper: bool = True,
    allow_outside_market_hours: bool = False,
    allow_off_window_execution: bool | None = None,
    execute_queue_board_proxy: bool = False,
    use_codex_referees: bool | None = None,
    collect_market_regime_fn: Collector = collect_market_regime,
    load_market_regime_fn: Loader = load_cached_market_regime,
    collect_market_liquidity_fn: Collector = collect_market_liquidity,
    load_market_liquidity_fn: Loader = load_cached_market_liquidity,
    collect_mainline_router_fn: Collector = collect_mainline_router,
    load_mainline_router_fn: Loader = load_cached_mainline_router,
    collect_intraday_confirmation_fn: Collector = collect_intraday_confirmation,
    load_intraday_confirmation_fn: Collector = load_cached_intraday_confirmation,
    collect_symbol_roles_fn: Collector = collect_symbol_roles,
    collect_structure_entries_fn: Collector = collect_structure_entries,
    collect_execution_bridge_fn: Collector = collect_execution_bridge,
    strategy_configurator: Executor = _default_strategy_configurator,
    execution_runner: Executor = _default_execution_runner,
    persist: bool = True,
) -> dict[str, Any]:
    runtime_root_path = _resolve_runtime_root(runtime_root)
    now = now or datetime.now().astimezone()
    resolved_trade_date = trade_date or now.date().isoformat()
    resolved_agent_id = agent_id or os.environ.get("WYCKOFF_MASTER_AUTO_AGENT_ID") or DEFAULT_MASTER_AGENT_ID
    resolved_display_name = display_name or (
        DEFAULT_MASTER_DISPLAY_NAME
        if resolved_agent_id == DEFAULT_MASTER_AGENT_ID
        else resolved_agent_id
    )
    resolved_allow_off_window = (
        _env_flag("WYCKOFF_MASTER_AUTO_ALLOW_OFF_WINDOW_EXECUTION", False)
        if allow_off_window_execution is None
        else allow_off_window_execution
    )
    resolved_use_codex = (
        _env_flag("WYCKOFF_MASTER_AUTO_USE_CODEX_REFEREES", True)
        if use_codex_referees is None
        else use_codex_referees
    )
    current_time = now.timetz().replace(tzinfo=None)

    if not allow_outside_market_hours and not is_a_share_trade_day(now):
        result = {
            "interface_version": "master-strategy-auto/v1",
            "status": "skipped",
            "reason": "non_trade_day",
            "trade_date": resolved_trade_date,
            "generated_at": now.isoformat(timespec="seconds"),
            "agent_id": resolved_agent_id,
            "layers": [],
        }
        result["prompt_context"] = _build_prompt_context(result)
        if persist:
            _write_cached_master_auto(result, runtime_root_path)
        return result

    if not allow_outside_market_hours and not _in_market_hours(current_time):
        result = {
            "interface_version": "master-strategy-auto/v1",
            "status": "skipped",
            "reason": "outside_market_hours",
            "trade_date": resolved_trade_date,
            "generated_at": now.isoformat(timespec="seconds"),
            "agent_id": resolved_agent_id,
            "layers": [],
        }
        result["prompt_context"] = _build_prompt_context(result)
        if persist:
            _write_cached_master_auto(result, runtime_root_path)
        return result

    checkpoint = checkpoint_for_time(current_time)
    execution_phase = execution_phase_for_time(
        current_time,
        allow_off_window_execution=resolved_allow_off_window,
    )
    layers: list[dict[str, Any]] = []

    market_context = _run_layer_with_cache_fallback(
        layers,
        "market_regime",
        lambda: collect_market_regime_fn(
            runtime_root=runtime_root_path,
            trade_date=resolved_trade_date,
            persist=True,
        ),
        fallback_loader=load_market_regime_fn,
        runtime_root=runtime_root_path,
        trade_date=resolved_trade_date,
    )
    liquidity_context = _run_layer_with_cache_fallback(
        layers,
        "market_liquidity",
        lambda: collect_market_liquidity_fn(
            runtime_root=runtime_root_path,
            trade_date=resolved_trade_date,
            persist=True,
        ),
        fallback_loader=load_market_liquidity_fn,
        runtime_root=runtime_root_path,
        trade_date=resolved_trade_date,
        synthetic_fallback=lambda exc: _build_runtime_liquidity_fallback(
            runtime_root=runtime_root_path,
            trade_date=resolved_trade_date,
            agent_id=resolved_agent_id,
            error=exc,
        ),
    )
    mainline_context = _run_layer_with_cache_fallback(
        layers,
        "mainline_router",
        lambda: collect_mainline_router_fn(
            runtime_root=runtime_root_path,
            trade_date=resolved_trade_date,
            persist=True,
        ),
        fallback_loader=load_mainline_router_fn,
        runtime_root=runtime_root_path,
        trade_date=resolved_trade_date,
        synthetic_fallback=lambda exc: _build_runtime_mainline_fallback(
            runtime_root=runtime_root_path,
            trade_date=resolved_trade_date,
            agent_id=resolved_agent_id,
            error=exc,
        ),
    )

    intraday_context: dict[str, Any] | None = None
    if checkpoint and market_context and mainline_context:
        intraday_context = _run_layer(
            layers,
            "intraday_confirmation",
            lambda: collect_intraday_confirmation_fn(
                runtime_root=runtime_root_path,
                trade_date=resolved_trade_date,
                checkpoint=checkpoint,
                market_regime_context=market_context,
                mainline_router_context=mainline_context,
                persist=True,
            ),
        )
    elif checkpoint:
        layers.append(_layer_skipped("intraday_confirmation", "missing_market_or_mainline_context"))
    else:
        try:
            intraday_context = load_intraday_confirmation_fn(
                runtime_root=runtime_root_path,
                trade_date=resolved_trade_date,
            )
        except Exception as exc:
            layers.append(_layer_error("intraday_confirmation", exc))
            intraday_context = None
        else:
            if intraday_context:
                layers.append(_layer_ok("intraday_confirmation", intraday_context))
            else:
                layers.append(_layer_skipped("intraday_confirmation", "no_checkpoint_for_current_time"))

    symbol_role_context: dict[str, Any] | None = None
    if mainline_context:
        symbol_role_context = _run_layer(
            layers,
            "symbol_role_classifier",
            lambda: collect_symbol_roles_fn(
                runtime_root=runtime_root_path,
                trade_date=resolved_trade_date,
                mainline_router_context=mainline_context,
                intraday_confirmation_context=intraday_context,
                use_codex_mini_referee=resolved_use_codex,
                persist=True,
            ),
        )
    else:
        layers.append(_layer_skipped("symbol_role_classifier", "missing_mainline_context"))

    structure_context: dict[str, Any] | None = None
    if symbol_role_context:
        structure_context = _run_layer(
            layers,
            "structure_entry",
            lambda: collect_structure_entries_fn(
                runtime_root=runtime_root_path,
                trade_date=resolved_trade_date,
                symbol_role_context=symbol_role_context,
                intraday_confirmation_context=intraday_context,
                use_codex_54_referee=resolved_use_codex,
                persist=True,
            ),
        )
    else:
        layers.append(_layer_skipped("structure_entry", "missing_symbol_role_context"))

    execution_context: dict[str, Any] | None = None
    if market_context and structure_context:
        execution_context = _run_layer(
            layers,
            "execution_bridge",
            lambda: collect_execution_bridge_fn(
                runtime_root=runtime_root_path,
                trade_date=resolved_trade_date,
                market_regime_context=market_context,
                liquidity_context=liquidity_context,
                mainline_context=mainline_context,
                intraday_confirmation_context=intraday_context,
                symbol_role_context=symbol_role_context,
                structure_entry_context=structure_context,
                persist=True,
            ),
        )
    else:
        layers.append(_layer_skipped("execution_bridge", "missing_market_or_structure_context"))

    paper_execution: dict[str, Any] | None = None
    execution_skip_reason: str | None = None
    if not execute_paper:
        execution_skip_reason = "paper_execution_disabled"
    elif not execution_context:
        execution_skip_reason = "missing_execution_bridge_context"
    elif _fallback_blocks_paper_execution(layers, trade_date=resolved_trade_date):
        execution_skip_reason = "fallback_context_not_current_for_paper_execution"
    elif not execution_phase:
        execution_skip_reason = "outside_execution_phase_window"
    else:
        try:
            strategy_configurator(
                agent_id=resolved_agent_id,
                display_name=resolved_display_name,
                mechanism=mechanism,
            )
            paper_execution = execution_runner(
                execution_bridge_context=execution_context,
                agent_id=resolved_agent_id,
                phase=execution_phase,
                runtime_root=runtime_root_path / "selection_agents",
                performance_root=runtime_root_path / "performance",
                enforce_phase_windows=not resolved_allow_off_window,
                execute_queue_board_proxy=execute_queue_board_proxy,
            )
        except Exception as exc:
            execution_skip_reason = f"paper_execution_error: {exc}"

    has_layer_error = any(layer.get("status") == "error" for layer in layers)
    has_fallback = any(layer.get("status") == "fallback" for layer in layers)
    status = "partial" if has_layer_error else "degraded" if has_fallback else "ok"
    result = {
        "interface_version": "master-strategy-auto/v1",
        "status": status,
        "trade_date": resolved_trade_date,
        "generated_at": now.isoformat(timespec="seconds"),
        "agent_id": resolved_agent_id,
        "checkpoint": checkpoint,
        "execution_phase": execution_phase,
        "allow_off_window_execution": resolved_allow_off_window,
        "execute_queue_board_proxy": bool(execute_queue_board_proxy),
        "use_codex_referees": resolved_use_codex,
        "layers": layers,
        "paper_execution": paper_execution,
        "execution_skip_reason": execution_skip_reason,
    }
    result["prompt_context"] = _build_prompt_context(result)
    if persist:
        _write_cached_master_auto(result, runtime_root_path)
    return result


__all__ = [
    "DEFAULT_MASTER_AGENT_ID",
    "MASTER_AUTO_CACHE_DIRNAME",
    "checkpoint_for_time",
    "execution_phase_for_time",
    "run_master_strategy_auto",
]
