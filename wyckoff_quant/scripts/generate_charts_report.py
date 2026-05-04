#!/usr/bin/env python3
"""
基于离线 JSON 生成 lightweight-charts 静态 HTML 报告。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_DAILY_REPORT_PATH = REPO_ROOT / "runtime" / "reports" / "daily_screener" / "latest.json"
DEFAULT_STATE_PATH = REPO_ROOT / "runtime" / "paper_trading" / "state.json"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "runtime" / "reports" / "charts"
DEFAULT_SELECTION_RUNTIME_ROOT = REPO_ROOT / "runtime" / "selection_agents"
LIGHTWEIGHT_CHARTS_CDN = (
    "https://unpkg.com/lightweight-charts/dist/lightweight-charts.standalone.production.js"
)
TRADINGVIEW_URL = "https://www.tradingview.com/"

GROUP_CONFIG = {
    "main_agents": {
        "title": "主策",
        "description": "已进入 registry 的主策略，按注册顺序优先展示。",
        "badge": "主策优先",
    },
    "shadow_agents": {
        "title": "Shadow 与实验策略",
        "description": "来自主策实验分支或 shadow 变体，按 parent + 名称排序。",
        "badge": "实验分组",
    },
    "unclassified": {
        "title": "未分类策略",
        "description": "运行时出现但未拿到 registry 元数据的策略，作为兜底显示。",
        "badge": "兜底显示",
    },
}


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value in ("", None):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def parse_datetime(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def parse_trade_date(value: Any) -> date | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        dt = parse_datetime(raw)
        return dt.date() if dt else None


def round_price(value: float) -> float:
    magnitude = abs(value)
    if magnitude >= 100:
        return round(value, 2)
    if magnitude >= 1:
        return round(value, 3)
    return round(value, 4)


def format_money(value: Any) -> str:
    return f"¥{safe_float(value):,.2f}"


def format_signed_money(value: Any) -> str:
    number = safe_float(value)
    return f"{number:+,.2f}"


def format_percent(value: Any, *, suffix: str = "%", digits: int = 2) -> str:
    number = safe_float(value)
    return f"{number:+.{digits}f}{suffix}"


def format_plain_percent(value: Any, *, digits: int = 2) -> str:
    number = safe_float(value)
    return f"{number:.{digits}f}%"


def format_optional_number(value: Any, *, digits: int = 2) -> str:
    if value in ("", None):
        return "—"
    return f"{safe_float(value):.{digits}f}"


def format_datetime_label(value: Any) -> str:
    dt = parse_datetime(value)
    if dt is not None:
        return dt.strftime("%Y-%m-%d %H:%M")
    raw = str(value or "").strip()
    return raw or "时间缺失"


def slug_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    slug = []
    for char in text:
        if char.isalnum():
            slug.append(char)
        else:
            slug.append("-")
    compact = "".join(slug).strip("-")
    while "--" in compact:
        compact = compact.replace("--", "-")
    return compact or "item"


def iter_items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        return [dict(item) for item in value.values() if isinstance(item, Mapping)]
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, Mapping)]
    return []


def read_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"找不到输入文件：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 解析失败：{path} ({exc})") from exc


def resolve_trade_date(daily_payload: Mapping[str, Any], state_payload: Mapping[str, Any]) -> str:
    daily_trade_date = parse_trade_date(daily_payload.get("trade_date"))
    if daily_trade_date is not None:
        return daily_trade_date.isoformat()

    for key in ("updated_at", "created_at"):
        dt = parse_datetime(state_payload.get(key))
        if dt is not None:
            return dt.date().isoformat()

    return date.today().isoformat()


def compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def _seed_from_text(value: Any) -> int:
    text = str(value or "")
    return sum((idx + 1) * ord(char) for idx, char in enumerate(text)) or 97


def build_mock_candlestick_series(
    code: str,
    trade_date: str,
    close: Any,
    change_pct: Any,
    *,
    points: int = 12,
) -> list[dict[str, Any]]:
    end_date = parse_trade_date(trade_date) or date.today()
    final_close = safe_float(close, 10.0)
    if final_close <= 0:
        final_close = 10.0
    pct = safe_float(change_pct, 0.0)
    denominator = 1 + pct / 100.0
    if abs(denominator) < 1e-6:
        start_close = final_close
    else:
        start_close = final_close / denominator
    if start_close <= 0:
        start_close = final_close * 0.94

    seed = _seed_from_text(code)
    previous_close = start_close * (1 + ((seed % 7) - 3) * 0.002)
    series: list[dict[str, Any]] = []
    for idx in range(points):
        candle_date = end_date - timedelta(days=points - idx - 1)
        progress = (idx + 1) / points
        baseline = start_close + (final_close - start_close) * progress
        swing = ((seed // (idx + 1)) % 11 - 5) * 0.004
        open_price = max(previous_close * (1 + (((seed + idx * 13) % 7) - 3) * 0.003), 0.01)
        close_price = max(baseline * (1 + swing), 0.01)
        if idx == points - 1:
            close_price = final_close
        high_price = max(open_price, close_price) * (1.01 + ((seed + idx * 7) % 4) * 0.003)
        low_price = min(open_price, close_price) * (0.99 - ((seed + idx * 5) % 3) * 0.002)
        if low_price <= 0:
            low_price = min(open_price, close_price) * 0.96
        series.append(
            {
                "time": candle_date.isoformat(),
                "open": round_price(open_price),
                "high": round_price(high_price),
                "low": round_price(low_price),
                "close": round_price(close_price),
            }
        )
        previous_close = close_price
    return series


def build_position_line_series(avg_cost: Any, last_price: Any, trade_date: str, opened_at: Any) -> list[dict[str, Any]]:
    end_day = parse_trade_date(trade_date) or date.today()
    opened_day = parse_datetime(opened_at)
    start_day = opened_day.date() if opened_day is not None else end_day - timedelta(days=2)
    if start_day >= end_day:
        start_day = end_day - timedelta(days=1)
    midpoint = start_day + (end_day - start_day) / 2
    avg_value = safe_float(avg_cost, 0.0)
    last_value = safe_float(last_price, avg_value)
    mid_value = avg_value + (last_value - avg_value) * 0.55
    return [
        {"time": start_day.isoformat(), "value": round_price(avg_value)},
        {"time": midpoint.isoformat(), "value": round_price(mid_value)},
        {"time": end_day.isoformat(), "value": round_price(last_value)},
    ]


def build_cumulative_pnl_series(orders: Iterable[Mapping[str, Any]], trade_date: str) -> list[dict[str, Any]]:
    base_day = parse_trade_date(trade_date) or date.today()
    cumulative = 0.0
    series: list[dict[str, Any]] = []
    for index, order in enumerate(orders):
        dt = parse_datetime(order.get("filled_at"))
        if dt is None:
            dt = datetime.combine(base_day, datetime.min.time()) + timedelta(minutes=index * 3)
        cumulative += safe_float(order.get("realized_pnl"))
        series.append(
            {
                "time": int(dt.timestamp()) + index,
                "value": round(cumulative, 2),
            }
        )
    if series:
        return series
    empty_dt = datetime.combine(base_day, datetime.min.time())
    return [{"time": int(empty_dt.timestamp()), "value": 0.0}]


def normalize_signal_text(item: Mapping[str, Any]) -> str:
    for key in ("stars", "fires"):
        value = item.get(key)
        if isinstance(value, list):
            values = [str(entry).strip() for entry in value if str(entry).strip()]
            if values:
                return " / ".join(values)
        raw = str(value or "").strip()
        if raw:
            return raw
    if item.get("star_count"):
        return f"{safe_int(item.get('star_count'))} 星"
    if item.get("fire_count"):
        return f"{safe_int(item.get('fire_count'))} 火"
    return "—"


def _load_agent_registry_from_builder(selection_runtime_root: Path) -> list[dict[str, Any]]:
    from wyckoff_quant.agents.main_selection_agents import build_default_main_selection_registry

    registry = build_default_main_selection_registry(
        runtime_root=selection_runtime_root,
        include_shadow=True,
    )
    return [agent.describe() for agent in registry.list_agents()]


def _load_agent_registry_from_runtime(selection_runtime_root: Path) -> dict[str, dict[str, Any]]:
    metadata: dict[str, dict[str, Any]] = {}
    shadow_parent_map: dict[str, str] = {}
    agents_root = selection_runtime_root / "agents"
    if agents_root.exists():
        for path in sorted(agents_root.glob("*/active_experiments.json")):
            base_agent_id = path.parent.name
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for spec in payload.get("experiments") or []:
                if not isinstance(spec, Mapping) or spec.get("retired"):
                    continue
                shadow_agent_id = str(
                    spec.get("shadow_agent_id") or spec.get("experiment_id") or ""
                ).strip()
                if shadow_agent_id:
                    shadow_parent_map[shadow_agent_id] = base_agent_id

    league_payload: dict[str, Any] = {}
    league_path = selection_runtime_root / "league" / "registry.json"
    if league_path.exists():
        try:
            league_payload = json.loads(league_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            league_payload = {}

    order = 0
    for agent_id, entry in league_payload.items():
        if not isinstance(entry, Mapping):
            continue
        metadata[agent_id] = {
            "agent_id": agent_id,
            "display_name": str(entry.get("display_name") or agent_id),
            "parent_agent_id": shadow_parent_map.get(agent_id),
            "is_shadow": agent_id in shadow_parent_map,
            "mechanism": str(entry.get("mechanism") or shadow_parent_map.get(agent_id) or agent_id),
            "registry_order": order,
        }
        order += 1

    for shadow_agent_id, parent_agent_id in shadow_parent_map.items():
        metadata.setdefault(
            shadow_agent_id,
            {
                "agent_id": shadow_agent_id,
                "display_name": shadow_agent_id,
                "parent_agent_id": parent_agent_id,
                "is_shadow": True,
                "mechanism": parent_agent_id,
                "registry_order": order,
            },
        )
        order += 1
        metadata.setdefault(
            parent_agent_id,
            {
                "agent_id": parent_agent_id,
                "display_name": parent_agent_id,
                "parent_agent_id": None,
                "is_shadow": False,
                "mechanism": parent_agent_id,
                "registry_order": order,
            },
        )
        order += 1

    return metadata


def load_agent_metadata(
    selection_runtime_root: Path,
    registry_loader: Callable[[Path], list[dict[str, Any]]] | None = None,
) -> tuple[dict[str, dict[str, Any]], str]:
    loader = registry_loader or _load_agent_registry_from_builder
    try:
        raw_entries = loader(selection_runtime_root)
    except Exception:
        raw_entries = []

    metadata: dict[str, dict[str, Any]] = {}
    if raw_entries:
        for order, entry in enumerate(raw_entries):
            if not isinstance(entry, Mapping):
                continue
            agent_id = str(entry.get("agent_id") or "").strip()
            if not agent_id:
                continue
            metadata[agent_id] = {
                "agent_id": agent_id,
                "display_name": str(entry.get("display_name") or agent_id),
                "parent_agent_id": (
                    str(entry.get("parent_agent_id")).strip()
                    if entry.get("parent_agent_id") not in ("", None)
                    else None
                ),
                "is_shadow": bool(entry.get("is_shadow")),
                "mechanism": str(entry.get("mechanism") or agent_id),
                "registry_order": order,
            }
        if metadata:
            return metadata, "registry"

    fallback = _load_agent_registry_from_runtime(selection_runtime_root)
    if fallback:
        return fallback, "runtime-fallback"
    return {}, "none"


def normalize_strategy(
    strategy_id: str,
    strategy_payload: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
) -> dict[str, Any]:
    display_name = (
        str((metadata or {}).get("display_name") or strategy_payload.get("display_name") or strategy_id)
    )
    parent_agent_id = (metadata or {}).get("parent_agent_id")
    is_shadow = bool((metadata or {}).get("is_shadow"))
    mechanism = str((metadata or {}).get("mechanism") or strategy_payload.get("mechanism") or strategy_id)
    registry_order = safe_int((metadata or {}).get("registry_order"), 10_000)

    positions: list[dict[str, Any]] = []
    for item in iter_items(strategy_payload.get("positions")):
        quantity = safe_int(item.get("quantity"))
        avg_cost = safe_float(item.get("avg_cost"))
        if avg_cost <= 0 and quantity > 0:
            avg_cost = safe_float(item.get("cost_basis")) / quantity
        last_price = safe_float(item.get("last_price"), avg_cost)
        if last_price <= 0:
            last_price = avg_cost
        floating_pnl = (last_price - avg_cost) * quantity
        cost_total = avg_cost * quantity
        floating_return_pct = (floating_pnl / cost_total * 100.0) if cost_total else 0.0
        positions.append(
            {
                "symbol": str(item.get("symbol") or item.get("code") or ""),
                "code": str(item.get("code") or ""),
                "name": str(item.get("name") or item.get("code") or "未命名"),
                "quantity": quantity,
                "avg_cost": avg_cost,
                "last_price": last_price,
                "opened_at": item.get("opened_at"),
                "floating_pnl": floating_pnl,
                "floating_return_pct": floating_return_pct,
            }
        )
    positions.sort(key=lambda item: (-abs(item["floating_pnl"]), item["symbol"]))

    orders: list[dict[str, Any]] = []
    for order in iter_items(strategy_payload.get("orders")):
        orders.append(
            {
                "strategy_id": strategy_id,
                "strategy_display_name": display_name,
                "group_key": "shadow_agents" if is_shadow else "main_agents",
                "group_title": GROUP_CONFIG["shadow_agents" if is_shadow else "main_agents"]["title"],
                "parent_agent_id": parent_agent_id,
                "filled_at": order.get("filled_at"),
                "filled_at_label": format_datetime_label(order.get("filled_at")),
                "side": str(order.get("side") or "").lower() or "unknown",
                "symbol": str(order.get("symbol") or ""),
                "code": str(order.get("code") or ""),
                "name": str(order.get("name") or order.get("code") or "未命名"),
                "fill_price": safe_float(order.get("fill_price")),
                "quantity": safe_int(order.get("quantity")),
                "realized_pnl": safe_float(order.get("realized_pnl")),
                "note": str(order.get("note") or "").strip(),
            }
        )

    market_value = sum(item["last_price"] * item["quantity"] for item in positions)
    equity = safe_float(strategy_payload.get("cash")) + market_value

    return {
        "strategy_id": strategy_id,
        "display_name": display_name,
        "parent_agent_id": parent_agent_id,
        "is_shadow": is_shadow,
        "mechanism": mechanism,
        "registry_order": registry_order,
        "initial_cash": safe_float(strategy_payload.get("initial_cash")),
        "cash": safe_float(strategy_payload.get("cash")),
        "realized_pnl": safe_float(strategy_payload.get("realized_pnl")),
        "market_value": market_value,
        "equity": equity,
        "positions": positions,
        "orders": orders,
    }


def group_strategies(
    strategies_payload: Mapping[str, Any],
    agent_metadata: Mapping[str, Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    grouped = {key: [] for key in GROUP_CONFIG}
    for strategy_id, strategy_payload in strategies_payload.items():
        if not isinstance(strategy_payload, Mapping):
            continue
        metadata = agent_metadata.get(strategy_id)
        strategy = normalize_strategy(strategy_id, strategy_payload, metadata)
        if metadata:
            group_key = "shadow_agents" if strategy["is_shadow"] else "main_agents"
        else:
            group_key = "unclassified"
            strategy["group_key"] = group_key
            strategy["group_title"] = GROUP_CONFIG[group_key]["title"]
            for order in strategy["orders"]:
                order["group_key"] = group_key
                order["group_title"] = GROUP_CONFIG[group_key]["title"]
        strategy["group_key"] = group_key
        strategy["group_title"] = GROUP_CONFIG[group_key]["title"]
        grouped[group_key].append(strategy)

    grouped["main_agents"].sort(key=lambda item: (item["registry_order"], item["display_name"]))
    grouped["shadow_agents"].sort(
        key=lambda item: (
            str(item.get("parent_agent_id") or ""),
            str(item.get("display_name") or ""),
            item["strategy_id"],
        )
    )
    grouped["unclassified"].sort(key=lambda item: item["strategy_id"])
    return grouped


def flatten_orders(grouped_strategies: Mapping[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    orders: list[dict[str, Any]] = []
    for strategies in grouped_strategies.values():
        for strategy in strategies:
            for order in strategy["orders"]:
                if order["group_key"] == "main_agents" and strategy["is_shadow"]:
                    order["group_key"] = "shadow_agents"
                    order["group_title"] = GROUP_CONFIG["shadow_agents"]["title"]
                orders.append(order)

    def order_sort_key(order: Mapping[str, Any]) -> tuple[int, str, str]:
        dt = parse_datetime(order.get("filled_at"))
        ts = int(dt.timestamp()) if dt is not None else 0
        return ts, str(order.get("strategy_id") or ""), str(order.get("symbol") or "")

    return sorted(orders, key=order_sort_key)


def render_detail_rows(rows: list[tuple[str, str]]) -> str:
    html_rows = []
    for label, value in rows:
        html_rows.append(
            f"<div class='detail-row'><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>"
        )
    return "<dl class='details'>" + "".join(html_rows) + "</dl>"


def render_status_chip(label: str, tone: str) -> str:
    return f"<span class='status-chip {escape(tone)}'>{escape(label)}</span>"


def render_candidate_section(
    title: str,
    description: str,
    items: list[dict[str, Any]],
    trade_date: str,
    prefix: str,
    charts: list[dict[str, Any]],
) -> str:
    if not items:
        return (
            "<section class='report-section'>"
            f"<div class='section-head'><h2>{escape(title)}</h2><p>{escape(description)}</p></div>"
            "<div class='empty-state'>当前没有可展示的候选。</div>"
            "</section>"
        )

    cards = []
    for index, item in enumerate(items):
        chart_id = f"{prefix}-{index}"
        code = str(item.get("code") or item.get("symbol") or f"candidate-{index}")
        name = str(item.get("name") or item.get("symbol_name") or "未命名")
        close_raw = item.get("close")
        close = safe_float(close_raw)
        score = item.get("score_a")
        signal_text = normalize_signal_text(item)
        change_pct_raw = item.get("change_pct")
        change_pct = safe_float(change_pct_raw)
        charts.append(
            {
                "id": chart_id,
                "type": "candlestick",
                "data": build_mock_candlestick_series(code, trade_date, close, change_pct),
                "seriesOptions": {
                    "upColor": "#22c55e",
                    "downColor": "#ef4444",
                    "borderVisible": False,
                    "wickUpColor": "#22c55e",
                    "wickDownColor": "#ef4444",
                },
                "chartOptions": {"timeScale": {"timeVisible": False}},
            }
        )
        detail_rows = [
            ("代码", code),
            ("名称", name),
            ("收盘", format_optional_number(close_raw)),
            ("涨跌幅", format_plain_percent(change_pct_raw)),
            ("分数", format_optional_number(score, digits=4) if score not in ("", None) else "—"),
            ("信号", signal_text),
        ]
        if item.get("trigger_method"):
            detail_rows.append(("触发", str(item.get("trigger_method"))))
        elif item.get("method"):
            detail_rows.append(("方法", str(item.get("method"))))
        cards.append(
            "<article class='card candidate-card'>"
            "<div class='card-topline'>"
            f"<span class='card-code'>{escape(code)}</span>"
            f"{render_status_chip(name, 'neutral')}"
            "</div>"
            f"<div class='chart-shell'><div id='{escape(chart_id)}' class='chart-host chart-host--candles'></div></div>"
            f"{render_detail_rows(detail_rows)}"
            "</article>"
        )

    return (
        "<section class='report-section'>"
        f"<div class='section-head'><h2>{escape(title)}</h2><p>{escape(description)}</p></div>"
        f"<div class='cards-grid'>{''.join(cards)}</div>"
        "</section>"
    )


def build_daily_screener_html(daily_payload: Mapping[str, Any], trade_date: str) -> str:
    charts: list[dict[str, Any]] = []
    market_ok = bool(daily_payload.get("market_ok"))
    breadth = daily_payload.get("market_breadth") or {}
    warnings = [str(item).strip() for item in daily_payload.get("warnings") or [] if str(item).strip()]
    chips = [
        render_status_chip("大盘通过" if market_ok else "大盘未过", "positive" if market_ok else "negative"),
        render_status_chip(f"上涨 {safe_int(breadth.get('up'))}", "neutral"),
        render_status_chip(f"下跌 {safe_int(breadth.get('down'))}", "neutral"),
        render_status_chip(f"平盘 {safe_int(breadth.get('flat'))}", "neutral"),
        render_status_chip(f"总数 {safe_int(breadth.get('total'))}", "neutral"),
    ]
    warning_html = ""
    if warnings:
        warning_items = "".join(f"<li>{escape(item)}</li>" for item in warnings)
        warning_html = (
            "<section class='callout callout--warning'>"
            "<h2>Warnings</h2>"
            f"<ul class='callout-list'>{warning_items}</ul>"
            "</section>"
        )

    body = (
        "<section class='hero'>"
        f"<div><p class='eyebrow'>静态复盘报告</p><h1>{escape(trade_date)} 选股复盘</h1>"
        "<p class='hero-copy'>K 线暂时使用 mock 占位数据，后续可直接替换为真实行情序列。</p></div>"
        f"<div class='chips'>{''.join(chips)}</div>"
        "</section>"
        f"{warning_html}"
        + render_candidate_section(
            "Candidate A",
            "放量上影 / 规则一候选池。",
            iter_items(daily_payload.get("candidate_a")),
            trade_date,
            "candidate-a-chart",
            charts,
        )
        + render_candidate_section(
            "Combined",
            "全量合并候选池，兼容后续规则扩展。",
            iter_items(daily_payload.get("combined")),
            trade_date,
            "combined-chart",
            charts,
        )
    )
    return build_page_html(
        title=f"{trade_date} 选股复盘",
        subtitle="每日候选池复盘页",
        body_html=body,
        chart_defs=charts,
        metadata_note="K 线为 mock 占位数据；页面可直接离线打开。",
    )


def render_strategy_section(strategy: Mapping[str, Any], trade_date: str, charts: list[dict[str, Any]]) -> str:
    metric_cards = "".join(
        [
            render_metric_card("初始资金", format_money(strategy.get("initial_cash"))),
            render_metric_card("当前现金", format_money(strategy.get("cash"))),
            render_metric_card("已实现盈亏", format_signed_money(strategy.get("realized_pnl"))),
            render_metric_card("持仓市值", format_money(strategy.get("market_value"))),
            render_metric_card("总权益", format_money(strategy.get("equity"))),
            render_metric_card("持仓数", str(len(strategy.get("positions") or []))),
        ]
    )

    positions_html: list[str] = []
    positions = strategy.get("positions") or []
    for index, position in enumerate(positions):
        chart_id = f"position-{slug_text(strategy.get('strategy_id'))}-{index}"
        last_price = safe_float(position.get("last_price"), safe_float(position.get("avg_cost")))
        avg_cost = safe_float(position.get("avg_cost"))
        charts.append(
            {
                "id": chart_id,
                "type": "line",
                "data": build_position_line_series(
                    avg_cost,
                    last_price,
                    trade_date,
                    position.get("opened_at"),
                ),
                "seriesOptions": {
                    "color": "#38bdf8" if last_price >= avg_cost else "#fb7185",
                    "lineWidth": 3,
                    "priceLineVisible": False,
                    "lastValueVisible": True,
                },
                "chartOptions": {"timeScale": {"timeVisible": False}},
            }
        )
        positions_html.append(
            "<article class='card position-card'>"
            "<div class='card-topline'>"
            f"<span class='card-code'>{escape(position.get('code') or position.get('symbol') or '—')}</span>"
            f"{render_status_chip(position.get('name') or '未命名', 'neutral')}"
            "</div>"
            f"<div class='chart-shell'><div id='{escape(chart_id)}' class='chart-host chart-host--line'></div></div>"
            + render_detail_rows(
                [
                    ("数量", str(safe_int(position.get("quantity")))),
                    ("均价", format_optional_number(position.get("avg_cost"))),
                    ("最新价", format_optional_number(position.get("last_price"))),
                    ("浮动盈亏", format_signed_money(position.get("floating_pnl"))),
                    ("浮动收益率", format_percent(position.get("floating_return_pct"))),
                ]
            )
            + "</article>"
        )

    if not positions_html:
        positions_html.append("<div class='empty-state'>当前没有持仓，保留策略资金概览。</div>")

    parent_note = ""
    if strategy.get("parent_agent_id"):
        parent_note = f" | parent: {strategy.get('parent_agent_id')}"

    return (
        "<section class='strategy-section'>"
        "<div class='strategy-header'>"
        f"<div><h3>{escape(strategy.get('display_name') or strategy.get('strategy_id') or '未命名策略')}</h3>"
        f"<p>{escape(strategy.get('strategy_id') or '')} | {escape(strategy.get('mechanism') or '')}{escape(parent_note)}</p></div>"
        f"{render_status_chip(strategy.get('group_title') or '策略', 'neutral')}"
        "</div>"
        f"<div class='metric-grid'>{metric_cards}</div>"
        f"<div class='cards-grid'>{''.join(positions_html)}</div>"
        "</section>"
    )


def build_portfolio_html(
    grouped_strategies: Mapping[str, list[dict[str, Any]]],
    trade_date: str,
    metadata_source: str,
) -> str:
    charts: list[dict[str, Any]] = []
    summary_cards = []
    all_strategies = [item for items in grouped_strategies.values() for item in items]
    summary_cards.extend(
        [
            render_metric_card("策略数", str(len(all_strategies))),
            render_metric_card("现金总额", format_money(sum(item["cash"] for item in all_strategies))),
            render_metric_card("市值总额", format_money(sum(item["market_value"] for item in all_strategies))),
            render_metric_card("已实现盈亏", format_signed_money(sum(item["realized_pnl"] for item in all_strategies))),
        ]
    )

    sections = []
    for group_key, config in GROUP_CONFIG.items():
        strategies = grouped_strategies.get(group_key) or []
        if not strategies:
            continue
        sections.append(
            "<section class='report-section'>"
            f"<div class='section-head'><h2>{escape(config['title'])}</h2><p>{escape(config['description'])}</p></div>"
            f"{''.join(render_strategy_section(strategy, trade_date, charts) for strategy in strategies)}"
            "</section>"
        )

    if not sections:
        sections.append("<section class='empty-state'>当前没有策略资产可展示。</section>")

    body = (
        "<section class='hero'>"
        f"<div><p class='eyebrow'>静态持仓总览</p><h1>{escape(trade_date)} 模拟盘持仓总览</h1>"
        "<p class='hero-copy'>主策优先展示，shadow 与未分类策略会单独分组，方便后续扩主策时自动跟随。</p></div>"
        f"<div class='chips'>{render_status_chip(f'元数据来源: {metadata_source}', 'neutral')}</div>"
        "</section>"
        f"<section class='report-section'><div class='metric-grid'>{''.join(summary_cards)}</div></section>"
        + "".join(sections)
    )
    return build_page_html(
        title=f"{trade_date} 模拟盘持仓总览",
        subtitle="Portfolio",
        body_html=body,
        chart_defs=charts,
        metadata_note="持仓折线图为 avg_cost → last_price 的占位走势。",
    )


def render_metric_card(label: str, value: str) -> str:
    return (
        "<div class='metric-card'>"
        f"<span class='metric-label'>{escape(label)}</span>"
        f"<strong class='metric-value'>{escape(value)}</strong>"
        "</div>"
    )


def build_orders_html(
    grouped_strategies: Mapping[str, list[dict[str, Any]]],
    trade_date: str,
    metadata_source: str,
) -> str:
    all_orders = flatten_orders(grouped_strategies)
    chart_id = "orders-cumulative-chart"
    charts = [
        {
            "id": chart_id,
            "type": "line",
            "data": build_cumulative_pnl_series(all_orders, trade_date),
            "seriesOptions": {
                "color": "#f59e0b",
                "lineWidth": 3,
                "priceLineVisible": False,
                "lastValueVisible": True,
            },
            "chartOptions": {"timeScale": {"timeVisible": True, "secondsVisible": False}},
        }
    ]
    total_realized = sum(safe_float(item.get("realized_pnl")) for item in all_orders)
    table_rows = []
    for order in all_orders:
        side_text = "买" if order.get("side") == "buy" else "卖" if order.get("side") == "sell" else "未知"
        table_rows.append(
            "<tr>"
            f"<td>{escape(order.get('filled_at_label') or '时间缺失')}</td>"
            f"<td>{escape(order.get('group_title') or '未分类')}</td>"
            f"<td>{escape(order.get('strategy_display_name') or order.get('strategy_id') or '—')}</td>"
            f"<td>{escape(side_text)}</td>"
            f"<td>{escape(order.get('code') or order.get('symbol') or '—')}</td>"
            f"<td>{escape(order.get('name') or '未命名')}</td>"
            f"<td>{escape(format_optional_number(order.get('fill_price')))}</td>"
            f"<td>{escape(str(safe_int(order.get('quantity'))))}</td>"
            f"<td>{escape(format_signed_money(order.get('realized_pnl')))}</td>"
            f"<td>{escape(order.get('note') or '—')}</td>"
            "</tr>"
        )

    if not table_rows:
        table_rows.append(
            "<tr><td colspan='10' class='empty-row'>当前没有成交记录，累计盈亏曲线保持 0。</td></tr>"
        )

    body = (
        "<section class='hero'>"
        f"<div><p class='eyebrow'>成交轨迹</p><h1>{escape(trade_date)} 成交记录轨迹</h1>"
        "<p class='hero-copy'>累计已实现盈亏按成交时间滚动累加，明细统一按时间排序。</p></div>"
        f"<div class='chips'>{render_status_chip(f'元数据来源: {metadata_source}', 'neutral')}</div>"
        "</section>"
        "<section class='report-section'>"
        "<div class='section-head'><h2>累计已实现盈亏曲线</h2><p>按成交时间累加 realized_pnl。</p></div>"
        "<div class='curve-panel'>"
        "<div class='metric-grid'>"
        f"{render_metric_card('成交数', str(len(all_orders)))}"
        f"{render_metric_card('累计已实现盈亏', format_signed_money(total_realized))}"
        "</div>"
        f"<div class='chart-shell chart-shell--large'><div id='{chart_id}' class='chart-host chart-host--line chart-host--large'></div></div>"
        "</div>"
        "</section>"
        "<section class='report-section'>"
        "<div class='section-head'><h2>成交明细</h2><p>所有策略统一按时间排序，附带所属分组与备注。</p></div>"
        "<div class='table-wrap'>"
        "<table class='orders-table'>"
        "<thead><tr><th>时间</th><th>分组</th><th>策略</th><th>方向</th><th>代码</th><th>名称</th><th>成交价</th><th>数量</th><th>已实现盈亏</th><th>备注</th></tr></thead>"
        f"<tbody>{''.join(table_rows)}</tbody>"
        "</table>"
        "</div>"
        "</section>"
    )
    return build_page_html(
        title=f"{trade_date} 成交记录轨迹",
        subtitle="Orders",
        body_html=body,
        chart_defs=charts,
        metadata_note="累计盈亏曲线使用真实成交 realized_pnl，不依赖外部行情。",
    )


def build_page_html(
    *,
    title: str,
    subtitle: str,
    body_html: str,
    chart_defs: list[dict[str, Any]],
    metadata_note: str,
) -> str:
    chart_data_json = compact_json({"charts": chart_defs})
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)}</title>
  <script src="{LIGHTWEIGHT_CHARTS_CDN}"></script>
  <style>
    :root {{
      --bg: #06101a;
      --bg-accent: #10243a;
      --panel: rgba(10, 18, 31, 0.82);
      --panel-strong: rgba(17, 34, 56, 0.96);
      --border: rgba(148, 163, 184, 0.18);
      --text: #ecf4ff;
      --muted: #94a3b8;
      --teal: #38bdf8;
      --emerald: #34d399;
      --amber: #f59e0b;
      --rose: #fb7185;
      --shadow: 0 24px 64px rgba(0, 0, 0, 0.35);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      background:
        radial-gradient(circle at top left, rgba(56, 189, 248, 0.18), transparent 32%),
        radial-gradient(circle at top right, rgba(245, 158, 11, 0.15), transparent 28%),
        linear-gradient(180deg, var(--bg-accent), var(--bg));
      color: var(--text);
      font-family: "IBM Plex Sans", "Helvetica Neue", sans-serif;
    }}
    a {{ color: var(--teal); }}
    .page {{
      width: min(1480px, calc(100vw - 32px));
      margin: 0 auto;
      padding: 28px 0 48px;
    }}
    .hero {{
      display: flex;
      gap: 24px;
      align-items: flex-start;
      justify-content: space-between;
      padding: 28px;
      border: 1px solid var(--border);
      border-radius: 28px;
      background: linear-gradient(135deg, rgba(15, 25, 42, 0.95), rgba(6, 16, 26, 0.88));
      box-shadow: var(--shadow);
    }}
    .eyebrow {{
      margin: 0 0 10px;
      text-transform: uppercase;
      letter-spacing: 0.18em;
      font-size: 12px;
      color: var(--amber);
    }}
    h1, h2, h3 {{
      margin: 0;
      font-weight: 650;
    }}
    h1 {{
      font-size: clamp(28px, 4vw, 42px);
      line-height: 1.06;
    }}
    h2 {{
      font-size: 22px;
      line-height: 1.15;
    }}
    h3 {{
      font-size: 18px;
      line-height: 1.18;
    }}
    p {{
      margin: 0;
      color: var(--muted);
      line-height: 1.6;
    }}
    .hero-copy {{
      margin-top: 12px;
      max-width: 720px;
    }}
    .chips {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      justify-content: flex-end;
      min-width: 260px;
    }}
    .status-chip {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 10px 14px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: rgba(15, 23, 42, 0.66);
      color: var(--text);
      font-size: 13px;
      white-space: nowrap;
    }}
    .status-chip.positive {{ border-color: rgba(52, 211, 153, 0.45); color: #d1fae5; }}
    .status-chip.negative {{ border-color: rgba(251, 113, 133, 0.45); color: #ffe4e6; }}
    .status-chip.neutral {{ border-color: rgba(56, 189, 248, 0.28); }}
    .report-section, .callout {{
      margin-top: 20px;
      padding: 22px;
      border-radius: 24px;
      border: 1px solid var(--border);
      background: var(--panel);
      box-shadow: var(--shadow);
    }}
    .section-head {{
      display: flex;
      justify-content: space-between;
      gap: 20px;
      align-items: baseline;
      margin-bottom: 18px;
    }}
    .cards-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 18px;
    }}
    .card {{
      padding: 18px;
      border-radius: 20px;
      border: 1px solid rgba(148, 163, 184, 0.16);
      background: rgba(15, 23, 42, 0.92);
    }}
    .card-topline {{
      display: flex;
      gap: 10px;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 14px;
    }}
    .card-code {{
      font-family: "IBM Plex Mono", "Menlo", monospace;
      font-size: 12px;
      letter-spacing: 0.08em;
      color: #cbd5e1;
      text-transform: uppercase;
    }}
    .chart-shell {{
      margin-bottom: 14px;
      padding: 10px;
      border-radius: 16px;
      background: linear-gradient(180deg, rgba(8, 18, 30, 0.96), rgba(13, 24, 40, 0.82));
      border: 1px solid rgba(56, 189, 248, 0.1);
    }}
    .chart-shell--large {{
      margin-top: 16px;
      padding: 14px;
    }}
    .chart-host {{
      width: 100%;
      height: 180px;
    }}
    .chart-host--large {{
      height: 320px;
    }}
    .details {{
      display: grid;
      gap: 8px;
      margin: 0;
    }}
    .detail-row {{
      display: flex;
      gap: 10px;
      justify-content: space-between;
      align-items: baseline;
      padding-bottom: 8px;
      border-bottom: 1px dashed rgba(148, 163, 184, 0.12);
    }}
    .detail-row:last-child {{ border-bottom: 0; padding-bottom: 0; }}
    .detail-row dt {{
      margin: 0;
      color: var(--muted);
      font-size: 13px;
    }}
    .detail-row dd {{
      margin: 0;
      max-width: 60%;
      text-align: right;
      font-size: 13px;
      line-height: 1.45;
    }}
    .metric-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 12px;
    }}
    .metric-card {{
      padding: 16px;
      border-radius: 18px;
      border: 1px solid rgba(148, 163, 184, 0.16);
      background: rgba(10, 18, 31, 0.88);
    }}
    .metric-label {{
      display: block;
      margin-bottom: 8px;
      font-size: 12px;
      letter-spacing: 0.1em;
      text-transform: uppercase;
      color: var(--muted);
    }}
    .metric-value {{
      font-size: 20px;
      line-height: 1.2;
    }}
    .strategy-section {{
      margin-top: 18px;
      padding: 18px;
      border-radius: 22px;
      border: 1px solid rgba(148, 163, 184, 0.14);
      background: rgba(9, 17, 30, 0.88);
    }}
    .strategy-header {{
      display: flex;
      justify-content: space-between;
      gap: 20px;
      align-items: flex-start;
      margin-bottom: 16px;
    }}
    .curve-panel {{
      border-radius: 22px;
      background: rgba(10, 18, 31, 0.76);
      padding: 20px;
      border: 1px solid rgba(148, 163, 184, 0.12);
    }}
    .table-wrap {{
      overflow-x: auto;
      border-radius: 18px;
      border: 1px solid rgba(148, 163, 184, 0.14);
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      min-width: 960px;
      background: rgba(9, 17, 30, 0.92);
    }}
    thead {{
      background: rgba(17, 34, 56, 0.92);
    }}
    th, td {{
      padding: 12px 14px;
      text-align: left;
      border-bottom: 1px solid rgba(148, 163, 184, 0.12);
      font-size: 13px;
      line-height: 1.45;
      white-space: nowrap;
    }}
    th {{
      text-transform: uppercase;
      letter-spacing: 0.08em;
      font-size: 11px;
      color: var(--muted);
    }}
    .empty-state, .empty-row {{
      padding: 24px;
      border-radius: 18px;
      text-align: center;
      color: var(--muted);
      background: rgba(10, 18, 31, 0.66);
    }}
    .callout--warning {{
      border-color: rgba(245, 158, 11, 0.35);
      background: rgba(49, 28, 7, 0.45);
    }}
    .callout-list {{
      margin: 14px 0 0;
      padding-left: 18px;
      color: #fef3c7;
    }}
    .page-footer {{
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: center;
      margin-top: 20px;
      padding: 20px 24px;
      border-radius: 20px;
      border: 1px solid var(--border);
      background: rgba(10, 18, 31, 0.84);
      color: var(--muted);
      font-size: 13px;
    }}
    .chart-error {{
      display: grid;
      place-items: center;
      height: 100%;
      color: var(--muted);
      font-size: 13px;
      border: 1px dashed rgba(148, 163, 184, 0.2);
      border-radius: 12px;
    }}
    @media (max-width: 900px) {{
      .page {{ width: min(100vw - 16px, 1480px); }}
      .hero, .section-head, .strategy-header, .page-footer {{
        flex-direction: column;
        align-items: flex-start;
      }}
      .chips {{ justify-content: flex-start; min-width: 0; }}
    }}
  </style>
</head>
<body>
  <main class="page">
    {body_html}
    <footer class="page-footer">
      <span>{escape(metadata_note)}</span>
      <span>Charts powered by <a href="{TRADINGVIEW_URL}" target="_blank" rel="noreferrer">TradingView Lightweight Charts</a>.</span>
    </footer>
  </main>
  <script>
    const REPORT_DATA = {chart_data_json};

    function createBaseChart(container, extraOptions) {{
      const baseOptions = {{
        width: container.clientWidth || 320,
        height: container.clientHeight || 200,
        layout: {{
          background: {{ color: '#08121e' }},
          textColor: '#bfd5f0',
          fontFamily: '"IBM Plex Sans", "Helvetica Neue", sans-serif',
        }},
        grid: {{
          vertLines: {{ color: 'rgba(148, 163, 184, 0.08)' }},
          horzLines: {{ color: 'rgba(148, 163, 184, 0.08)' }},
        }},
        rightPriceScale: {{
          borderColor: 'rgba(148, 163, 184, 0.12)',
        }},
        timeScale: {{
          borderColor: 'rgba(148, 163, 184, 0.12)',
        }},
        crosshair: {{
          mode: 0,
        }},
        localization: {{
          locale: 'zh-CN',
        }},
      }};
      const chart = LightweightCharts.createChart(
        container,
        Object.assign({{}}, baseOptions, extraOptions || {{}})
      );
      const resize = () => {{
        chart.applyOptions({{
          width: container.clientWidth || 320,
          height: container.clientHeight || 200,
        }});
      }};
      resize();
      if (typeof ResizeObserver !== 'undefined') {{
        const observer = new ResizeObserver(() => resize());
        observer.observe(container);
      }} else {{
        window.addEventListener('resize', resize);
      }}
      return chart;
    }}

    function addCandlestickSeries(chart, options) {{
      if (typeof chart.addCandlestickSeries === 'function') {{
        return chart.addCandlestickSeries(options || {{}});
      }}
      return chart.addSeries(LightweightCharts.CandlestickSeries, options || {{}});
    }}

    function addLineSeries(chart, options) {{
      if (typeof chart.addLineSeries === 'function') {{
        return chart.addLineSeries(options || {{}});
      }}
      return chart.addSeries(LightweightCharts.LineSeries, options || {{}});
    }}

    function renderChart(def) {{
      const container = document.getElementById(def.id);
      if (!container || container.dataset.rendered === '1') {{
        return;
      }}
      if (!window.LightweightCharts) {{
        container.innerHTML = '<div class="chart-error">图表库加载失败</div>';
        return;
      }}
      const chart = createBaseChart(container, def.chartOptions || {{}});
      const series = def.type === 'candlestick'
        ? addCandlestickSeries(chart, def.seriesOptions)
        : addLineSeries(chart, def.seriesOptions);
      series.setData(def.data || []);
      if (chart.timeScale && typeof chart.timeScale().fitContent === 'function') {{
        chart.timeScale().fitContent();
      }}
      container.dataset.rendered = '1';
    }}

    function bootCharts() {{
      const defs = REPORT_DATA.charts || [];
      if (!defs.length) {{
        return;
      }}
      const renderByIndex = (index) => renderChart(defs[index]);
      if ('IntersectionObserver' in window) {{
        const observer = new IntersectionObserver((entries) => {{
          entries.forEach((entry) => {{
            if (!entry.isIntersecting) {{
              return;
            }}
            const index = Number(entry.target.dataset.chartIndex);
            renderByIndex(index);
            observer.unobserve(entry.target);
          }});
        }}, {{ rootMargin: '240px 0px' }});
        defs.forEach((def, index) => {{
          const element = document.getElementById(def.id);
          if (!element) {{
            return;
          }}
          element.dataset.chartIndex = String(index);
          observer.observe(element);
        }});
      }} else {{
        defs.forEach((_, index) => renderByIndex(index));
      }}
    }}

    document.addEventListener('DOMContentLoaded', bootCharts);
  </script>
</body>
</html>
"""


