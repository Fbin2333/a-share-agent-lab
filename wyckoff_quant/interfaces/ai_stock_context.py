"""
给 OpenClaw / Codex / 其他 AI 使用的稳定股票上下文接口。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import json

from wyckoff_quant.data.a_share_quote_provider import (
    QuoteProvider,
    build_default_quote_provider,
    normalize_a_share_symbol,
)
from wyckoff_quant.data.tonghuashun_fuyao_quote_provider import (
    TonghuashunFuyaoQuoteProvider,
    build_default_intraday_quote_provider,
)
from wyckoff_quant.data.tonghuashun_local_provider import (
    DEFAULT_SEGMENT,
    TonghuashunLocalProvider,
)


def _tag_bucket(tag: dict[str, Any]) -> str:
    score = tag.get("is_bull")
    if isinstance(score, (int, float)):
        if score >= 3:
            return "bullish"
        if score <= 1:
            return "risk"
    return "watch"


def _brief_tag(tag: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": tag.get("tag_name"),
        "type": tag.get("type"),
        "signal": _tag_bucket(tag),
        "query": tag.get("query"),
        "abstract": tag.get("abstract"),
    }


def _brief_feed_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": item.get("title"),
        "tag": item.get("tag"),
        "local_time": item.get("local_time") or item.get("date"),
        "abstract": item.get("abstract"),
        "url": item.get("url"),
    }


def _brief_realtime_quote(item: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(item, dict) or item.get("price") in (None, ""):
        return None
    return {
        "symbol": item.get("symbol"),
        "name": item.get("name"),
        "price": item.get("price"),
        "previous_close": item.get("previous_close"),
        "open_price": item.get("open_price"),
        "high": item.get("high"),
        "low": item.get("low"),
        "percent_change": item.get("percent_change"),
        "change_amount": item.get("change_amount"),
        "as_of": item.get("as_of"),
        "source": item.get("source"),
    }


def _safe_float(value: Any) -> float | None:
    try:
        if value in ("", None):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _brief_trend_points(points: list[dict[str, Any]], *, limit: int = 5) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in points[-limit:]:
        result.append(
            {
                "as_of": item.get("as_of"),
                "price": item.get("price"),
                "minute_volume": item.get("minute_volume"),
                "minute_turnover": item.get("minute_turnover"),
            }
        )
    return result


def _summarize_trend(trend: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(trend, dict):
        return None
    points = list(trend.get("points") or [])
    if not points:
        return None

    prices = [
        _safe_float(item.get("price"))
        for item in points
        if _safe_float(item.get("price")) is not None
    ]
    first_point = points[0]
    last_point = points[-1]
    return {
        "point_count": len(points),
        "base_price": trend.get("base_price"),
        "first_as_of": first_point.get("as_of"),
        "last_as_of": last_point.get("as_of"),
        "open_price": first_point.get("price"),
        "latest_price": last_point.get("price"),
        "session_high": max(prices) if prices else None,
        "session_low": min(prices) if prices else None,
        "total_volume": last_point.get("cumulative_volume"),
        "total_turnover": last_point.get("cumulative_turnover"),
        "latest_minute_volume": last_point.get("minute_volume"),
        "latest_minute_turnover": last_point.get("minute_turnover"),
        "recent_points": _brief_trend_points(points),
    }


def _summarize_queue(queue: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(queue, dict):
        return None
    levels = list(queue.get("levels") or [])
    best_level = levels[0] if levels else {}
    visible_volume = sum(_safe_float(item.get("queued_volume")) or 0.0 for item in levels)
    return {
        "side": queue.get("side"),
        "best_price": best_level.get("price") or queue.get("price"),
        "best_order_count": best_level.get("order_count"),
        "best_queued_volume": best_level.get("queued_volume"),
        "visible_level_count": len(levels),
        "visible_total_volume": visible_volume,
        "exact_price": queue.get("price"),
        "exact_order_count": queue.get("exact_order_count"),
        "exact_queued_volume": queue.get("exact_queued_volume"),
    }


def _brief_intraday_quote(bundle: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(bundle, dict):
        return None
    snapshot_items = list(((bundle.get("snapshot") or {}).get("items") or []))
    snapshot = _brief_realtime_quote(snapshot_items[0]) if snapshot_items else None
    return {
        "symbol": bundle.get("symbol"),
        "source": bundle.get("source"),
        "auth": {
            "source_mode": ((bundle.get("auth") or {}).get("source_mode")),
            "discovered_from": ((bundle.get("auth") or {}).get("discovered_from")),
            "bundle_url": ((bundle.get("auth") or {}).get("bundle_url")),
        },
        "snapshot": snapshot,
        "trend": _summarize_trend(bundle.get("trend")),
        "buy_queue": _summarize_queue(bundle.get("buy_queue")),
        "sell_queue": _summarize_queue(bundle.get("sell_queue")),
        "price_queue": _summarize_queue(bundle.get("price_queue")),
    }


def _build_prompt_context(context: dict[str, Any]) -> str:
    stock = context["stock"]
    lines = [
        f"股票: {stock['code']} {stock.get('name') or '未知'} ({stock.get('market_label') or '未知市场'})",
        f"采集时间: {context['captured_at']}",
        f"数据源: {context['source']['provider']} | 刷新UI: {context['source']['refresh_ui']}",
    ]

    realtime_quote = context.get("realtime_quote")
    if realtime_quote:
        lines.extend(
            [
                "",
                "实时行情:",
                (
                    f"- 现价 {realtime_quote.get('price')} | "
                    f"昨收 {realtime_quote.get('previous_close')} | "
                    f"今开 {realtime_quote.get('open_price')} | "
                    f"高低 {realtime_quote.get('high')} / {realtime_quote.get('low')} | "
                    f"涨跌幅 {realtime_quote.get('percent_change')} | "
                    f"来源 {realtime_quote.get('source')}"
                ),
            ]
        )
    elif context.get("realtime_quote_error"):
        lines.extend(["", "实时行情:", f"- 获取失败 | {context['realtime_quote_error']}"])

    intraday_quote = context.get("intraday_quote")
    if intraday_quote:
        trend = intraday_quote.get("trend") or {}
        buy_queue = intraday_quote.get("buy_queue") or {}
        sell_queue = intraday_quote.get("sell_queue") or {}
        lines.extend(["", "盘中结构:"])
        if trend:
            lines.append(
                (
                    f"- 分时 {trend.get('point_count')} 点 | "
                    f"最新 {trend.get('latest_price')} | "
                    f"日内高低 {trend.get('session_high')} / {trend.get('session_low')} | "
                    f"最新分钟量 {trend.get('latest_minute_volume')}"
                )
            )
        if buy_queue or sell_queue:
            lines.append(
                (
                    f"- 买一 {buy_queue.get('best_price')} / 可见量 {buy_queue.get('best_queued_volume')} | "
                    f"卖一 {sell_queue.get('best_price')} / 可见量 {sell_queue.get('best_queued_volume')}"
                )
            )
    elif context.get("intraday_quote_error"):
        lines.extend(["", "盘中结构:", f"- 获取失败 | {context['intraday_quote_error']}"])

    lines.extend(["", "高亮标签:"])

    signals = context["signals"]
    if signals["bullish_tags"] or signals["watch_tags"] or signals["risk_tags"]:
        for label, items in (
            ("偏多", signals["bullish_tags"]),
            ("观察", signals["watch_tags"]),
            ("风险", signals["risk_tags"]),
        ):
            if not items:
                continue
            for item in items:
                summary = item.get("abstract") or "N/A"
                lines.append(f"- {label} | {item['name']} | {summary}")
    else:
        lines.append("- 无可用标签")

    lines.append("")
    lines.append("最新新闻:")
    if context["latest_news"]:
        for item in context["latest_news"]:
            lines.append(
                f"- {item.get('local_time') or '未知时间'} | {item['title']} | {item.get('tag') or '新闻'}"
            )
    else:
        lines.append("- 无新闻")

    lines.append("")
    lines.append("最新公告/研报:")
    if context["latest_notices"]:
        for item in context["latest_notices"]:
            lines.append(
                f"- {item.get('local_time') or '未知时间'} | {item['title']} | {item.get('tag') or '公告'}"
            )
    else:
        lines.append("- 无公告/研报")

    operator_behavior = context.get("operator_behavior")
    if operator_behavior:
        lines.append("")
        lines.append("资金行为观测:")
        lines.append(
            f"- behavior_type: {operator_behavior.get('behavior_type')}  "
            f"confidence: {operator_behavior.get('confidence')}  "
            f"phase_days: {operator_behavior.get('phase_days')}"
        )
        active_signals = operator_behavior.get("active_signals") or []
        if active_signals:
            lines.append(f"- 触发信号: {', '.join(active_signals)}")
        ai_summary = operator_behavior.get("ai_summary") or ""
        if ai_summary:
            lines.append(f"- 摘要: {ai_summary}")

    market_sectors = context.get("market_sectors")
    if market_sectors:
        lines.append("")
        lines.append("板块情绪（前5热）:")
        sorted_sectors = sorted(
            market_sectors, key=lambda s: s.get("heat_score", 0), reverse=True
        )
        for sector in sorted_sectors[:5]:
            sector_name = sector.get("sector_name", "")
            sector_type = sector.get("sector_type", "")
            current_stage = sector.get("current_stage", "")
            heat_score = sector.get("heat_score", 0)
            limit_up_count = sector.get("limit_up_count", 0)
            change_pct = sector.get("change_pct", 0.0)
            lines.append(
                f"- {sector_name}（{sector_type}） | 阶段: {current_stage} | "
                f"热度: {heat_score} | 涨停: {limit_up_count} | 涨跌: {change_pct:+.2f}%"
            )

    turnover_cost = context.get("turnover_cost")
    if turnover_cost:
        lines.append("")
        lines.append("换手成本迁移:")
        lines.append(
            f"- direction: {turnover_cost.get('migration_direction')} | "
            f"elevation_rate: {turnover_cost.get('elevation_rate')} | "
            f"high_turnover_with_hold: {turnover_cost.get('high_turnover_with_hold')}"
        )

    volume_price = context.get("volume_price")
    if volume_price:
        lines.append("")
        lines.append("量价确认:")
        lines.append(
            f"- daily_confirmation: {volume_price.get('daily_confirmation')} | "
            f"divergence_type: {volume_price.get('divergence_type')} | "
            f"stopping_volume: {volume_price.get('stopping_volume')} | "
            f"climax_volume: {volume_price.get('climax_volume')} | "
            f"low_volume_test: {volume_price.get('low_volume_test')}"
        )

    distribution_warning = context.get("distribution_warning")
    if distribution_warning:
        lines.append("")
        lines.append("出货预警:")
        lines.append(
            f"- risk_level: {distribution_warning.get('risk_level')} | "
            f"evidence: {distribution_warning.get('evidence')} | "
            f"distribution_score: {distribution_warning.get('distribution_score')}"
        )

    relative_strength = context.get("relative_strength")
    if relative_strength:
        lines.append("")
        lines.append("相对强弱:")
        lines.append(
            f"- rs_5d: {relative_strength.get('rs_5d')} | "
            f"rs_20d: {relative_strength.get('rs_20d')} | "
            f"rs_trend: {relative_strength.get('rs_trend')} | "
            f"against_market: {relative_strength.get('against_market')}"
        )

    return "\n".join(lines)


def build_ai_stock_context(
    probe_result: dict[str, Any],
    *,
    max_tags: int = 8,
    max_news: int = 5,
    max_notices: int = 5,
    operator_behavior: dict[str, Any] | None = None,
    market_sectors: list[dict[str, Any]] | None = None,
    turnover_cost: dict[str, Any] | None = None,
    volume_price: dict[str, Any] | None = None,
    distribution_warning: dict[str, Any] | None = None,
    relative_strength: dict[str, Any] | None = None,
    realtime_quote: dict[str, Any] | None = None,
    realtime_quote_error: str | None = None,
    intraday_quote: dict[str, Any] | None = None,
    intraday_quote_error: str | None = None,
) -> dict[str, Any]:
    resolved = probe_result.get("resolved_stock") or {}
    stock = {
        "code": probe_result["code"],
        "name": resolved.get("name"),
        "market": resolved.get("market"),
        "market_label": resolved.get("market_label"),
        "source": resolved.get("source"),
    }

    all_tags = [_brief_tag(tag) for tag in probe_result.get("highlight_tags", [])[:max_tags]]
    bullish_tags = [tag for tag in all_tags if tag["signal"] == "bullish"]
    watch_tags = [tag for tag in all_tags if tag["signal"] == "watch"]
    risk_tags = [tag for tag in all_tags if tag["signal"] == "risk"]
    latest_news = [
        _brief_feed_item(item)
        for item in probe_result.get("latest_news", [])[:max_news]
    ]
    latest_notices = [
        _brief_feed_item(item)
        for item in probe_result.get("latest_notices", [])[:max_notices]
    ]

    context = {
        "interface_version": "ai-stock-context/v1",
        "captured_at": probe_result.get("captured_at"),
        "stock": stock,
        "signals": {
            "bullish_tags": bullish_tags,
            "watch_tags": watch_tags,
            "risk_tags": risk_tags,
        },
        "latest_news": latest_news,
        "latest_notices": latest_notices,
        "source": {
            "provider": probe_result.get("meta", {}).get("provider", "tonghuashun_local"),
            "refresh_ui": probe_result.get("meta", {}).get("refresh_ui", False),
            "segment": probe_result.get("meta", {}).get("segment"),
            "cache_entry_count": probe_result.get("meta", {}).get("cache_entry_count", 0),
        },
    }
    context["operator_behavior"] = operator_behavior
    context["market_sectors"] = market_sectors
    context["turnover_cost"] = turnover_cost
    context["volume_price"] = volume_price
    context["distribution_warning"] = distribution_warning
    context["relative_strength"] = relative_strength
    context["realtime_quote"] = _brief_realtime_quote(realtime_quote)
    context["realtime_quote_error"] = realtime_quote_error
    context["intraday_quote"] = _brief_intraday_quote(intraday_quote)
    context["intraday_quote_error"] = intraday_quote_error
    context["prompt_context"] = _build_prompt_context(context)
    return context


def get_ai_stock_context(
    code: str,
    *,
    provider: TonghuashunLocalProvider | None = None,
    realtime_quote_provider: QuoteProvider | None = None,
    intraday_quote_provider: TonghuashunFuyaoQuoteProvider | None = None,
    refresh_ui: bool = True,
    segment: str = DEFAULT_SEGMENT,
    timeout: float = 8.0,
    poll_interval: float = 0.5,
    stabilize_window: float = 1.5,
    max_tags: int = 8,
    max_news: int = 5,
    max_notices: int = 5,
    include_probe_result: bool = False,
    include_realtime_quote: bool = True,
    include_intraday_quote: bool = True,
    runtime_root: str | Path | None = None,
) -> dict[str, Any]:
    operator_behavior: dict[str, Any] | None = None
    market_sectors: list[dict[str, Any]] | None = None
    turnover_cost: dict[str, Any] | None = None
    volume_price: dict[str, Any] | None = None
    distribution_warning: dict[str, Any] | None = None
    relative_strength_data: dict[str, Any] | None = None
    realtime_quote: dict[str, Any] | None = None
    realtime_quote_error: str | None = None
    intraday_quote: dict[str, Any] | None = None
    intraday_quote_error: str | None = None

    if runtime_root is not None:
        from wyckoff_quant.core.operator_behavior_detector import OperatorBehaviorDetector
        from wyckoff_quant.core.distribution_warning_detector import (
            detect_distribution_warning,
        )
        from wyckoff_quant.core.relative_strength import compute_relative_strength
        from wyckoff_quant.core.sector_sentiment_cycle import SectorSentimentCycleDetector
        from wyckoff_quant.core.turnover_cost_tracker import compute_turnover_cost
        from wyckoff_quant.core.volume_price_confirmation import analyze_volume_price

        kline, fund_flow = OperatorBehaviorDetector.load_from_cache(code, runtime_root)
        if kline:
            operator_behavior = OperatorBehaviorDetector().detect(code, kline, fund_flow)
            turnover_cost = compute_turnover_cost(kline)
            volume_price = analyze_volume_price(kline)
            distribution_warning = detect_distribution_warning(kline, fund_flow)
        else:
            operator_behavior = None

        sector_snapshots = SectorSentimentCycleDetector.load_from_cache(runtime_root)
        if sector_snapshots:
            market_sectors = SectorSentimentCycleDetector().analyze_batch(sector_snapshots)
        else:
            market_sectors = None

        benchmark_klines = _load_benchmark_klines(runtime_root)
        if kline and benchmark_klines:
            relative_strength_data = compute_relative_strength(kline, benchmark_klines)

    provider = provider or TonghuashunLocalProvider()
    probe_result = provider.probe(
        code,
        segment=segment,
        refresh_ui=refresh_ui,
        timeout=timeout,
        poll_interval=poll_interval,
        stabilize_window=stabilize_window,
    )
    normalized_symbol = normalize_a_share_symbol(code)[2]
    if include_intraday_quote:
        intraday_loader = intraday_quote_provider or build_default_intraday_quote_provider()
        try:
            intraday_quote = intraday_loader.capture_intraday_bundle(
                normalized_symbol,
                include_order_queue=True,
            )
            snapshot_items = list(((intraday_quote.get("snapshot") or {}).get("items") or []))
            if snapshot_items:
                realtime_quote = snapshot_items[0]
        except Exception as exc:
            intraday_quote_error = str(exc)
    if include_realtime_quote and realtime_quote is None:
        quote_loader = realtime_quote_provider or build_default_quote_provider()
        try:
            realtime_quote = quote_loader.get_quotes([normalized_symbol]).get(normalized_symbol)
        except Exception as exc:
            realtime_quote_error = str(exc)
    context = build_ai_stock_context(
        probe_result,
        max_tags=max_tags,
        max_news=max_news,
        max_notices=max_notices,
        operator_behavior=operator_behavior,
        market_sectors=market_sectors,
        turnover_cost=turnover_cost,
        volume_price=volume_price,
        distribution_warning=distribution_warning,
        relative_strength=relative_strength_data,
        realtime_quote=realtime_quote,
        realtime_quote_error=realtime_quote_error,
        intraday_quote=intraday_quote,
        intraday_quote_error=intraday_quote_error,
    )
    if include_probe_result:
        context["probe_result"] = probe_result
    return context


def _load_benchmark_klines(runtime_root: str | Path) -> list[dict[str, Any]] | None:
    root = Path(runtime_root)
    for path in (
        root / "market_cache" / "tdx" / "kline" / "000001.json",
        root / "market_cache" / "kline" / "000001.json",
    ):
        bars = _load_cached_bars(path)
        if bars:
            return bars
    try:
        from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider

        return _ensure_change_pct_bars(EastmoneyProvider().get_daily_kline("000001", days=60))
    except Exception:
        return None


def _load_cached_bars(path: Path) -> list[dict[str, Any]] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    bars = payload.get("bars") or []
    if not isinstance(bars, list) or not bars:
        return None
    return _ensure_change_pct_bars(bars)


def _ensure_change_pct_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    previous_close: float | None = None
    for raw in bars or []:
        bar = dict(raw)
        close = _safe_float(bar.get("close"))
        if bar.get("change_pct") in ("", None) and close is not None and previous_close not in (None, 0.0):
            bar["change_pct"] = round((close / previous_close - 1.0) * 100.0, 4)
        if close is not None:
            previous_close = close
        normalized.append(bar)
    return normalized
