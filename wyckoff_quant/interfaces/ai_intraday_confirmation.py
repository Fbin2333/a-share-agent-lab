"""
第四层盘中兑现验证稳定接口。
"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.core.intraday_confirmation_engine import (
    CHECKPOINT_ORDER,
    generate_intraday_confirmation_report,
)
from wyckoff_quant.core.orderbook_behavior_analyzer import analyze_orderbook_behavior
from wyckoff_quant.core.sector_sentiment_cycle import SectorSentimentCycleDetector
from wyckoff_quant.core.sector_strength import merge_and_rank_sector_snapshots
from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider
from wyckoff_quant.data.tonghuashun_fuyao_quote_provider import TonghuashunFuyaoQuoteProvider
from wyckoff_quant.interfaces.ai_mainline_router import load_cached_mainline_router
from wyckoff_quant.interfaces.ai_market_regime import load_cached_market_regime

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
INTRADAY_CONFIRMATION_CACHE_DIRNAME = "intraday_confirmation_snapshots"
INTRADAY_CONFIRMATION_CACHE_LATEST = "latest.json"


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_intraday_confirmation_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / INTRADAY_CONFIRMATION_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_intraday_confirmation_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_intraday_confirmation_cache_dir(runtime_root) / INTRADAY_CONFIRMATION_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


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


def _dedup_symbols(values: Sequence[Any] | None) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values or []:
        text = str(value or "").strip().upper()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _dedup_texts(values: Sequence[Any] | None) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _checkpoint_slug(checkpoint: str) -> str:
    return checkpoint.replace(":", "")


def _pct_from_reference(current: float | None, reference: float | None) -> float | None:
    if current is None or reference in (None, 0.0, 0):
        return None
    return round((current / reference - 1.0) * 100.0, 4)


def _mean(values: Sequence[float | None]) -> float | None:
    numbers = [float(item) for item in values if item is not None]
    if not numbers:
        return None
    return round(sum(numbers) / len(numbers), 4)


def _normalize_checkpoint(checkpoint: str) -> str:
    text = str(checkpoint or "").strip()
    if text not in CHECKPOINT_ORDER:
        raise ValueError(f"不支持的 checkpoint: {checkpoint}")
    return text


def _next_checkpoint(checkpoint: str) -> str | None:
    try:
        index = CHECKPOINT_ORDER.index(checkpoint)
    except ValueError:
        return None
    if index + 1 >= len(CHECKPOINT_ORDER):
        return None
    return CHECKPOINT_ORDER[index + 1]


def _snapshot_item_map(snapshot: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    items = list(((snapshot or {}).get("items") or []))
    for item in items:
        symbol = str(item.get("symbol") or "").strip().upper()
        if symbol:
            result[symbol] = dict(item)
    return result


def _bulk_capture_snapshot(
    provider: TonghuashunFuyaoQuoteProvider,
    symbols: Sequence[str],
) -> dict[str, Any]:
    normalized = _dedup_symbols(symbols)
    if not normalized:
        return {"requested_symbols": [], "items": [], "captured_at": None}
    return provider.get_snapshot(normalized)


def _compute_pullback_score(bundle: Mapping[str, Any]) -> float | None:
    trend_points = list(((bundle.get("trend") or {}).get("points") or []))
    snapshot_items = list(((bundle.get("snapshot") or {}).get("items") or []))
    item = snapshot_items[0] if snapshot_items else {}
    open_price = _safe_float(item.get("open_price"))
    current_price = _safe_float(item.get("price"))
    if current_price is None and trend_points:
        current_price = _safe_float(trend_points[-1].get("price"))
    if current_price is None or open_price in (None, 0.0):
        return None

    high_price = current_price
    for point in trend_points:
        price = _safe_float(point.get("price"))
        if price is not None:
            high_price = max(high_price, price)

    if high_price <= 0:
        return None
    if current_price >= high_price * 0.997:
        return 90.0
    if current_price >= open_price:
        retrace = 1.0
        if high_price > open_price:
            retrace = (current_price - open_price) / max(high_price - open_price, 0.0001)
        return round(65.0 + max(0.0, min(retrace, 1.0)) * 25.0, 2)
    drawdown = (current_price - open_price) / open_price
    return round(max(6.0, 60.0 + drawdown * 420.0), 2)


def _compute_orderbook_support_score(bundle: Mapping[str, Any]) -> float | None:
    analysis = analyze_orderbook_behavior(dict(bundle))
    if not analysis:
        return None

    score = 50.0
    score += (float(analysis.get("buy_pressure") or 0.5) - 0.5) * 48.0
    imbalance = str(analysis.get("queue_imbalance") or "")
    if imbalance == "buy_heavy":
        score += 12.0
    elif imbalance == "sell_heavy":
        score -= 14.0

    defense = str(((analysis.get("key_level_defense") or {}).get("defense_strength")) or "")
    if defense == "strong":
        score += 14.0
    elif defense == "moderate":
        score += 7.0
    elif defense == "weak":
        score -= 5.0

    sweep = str(((analysis.get("active_sweep") or {}).get("direction")) or "")
    if sweep == "buy":
        score += 8.0
    elif sweep == "sell":
        score -= 8.0

    phase = str(analysis.get("session_phase_strength") or "")
    if phase in {"morning_strong", "afternoon_strong"}:
        score += 6.0
    elif phase == "eod_dump":
        score -= 12.0

    return round(max(0.0, min(100.0, score)), 2)


def _capture_bundle_metrics(
    provider: TonghuashunFuyaoQuoteProvider,
    symbols: Sequence[str],
    *,
    missing_fields: list[str],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for symbol in _dedup_symbols(symbols):
        try:
            bundle = provider.capture_intraday_bundle(symbol, include_order_queue=True)
        except Exception:
            missing_fields.append(f"bundle.{symbol}")
            continue
        snapshot_items = list(((bundle.get("snapshot") or {}).get("items") or []))
        quote_item = dict(snapshot_items[0]) if snapshot_items else {}
        result[symbol] = {
            "symbol": symbol,
            "price": _safe_float(quote_item.get("price")),
            "previous_close": _safe_float(quote_item.get("previous_close")),
            "open_price": _safe_float(quote_item.get("open_price")),
            "pullback_score": _compute_pullback_score(bundle),
            "orderbook_support_score": _compute_orderbook_support_score(bundle),
        }
    return result


def _is_red(quote_item: Mapping[str, Any]) -> bool:
    price = _safe_float(quote_item.get("price"))
    previous_close = _safe_float(quote_item.get("previous_close"))
    return price is not None and previous_close is not None and price > previous_close


def _is_alive(quote_item: Mapping[str, Any]) -> bool:
    price = _safe_float(quote_item.get("price"))
    previous_close = _safe_float(quote_item.get("previous_close"))
    open_price = _safe_float(quote_item.get("open_price"))
    if price is None:
        return False
    thresholds = [value for value in (previous_close, open_price) if value not in (None, 0.0)]
    if not thresholds:
        return False
    return price >= min(thresholds) * 0.99


def _count_alive(quote_map: Mapping[str, Mapping[str, Any]], symbols: Sequence[str]) -> int | None:
    normalized = _dedup_symbols(symbols)
    if not normalized:
        return 0
    available = [quote_map.get(symbol) for symbol in normalized if quote_map.get(symbol)]
    if not available:
        return None
    return sum(1 for item in available if _is_alive(item))


def _compute_sector_state(
    sector_provider: EastmoneyProvider,
    *,
    mainline_name: str | None,
    mainline_code: str | None,
    runner_up_name: str | None,
    runner_up_code: str | None,
    missing_fields: list[str],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
    sector_snapshots = sector_provider.get_sector_snapshot(sector_type="both")
    if not sector_snapshots:
        missing_fields.append("sector_snapshot_current")
        return None, None, []
    sector_analysis = SectorSentimentCycleDetector().analyze_batch(sector_snapshots)
    ranked = merge_and_rank_sector_snapshots(sector_snapshots, sector_analysis=sector_analysis)

    def _pick(name: str | None, code: str | None) -> dict[str, Any] | None:
        for item in ranked:
            if code and str(item.get("sector_code") or "").strip() == code:
                return dict(item)
            if name and str(item.get("sector_name") or "").strip() == name:
                return dict(item)
        return None

    return _pick(mainline_name, mainline_code), _pick(runner_up_name, runner_up_code), ranked


def _extract_preopen_contract(
    market_regime_context: Mapping[str, Any],
    mainline_router_context: Mapping[str, Any],
    *,
    missing_fields: list[str],
) -> dict[str, Any]:
    market_permission = dict(market_regime_context.get("market_permission") or {})
    snapshot_refs = dict(market_regime_context.get("snapshot_refs") or {})
    carry_forward_snapshot = dict(market_regime_context.get("carry_forward_snapshot") or {})
    mainline = dict(mainline_router_context.get("mainline") or {})
    secondary_mainline = dict(mainline_router_context.get("secondary_mainline") or {})
    mainline_decision = dict(mainline_router_context.get("mainline_decision") or {})

    mainline_sector_board = next(
        (
            item
            for item in mainline_router_context.get("sector_board") or []
            if str(item.get("sector_code") or "").strip() == str(mainline.get("sector_code") or "").strip()
        ),
        {},
    )

    contract = {
        "attack_permission_preopen": market_permission.get("attack_permission"),
        "attack_level_preopen": market_permission.get("attack_level"),
        "attack_level_preopen_label": market_permission.get("attack_level_label"),
        "mainline": mainline.get("sector_name"),
        "mainline_code": mainline.get("sector_code"),
        "runner_up": secondary_mainline.get("sector_name"),
        "runner_up_code": secondary_mainline.get("sector_code"),
        "core_symbols": _dedup_symbols(mainline.get("core_symbols") or []),
        "runner_up_core_symbols": _dedup_symbols(secondary_mainline.get("core_symbols") or []),
        "risk_flags_preopen": _dedup_texts(market_permission.get("risk_flags") or []),
        "mainline_lead_gap_preopen": _safe_float(mainline_decision.get("lead_gap")),
        "mainline_breadth_score_preopen": _safe_float(mainline_sector_board.get("breadth_ratio")),
        "yesterday_high_pool_symbols": _dedup_symbols(
            snapshot_refs.get("yesterday_high_pool_symbols")
            or carry_forward_snapshot.get("current_high_pool_symbols")
        ),
        "yesterday_leader_symbols": _dedup_symbols(
            snapshot_refs.get("yesterday_leader_symbols")
            or carry_forward_snapshot.get("current_leader_symbols")
        ),
    }
    for field in ("mainline", "core_symbols", "attack_permission_preopen"):
        if contract.get(field) in (None, [], ""):
            missing_fields.append(f"preopen.{field}")
    return contract


def _build_checkpoint_snapshot(
    *,
    checkpoint: str,
    preopen_contract: Mapping[str, Any],
    snapshot_provider: TonghuashunFuyaoQuoteProvider,
    sector_provider: EastmoneyProvider,
) -> dict[str, Any]:
    missing_fields: list[str] = []
    assumptions: list[str] = []

    high_pool_symbols = _dedup_symbols(preopen_contract.get("yesterday_high_pool_symbols"))
    mainline_core_symbols = _dedup_symbols(preopen_contract.get("core_symbols"))
    runner_up_core_symbols = _dedup_symbols(preopen_contract.get("runner_up_core_symbols"))
    leader_symbols = _dedup_symbols(preopen_contract.get("yesterday_leader_symbols")) or mainline_core_symbols[:1]

    bulk_symbols = _dedup_symbols(high_pool_symbols + mainline_core_symbols + runner_up_core_symbols + leader_symbols)
    bulk_snapshot = _bulk_capture_snapshot(snapshot_provider, bulk_symbols)
    quote_map = _snapshot_item_map(bulk_snapshot)

    if high_pool_symbols and len(quote_map) < len(high_pool_symbols):
        assumptions.append("high_pool_quote_partial")
    if mainline_core_symbols and not any(symbol in quote_map for symbol in mainline_core_symbols):
        missing_fields.append("mainline_core_quotes")

    core_bundle_metrics = _capture_bundle_metrics(
        snapshot_provider,
        _dedup_symbols(mainline_core_symbols + leader_symbols),
        missing_fields=missing_fields,
    )

    high_pool_quotes = [quote_map[symbol] for symbol in high_pool_symbols if symbol in quote_map]
    open_negative_ratio = None
    red_ratio = None
    alive_ratio = None
    if high_pool_quotes:
        open_negative_ratio = round(
            sum(
                1
                for item in high_pool_quotes
                if (
                    _safe_float(item.get("open_price")) is not None
                    and _safe_float(item.get("previous_close")) is not None
                    and _safe_float(item.get("open_price")) < _safe_float(item.get("previous_close"))
                )
            )
            / len(high_pool_quotes),
            4,
        )
        red_ratio = round(sum(1 for item in high_pool_quotes if _is_red(item)) / len(high_pool_quotes), 4)
        alive_ratio = round(sum(1 for item in high_pool_quotes if _is_alive(item)) / len(high_pool_quotes), 4)
    elif high_pool_symbols:
        missing_fields.append("high_pool_quotes")

    leader_symbol = next((symbol for symbol in leader_symbols if symbol in quote_map), leader_symbols[0] if leader_symbols else None)
    leader_quote = quote_map.get(leader_symbol or "")
    if leader_quote is None and leader_symbol:
        missing_fields.append(f"leader_quote.{leader_symbol}")

    leader_open_premium_pct = None
    leader_premium_hold_pct = None
    if leader_quote:
        leader_open_premium_pct = _pct_from_reference(
            _safe_float(leader_quote.get("open_price")),
            _safe_float(leader_quote.get("previous_close")),
        )
        leader_premium_hold_pct = _pct_from_reference(
            _safe_float(leader_quote.get("price")),
            _safe_float(leader_quote.get("previous_close")),
        )

    current_collective_weakness = bool(
        (red_ratio is not None and red_ratio < 0.38 and open_negative_ratio is not None and open_negative_ratio > 0.45)
        or (alive_ratio is not None and alive_ratio < 0.42 and (leader_premium_hold_pct or 0.0) <= 0.0)
    )

    mainline_core_alive_count = _count_alive(quote_map, mainline_core_symbols)
    runner_up_core_alive_count = _count_alive(quote_map, runner_up_core_symbols)

    mainline_pullback_score = _mean(
        [(_safe_float(core_bundle_metrics.get(symbol, {}).get("pullback_score"))) for symbol in mainline_core_symbols]
    )
    mainline_orderbook_support = _mean(
        [(_safe_float(core_bundle_metrics.get(symbol, {}).get("orderbook_support_score"))) for symbol in mainline_core_symbols]
    )

    mainline_sector, runner_up_sector, ranked_sectors = _compute_sector_state(
        sector_provider,
        mainline_name=str(preopen_contract.get("mainline") or ""),
        mainline_code=str(preopen_contract.get("mainline_code") or ""),
        runner_up_name=str(preopen_contract.get("runner_up") or ""),
        runner_up_code=str(preopen_contract.get("runner_up_code") or ""),
        missing_fields=missing_fields,
    )

    mainline_lead_gap = None
    if mainline_sector and runner_up_sector:
        mainline_lead_gap = round(
            float(mainline_sector.get("ranking_score") or 0.0)
            - float(runner_up_sector.get("ranking_score") or 0.0),
            2,
        )
    elif mainline_sector:
        mainline_lead_gap = float(mainline_sector.get("ranking_score") or 0.0)

    return {
        "checkpoint": checkpoint,
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "symbol_book": {
            "yesterday_high_pool_symbols": high_pool_symbols,
            "yesterday_leader_symbols": leader_symbols,
            "mainline_core_symbols": mainline_core_symbols,
            "runner_up_core_symbols": runner_up_core_symbols,
        },
        "high_pool_feedback": {
            "yesterday_high_pool_size": len(high_pool_symbols),
            "high_pool_open_negative_ratio": open_negative_ratio,
            "high_pool_red_ratio": red_ratio,
            "high_pool_alive_ratio": alive_ratio,
            "collective_weakness_flag": current_collective_weakness,
            "leader_symbol": leader_symbol,
            "leader_open_premium_pct": leader_open_premium_pct,
            "leader_premium_hold_pct": leader_premium_hold_pct,
        },
        "mainline_core_feedback": {
            "mainline_core_alive_count": mainline_core_alive_count,
            "runner_up_core_alive_count": runner_up_core_alive_count,
            "core_pullback_score": mainline_pullback_score,
            "orderbook_support_score": mainline_orderbook_support,
        },
        "lead_gap_feedback": {
            "mainline_lead_gap": mainline_lead_gap,
            "mainline_breadth_score": _safe_float((mainline_sector or {}).get("breadth_ratio")),
            "mainline_sector_rank": _safe_int((mainline_sector or {}).get("sector_rank")),
            "runner_up_sector_rank": _safe_int((runner_up_sector or {}).get("sector_rank")),
        },
        "current_sector_board": ranked_sectors[:8],
        "data_quality": {
            "missing_fields": missing_fields,
            "assumptions": assumptions,
        },
    }


def _build_input_card_from_snapshots(
    *,
    preopen_contract: Mapping[str, Any],
    snapshots: Mapping[str, Any],
    checkpoint: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    missing_fields: list[str] = []
    assumptions: list[str] = []
    snapshot_0935 = dict(snapshots.get("09:35") or {})
    snapshot_1000 = dict(snapshots.get("10:00") or {})
    latest_snapshot = dict(snapshots.get(checkpoint) or {})

    def _feedback(snapshot: Mapping[str, Any], group: str, field: str) -> Any:
        return ((snapshot.get(group) or {}).get(field))

    if checkpoint == "10:00" and not snapshot_0935:
        assumptions.append("missing_0935_snapshot")
    if checkpoint == "09:35":
        missing_fields.extend(
            [
                "high_pool_alive_ratio_1000",
                "leader_premium_hold_pct_1000",
                "mainline_core_alive_count_1000",
                "runner_up_core_alive_count_1000",
                "core_pullback_score_1000",
                "orderbook_support_score_1000",
                "mainline_lead_gap_1000",
                "mainline_breadth_score_1000",
            ]
        )

    input_card = {
        "attack_permission_preopen": preopen_contract.get("attack_permission_preopen"),
        "attack_level_preopen": preopen_contract.get("attack_level_preopen"),
        "mainline": preopen_contract.get("mainline"),
        "runner_up": preopen_contract.get("runner_up"),
        "core_symbols": list(preopen_contract.get("core_symbols") or []),
        "runner_up_core_symbols": list(preopen_contract.get("runner_up_core_symbols") or []),
        "risk_flags_preopen": list(preopen_contract.get("risk_flags_preopen") or []),
        "yesterday_high_pool_size": _feedback(latest_snapshot, "high_pool_feedback", "yesterday_high_pool_size")
        or len(preopen_contract.get("yesterday_high_pool_symbols") or []),
        "high_pool_open_negative_ratio": (
            _feedback(snapshot_0935, "high_pool_feedback", "high_pool_open_negative_ratio")
            or _feedback(snapshot_1000, "high_pool_feedback", "high_pool_open_negative_ratio")
            or _feedback(latest_snapshot, "high_pool_feedback", "high_pool_open_negative_ratio")
        ),
        "high_pool_red_ratio_0935": _feedback(snapshot_0935, "high_pool_feedback", "high_pool_red_ratio"),
        "high_pool_alive_ratio_1000": _feedback(snapshot_1000, "high_pool_feedback", "high_pool_alive_ratio"),
        "collective_weakness_flag": (
            _feedback(snapshot_1000, "high_pool_feedback", "collective_weakness_flag")
            or _feedback(snapshot_0935, "high_pool_feedback", "collective_weakness_flag")
            or _feedback(latest_snapshot, "high_pool_feedback", "collective_weakness_flag")
        ),
        "leader_open_premium_pct": (
            _feedback(snapshot_0935, "high_pool_feedback", "leader_open_premium_pct")
            or _feedback(snapshot_1000, "high_pool_feedback", "leader_open_premium_pct")
            or _feedback(latest_snapshot, "high_pool_feedback", "leader_open_premium_pct")
        ),
        "leader_premium_hold_pct_0935": _feedback(snapshot_0935, "high_pool_feedback", "leader_premium_hold_pct"),
        "leader_premium_hold_pct_1000": _feedback(snapshot_1000, "high_pool_feedback", "leader_premium_hold_pct"),
        "mainline_core_alive_count_0935": _feedback(snapshot_0935, "mainline_core_feedback", "mainline_core_alive_count"),
        "mainline_core_alive_count_1000": _feedback(snapshot_1000, "mainline_core_feedback", "mainline_core_alive_count"),
        "runner_up_core_alive_count_0935": _feedback(snapshot_0935, "mainline_core_feedback", "runner_up_core_alive_count"),
        "runner_up_core_alive_count_1000": _feedback(snapshot_1000, "mainline_core_feedback", "runner_up_core_alive_count"),
        "core_pullback_score_0935": _feedback(snapshot_0935, "mainline_core_feedback", "core_pullback_score"),
        "core_pullback_score_1000": _feedback(snapshot_1000, "mainline_core_feedback", "core_pullback_score"),
        "orderbook_support_score_0935": _feedback(snapshot_0935, "mainline_core_feedback", "orderbook_support_score"),
        "orderbook_support_score_1000": _feedback(snapshot_1000, "mainline_core_feedback", "orderbook_support_score"),
        "mainline_lead_gap_preopen": preopen_contract.get("mainline_lead_gap_preopen"),
        "mainline_lead_gap_0935": _feedback(snapshot_0935, "lead_gap_feedback", "mainline_lead_gap"),
        "mainline_lead_gap_1000": _feedback(snapshot_1000, "lead_gap_feedback", "mainline_lead_gap"),
        "mainline_breadth_score_preopen": preopen_contract.get("mainline_breadth_score_preopen"),
        "mainline_breadth_score_0935": _feedback(snapshot_0935, "lead_gap_feedback", "mainline_breadth_score"),
        "mainline_breadth_score_1000": _feedback(snapshot_1000, "lead_gap_feedback", "mainline_breadth_score"),
    }
    return input_card, {"missing_fields": missing_fields, "assumptions": assumptions}


def build_ai_intraday_confirmation_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    scorecard = payload.get("scorecard") or {}
    data_quality = payload.get("data_quality") or {}
    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        f"检查时点: {payload.get('checkpoint') or '未知'}",
        f"采集时间: {payload.get('check_time') or '未知'}",
        (
            "第四层结论: "
            f"{payload.get('decision_label') or payload.get('decision') or '未知'} | "
            f"置信度 {payload.get('confidence_label') or payload.get('confidence') or '未知'}"
        ),
        f"主线/次主线: {payload.get('mainline') or '未知'} / {payload.get('runner_up') or '未知'}",
        f"硬失效: {'是' if payload.get('hard_failure') else '否'}",
        "核心原因:",
    ]
    for item in payload.get("reason") or []:
        lines.append(f"- {item}")
    if payload.get("risk_flags"):
        lines.append("风险标记:")
        lines.extend(f"- {item}" for item in payload.get("risk_flags") or [])
    if scorecard:
        lines.extend(
            [
                "评分卡:",
                f"- 高位反馈: {scorecard.get('high_pool_feedback') or 'unknown'}",
                f"- 龙头溢价: {scorecard.get('leader_hold') or 'unknown'}",
                f"- 核心存活: {scorecard.get('core_survival') or 'unknown'}",
                f"- 主线领先差: {scorecard.get('lead_gap_trend') or 'unknown'}",
                f"- 主线扩散: {scorecard.get('breadth_trend') or 'unknown'}",
                f"- 盘口承接: {scorecard.get('orderbook_support') or 'unknown'}",
            ]
        )
    if payload.get("next_check_time"):
        lines.append(f"下一检查点: {payload.get('next_check_time')}")
    missing_fields = data_quality.get("missing_fields") or []
    assumptions = data_quality.get("assumptions") or []
    if missing_fields or assumptions:
        lines.append("数据质量:")
        if missing_fields:
            lines.append(f"- 缺失字段: {', '.join(str(item) for item in missing_fields)}")
        if assumptions:
            lines.append(f"- 使用假设: {', '.join(str(item) for item in assumptions)}")
    payload["interface_version"] = "intraday-confirmation/v1"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def load_cached_intraday_confirmation(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_intraday_confirmation_context(payload)


def write_cached_intraday_confirmation(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 intraday confirmation 缓存")
    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_intraday_confirmation_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / INTRADAY_CONFIRMATION_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def collect_intraday_confirmation(
    *,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    checkpoint: str,
    market_regime_context: Mapping[str, Any] | None = None,
    mainline_router_context: Mapping[str, Any] | None = None,
    snapshot_provider: TonghuashunFuyaoQuoteProvider | None = None,
    sector_provider: EastmoneyProvider | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    normalized_checkpoint = _normalize_checkpoint(checkpoint)
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    runtime_root = _resolve_runtime_root(runtime_root)
    snapshot_provider = snapshot_provider or TonghuashunFuyaoQuoteProvider()
    sector_provider = sector_provider or EastmoneyProvider()

    market_regime_context = market_regime_context or load_cached_market_regime(
        runtime_root=runtime_root,
        trade_date=resolved_trade_date,
    )
    mainline_router_context = mainline_router_context or load_cached_mainline_router(
        runtime_root=runtime_root,
        trade_date=resolved_trade_date,
    )

    if not market_regime_context:
        raise ValueError("缺少第一层缓存，无法构建第四层盘中确认")
    if not mainline_router_context:
        raise ValueError("缺少第三层缓存，无法构建第四层盘中确认")

    preopen_missing_fields: list[str] = []
    preopen_contract = _extract_preopen_contract(
        market_regime_context,
        mainline_router_context,
        missing_fields=preopen_missing_fields,
    )

    existing_store = _load_json(_dated_cache_path(runtime_root, resolved_trade_date)) or {}
    existing_snapshots = dict(existing_store.get("snapshots") or {})
    current_snapshot = _build_checkpoint_snapshot(
        checkpoint=normalized_checkpoint,
        preopen_contract=preopen_contract,
        snapshot_provider=snapshot_provider,
        sector_provider=sector_provider,
    )
    snapshots = dict(existing_snapshots)
    snapshots[normalized_checkpoint] = current_snapshot

    input_card, card_data_quality = _build_input_card_from_snapshots(
        preopen_contract=preopen_contract,
        snapshots=snapshots,
        checkpoint=normalized_checkpoint,
    )
    report = generate_intraday_confirmation_report(
        input_card,
        trade_date=resolved_trade_date,
        checkpoint=normalized_checkpoint,
    )

    merged_missing_fields = _dedup_texts(
        preopen_missing_fields
        + list((current_snapshot.get("data_quality") or {}).get("missing_fields") or [])
        + list((card_data_quality.get("missing_fields") or []))
        + list((report.get("data_quality") or {}).get("missing_fields") or [])
    )
    merged_assumptions = _dedup_texts(
        list((current_snapshot.get("data_quality") or {}).get("assumptions") or [])
        + list((card_data_quality.get("assumptions") or []))
        + list((report.get("data_quality") or {}).get("assumptions") or [])
    )

    result = {
        **report,
        "preopen_contract": preopen_contract,
        "snapshots": snapshots,
        "snapshot_summary": {
            "available_checkpoints": [item for item in CHECKPOINT_ORDER if item in snapshots],
            "latest_snapshot_at": current_snapshot.get("captured_at"),
        },
        "data_quality": {
            "missing_fields": merged_missing_fields,
            "assumptions": merged_assumptions,
        },
    }
    context = build_ai_intraday_confirmation_context(result)
    if persist:
        write_cached_intraday_confirmation(context, runtime_root=runtime_root)
    return context


__all__ = [
    "INTRADAY_CONFIRMATION_CACHE_DIRNAME",
    "INTRADAY_CONFIRMATION_CACHE_LATEST",
    "build_ai_intraday_confirmation_context",
    "collect_intraday_confirmation",
    "get_intraday_confirmation_cache_dir",
    "load_cached_intraday_confirmation",
    "write_cached_intraday_confirmation",
]