def generate_reports(
    *,
    daily_report_path: Path = DEFAULT_DAILY_REPORT_PATH,
    state_path: Path = DEFAULT_STATE_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    selection_runtime_root: Path | None = None,
    registry_loader: Callable[[Path], list[dict[str, Any]]] | None = None,
) -> list[Path]:
    daily_payload = read_json_file(daily_report_path)
    state_payload = read_json_file(state_path)
    trade_date = resolve_trade_date(daily_payload, state_payload)
    runtime_root = selection_runtime_root or (state_path.parent.parent / "selection_agents")
    agent_metadata, metadata_source = load_agent_metadata(runtime_root, registry_loader=registry_loader)
    strategies_payload = state_payload.get("strategies")
    grouped_strategies = group_strategies(
        strategies_payload if isinstance(strategies_payload, Mapping) else {},
        agent_metadata,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        output_dir / f"daily_screener_{trade_date}.html": build_daily_screener_html(daily_payload, trade_date),
        output_dir / f"portfolio_{trade_date}.html": build_portfolio_html(
            grouped_strategies,
            trade_date,
            metadata_source,
        ),
        output_dir / f"orders_{trade_date}.html": build_orders_html(
            grouped_strategies,
            trade_date,
            metadata_source,
        ),
    }
    for path, html in outputs.items():
        path.write_text(html, encoding="utf-8")
    return list(outputs.keys())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="读取离线 daily_screener 与 paper_trading 状态，生成 lightweight-charts 静态 HTML 报告。",
    )
    parser.add_argument(
        "--daily-report",
        default=str(DEFAULT_DAILY_REPORT_PATH),
        help="每日选股 JSON 路径，默认 runtime/reports/daily_screener/latest.json",
    )
    parser.add_argument(
        "--state-path",
        default=str(DEFAULT_STATE_PATH),
        help="模拟盘 state.json 路径，默认 runtime/paper_trading/state.json",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="输出目录，默认 runtime/reports/charts/",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        outputs = generate_reports(
            daily_report_path=Path(args.daily_report),
            state_path=Path(args.state_path),
            output_dir=Path(args.output_dir),
        )
    except (FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"生成报告失败：{exc}", file=sys.stderr)
        return 1

    for path in outputs:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
