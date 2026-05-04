"""Static HTML renderer for public main-selection dashboard snapshots."""

from __future__ import annotations

import html
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_read_model import (
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
)


DASHBOARD_HTML_INTERFACE_VERSION = "main-selection-dashboard-html/v1"
DEFAULT_DASHBOARD_ACTIVITY_ROWS = 10
DEFAULT_DASHBOARD_SECTION_ROWS = 12
DETAIL_POSITION_PREVIEW_ROWS = 4


def _escape(value: Any, *, default: str = "-") -> str:
    if value in (None, ""):
        return html.escape(default, quote=True)
    return html.escape(str(value), quote=True)


def _number(value: Any, *, default: str = "0") -> str:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return f"{int(number):,}"
    return f"{number:,.2f}".rstrip("0").rstrip(".")


def _signed_class(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "is-neutral"
    if number > 0:
        return "is-positive"
    if number < 0:
        return "is-negative"
    return "is-neutral"


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _count(value: Any) -> int:
    if value in (None, "") or isinstance(value, bool):
        return 0
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _float_value(value: Any) -> float:
    if value in (None, "") or isinstance(value, bool):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _date_part(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.split("T", 1)[0].split(" ", 1)[0]


def _time_part(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "T" in text:
        time_text = text.split("T", 1)[1]
    elif " " in text:
        time_text = text.split(" ", 1)[1]
    else:
        return ""
    return time_text.split("+", 1)[0].split("-", 1)[0][:8]


def _join_values(value: Any, *, default: str = "-", limit: int = 5) -> str:
    if isinstance(value, list):
        values = [str(item) for item in value if item not in (None, "")]
        if not values:
            return default
        visible = values[:limit]
        if len(values) > limit:
            visible.append(f"+{len(values) - limit}")
        return ", ".join(visible)
    if value in (None, ""):
        return default
    return str(value)


def _public_note_text(value: Any, *, limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    lowered = text.lower()
    forbidden = (
        "private_thesis",
        "private_notes",
        "raw_snapshot",
        "raw_live_snapshot",
        "raw_market_snapshot",
        "phase_payload",
        "metadata",
        "selection_agents/agents",
        "selection_agents\\agents",
        "/users/",
        "\\users\\",
        "主策内部理由摘要",
    )
    if any(marker in lowered for marker in forbidden):
        return ""
    return text[:limit]


def _count_pairs(value: Any, *, limit: int = 5) -> str:
    if not isinstance(value, Mapping) or not value:
        return "-"
    pairs: list[str] = []
    for key in sorted(value):
        if len(pairs) >= limit:
            pairs.append(f"+{len(value) - limit}")
            break
        pairs.append(f"{_zh_reason(key)}:{_number(value.get(key))}")
    return ", ".join(pairs) if pairs else "-"


AGENT_NAME_LABELS = {
    "wyckoff": "一号主策 · Wyckoff",
    "chan": "二号主策 · 缠论",
    "wkfnew": "三号主策 · WKFNew",
    "duanxian-king": "短线王",
    "chain": "产业链主策",
    "pankou": "盘口主策",
    "zihan": "子涵反转",
    "oversold-hammer": "超跌锤子",
    "oversold-engulf": "超跌吞没",
    "stopping-volume-reversal": "止跌放量",
    "ma5-reclaim-reversal": "五日线收复",
    "oversold-gap-reversal": "跳空反包",
    "nirvana": "涅槃主策",
    "douyin-elite-signal": "抖音高手",
}

AGENT_DISPLAY_ORDER = {
    agent_id: index
    for index, agent_id in enumerate(
        (
            "wyckoff",
            "chan",
            "wkfnew",
            "duanxian-king",
            "chain",
            "pankou",
            "zihan",
            "oversold-hammer",
            "oversold-engulf",
            "stopping-volume-reversal",
            "ma5-reclaim-reversal",
            "oversold-gap-reversal",
            "nirvana",
            "douyin-elite-signal",
        )
    )
}

ACTION_LABELS = {
    "buy": "买入",
    "sell": "卖出",
    "cancel": "撤单",
    "hold": "持有",
    "observe": "观察",
    "buy_now": "立即买入",
    "buy_at_open": "开盘买入",
    "buy_before_close": "尾盘买入",
    "sell_now": "立即卖出",
    "sell_before_close": "尾盘卖出",
    "review": "盘中复看",
    "close_review": "尾盘复看",
    "reduce": "减仓",
    "wait": "等待",
}

STATUS_LABELS = {
    "ok": "正常",
    "ready": "就绪",
    "preview": "预览",
    "executable": "可执行",
    "queued": "排队",
    "blocked": "阻塞",
    "skipped": "跳过",
    "disabled": "已关闭",
    "record_only": "仅记录",
    "missing": "缺失",
    "error": "异常",
    "failed": "失败",
}

REASON_LABELS = {
    "ready": "风控通过",
    "budget_below_minimum": "预算不足",
    "empty_candidates": "无候选",
    "phase_window_skip": "阶段窗口外",
    "non_trade_day": "非交易日",
    "non_trading_session": "非交易时段",
    "unsupported_entry_plan": "操作类型暂不支持",
    "missing_symbol": "缺少标的",
    "missing_account_context": "缺少账户上下文",
    "existing_position_without_scale_in": "已有持仓且未允许加仓",
    "no_position_to_sell": "无持仓可卖",
    "no_sellable_position": "无可卖数量",
    "invalid_status": "状态无效",
    "invalid_candidate": "候选无效",
    "cancel_not_supported_in_paper_entry": "连续模拟盘暂不支持撤单",
}

SOURCE_LABELS = {
    "selection": "盘前选股",
    "review": "盘中复看",
    "close_review_prep": "尾盘准备",
    "close_review": "尾盘复看",
    "reflection": "复盘",
    "continuous_execution": "连续模拟",
    "phase_observation": "阶段观察",
    "manual_preview": "人工预览",
    "execution_bridge_phase_result": "执行桥结果",
    "public_phase_payload": "公开阶段结果",
    "continuous_execution_proposal": "连续执行提案",
    "continuous_execution_scheduler": "连续调度",
    "scheduler": "调度器",
    "events": "观察记录",
    "intents": "操作意图",
    "rejections": "已拒绝",
    "main": "主策账户",
    "registered": "注册账户",
    "all": "全部账户",
}


def _first_public_text(*values: Any, default: str = "-") -> str:
    for value in values:
        if value not in (None, ""):
            return str(value)
    return default


def _label_lookup(value: Any, mapping: Mapping[str, str], *, default: str | None = None) -> str:
    text = str(value or "").strip()
    if not text:
        return default if default is not None else "-"
    lowered = text.lower()
    return mapping.get(text) or mapping.get(lowered) or (default if default is not None else text)


def _zh_agent_name(value: Any, fallback: Any = None) -> str:
    text = str(value or "").strip()
    fallback_text = str(fallback or "").strip()
    return AGENT_NAME_LABELS.get(text) or fallback_text or text or "-"


def _zh_action(value: Any) -> str:
    return _label_lookup(value, ACTION_LABELS)


def _zh_status(value: Any) -> str:
    return _label_lookup(value, STATUS_LABELS)


def _zh_reason(value: Any) -> str:
    return _label_lookup(value, REASON_LABELS)


def _zh_source(value: Any) -> str:
    return _label_lookup(value, SOURCE_LABELS)


def _safe_anchor(value: Any, *, prefix: str) -> str:
    text = str(value or "").strip().lower()
    safe = "".join(char if char.isalnum() else "-" for char in text).strip("-")
    return f"{prefix}-{safe or 'unknown'}"


def _agent_detail_page_path(agent_id: Any) -> str:
    return f"agents/{_safe_anchor(agent_id, prefix='agent')}.html"


def _format_money(value: Any) -> str:
    if value in (None, ""):
        return "暂无"
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def _format_shares(value: Any) -> str:
    if value in (None, "") or isinstance(value, bool):
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    if number.is_integer():
        return f"{int(number):,}股"
    return f"{number:,.2f}".rstrip("0").rstrip(".") + "股"


def _position_brief(items: list[Mapping[str, Any]]) -> str:
    if not items:
        return "空仓"
    first = items[0]
    symbol = first.get("symbol") or "-"
    name = first.get("name") or ""
    shares = _format_shares(first.get("quantity"))
    parts = [str(part).strip() for part in (symbol, name, shares) if str(part or "").strip()]
    suffix = f" 等 {len(items)} 只" if len(items) > 1 else ""
    return f"{' '.join(parts)}{suffix}".strip()


def _operation_action(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"buy", "buy_now", "buy_at_open", "buy_before_close", "scale_in"}:
        return "买入"
    if text in {"sell", "sell_now", "reduce", "exit", "take_profit", "stop_loss"}:
        return "卖出" if text != "reduce" else "减仓"
    if text in {"cancel", "cancel_order"}:
        return "撤单"
    if text in {"observe", "review", "close_review", "wait", "hold"}:
        return _zh_action(text)
    return _zh_action(value)


def _operation_brief(item: Mapping[str, Any]) -> str:
    if not item:
        return "暂无公开操作"
    raw_action = item.get("side") or item.get("entry_plan")
    symbol = str(item.get("symbol") or item.get("code") or "").strip()
    name = str(item.get("name") or "").strip()
    shares = _format_shares(item.get("quantity"))
    if not raw_action and not symbol and not name and not shares:
        return "暂无公开操作"
    action = _operation_action(raw_action) if raw_action else _activity_label(_activity_row_kind(item))
    parts = [part for part in (action, symbol, name, shares) if part and part != "-"]
    return " ".join(parts) if parts else "暂无公开操作"


def _latest_agent_activity(items: list[Mapping[str, Any]]) -> Mapping[str, Any]:
    return items[0] if items else {}


def _agent_positions(snapshot: Mapping[str, Any], agent_id: str) -> list[Mapping[str, Any]]:
    positions = _mapping(snapshot.get("positions"))
    return [
        item
        for item in _list(positions.get("items"))
        if str(item.get("strategy_id") or "") == agent_id
    ]


def _agent_activities(snapshot: Mapping[str, Any], agent_id: str) -> list[Mapping[str, Any]]:
    return [
        item
        for item in _list(snapshot.get("activity_timeline"))
        if str(item.get("agent_id") or "") == agent_id
    ]


def _agent_proposals(snapshot: Mapping[str, Any], agent_id: str) -> list[Mapping[str, Any]]:
    proposals = _mapping(snapshot.get("proposals"))
    return [
        item
        for item in _list(proposals.get("items"))
        if str(item.get("agent_id") or "") == agent_id
    ]


def _is_shadow_agent(agent: Mapping[str, Any]) -> bool:
    agent_id = str(agent.get("agent_id") or "")
    return bool(agent.get("is_shadow")) or "_shadow_" in agent_id


def _visible_strategy_agents(snapshot: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    agents = [
        agent
        for agent in _list(snapshot.get("agents"))
        if not _is_shadow_agent(agent)
    ]
    return sorted(
        agents,
        key=lambda agent: (
            AGENT_DISPLAY_ORDER.get(str(agent.get("agent_id") or ""), 10_000),
            str(agent.get("agent_id") or ""),
        ),
    )


def _candidate_label(item: Mapping[str, Any]) -> str:
    symbol = item.get("symbol") or item.get("code") or "-"
    entry_plan = _zh_action(item.get("entry_plan") or "-")
    score = item.get("score")
    confidence = item.get("confidence")
    suffix = ""
    if score not in (None, ""):
        suffix = f" 评分 {_number(score)}"
    elif confidence not in (None, ""):
        suffix = f" 信心 {_number(confidence)}"
    return f"{symbol} / {entry_plan}{suffix}"


def _state_from_status(status: Any) -> str:
    text = str(status or "").strip().lower()
    if text in {"error", "failed", "failure", "unavailable"}:
        return "error"
    if text in {"stale", "outdated"}:
        return "stale"
    return ""


def _section_state(
    *,
    count: Any = None,
    status: Any = None,
    stale: bool = False,
    empty_when_zero: bool = True,
) -> str:
    status_state = _state_from_status(status)
    if status_state:
        return status_state
    if stale:
        return "stale"
    if empty_when_zero and _count(count) <= 0:
        return "empty"
    return "ready"


def _state_label(state: str) -> str:
    labels = {
        "ready": "正常",
        "empty": "暂无数据",
        "stale": "可能过期",
        "error": "数据异常",
    }
    return labels.get(state, "正常")


def _state_badge(state: str, *, css_class: str = "") -> str:
    extra = f" {css_class}" if css_class else ""
    return (
        f'<span class="section-state section-state--{_escape(state)}{extra}" '
        f'data-state="{_escape(state)}">{_escape(_state_label(state))}</span>'
    )


def _state_hint(
    state: str,
    *,
    ready: str,
    empty: str,
    stale: str,
    error: str,
) -> str:
    if state == "ready":
        return ""
    messages = {
        "ready": ready,
        "empty": empty,
        "stale": stale,
        "error": error,
    }
    return (
        f'<p class="section-hint section-hint--{_escape(state)}" '
        f'data-state-message="{_escape(state)}">'
        f"{_escape(messages.get(state, ready))}</p>"
    )


def _activity_stale(snapshot: Mapping[str, Any]) -> bool:
    health = _mapping(snapshot.get("health"))
    activity_count = _count(health.get("activity_count"))
    latest_activity_at = health.get("latest_activity_at")
    if activity_count <= 0:
        return False
    trade_date = _date_part(snapshot.get("trade_date"))
    latest_date = _date_part(latest_activity_at)
    if trade_date and latest_date and trade_date != latest_date:
        return True
    return not bool(latest_activity_at)


def _activity_row_kind(item: Mapping[str, Any]) -> str:
    item_type = str(item.get("type") or "")
    activity_kind = str(item.get("activity_kind") or "")
    stream = str(item.get("stream") or "")
    if item_type == CONTINUOUS_EXECUTION_PROPOSAL_EVENT or activity_kind == "continuous_execution_proposal":
        return "proposal"
    if item_type == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT or activity_kind == "continuous_execution_scheduler":
        return "scheduler"
    if stream == "intents":
        return "intent"
    if stream == "rejections":
        return "rejection"
    return "observation"


def _activity_label(kind: str) -> str:
    labels = {
        "observation": "观察",
        "proposal": "提案",
        "scheduler": "调度",
        "intent": "意图",
        "rejection": "拒绝",
    }
    return labels.get(kind, "活动")


def _activity_detail(item: Mapping[str, Any], kind: str) -> str:
    if kind == "scheduler":
        return (
            f"计划 {_number(item.get('scheduled_count'))} / "
            f"提案 {_number(item.get('proposal_count'))} / "
            f"跳过 {_number(item.get('skipped_count'))}"
        )
    if kind == "proposal":
        return (
            f"候选 {_number(item.get('proposal_candidate_count'))} / "
            f"可执行 {_number(item.get('proposal_actionable_candidate_count'))}"
        )
    if kind == "rejection":
        return _zh_reason(item.get("reason_code") or item.get("reason") or "-")
    if kind == "intent":
        side = _zh_action(item.get("side") or "-")
        entry_plan = _zh_action(item.get("entry_plan") or "-")
        return f"{side} / {entry_plan}"
    return _zh_status(item.get("status")) if item.get("status") else str(item.get("summary") or "-")


def _metric(label: str, value: Any, *, css_class: str = "") -> str:
    class_attr = f' class="metric-value {css_class}"' if css_class else ' class="metric-value"'
    return (
        '<div class="metric">'
        f'<span class="metric-label">{html.escape(label, quote=True)}</span>'
        f'<strong{class_attr}>{_escape(_number(value))}</strong>'
        "</div>"
    )


def _render_activity_rows(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    visible_activities = [
        item
        for item in _list(snapshot.get("activity_timeline"))
        if "_shadow_" not in str(item.get("agent_id") or "")
    ]
    for index, item in enumerate(
        visible_activities[:DEFAULT_DASHBOARD_ACTIVITY_ROWS],
        start=1,
    ):
        kind = _activity_row_kind(item)
        agent = _zh_agent_name(item.get("agent_id"), item.get("agent_name"))
        phase = _zh_source(item.get("phase") or item.get("activity_kind") or item.get("type") or "-")
        if item.get("status"):
            status = _zh_status(item.get("status"))
        elif item.get("reason_code"):
            status = _zh_reason(item.get("reason_code"))
        else:
            status = _zh_source(item.get("activity_kind") or "-")
        symbol = item.get("symbol") or ""
        summary = item.get("summary") or (
            _zh_reason(item.get("reason_code")) if item.get("reason_code") else item.get("reason")
        ) or ""
        detail = _activity_detail(item, kind)
        rows.append(
            f'<tr class="activity-row activity-row--{kind}" '
            f'data-row="activity" data-kind="{_escape(kind)}" data-index="{index}">'
            "<td>"
            f'<span class="activity-label activity-label--{kind}">{_escape(_activity_label(kind))}</span>'
            "</td>"
            f"<td>{_escape(item.get('generated_at'))}</td>"
            f"<td>{_escape(agent)}</td>"
            f"<td>{_escape(phase)}<span>{_escape(status)}</span></td>"
            f"<td>{_escape(symbol, default='')}</td>"
            f"<td>{_escape(detail)}<span>{_escape(summary, default='')}</span></td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="activity-row activity-row--empty" data-row="activity-empty">'
            '<td colspan="6">暂无公开活动</td>'
            "</tr>"
        )
    return "\n".join(rows)


def _render_scheduler_rows(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    scheduler = _mapping(snapshot.get("scheduler"))
    for index, item in enumerate(
        _list(scheduler.get("items"))[:DEFAULT_DASHBOARD_SECTION_ROWS],
        start=1,
    ):
        source = (
            item.get("scheduler_request_source")
            or item.get("request_source")
            or item.get("source")
            or "-"
        )
        agents = _join_values([
            _zh_agent_name(agent_id)
            for agent_id in (item.get("agent_ids") or item.get("scheduler_agent_ids") or [])
        ])
        symbols = _join_values(item.get("symbols") or item.get("scheduler_symbols"))
        skip_summary = _count_pairs(item.get("skip_reason_counts"))
        if skip_summary == "-":
            skip_items = [
                _zh_reason(skip.get("reason_code") or skip.get("stage") or "")
                for skip in _list(item.get("skip_summary"))
                if skip.get("reason_code") or skip.get("stage")
            ]
            skip_summary = ", ".join(skip_items[:5]) if skip_items else "-"
        rows.append(
            '<tr class="scheduler-row" data-row="scheduler" '
            f'data-index="{index}">'
            f"<td>{_escape(item.get('generated_at'))}</td>"
            f"<td>{_escape(_zh_source(source))}</td>"
            f"<td>{_escape(_number(item.get('scheduled_count')))}</td>"
            f"<td>{_escape(_number(item.get('proposal_count')))}</td>"
            f"<td>{_escape(_number(item.get('skipped_count')))}</td>"
            f"<td>{_escape(agents)}<span>{_escape(symbols)}</span></td>"
            f"<td>{_escape(skip_summary)}</td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="scheduler-row scheduler-row--empty" data-row="scheduler-empty">'
            '<td colspan="7">暂无调度摘要</td>'
            "</tr>"
        )
    return "\n".join(rows)


def _render_proposal_rows(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    proposals = _mapping(snapshot.get("proposals"))
    for index, item in enumerate(
        _list(proposals.get("items"))[:DEFAULT_DASHBOARD_SECTION_ROWS],
        start=1,
    ):
        source = item.get("request_source") or item.get("source") or "-"
        candidates = _list(item.get("candidates"))
        candidate_labels = [_candidate_label(candidate) for candidate in candidates[:4]]
        if len(candidates) > 4:
            candidate_labels.append(f"+{len(candidates) - 4}")
        candidate_html = "".join(
            f'<span class="candidate-chip">{_escape(label)}</span>'
            for label in candidate_labels
        ) or '<span class="muted-inline">暂无候选摘要</span>'
        rows.append(
            '<tr class="proposal-row" data-row="proposal" '
            f'data-index="{index}">'
            f"<td>{_escape(item.get('generated_at'))}</td>"
            f"<td>{_escape(_zh_agent_name(item.get('agent_id'), item.get('agent_name')))}</td>"
            f"<td>{_escape(_zh_source(source))}</td>"
            f"<td>{_escape(_number(item.get('proposal_candidate_count')))}</td>"
            f"<td>{_escape(_number(item.get('proposal_actionable_candidate_count')))}</td>"
            f'<td class="candidate-cell">{candidate_html}</td>'
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="proposal-row proposal-row--empty" data-row="proposal-empty">'
            '<td colspan="6">暂无公开提案</td>'
            "</tr>"
        )
    return "\n".join(rows)


def _render_positions(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    positions = _mapping(snapshot.get("positions"))
    for index, item in enumerate(_list(positions.get("items")), start=1):
        pnl_class = _signed_class(item.get("unrealized_pnl"))
        rows.append(
            '<tr class="position-row" data-row="position" '
            f'data-index="{index}">'
            f"<td>{_escape(_zh_agent_name(item.get('strategy_id'), item.get('strategy_label')))}</td>"
            f"<td>{_escape(item.get('symbol'))}</td>"
            f"<td>{_escape(item.get('name'))}</td>"
            f"<td>{_escape(_number(item.get('quantity')))}</td>"
            f"<td>{_escape(_number(item.get('latest_price')))}</td>"
            f"<td>{_escape(_number(item.get('market_value')))}</td>"
            f'<td class="{pnl_class}">{_escape(_number(item.get("unrealized_pnl")))}</td>'
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="position-row position-row--empty" data-row="position-empty">'
            '<td colspan="7">暂无公开持仓</td></tr>'
        )
    return "\n".join(rows)


def _render_agents(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    for index, item in enumerate(_visible_strategy_agents(snapshot), start=1):
        rows.append(
            '<tr class="agent-row" data-row="agent" '
            f'data-index="{index}">'
            f"<td>{_escape(item.get('agent_id'))}</td>"
            f"<td>{_escape(_zh_agent_name(item.get('agent_id'), item.get('agent_name') or item.get('label')))}</td>"
            f"<td>{_escape(_number(item.get('activity_count')))}</td>"
            f"<td>{_escape(_number(item.get('intent_count')))}</td>"
            f"<td>{_escape(_number(item.get('rejection_count')))}</td>"
            f"<td>{_escape(_number(item.get('positions_count')))}</td>"
            f"<td>{_escape(_zh_status(item.get('last_status')))}</td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="agent-row agent-row--empty" data-row="agent-empty">'
            '<td colspan="7">暂无公开主策状态</td></tr>'
        )
    return "\n".join(rows)


def _render_strategy_cards(snapshot: Mapping[str, Any]) -> str:
    cards: list[str] = []
    for index, agent in enumerate(_visible_strategy_agents(snapshot), start=1):
        agent_id = str(agent.get("agent_id") or "").strip()
        if not agent_id:
            continue
        name = _zh_agent_name(agent_id, agent.get("agent_name") or agent.get("label"))
        positions = _agent_positions(snapshot, agent_id)
        activities = _agent_activities(snapshot, agent_id)
        latest_activity = _latest_agent_activity(activities)
        kind = _activity_row_kind(latest_activity) if latest_activity else "observation"
        latest_operation = _mapping(agent.get("last_operation")) or latest_activity
        cards.append(
            f'<a class="strategy-card strategy-card--{_escape(kind)}" '
            f'href="#{_escape(_safe_anchor(agent_id, prefix="agent-detail"))}" '
            f'data-row="agent-card" data-agent-id="{_escape(agent_id)}" data-index="{index}">'
            '<span class="strategy-card-head">'
            f'<strong>{_escape(name)}</strong>'
            f'<span class="status-dot status-dot--{_escape(kind)}" aria-hidden="true"></span>'
            "</span>"
            '<span class="strategy-card-line">'
            '<strong>持仓</strong>'
            f'<span>{_escape(_position_brief(positions))}</span>'
            "</span>"
            '<span class="strategy-card-line">'
            '<strong>操作</strong>'
            f'<span>{_escape(_operation_brief(latest_operation))}</span>'
            "</span>"
            '<span class="strategy-card-foot">'
            '<em>查看最近操作</em>'
            "</span>"
            "</a>"
        )
    if not cards:
        cards.append(
            '<div class="strategy-card strategy-card--empty" data-row="agent-card-empty">'
            "暂无公开主策卡片"
            "</div>"
        )
    return "\n".join(cards)


def _render_strategy_selection_css(snapshot: Mapping[str, Any]) -> str:
    agents = _visible_strategy_agents(snapshot)
    if not agents:
        return ""
    selectors = [
        ".strategy-layout:not(:has(.agent-detail:target)) .strategy-grid .strategy-card:first-of-type"
    ]
    for agent in agents:
        agent_id = str(agent.get("agent_id") or "").strip()
        if not agent_id:
            continue
        anchor = _safe_anchor(agent_id, prefix="agent-detail")
        selectors.append(
            f'.strategy-layout:has(#{anchor}:target) .strategy-card[href="#{anchor}"]'
        )
    selector_text = ",\n    ".join(selectors)
    return (
        f"{selector_text} {{ border-color: #2563eb; "
        "background: linear-gradient(180deg, #ffffff 0%, #f8fbff 100%); "
        "box-shadow: inset 3px 0 0 #2563eb, 0 8px 22px rgba(37,99,235,.08); }"
    )


def _render_agent_timeline_rows(items: list[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for index, item in enumerate(items[:4], start=1):
        kind = _activity_row_kind(item)
        rows.append(
            f'<li data-row="agent-activity" data-kind="{_escape(kind)}" data-index="{index}">'
            f'<span class="activity-label activity-label--{_escape(kind)}">{_escape(_activity_label(kind))}</span>'
            f'<strong>{_escape(item.get("generated_at"))}</strong>'
            f'<span>{_escape(item.get("symbol"), default="暂无标的")} · {_escape(_activity_detail(item, kind))}</span>'
            "</li>"
        )
    if not rows:
        rows.append('<li data-row="agent-activity-empty">暂无公开操作记录</li>')
    return "\n".join(rows)


def _operation_record_time(item: Mapping[str, Any]) -> str:
    return str(item.get("filled_at") or item.get("generated_at") or item.get("created_at") or "").strip()


def _operation_record_action(item: Mapping[str, Any], *, kind: str = "") -> str:
    raw_action = item.get("side") or item.get("entry_plan")
    if raw_action:
        return _operation_action(raw_action)
    if kind:
        return _activity_label(kind)
    return "操作"


def _operation_record_symbol(item: Mapping[str, Any]) -> str:
    return str(item.get("symbol") or item.get("code") or "").strip()


def _operation_record_key(item: Mapping[str, Any], *, kind: str = "") -> tuple[str, str, str]:
    return (
        _operation_record_time(item),
        _operation_record_symbol(item),
        _operation_record_action(item, kind=kind),
    )


def _operation_record_brief(item: Mapping[str, Any], *, kind: str = "") -> str:
    action = _operation_record_action(item, kind=kind)
    symbol = _operation_record_symbol(item)
    name = str(item.get("name") or "").strip()
    shares = _format_shares(item.get("quantity"))
    parts = [part for part in (action, symbol, name, shares) if part]
    if parts:
        return " ".join(parts)
    detail = _activity_detail(item, kind) if kind else ""
    return detail if detail and detail != "-" else action


def _operation_status_text(item: Mapping[str, Any], *, kind: str = "") -> str:
    if item.get("status"):
        return _zh_status(item.get("status"))
    if item.get("reason_code"):
        return _zh_reason(item.get("reason_code"))
    if kind:
        return _activity_label(kind)
    return "-"


def _render_operation_focus_card(
    item: Mapping[str, Any],
    *,
    title: str,
    kind: str = "",
    data_row: str,
    data_state: str = "ready",
) -> str:
    action = _operation_record_action(item, kind=kind)
    symbol = _operation_record_symbol(item) or "暂无标的"
    name = str(item.get("name") or "").strip()
    quantity = _format_shares(item.get("quantity")) or ""
    time_text = _operation_record_time(item)
    return (
        f'<div class="operation-focus operation-focus--compact" data-row="{_escape(data_row)}" '
        f'data-state="{_escape(data_state)}">'
        f"<span>{_escape(title)}</span>"
        f"<strong>{_escape(action)}</strong>"
        f'<em>{_escape(symbol)} {_escape(name, default="")}</em>'
        f'<b>{_escape(quantity, default="")}</b>'
        f'<small>{_escape(time_text, default="")}</small>'
        "</div>"
    )


def _agent_operation_items(
    agent: Mapping[str, Any],
    activities: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    latest_activity = _latest_agent_activity(activities)
    decision = _mapping(agent.get("last_decision"))
    latest_operation = _latest_decision_operation(agent, latest_activity)
    latest_key: tuple[str, str, str] | None = None
    if latest_operation:
        latest_key = _operation_record_key(latest_operation)
        items.append(
            {
                "item": latest_operation,
                "kind": "intent",
                "title": "最近一次操作",
                "is_latest": True,
                "decision": decision,
            }
        )
    for activity in activities:
        kind = _activity_row_kind(activity)
        key = _operation_record_key(activity, kind=kind)
        if latest_key and key == latest_key:
            continue
        items.append(
            {
                "item": activity,
                "kind": kind,
                "title": _activity_label(kind),
                "is_latest": False,
                "decision": {},
            }
        )
    return items


def _render_operation_detail_notes(item: Mapping[str, Any], *, kind: str) -> str:
    notes = [
        _activity_detail(item, kind),
        _public_note_text(item.get("summary")),
        _operation_status_text(item, kind=kind),
    ]
    visible_notes: list[str] = []
    for note in notes:
        if note and note != "-" and note not in visible_notes:
            visible_notes.append(note)
    if not visible_notes:
        visible_notes.append("暂无更多公开说明。")
    visible_notes.append("这条记录暂无公开K线细节。")
    return (
        '<div class="logic-translation logic-translation--compact" data-section="agent-operation-notes">'
        '<div class="logic-note-group">'
        "<strong>公开记录</strong>"
        '<ul class="decision-notes decision-notes--evidence">'
        + "".join(
            f'<li data-row="agent-operation-note" data-index="{index}">{_escape(note)}</li>'
            for index, note in enumerate(visible_notes[:5], start=1)
        )
        + "</ul></div></div>"
    )


def _render_agent_operation_details(
    agent: Mapping[str, Any],
    activities: list[Mapping[str, Any]],
) -> str:
    operation_items = _agent_operation_items(agent, activities)
    if not operation_items:
        return (
            '<div class="operation-list operation-list--empty" data-row="agent-operation-empty">'
            "暂无公开操作"
            "</div>"
        )
    rows: list[str] = []
    for index, record in enumerate(operation_items, start=1):
        item = _mapping(record.get("item"))
        kind = str(record.get("kind") or "")
        decision = _mapping(record.get("decision"))
        is_latest = bool(record.get("is_latest"))
        summary_class = f"activity-label activity-label--{kind}" if kind else "activity-label"
        open_attr = " open" if index == 1 else ""
        detail_body = (
            _render_decision_notes(decision)
            + _render_kline_decision_chart(decision)
            if is_latest and decision
            else _render_operation_detail_notes(item, kind=kind)
        )
        rows.append(
            f'<details class="operation-item operation-item--{_escape(kind)}" '
            f'data-row="agent-operation" data-kind="{_escape(kind)}" data-index="{index}"{open_attr}>'
            "<summary>"
            f'<span class="{_escape(summary_class)}">{_escape(record.get("title"))}</span>'
            f"<strong>{_escape(_operation_record_time(item), default='-')}</strong>"
            f"<em>{_escape(_operation_record_brief(item, kind=kind))}</em>"
            "</summary>"
            '<div class="operation-item-body" data-section="agent-operation-detail">'
            f'{_render_operation_focus_card(item, title=str(record.get("title") or "操作详情"), kind=kind, data_row="agent-operation-focus")}'
            f"{detail_body}"
            "</div>"
            "</details>"
        )
    return f'<div class="operation-list" data-section="agent-operations">{"".join(rows)}</div>'


def _float_value(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _latest_decision_operation(
    agent: Mapping[str, Any],
    latest_activity: Mapping[str, Any],
) -> Mapping[str, Any]:
    decision = _mapping(agent.get("last_decision"))
    operation = _mapping(decision.get("operation"))
    if operation:
        return operation
    last_operation = _mapping(agent.get("last_operation"))
    if last_operation:
        return last_operation
    if any(
        latest_activity.get(field) not in (None, "")
        for field in ("side", "entry_plan", "symbol", "code", "name", "quantity")
    ):
        return latest_activity
    return {}


def _render_operation_focus(
    agent: Mapping[str, Any],
    latest_activity: Mapping[str, Any],
) -> str:
    decision = _mapping(agent.get("last_decision"))
    operation = _latest_decision_operation(agent, latest_activity)
    action = _operation_action(operation.get("side") or operation.get("entry_plan"))
    symbol = operation.get("symbol") or operation.get("code") or "暂无标的"
    name = operation.get("name") or ""
    quantity = _format_shares(operation.get("quantity")) or ""
    time_text = operation.get("filled_at") or operation.get("generated_at") or ""
    data_state = decision.get("data_state") or "missing_operation"
    if not operation:
        return (
            '<div class="operation-focus operation-focus--empty" '
            'data-row="agent-latest-operation" data-state="empty">'
            '<span>最近一次操作</span><strong>暂无公开操作</strong>'
            "</div>"
        )
    return (
        '<div class="operation-focus" data-row="agent-latest-operation" '
        f'data-state="{_escape(data_state)}">'
        '<span>最近一次操作</span>'
        f'<strong>{_escape(action)}</strong>'
        f'<em>{_escape(symbol)} {_escape(name, default="")}</em>'
        f'<b>{_escape(quantity, default="")}</b>'
        f'<small>{_escape(time_text, default="")}</small>'
        "</div>"
    )


def _chart_points(decision: Mapping[str, Any]) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    for item in _list(decision.get("bars")):
        open_value = _float_value(item.get("open"))
        high_value = _float_value(item.get("high"))
        low_value = _float_value(item.get("low"))
        close_value = _float_value(item.get("close"))
        volume_value = _float_value(item.get("volume")) or 0.0
        if None in (open_value, high_value, low_value, close_value):
            continue
        bars.append(
            {
                "date": str(item.get("date") or ""),
                "open": open_value,
                "high": high_value,
                "low": low_value,
                "close": close_value,
                "volume": max(0.0, volume_value),
            }
        )
    return bars


def _render_kline_decision_chart(decision: Mapping[str, Any]) -> str:
    bars = _chart_points(decision)
    operation = _mapping(decision.get("operation"))
    if len(bars) < 2:
        return (
            '<div class="chart-empty" data-section="agent-chart" data-state="empty">'
            '<span>暂无公开K线，先展示操作摘要</span>'
            "</div>"
        )
    levels = _mapping(decision.get("levels"))
    width = 560.0
    height = 246.0
    plot_x = 38.0
    plot_y = 16.0
    plot_w = 482.0
    plot_h = 148.0
    volume_y = 184.0
    volume_h = 42.0
    high = max(item["high"] for item in bars)
    low = min(item["low"] for item in bars)
    if high <= low:
        high += 1
        low -= 1
    pad = max((high - low) * 0.06, 0.01)
    high += pad
    low -= pad
    volume_max = max(max(item["volume"] for item in bars), 1)
    step = plot_w / max(1, len(bars) - 1)
    candle_w = max(4.0, min(11.0, plot_w / max(1, len(bars)) * 0.58))

    def y_price(value: float) -> float:
        return plot_y + (high - value) / (high - low) * plot_h

    def x_pos(index: int) -> float:
        return plot_x + index * step

    grid: list[str] = []
    for ratio in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = plot_y + plot_h * ratio
        price = high - (high - low) * ratio
        grid.append(
            f'<line x1="{plot_x:.1f}" y1="{y:.1f}" x2="{plot_x + plot_w:.1f}" y2="{y:.1f}" class="chart-grid-line" />'
            f'<text x="{plot_x + plot_w + 8:.1f}" y="{y + 4:.1f}" class="chart-axis-text">{_escape(_number(price))}</text>'
        )
    candles: list[str] = []
    volumes: list[str] = []
    for index, item in enumerate(bars):
        x = x_pos(index)
        is_up = item["close"] >= item["open"]
        color_class = "is-up" if is_up else "is-down"
        wick_y1 = y_price(item["high"])
        wick_y2 = y_price(item["low"])
        body_y = min(y_price(item["open"]), y_price(item["close"]))
        body_h = max(2.0, abs(y_price(item["open"]) - y_price(item["close"])))
        volume_height = item["volume"] / volume_max * volume_h
        volume_top = volume_y + volume_h - volume_height
        candles.append(
            f'<g class="kline-candle {color_class}" data-row="kline-bar" data-index="{index + 1}">'
            f'<line x1="{x:.1f}" y1="{wick_y1:.1f}" x2="{x:.1f}" y2="{wick_y2:.1f}" />'
            f'<rect x="{x - candle_w / 2:.1f}" y="{body_y:.1f}" width="{candle_w:.1f}" height="{body_h:.1f}" rx="1.2" />'
            "</g>"
        )
        volumes.append(
            f'<rect class="volume-bar {color_class}" x="{x - candle_w / 2:.1f}" y="{volume_top:.1f}" '
            f'width="{candle_w:.1f}" height="{volume_height:.1f}" rx="1" />'
        )

    level_lines: list[str] = []
    support = _float_value(levels.get("support"))
    resistance = _float_value(levels.get("resistance"))
    if support is not None and low <= support <= high:
        y = y_price(support)
        level_lines.append(
            f'<line x1="{plot_x:.1f}" y1="{y:.1f}" x2="{plot_x + plot_w:.1f}" y2="{y:.1f}" class="level-line level-line--support" />'
            f'<text x="{plot_x + 6:.1f}" y="{y - 6:.1f}" class="level-label level-label--support">支撑 {_escape(_number(support))}</text>'
        )
    if resistance is not None and low <= resistance <= high:
        y = y_price(resistance)
        level_lines.append(
            f'<line x1="{plot_x:.1f}" y1="{y:.1f}" x2="{plot_x + plot_w:.1f}" y2="{y:.1f}" class="level-line level-line--resistance" />'
            f'<text x="{plot_x + 6:.1f}" y="{y + 14:.1f}" class="level-label level-label--resistance">压力 {_escape(_number(resistance))}</text>'
        )

    last_index = len(bars) - 1
    last_x = x_pos(last_index)
    last_y = y_price(bars[-1]["close"])
    action = _operation_action(operation.get("side"))
    date_labels = []
    for index in (0, len(bars) // 2, len(bars) - 1):
        date_labels.append(
            f'<text x="{x_pos(index):.1f}" y="{height - 8:.1f}" class="chart-axis-text" text-anchor="middle">'
            f'{_escape(str(bars[index].get("date") or "")[-5:])}</text>'
        )
    return (
        '<div class="kline-card" data-section="agent-chart" data-state="ready">'
        '<div class="chart-head">'
        f'<strong>{_escape(operation.get("symbol"), default="K线")}</strong>'
        f'<span>{_escape(action)}原因</span>'
        "</div>"
        f'<svg class="kline-svg" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="最近K线解释">'
        f"{''.join(grid)}"
        f"{''.join(level_lines)}"
        f"{''.join(candles)}"
        f"{''.join(volumes)}"
        f'<line x1="{plot_x:.1f}" y1="{volume_y:.1f}" x2="{plot_x + plot_w:.1f}" y2="{volume_y:.1f}" class="volume-axis" />'
        f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="4.5" class="operation-marker" />'
        f'<text x="{min(last_x + 8, plot_x + plot_w - 72):.1f}" y="{max(last_y - 10, plot_y + 14):.1f}" class="operation-label">{_escape(action)}</text>'
        f"{''.join(date_labels)}"
        "</svg>"
        '<div class="chart-levels">'
        f'<span>支撑 {_escape(_number(levels.get("support"), default="-"))}</span>'
        f'<span>压力 {_escape(_number(levels.get("resistance"), default="-"))}</span>'
        f'<span>量能 {_escape(_number(levels.get("volume_ratio"), default="-"))}x</span>'
        "</div>"
        "</div>"
    )


def _render_decision_notes(decision: Mapping[str, Any]) -> str:
    strategy_logic = _mapping(decision.get("strategy_logic"))
    strategy_notes = [
        _public_note_text(item)
        for item in strategy_logic.get("notes", [])
        if _public_note_text(item)
    ] if isinstance(strategy_logic.get("notes"), list) else []
    evidence_notes = [
        _public_note_text(item)
        for item in decision.get("notes", [])
        if _public_note_text(item)
    ] if isinstance(decision.get("notes"), list) else []
    if not strategy_notes:
        strategy_notes = ["暂时没有主策可展示的判断；下面只看行情证据。"]
    if not evidence_notes:
        evidence_notes = ["暂无公开行情证据。"]
    return (
        '<div class="logic-translation" data-section="logic-translation">'
        '<div class="logic-note-group">'
        '<strong>主策判断</strong>'
        '<ul class="decision-notes decision-notes--strategy">'
        + "".join(
            f'<li data-row="logic-note" data-kind="strategy" data-index="{index}">{_escape(note)}</li>'
            for index, note in enumerate(strategy_notes[:3], start=1)
        )
        + "</ul></div>"
        '<div class="logic-note-group">'
        '<strong>行情证据</strong>'
        '<ul class="decision-notes decision-notes--evidence">'
        + "".join(
            f'<li data-row="logic-note" data-kind="evidence" data-index="{index}">{_escape(note)}</li>'
            for index, note in enumerate(evidence_notes[:5], start=1)
        )
        + "</ul></div>"
        "</div>"
    )


def _render_agent_position_rows(items: list[Mapping[str, Any]]) -> str:
    rows: list[str] = []
    for index, item in enumerate(items, start=1):
        pnl_class = _signed_class(item.get("unrealized_pnl"))
        rows.append(
            f'<tr data-row="agent-position" data-index="{index}">'
            f"<td>{_escape(item.get('symbol'))}</td>"
            f"<td>{_escape(item.get('name'))}</td>"
            f"<td>{_escape(_number(item.get('quantity')))}</td>"
            f"<td>{_escape(_number(item.get('market_value')))}</td>"
            f'<td class="{pnl_class}">{_escape(_number(item.get("unrealized_pnl")))}</td>'
            "</tr>"
        )
    if not rows:
        rows.append('<tr data-row="agent-position-empty"><td colspan="5">暂无公开持仓明细</td></tr>')
    return "\n".join(rows)


def _render_agent_position_summary(items: list[Mapping[str, Any]]) -> str:
    total_quantity = sum(_float_value(item.get("quantity")) for item in items)
    total_market_value = sum(_float_value(item.get("market_value")) for item in items)
    total_unrealized_pnl = sum(_float_value(item.get("unrealized_pnl")) for item in items)
    pnl_class = _signed_class(total_unrealized_pnl)
    return (
        '<div class="position-summary" data-section="agent-position-summary" '
        'data-row="agent-position-summary">'
        '<div class="position-summary-item">'
        "<span>总持仓</span>"
        f"<strong>{_escape(_number(len(items)))} 只</strong>"
        "</div>"
        '<div class="position-summary-item">'
        "<span>总股数</span>"
        f"<strong>{_escape(_number(total_quantity))}股</strong>"
        "</div>"
        '<div class="position-summary-item">'
        "<span>总市值</span>"
        f"<strong>{_escape(_number(total_market_value))}</strong>"
        "</div>"
        '<div class="position-summary-item">'
        "<span>总浮盈</span>"
        f'<strong class="{pnl_class}">{_escape(_number(total_unrealized_pnl))}</strong>'
        "</div>"
        "</div>"
    )


def _render_agent_position_preview(items: list[Mapping[str, Any]]) -> str:
    if not items:
        return (
            '<div class="holding-preview holding-preview--empty" data-row="agent-position-empty">'
            "空仓"
            "</div>"
        )
    rows: list[str] = []
    for index, item in enumerate(items[:DETAIL_POSITION_PREVIEW_ROWS], start=1):
        pnl_class = _signed_class(item.get("unrealized_pnl"))
        rows.append(
            '<div class="holding-preview" data-row="agent-position" '
            f'data-index="{index}">'
            f'<strong>{_escape(item.get("symbol"))}</strong>'
            f'<span>{_escape(item.get("name"))}</span>'
            f'<em>{_escape(_number(item.get("quantity")))}股</em>'
            f'<b class="{pnl_class}">{_escape(_number(item.get("unrealized_pnl")))}</b>'
            "</div>"
        )
    hidden_count = max(0, len(items) - DETAIL_POSITION_PREVIEW_ROWS)
    if hidden_count:
        rows.append(
            '<div class="holding-preview holding-preview--more" data-row="agent-position-more">'
            f"另 {hidden_count} 只"
            "</div>"
        )
    return "\n".join(rows)


def _render_single_strategy_detail(
    snapshot: Mapping[str, Any],
    agent: Mapping[str, Any],
    *,
    index: int = 1,
    include_back_link: bool = False,
) -> str:
    agent_id = str(agent.get("agent_id") or "").strip()
    name = _zh_agent_name(agent_id, agent.get("agent_name") or agent.get("label"))
    positions = _agent_positions(snapshot, agent_id)
    activities = _agent_activities(snapshot, agent_id)
    proposals = _agent_proposals(snapshot, agent_id)
    latest_activity = _latest_agent_activity(activities)
    decision = _mapping(agent.get("last_decision"))
    back_link = (
        '<a class="back-link" href="../index.html" data-row="agent-detail-back">返回主策列表</a>'
        if include_back_link
        else ""
    )
    return (
        f'<section class="agent-detail" id="{_escape(_safe_anchor(agent_id, prefix="agent-detail"))}" '
        f'data-section="agent-detail" data-agent-id="{_escape(agent_id)}" data-index="{index}">'
        '<div class="section-heading">'
        f'<h2 class="panel-title">主策详情<span class="section-kicker">{_escape(name)}</span></h2>'
        f'{back_link}'
        f'{_state_badge(_section_state(count=len(activities) + len(positions), empty_when_zero=False))}'
        "</div>"
        '<div class="detail-grid">'
        '<section class="detail-block detail-block--operation">'
        f'{_render_operation_focus(agent, latest_activity)}'
        "</section>"
        '<section class="detail-block detail-block--chart">'
        f'{_render_kline_decision_chart(decision)}'
        "</section>"
        '<section class="detail-block detail-block--logic">'
        '<h3>为什么这样操作</h3>'
        f'{_render_decision_notes(decision)}'
        '<div class="detail-copy">候选记录 '
        f'{_escape(_number(len(proposals)))} 条 · 这里只解释原因，不会下单。</div>'
        "</section>"
        '<section class="detail-block detail-block--operation-list">'
        '<h3>全部操作</h3>'
        f'{_render_agent_operation_details(agent, activities)}'
        "</section>"
        '<section class="detail-block detail-block--holdings">'
        '<h3>全部持仓</h3>'
        f"{_render_agent_position_summary(positions)}"
        '<table class="agent-position-table" data-section="agent-positions">'
        "<thead><tr><th>代码</th><th>名称</th><th>数量</th><th>市值</th><th>浮盈</th></tr></thead>"
        f"<tbody>{_render_agent_position_rows(positions)}</tbody>"
        "</table>"
        "</section>"
        "</div>"
        "</section>"
    )


def _render_single_strategy_home_detail(
    snapshot: Mapping[str, Any],
    agent: Mapping[str, Any],
    *,
    index: int = 1,
) -> str:
    agent_id = str(agent.get("agent_id") or "").strip()
    name = _zh_agent_name(agent_id, agent.get("agent_name") or agent.get("label"))
    positions = _agent_positions(snapshot, agent_id)
    activities = _agent_activities(snapshot, agent_id)
    proposals = _agent_proposals(snapshot, agent_id)
    latest_activity = _latest_agent_activity(activities)
    decision = _mapping(agent.get("last_decision"))
    detail_link = _agent_detail_page_path(agent_id)
    return (
        f'<section class="agent-detail" id="{_escape(_safe_anchor(agent_id, prefix="agent-detail"))}" '
        f'data-section="agent-detail" data-agent-id="{_escape(agent_id)}" data-index="{index}">'
        '<div class="section-heading">'
        f'<h2 class="panel-title">最近一次操作<span class="section-kicker">{_escape(name)}</span></h2>'
        f'<a class="back-link" href="{_escape(detail_link)}" data-row="agent-detail-link">查看完整详情</a>'
        f'{_state_badge(_section_state(count=len(activities) + len(positions), empty_when_zero=False))}'
        "</div>"
        '<div class="detail-grid">'
        '<section class="detail-block detail-block--operation">'
        f'{_render_operation_focus(agent, latest_activity)}'
        "</section>"
        '<section class="detail-block detail-block--chart">'
        f'{_render_kline_decision_chart(decision)}'
        "</section>"
        '<section class="detail-block detail-block--logic">'
        '<h3>为什么这样操作</h3>'
        f'{_render_decision_notes(decision)}'
        '<div class="detail-copy">候选记录 '
        f'{_escape(_number(len(proposals)))} 条 · 首页只展示最近一次操作，完整操作和持仓在详情页。</div>'
        "</section>"
        "</div>"
        "</section>"
    )


def _render_strategy_details(snapshot: Mapping[str, Any]) -> str:
    panels: list[str] = []
    for index, agent in enumerate(_visible_strategy_agents(snapshot), start=1):
        agent_id = str(agent.get("agent_id") or "").strip()
        if not agent_id:
            continue
        panels.append(_render_single_strategy_home_detail(snapshot, agent, index=index))
    if not panels:
        panels.append(
            '<section class="agent-detail" data-section="agent-detail" data-state="empty">'
            "暂无主策详情"
            "</section>"
        )
    return "\n".join(panels)


def _render_readiness_reasons(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    readiness = _mapping(snapshot.get("readiness"))
    for index, item in enumerate(_list(readiness.get("recent_reasons")), start=1):
        rows.append(
            '<tr class="readiness-row" data-row="readiness" '
            f'data-status="{_escape(item.get("status"))}" data-index="{index}">'
            f"<td>{_escape(_zh_status(item.get('status')))}</td>"
            f"<td>{_escape(_zh_agent_name(item.get('agent_id')))}</td>"
            f"<td>{_escape(item.get('symbol'))}</td>"
            f"<td>{_escape(_zh_reason(item.get('reason_code')))}<span>公开风控原因</span></td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="readiness-row readiness-row--empty" data-row="readiness-empty">'
            '<td colspan="4">暂无执行准备摘要</td>'
            "</tr>"
        )
    return "\n".join(rows)


def _render_rehearsal_reasons(snapshot: Mapping[str, Any]) -> str:
    rows: list[str] = []
    rehearsal = _mapping(snapshot.get("rehearsal"))
    for index, item in enumerate(_list(rehearsal.get("recent_reasons")), start=1):
        rows.append(
            '<tr class="rehearsal-row" data-row="rehearsal" '
            f'data-status="{_escape(item.get("status"))}" data-index="{index}">'
            f"<td>{_escape(_zh_status(item.get('status')))}</td>"
            f"<td>{_escape(_zh_agent_name(item.get('agent_id')))}</td>"
            f"<td>{_escape(item.get('symbol'))}</td>"
            f"<td>{_escape(_zh_reason(item.get('reason_code')))}<span>公开演练原因</span></td>"
            "</tr>"
        )
    if not rows:
        rows.append(
            '<tr class="rehearsal-row rehearsal-row--empty" data-row="rehearsal-empty">'
            '<td colspan="4">暂无演练摘要</td>'
            "</tr>"
        )
    return "\n".join(rows)


def _render_text_points(items: Any, *, row_name: str, empty_text: str) -> str:
    if not isinstance(items, list) or not items:
        return f'<li class="weekly-point weekly-point--empty" data-row="{row_name}-empty">{_escape(empty_text)}</li>'
    rows: list[str] = []
    for item in items[:3]:
        text = _public_note_text(item, limit=180)
        if not text:
            continue
        rows.append(
            f'<li class="weekly-point" data-row="{row_name}">{_escape(text)}</li>'
        )
    if not rows:
        return f'<li class="weekly-point weekly-point--empty" data-row="{row_name}-empty">{_escape(empty_text)}</li>'
    return "\n".join(rows)


def _render_weekly_discussion(snapshot: Mapping[str, Any]) -> str:
    discussion = _mapping(snapshot.get("weekly_discussion"))
    state = _section_state(
        count=discussion.get("participant_count"),
        status=discussion.get("status"),
    )
    if discussion.get("status") != "ok":
        return f"""
      <section class="panel weekly-discussion" data-section="weekly-discussion" data-state="{state}">
        <div class="section-heading">
          <h2 class="panel-title">每周开会<span class="section-kicker">暂无会议同步</span></h2>
          {_state_badge(state)}
        </div>
        <p class="section-hint">最近还没有可展示的主策讨论记录。</p>
      </section>
"""
    candidates = _join_values(discussion.get("graduation_candidates"), default="暂无", limit=6)
    return f"""
      <section class="panel weekly-discussion" data-section="weekly-discussion" data-state="{state}">
        <div class="section-heading">
          <h2 class="panel-title">每周开会<span class="section-kicker">{_escape(discussion.get("date"))}</span></h2>
          {_state_badge(state)}
        </div>
        <div class="weekly-grid">
          <div class="weekly-stat" data-row="weekly-discussion-stat">
            <span>参与主策</span>
            <strong>{_escape(_number(discussion.get("participant_count")))}</strong>
          </div>
          <div class="weekly-stat" data-row="weekly-discussion-stat">
            <span>共识 / 争议</span>
            <strong>{_escape(_number(discussion.get("consensus_count")))} / {_escape(_number(discussion.get("dispute_count")))}</strong>
          </div>
          <div class="weekly-stat" data-row="weekly-discussion-stat">
            <span>记忆同步</span>
            <strong>{_escape(_number(discussion.get("memory_synced_count")))} / {_escape(_number(discussion.get("participant_count")))}</strong>
          </div>
        </div>
        <div class="weekly-body">
          <div class="weekly-column">
            <h3>本周共识</h3>
            <ul>{_render_text_points(discussion.get("consensus"), row_name="weekly-consensus", empty_text="暂无共识")}</ul>
          </div>
          <div class="weekly-column">
            <h3>主要争议</h3>
            <ul>{_render_text_points(discussion.get("disputes"), row_name="weekly-dispute", empty_text="暂无争议")}</ul>
            <p class="weekly-candidates" data-row="weekly-graduation-candidates">晋升观察：{_escape(candidates)}</p>
          </div>
        </div>
      </section>
"""


def _find_visible_agent(snapshot: Mapping[str, Any], agent_id: Any) -> Mapping[str, Any]:
    target = str(agent_id or "").strip()
    for agent in _visible_strategy_agents(snapshot):
        if str(agent.get("agent_id") or "").strip() == target:
            return agent
    return {}


def render_main_selection_agent_detail_html(
    snapshot: Mapping[str, Any],
    agent_id: Any,
) -> str:
    """Render a static public detail page for one strategy agent."""

    public_snapshot = _mapping(snapshot)
    agent = _find_visible_agent(public_snapshot, agent_id)
    trade_date = public_snapshot.get("trade_date") or "latest"
    snapshot_version = public_snapshot.get("interface_version") or "main-selection-dashboard-snapshot/v1"
    name = _zh_agent_name(agent_id, agent.get("agent_name") or agent.get("label")) if agent else "主策详情"
    if agent:
        content = _render_single_strategy_detail(
            public_snapshot,
            agent,
            include_back_link=True,
        )
    else:
        content = (
            '<section class="agent-detail" data-section="agent-detail" data-state="empty">'
            '<div class="section-heading">'
            '<h2 class="panel-title">主策详情<span class="section-kicker">未找到主策</span></h2>'
            '<a class="back-link" href="../index.html" data-row="agent-detail-back">返回主策列表</a>'
            f'{_state_badge("empty")}'
            "</div>"
            "<p>这个主策不在当前公开快照中。</p>"
            "</section>"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="dashboard-html-version" content="{DASHBOARD_HTML_INTERFACE_VERSION}">
  <title>{_escape(name)} · Wyckoff Quant {_escape(trade_date)}</title>
  <style>
    :root {{ color-scheme: light; --bg: #f4f6f9; --panel: #ffffff; --line: #e3e8ef; --soft-line: #edf1f5; --text: #111827; --muted: #6b7280; --faint: #98a2b3; --accent: #2563eb; --warn: #f59e0b; --bad: #dc2626; --good: #059669; --green-soft: #ecfdf3; --red-soft: #fef2f2; --shadow: 0 1px 2px rgba(15,23,42,.04), 0 14px 34px rgba(15,23,42,.055); }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; font-size: 14px; line-height: 1.42; }}
    .dashboard-shell {{ max-width: 1320px; margin: 0 auto; padding: 14px 16px 20px; }}
    .dashboard-header {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 52px; margin: -14px -16px 14px; padding: 9px 16px; border-bottom: 1px solid var(--line); background: rgba(255,255,255,.94); position: sticky; top: 0; z-index: 10; }}
    .brand-row {{ display: flex; align-items: center; gap: 12px; min-width: 0; }}
    .app-logo {{ width: 32px; height: 32px; border-radius: 8px; background: #0b1220; box-shadow: 0 8px 22px rgba(11,18,32,.18); position: relative; flex: 0 0 auto; }}
    .app-logo::before {{ content: ""; position: absolute; left: 9px; bottom: 9px; width: 15px; height: 15px; border-left: 2px solid #ffffff; border-top: 2px solid #ffffff; transform: rotate(45deg); }}
    .app-logo::after {{ content: ""; position: absolute; right: 8px; top: 8px; width: 7px; height: 7px; border-top: 2px solid #ffffff; border-right: 2px solid #ffffff; }}
    h1 {{ margin: 0; font-size: 20px; font-weight: 760; letter-spacing: 0; white-space: nowrap; }}
    .dashboard-meta {{ color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; align-items: center; min-width: 0; }}
    .date-chip, .safety-badge {{ display: inline-flex; align-items: center; min-height: 28px; padding: 4px 10px; border-radius: 7px; border: 1px solid var(--line); background: #fff; font-weight: 650; white-space: nowrap; }}
    .safety-badge {{ border-color: #fed7aa; background: #fff7ed; color: #b45309; }}
    .agent-detail {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px; box-shadow: var(--shadow); }}
    .section-heading {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 10px; }}
    .panel-title {{ margin: 0; font-size: 13px; color: var(--muted); font-weight: 650; }}
    .section-kicker {{ display: block; color: var(--text); font-size: 18px; font-weight: 760; margin-top: 2px; }}
    .back-link {{ color: var(--accent); text-decoration: none; font-size: 13px; font-weight: 680; white-space: nowrap; }}
    .section-state {{ display: inline-flex; align-items: center; min-height: 22px; border-radius: 999px; padding: 2px 8px; border: 1px solid var(--line); background: #f8fafb; font-size: 12px; font-weight: 650; white-space: nowrap; }}
    .section-state--ready {{ border-color: #b9d6c6; background: #eef8f1; color: var(--good); }}
    .section-state--empty {{ border-color: #d7dce0; background: #f4f6f7; color: var(--muted); }}
    .detail-grid {{ display: grid; grid-template-columns: minmax(0, 1.08fr) minmax(380px, .92fr); gap: 12px; align-items: start; }}
    .detail-block {{ min-width: 0; }}
    .detail-block--logic, .detail-block--operation-list, .detail-block--holdings {{ grid-column: 1 / -1; }}
    .agent-detail h3 {{ margin: 0 0 8px; font-size: 12px; color: var(--muted); font-weight: 680; }}
    .operation-focus {{ display: grid; grid-template-columns: auto 1fr auto; gap: 4px 9px; align-items: center; border: 1px solid var(--line); border-radius: 8px; padding: 10px 11px; background: linear-gradient(180deg, #ffffff 0%, #f8fbff 100%); }}
    .operation-focus span {{ grid-column: 1 / -1; color: var(--muted); font-size: 12px; font-weight: 650; }}
    .operation-focus strong {{ display: inline-flex; min-height: 24px; align-items: center; justify-content: center; width: fit-content; border-radius: 5px; padding: 2px 8px; color: #b42318; background: #fff1f3; border: 1px solid #ffd3d8; font-size: 13px; }}
    .operation-focus em {{ min-width: 0; color: var(--text); font-style: normal; font-weight: 700; overflow-wrap: anywhere; }}
    .operation-focus b {{ font-size: 13px; color: #344054; white-space: nowrap; }}
    .operation-focus small {{ grid-column: 2 / -1; color: var(--faint); font-size: 12px; }}
    .kline-card {{ border: 1px solid var(--line); border-radius: 8px; padding: 10px; background: #fff; overflow: hidden; }}
    .chart-head {{ display: flex; justify-content: space-between; gap: 8px; margin-bottom: 6px; color: var(--muted); font-size: 12px; }}
    .chart-head strong {{ color: var(--text); font-size: 13px; }}
    .kline-svg {{ width: 100%; height: auto; display: block; }}
    .chart-grid-line {{ stroke: #edf1f5; stroke-width: 1; }}
    .chart-axis-text {{ fill: #667085; font-size: 10px; }}
    .kline-candle line {{ stroke-width: 1.4; }}
    .kline-candle.is-up line, .kline-candle.is-up rect {{ stroke: #dc2626; fill: #ef4444; }}
    .kline-candle.is-down line, .kline-candle.is-down rect {{ stroke: #059669; fill: #10b981; }}
    .volume-bar.is-up {{ fill: #fca5a5; }}
    .volume-bar.is-down {{ fill: #86efac; }}
    .volume-axis {{ stroke: #e3e8ef; stroke-width: 1; }}
    .level-line {{ stroke-width: 1.2; stroke-dasharray: 4 4; }}
    .level-line--support {{ stroke: #2563eb; }}
    .level-line--resistance {{ stroke: #dc2626; }}
    .level-label {{ font-size: 10px; font-weight: 650; paint-order: stroke; stroke: #fff; stroke-width: 3px; stroke-linejoin: round; }}
    .level-label--support {{ fill: #2563eb; }}
    .level-label--resistance {{ fill: #dc2626; }}
    .operation-marker {{ fill: #111827; stroke: #fff; stroke-width: 2; }}
    .operation-label {{ fill: #111827; font-size: 11px; font-weight: 760; paint-order: stroke; stroke: #fff; stroke-width: 3px; stroke-linejoin: round; }}
    .chart-levels {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 4px; }}
    .chart-levels span {{ border: 1px solid var(--soft-line); border-radius: 6px; padding: 5px 6px; background: #fbfcfe; color: #344054; text-align: center; font-size: 12px; }}
    .chart-empty {{ min-height: 160px; display: grid; place-items: center; border: 1px dashed var(--line); border-radius: 8px; color: var(--muted); background: #fbfcfe; }}
    .logic-translation {{ display: grid; gap: 8px; margin-bottom: 8px; }}
    .logic-note-group {{ border: 1px solid var(--soft-line); border-radius: 8px; padding: 8px 9px; background: #fbfcfe; }}
    .logic-note-group strong {{ display: block; margin-bottom: 5px; font-size: 12px; color: var(--muted); }}
    .decision-notes {{ display: grid; gap: 5px; margin: 0; padding: 0; list-style: none; }}
    .decision-notes li {{ border: 1px solid var(--soft-line); border-radius: 6px; padding: 6px 8px; background: #fff; color: #344054; font-size: 12px; }}
    .detail-copy {{ margin: 0 0 8px; color: var(--muted); font-size: 12px; }}
    .operation-list {{ display: grid; gap: 8px; }}
    .operation-list--empty {{ border: 1px solid var(--soft-line); border-radius: 8px; padding: 10px; color: var(--muted); background: #fbfcfe; }}
    .operation-item {{ border: 1px solid var(--soft-line); border-radius: 8px; background: #fff; overflow: hidden; }}
    .operation-item[open] {{ border-color: #bfd0f7; box-shadow: 0 8px 22px rgba(37,99,235,.06); }}
    .operation-item summary {{ display: grid; grid-template-columns: auto 132px minmax(0, 1fr) auto; gap: 8px; align-items: center; padding: 9px 10px; cursor: pointer; list-style: none; }}
    .operation-item summary::-webkit-details-marker {{ display: none; }}
    .operation-item summary::after {{ content: "›"; justify-self: end; color: var(--faint); transform: rotate(90deg); }}
    .operation-item[open] summary::after {{ transform: rotate(-90deg); }}
    .operation-item summary strong {{ font-size: 12px; color: var(--muted); font-weight: 650; }}
    .operation-item summary em {{ min-width: 0; font-style: normal; color: var(--text); font-weight: 680; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .operation-item-body {{ display: grid; gap: 10px; padding: 0 10px 10px; }}
    .activity-label {{ display: inline-block; min-width: 42px; border-radius: 4px; padding: 2px 6px; color: #fff; text-align: center; font-size: 12px; font-weight: 650; }}
    .activity-label--observation {{ background: #12b76a; }}
    .activity-label--proposal {{ background: #f04438; }}
    .activity-label--scheduler {{ background: #1570ef; }}
    .activity-label--intent {{ background: var(--good); }}
    .activity-label--rejection {{ background: #98a2b3; }}
    .position-summary {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-bottom: 8px; }}
    .position-summary-item {{ border: 1px solid var(--soft-line); border-radius: 8px; padding: 8px 9px; background: #fbfcfe; min-width: 0; }}
    .position-summary-item span {{ display: block; margin-bottom: 3px; color: var(--muted); font-size: 12px; font-weight: 650; }}
    .position-summary-item strong {{ display: block; color: var(--text); font-size: 17px; line-height: 1.2; font-weight: 760; overflow-wrap: anywhere; }}
    table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
    th, td {{ border-bottom: 1px solid var(--line); padding: 8px 7px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }}
    th {{ color: var(--muted); font-size: 12px; font-weight: 650; }}
    .agent-position-table {{ font-size: 12px; border: 1px solid var(--soft-line); border-radius: 8px; overflow: hidden; }}
    .is-positive {{ color: var(--good); }}
    .is-negative {{ color: var(--bad); }}
    .is-neutral {{ color: var(--text); }}
    @media (max-width: 960px) {{ .detail-grid {{ grid-template-columns: 1fr; }} .dashboard-header {{ position: static; align-items: flex-start; flex-direction: column; }} }}
    @media (max-width: 640px) {{ .dashboard-shell {{ padding: 12px; }} .dashboard-header {{ margin: -12px -12px 12px; padding: 10px 12px; }} .position-summary {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} .operation-item summary {{ grid-template-columns: auto 1fr auto; }} .operation-item summary strong {{ display: none; }} }}
  </style>
</head>
<body>
  <main class="dashboard-shell" data-dashboard-version="{DASHBOARD_HTML_INTERFACE_VERSION}" data-snapshot-version="{_escape(snapshot_version)}" data-trade-date="{_escape(trade_date)}">
    <header class="dashboard-header">
      <div class="brand-row">
        <span class="app-logo" aria-hidden="true"></span>
        <h1>Wyckoff Quant Console</h1>
        <div class="dashboard-meta">
          <span class="date-chip">{_escape(trade_date)}</span>
        </div>
      </div>
      <span class="safety-badge">Read-only / no execution</span>
    </header>
    {content}
  </main>
</body>
</html>
"""


def build_main_selection_agent_detail_pages(snapshot: Mapping[str, Any]) -> dict[str, str]:
    """Build path-to-HTML mapping for all public strategy agent detail pages."""

    public_snapshot = _mapping(snapshot)
    pages: dict[str, str] = {}
    for agent in _visible_strategy_agents(public_snapshot):
        agent_id = str(agent.get("agent_id") or "").strip()
        if not agent_id:
            continue
        pages[_agent_detail_page_path(agent_id)] = render_main_selection_agent_detail_html(
            public_snapshot,
            agent_id,
        )
    return pages


def render_main_selection_dashboard_html(snapshot: Mapping[str, Any]) -> str:
    """Render a static operational dashboard from an already-public snapshot."""

    public_snapshot = _mapping(snapshot)
    health = _mapping(public_snapshot.get("health"))
    scheduler = _mapping(public_snapshot.get("scheduler"))
    proposals = _mapping(public_snapshot.get("proposals"))
    readiness = _mapping(public_snapshot.get("readiness"))
    readiness_status_counts = _mapping(readiness.get("status_counts"))
    rehearsal = _mapping(public_snapshot.get("rehearsal"))
    rehearsal_status_counts = _mapping(rehearsal.get("status_counts"))
    rehearsal_candidate_counts = _mapping(rehearsal.get("candidate_counts"))
    positions = _mapping(public_snapshot.get("positions"))
    pnl_totals = _mapping(public_snapshot.get("pnl_totals"))
    counts = _mapping(public_snapshot.get("intent_rejection_counts"))
    trade_date = public_snapshot.get("trade_date") or "latest"
    snapshot_version = public_snapshot.get("interface_version") or "main-selection-dashboard-snapshot/v1"
    pnl_class = _signed_class(pnl_totals.get("total_pnl"))
    activity_state = _section_state(
        count=health.get("activity_count"),
        status=health.get("status"),
        stale=_activity_stale(public_snapshot),
    )
    scheduler_state = _section_state(
        count=scheduler.get("summary_count"),
        status=scheduler.get("status"),
    )
    proposal_state = _section_state(
        count=proposals.get("record_count") or proposals.get("candidate_count"),
        status=proposals.get("status"),
    )
    readiness_state = _section_state(
        count=readiness.get("candidate_count") if readiness else 0,
        status=readiness.get("status"),
    )
    rehearsal_state = _section_state(
        count=rehearsal.get("candidate_count") if rehearsal else 0,
        status=rehearsal.get("status"),
    )
    positions_state = _section_state(
        count=positions.get("count"),
        status=positions.get("status"),
    )
    market = _mapping(readiness.get("market")) or _mapping(rehearsal.get("market"))
    if market:
        if market.get("trade_day") is False:
            market_permission = "休市"
        elif market.get("trading_session") is False:
            market_permission = "非交易时段"
        else:
            market_permission = "允许观察"
    else:
        market_permission = "暂无公开快照"
    liquidity = _mapping(public_snapshot.get("market_liquidity"))
    liquidity_value = liquidity.get("liquidity_score") or liquidity.get("capital_permission_hint") or "暂无公开数据"
    visible_agent_count = len(_visible_strategy_agents(public_snapshot))
    generated_time = _time_part(public_snapshot.get("generated_at"))
    trading_state = f"交易日  进行中 {generated_time}" if generated_time else "交易日  快照"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="dashboard-html-version" content="{DASHBOARD_HTML_INTERFACE_VERSION}">
  <title>Wyckoff Quant 主策控制台 {_escape(trade_date)}</title>
  <style>
    :root {{ color-scheme: light; --bg: #f4f6f9; --panel: #ffffff; --panel-solid: #ffffff; --line: #e3e8ef; --soft-line: #edf1f5; --text: #111827; --muted: #6b7280; --faint: #98a2b3; --accent: #2563eb; --accent-soft: #eff6ff; --warn: #f59e0b; --bad: #dc2626; --good: #059669; --green-soft: #ecfdf3; --red-soft: #fef2f2; --blue-soft: #eff6ff; --shadow: 0 1px 2px rgba(15,23,42,.04), 0 14px 34px rgba(15,23,42,.055); }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; font-size: 14px; line-height: 1.42; }}
    .dashboard-shell {{ max-width: 1640px; margin: 0 auto; padding: 12px 16px 18px; }}
    .dashboard-header {{ display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 52px; margin: -12px -16px 12px; padding: 9px 16px; border-bottom: 1px solid var(--line); background: rgba(255,255,255,.94); backdrop-filter: blur(18px); position: sticky; top: 0; z-index: 10; }}
    .brand-row {{ display: flex; align-items: center; gap: 12px; min-width: 0; }}
    .app-logo {{ width: 32px; height: 32px; border-radius: 8px; background: #0b1220; box-shadow: 0 8px 22px rgba(11,18,32,.18); position: relative; flex: 0 0 auto; }}
    .app-logo::before {{ content: ""; position: absolute; left: 9px; bottom: 9px; width: 15px; height: 15px; border-left: 2px solid #ffffff; border-top: 2px solid #ffffff; transform: rotate(45deg); }}
    .app-logo::after {{ content: ""; position: absolute; right: 8px; top: 8px; width: 7px; height: 7px; border-top: 2px solid #ffffff; border-right: 2px solid #ffffff; }}
    h1 {{ margin: 0; font-size: 20px; font-weight: 760; letter-spacing: 0; white-space: nowrap; }}
    .dashboard-meta {{ color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; align-items: center; min-width: 0; }}
    .date-chip, .trading-chip, .safety-badge {{ display: inline-flex; align-items: center; min-height: 28px; padding: 4px 10px; border-radius: 7px; border: 1px solid var(--line); background: #fff; font-weight: 650; white-space: nowrap; }}
    .date-chip {{ color: #475467; border: 0; padding-left: 0; }}
    .trading-chip {{ border-color: #abefc6; background: var(--green-soft); color: var(--good); }}
    .safety-badge {{ border-color: #fed7aa; background: #fff7ed; color: #b45309; }}
    .toolbar {{ display: flex; gap: 8px; align-items: center; justify-content: flex-end; flex-wrap: nowrap; }}
    .toolbar-control, .toolbar-button {{ min-height: 34px; border: 1px solid var(--line); border-radius: 7px; background: var(--panel-solid); color: var(--text); padding: 6px 10px; box-shadow: 0 1px 2px rgba(16,24,40,.02); }}
    .toolbar-control {{ width: min(280px, 34vw); }}
    .toolbar-button {{ min-width: 34px; font-weight: 650; }}
    .ops-nav {{ display: none; gap: 8px; flex-wrap: wrap; margin: 0 0 14px; }}
    .ops-tab {{ display: inline-flex; align-items: center; gap: 7px; min-height: 32px; padding: 5px 9px; border: 1px solid var(--line); border-radius: 6px; background: var(--panel); color: var(--text); text-decoration: none; font-size: 13px; }}
    .ops-tab:hover {{ border-color: var(--accent); }}
    .top-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 12px; }}
    .panel {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 12px; box-shadow: var(--shadow); }}
    .top-card {{ min-height: 88px; display: grid; grid-template-columns: auto 1fr; gap: 12px; align-items: center; overflow: hidden; }}
    .top-card-icon {{ width: 32px; height: 32px; border-radius: 999px; background: var(--accent-soft); display: grid; place-items: center; font-weight: 760; font-size: 14px; }}
    .top-card-icon--green {{ color: var(--good); }}
    .top-card-icon--blue {{ color: #1570ef; }}
    .top-card-icon--orange {{ color: var(--warn); }}
    .top-card-copy {{ min-width: 0; }}
    .top-card-label {{ color: var(--muted); font-size: 12px; }}
    .top-card-value {{ margin-top: 2px; font-size: 22px; font-weight: 760; line-height: 1.06; overflow-wrap: anywhere; }}
    .top-card-sub {{ margin-top: 6px; color: var(--faint); font-size: 12px; }}
    .mini-spark {{ display: none; }}
    .weekly-discussion {{ margin-bottom: 12px; }}
    .weekly-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-bottom: 10px; }}
    .weekly-stat {{ border: 1px solid var(--soft-line); border-radius: 7px; padding: 8px 9px; background: #fbfcfe; min-width: 0; }}
    .weekly-stat span {{ display: block; color: var(--muted); font-size: 12px; }}
    .weekly-stat strong {{ display: block; margin-top: 2px; font-size: 18px; line-height: 1.2; overflow-wrap: anywhere; }}
    .weekly-body {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, .82fr); gap: 10px; }}
    .weekly-column h3 {{ margin: 0 0 6px; color: var(--muted); font-size: 12px; font-weight: 680; }}
    .weekly-column ul {{ display: grid; gap: 6px; padding: 0; margin: 0; list-style: none; }}
    .weekly-point {{ border: 1px solid var(--soft-line); border-radius: 7px; padding: 7px 9px; background: #fff; color: #344054; font-size: 12px; }}
    .weekly-point--empty {{ color: var(--muted); background: #f8fafb; }}
    .weekly-candidates {{ margin: 8px 0 0; color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }}
    .section-heading {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 10px; }}
    .panel-title {{ margin: 0; font-size: 13px; color: var(--muted); font-weight: 650; }}
    .section-kicker {{ display: block; color: var(--text); font-size: 15px; font-weight: 700; text-transform: none; margin-top: 2px; }}
    .section-state {{ display: inline-flex; align-items: center; min-height: 22px; border-radius: 999px; padding: 2px 8px; border: 1px solid var(--line); color: var(--text); background: #f8fafb; font-size: 12px; font-weight: 650; white-space: nowrap; }}
    .section-state--ready {{ border-color: #b9d6c6; background: #eef8f1; color: var(--good); }}
    .section-state--empty {{ border-color: #d7dce0; background: #f4f6f7; color: var(--muted); }}
    .section-state--stale {{ border-color: #e0c692; background: #fff7e6; color: var(--warn); }}
    .section-state--error {{ border-color: #e1b2ac; background: #fff1ef; color: var(--bad); }}
    .section-hint {{ margin: 0 0 10px; color: var(--muted); font-size: 12px; }}
    .section-hint--stale {{ color: var(--warn); }}
    .section-hint--error {{ color: var(--bad); }}
    .metric-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }}
    .metric {{ min-width: 0; border-left: 3px solid var(--accent); padding-left: 8px; }}
    .metric-label {{ display: block; color: var(--muted); font-size: 12px; }}
    .metric-value {{ display: block; font-size: 20px; line-height: 1.25; overflow-wrap: anywhere; }}
    .is-positive {{ color: var(--good); }}
    .is-negative {{ color: var(--bad); }}
    .is-neutral {{ color: var(--text); }}
    .strategy-layout {{ display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(430px, .8fr); gap: 12px; align-items: start; margin-bottom: 12px; }}
    .strategy-overview {{ min-height: 480px; }}
    .strategy-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 9px; }}
    .strategy-card {{ display: grid; gap: 9px; min-height: 118px; padding: 12px; color: var(--text); text-decoration: none; background: var(--panel-solid); border: 1px solid var(--line); border-radius: 8px; box-shadow: 0 1px 2px rgba(16,24,40,.025); transition: border-color .15s ease, box-shadow .15s ease, transform .15s ease; }}
    .strategy-card:hover, .strategy-card:focus {{ border-color: var(--accent); outline: none; }}
    .strategy-card:hover {{ box-shadow: 0 10px 22px rgba(15,23,42,.07); transform: translateY(-1px); }}
    {_render_strategy_selection_css(public_snapshot)}
    .strategy-card-head, .strategy-card-foot {{ display: flex; justify-content: space-between; gap: 8px; align-items: center; }}
    .strategy-card-head strong {{ font-size: 14px; font-weight: 730; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .strategy-card-line {{ display: grid; grid-template-columns: 42px minmax(0, 1fr); gap: 8px; align-items: start; font-size: 13px; overflow-wrap: anywhere; }}
    .strategy-card-line strong {{ color: var(--muted); font-size: 12px; font-weight: 650; }}
    .strategy-card-line span {{ color: var(--text); min-width: 0; }}
    .strategy-card-foot em {{ color: var(--accent); font-size: 12px; font-style: normal; font-weight: 680; }}
    .strategy-card-status {{ color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }}
    .status-dot {{ width: 9px; height: 9px; border-radius: 999px; background: var(--muted); flex: 0 0 auto; }}
    .status-dot--proposal, .status-dot--intent {{ background: var(--good); }}
    .status-dot--rejection {{ background: var(--bad); }}
    .status-dot--scheduler {{ background: #6a4f9c; }}
    .strategy-details {{ position: sticky; top: 68px; }}
    .strategy-details .agent-detail {{ display: none; }}
    .strategy-details .agent-detail:first-of-type {{ display: block; }}
    .strategy-details:has(.agent-detail:target) .agent-detail {{ display: none; }}
    .strategy-details:has(.agent-detail:target) .agent-detail:target {{ display: block; }}
    .agent-detail {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px; margin-bottom: 10px; box-shadow: var(--shadow); scroll-margin-top: 78px; }}
    .detail-grid {{ display: grid; grid-template-columns: 1fr; gap: 12px; }}
    .detail-block {{ min-width: 0; }}
    .agent-detail h3 {{ margin: 0 0 8px; font-size: 12px; color: var(--muted); font-weight: 680; }}
    .operation-focus {{ display: grid; grid-template-columns: auto 1fr auto; gap: 4px 9px; align-items: center; border: 1px solid var(--line); border-radius: 8px; padding: 10px 11px; background: linear-gradient(180deg, #ffffff 0%, #f8fbff 100%); }}
    .operation-focus span {{ grid-column: 1 / -1; color: var(--muted); font-size: 12px; font-weight: 650; }}
    .operation-focus strong {{ display: inline-flex; min-height: 24px; align-items: center; justify-content: center; width: fit-content; border-radius: 5px; padding: 2px 8px; color: #b42318; background: #fff1f3; border: 1px solid #ffd3d8; font-size: 13px; }}
    .operation-focus em {{ min-width: 0; color: var(--text); font-style: normal; font-weight: 700; overflow-wrap: anywhere; }}
    .operation-focus b {{ font-size: 13px; color: #344054; white-space: nowrap; }}
    .operation-focus small {{ grid-column: 2 / -1; color: var(--faint); font-size: 12px; }}
    .agent-timeline {{ display: grid; gap: 0; list-style: none; padding: 0; margin: 0; border: 1px solid var(--soft-line); border-radius: 8px; overflow: hidden; }}
    .agent-timeline li {{ display: grid; grid-template-columns: auto 1fr; gap: 3px 8px; border-bottom: 1px solid var(--soft-line); padding: 8px 9px; background: #fff; }}
    .agent-timeline li:last-child {{ border-bottom: 0; }}
    .agent-timeline li > span:last-child {{ grid-column: 1 / -1; color: var(--muted); }}
    .operation-list {{ display: grid; gap: 8px; }}
    .operation-list--empty {{ border: 1px solid var(--soft-line); border-radius: 8px; padding: 10px; color: var(--muted); background: #fbfcfe; }}
    .operation-item {{ border: 1px solid var(--soft-line); border-radius: 8px; background: #fff; overflow: hidden; }}
    .operation-item[open] {{ border-color: #bfd0f7; box-shadow: 0 8px 22px rgba(37,99,235,.06); }}
    .operation-item summary {{ display: grid; grid-template-columns: auto 132px minmax(0, 1fr); gap: 8px; align-items: center; padding: 9px 10px; cursor: pointer; list-style: none; }}
    .operation-item summary::-webkit-details-marker {{ display: none; }}
    .operation-item summary::after {{ content: "›"; justify-self: end; color: var(--faint); transform: rotate(90deg); }}
    .operation-item[open] summary::after {{ transform: rotate(-90deg); }}
    .operation-item summary strong {{ font-size: 12px; color: var(--muted); font-weight: 650; }}
    .operation-item summary em {{ min-width: 0; font-style: normal; color: var(--text); font-weight: 680; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .operation-item-body {{ display: grid; gap: 10px; padding: 0 10px 10px; }}
    .operation-item-body .kline-card {{ margin-top: 0; }}
    .logic-translation--compact {{ margin-bottom: 0; }}
    .detail-copy {{ margin: 0 0 8px; color: var(--muted); font-size: 12px; }}
    .logic-translation {{ display: grid; gap: 8px; margin-bottom: 8px; }}
    .logic-note-group strong {{ display: block; margin: 0 0 5px; color: var(--muted); font-size: 12px; font-weight: 680; }}
    .decision-notes {{ display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }}
    .decision-notes li {{ position: relative; border: 1px solid var(--soft-line); border-radius: 7px; padding: 7px 9px 7px 24px; background: #fbfcfe; color: #344054; font-size: 12px; }}
    .decision-notes li::before {{ content: ""; position: absolute; left: 10px; top: 14px; width: 6px; height: 6px; border-radius: 999px; background: var(--accent); }}
    .decision-notes--strategy li {{ border-color: #c7d7fe; background: #f8fbff; color: #1f2937; }}
    .decision-notes--strategy li::before {{ background: #2563eb; }}
    .decision-notes--evidence li::before {{ background: #667085; }}
    .chart-empty {{ min-height: 190px; border: 1px solid var(--soft-line); border-radius: 8px; padding: 18px; color: var(--muted); background:
      linear-gradient(to right, rgba(102,112,133,.08) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(102,112,133,.08) 1px, transparent 1px),
      linear-gradient(180deg, #ffffff 0%, #fbfdff 100%);
      background-size: 72px 42px, 72px 42px, auto;
      display: grid; place-items: center; text-align: center;
    }}
    .chart-empty span {{ display: inline-flex; min-height: 28px; align-items: center; border: 1px solid var(--line); border-radius: 999px; padding: 4px 10px; background: rgba(255,255,255,.86); color: var(--faint); }}
    .kline-card {{ border: 1px solid var(--soft-line); border-radius: 8px; padding: 10px 10px 8px; background: #fff; overflow: hidden; }}
    .chart-head {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 0 2px 4px; }}
    .chart-head strong {{ font-size: 13px; }}
    .chart-head span {{ color: var(--muted); font-size: 12px; }}
    .kline-svg {{ display: block; width: 100%; height: auto; min-height: 210px; }}
    .chart-grid-line {{ stroke: #edf1f5; stroke-width: 1; }}
    .chart-axis-text {{ fill: #98a2b3; font-size: 10px; }}
    .kline-candle line {{ stroke-width: 1.3; }}
    .kline-candle rect {{ stroke-width: 1; }}
    .kline-candle.is-up line, .kline-candle.is-up rect {{ stroke: #ef4444; fill: #ef4444; }}
    .kline-candle.is-down line, .kline-candle.is-down rect {{ stroke: #10b981; fill: #10b981; }}
    .volume-bar {{ opacity: .55; }}
    .volume-bar.is-up {{ fill: #ef4444; }}
    .volume-bar.is-down {{ fill: #10b981; }}
    .volume-axis {{ stroke: #e3e8ef; stroke-width: 1; }}
    .level-line {{ stroke-width: 1.2; stroke-dasharray: 4 4; }}
    .level-line--support {{ stroke: #2563eb; }}
    .level-line--resistance {{ stroke: #dc2626; }}
    .level-label {{ font-size: 10px; font-weight: 650; paint-order: stroke; stroke: #fff; stroke-width: 3px; stroke-linejoin: round; }}
    .level-label--support {{ fill: #2563eb; }}
    .level-label--resistance {{ fill: #dc2626; }}
    .operation-marker {{ fill: #111827; stroke: #fff; stroke-width: 2; }}
    .operation-label {{ fill: #111827; font-size: 11px; font-weight: 760; paint-order: stroke; stroke: #fff; stroke-width: 3px; stroke-linejoin: round; }}
    .chart-levels {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; margin-top: 4px; }}
    .chart-levels span {{ border: 1px solid var(--soft-line); border-radius: 6px; padding: 5px 6px; background: #fbfcfe; color: #344054; text-align: center; font-size: 12px; }}
    .holding-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }}
    .holding-preview {{ min-width: 0; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 8px; border: 1px solid var(--soft-line); border-radius: 8px; padding: 8px 9px; background: #fbfcfe; }}
    .holding-preview strong {{ font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .holding-preview span {{ color: var(--muted); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .holding-preview em {{ color: var(--faint); font-size: 12px; font-style: normal; }}
    .holding-preview b {{ font-size: 12px; }}
    .holding-preview--empty, .holding-preview--more {{ display: flex; align-items: center; color: var(--muted); }}
    .agent-position-table {{ font-size: 12px; border: 1px solid var(--soft-line); border-radius: 8px; overflow: hidden; }}
    .agent-position-table th, .agent-position-table td {{ padding: 7px 8px; }}
    .content-grid {{ display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(360px, .85fr); gap: 12px; align-items: start; }}
    .stack {{ display: grid; gap: 12px; }}
    table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
    th, td {{ border-bottom: 1px solid var(--line); padding: 8px 7px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }}
    th {{ color: var(--muted); font-size: 12px; font-weight: 650; }}
    td span {{ display: block; color: var(--muted); font-size: 12px; margin-top: 2px; }}
    .candidate-cell {{ display: flex; flex-wrap: wrap; gap: 5px; }}
    .candidate-chip {{ display: inline-flex; width: fit-content; max-width: 100%; border: 1px solid var(--soft-line); border-radius: 6px; padding: 2px 7px; margin: 0 4px 4px 0; color: var(--text); background: #f8fafc; font-size: 12px; }}
    .muted-inline {{ color: var(--muted); font-size: 12px; }}
    .activity-label {{ display: inline-block; min-width: 42px; border-radius: 4px; padding: 2px 6px; color: #fff; text-align: center; font-size: 12px; font-weight: 650; }}
    .activity-label--observation {{ background: #12b76a; }}
    .activity-label--proposal {{ background: #f04438; }}
    .activity-label--scheduler {{ background: #1570ef; }}
    .activity-label--intent {{ background: var(--good); }}
    .activity-label--rejection {{ background: #98a2b3; }}
    .activity-row--proposal td {{ background: #f2f8f6; }}
    .activity-row--scheduler td {{ background: #f6f3fb; }}
    .activity-row--intent td {{ background: #f1f8f4; }}
    .activity-row--rejection td {{ background: #fff3f1; }}
    .readiness-row td {{ background: #f7f6f1; }}
    .rehearsal-row td {{ background: #f3f7f7; }}
    .activity-row--empty td, .position-row--empty td, .agent-row--empty td, .readiness-row--empty td, .rehearsal-row--empty td, .proposal-row--empty td, .scheduler-row--empty td {{ color: var(--muted); background: #f8fafb; }}
    [data-state="error"].panel {{ border-color: #dfa9a2; }}
    [data-state="stale"].panel {{ border-color: #dfc27c; }}
    @media (max-width: 1320px) {{ .strategy-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} .top-card {{ grid-template-columns: auto 1fr; }} .mini-spark {{ display: none; }} }}
    @media (max-width: 1080px) {{ .top-grid, .content-grid, .strategy-layout, .weekly-body {{ grid-template-columns: 1fr; }} .dashboard-header {{ align-items: flex-start; flex-direction: column; position: static; }} .dashboard-meta {{ justify-content: flex-start; }} .toolbar {{ justify-content: flex-start; flex-wrap: wrap; }} .toolbar-control {{ width: min(100%, 320px); }} .strategy-details {{ position: static; }} }}
    @media (max-width: 720px) {{ .strategy-grid {{ grid-template-columns: 1fr; }} .top-grid {{ grid-template-columns: 1fr 1fr; }} .brand-row {{ flex-wrap: wrap; }} h1 {{ font-size: 20px; }} }}
    @media (max-width: 640px) {{ .dashboard-shell {{ padding: 12px; }} .dashboard-header {{ margin: -12px -12px 12px; padding: 10px 12px; }} .metric-grid {{ grid-template-columns: 1fr 1fr; }} .top-grid {{ grid-template-columns: 1fr; }} table {{ font-size: 13px; }} .operation-item summary {{ grid-template-columns: auto 1fr; }} .operation-item summary strong {{ display: none; }} .scheduler-proposals th:first-child, .scheduler-proposals td:first-child, .proposal-section th:first-child, .proposal-section td:first-child {{ display: none; }} }}
  </style>
</head>
<body>
  <main class="dashboard-shell" data-dashboard-version="{DASHBOARD_HTML_INTERFACE_VERSION}" data-snapshot-version="{_escape(snapshot_version)}" data-trade-date="{_escape(trade_date)}">
    <header class="dashboard-header">
      <div class="brand-row">
        <span class="app-logo" aria-hidden="true"></span>
        <h1>Wyckoff Quant Console</h1>
        <div class="dashboard-meta">
          <span class="date-chip">{_escape(trade_date)}</span>
          <span class="trading-chip">{_escape(trading_state)}</span>
        </div>
      </div>
      <div class="toolbar" aria-label="控制台工具">
        <span class="safety-badge">Read-only / no execution</span>
        <input class="toolbar-control" type="search" aria-label="搜索主策或标的" placeholder="搜索代码 / 名称 / 主策">
        <button class="toolbar-button" type="button" aria-label="设置">设置</button>
        <button class="toolbar-button" type="button" aria-label="视图">视图</button>
      </div>
    </header>

    <section class="top-grid" aria-label="概览指标">
      <section class="panel top-card activity-health" data-section="health" data-state="{activity_state}">
        <span class="top-card-icon top-card-icon--green">✓</span>
        <div class="top-card-copy">
          <div class="top-card-label">市场许可</div>
          <div class="top-card-value">{_escape(market_permission)}</div>
          <div class="top-card-sub">公开活动 {_escape(_number(health.get("activity_count")))} · 持仓 {_escape(_number(health.get("position_count")))}</div>
        </div>
        <div class="mini-spark mini-spark--green" aria-hidden="true"></div>
      </section>
      <section class="panel top-card scheduler-proposals" data-section="scheduler-summary" data-state="{scheduler_state}">
        <span class="top-card-icon top-card-icon--blue">L</span>
        <div class="top-card-copy">
          <div class="top-card-label">流动性评分</div>
          <div class="top-card-value">{_escape(liquidity_value)}</div>
          <div class="top-card-sub">调度 {_escape(_number(scheduler.get("summary_count")))} · 可执行候选 {_escape(_number(proposals.get("actionable_candidate_count")))}</div>
        </div>
        <div class="mini-spark mini-spark--blue" aria-hidden="true"></div>
      </section>
      <section class="panel top-card readiness-summary" data-section="readiness-summary" data-state="{readiness_state}">
        <span class="top-card-icon top-card-icon--orange">P</span>
        <div class="top-card-copy">
          <div class="top-card-label">活跃提案</div>
          <div class="top-card-value">{_escape(_number(proposals.get("record_count")))}</div>
          <div class="top-card-sub">可执行 {_escape(_number(readiness_status_counts.get("executable")))} · 阻塞 {_escape(_number(readiness_status_counts.get("blocked")))}</div>
        </div>
        <div class="mini-spark mini-spark--orange" aria-hidden="true"></div>
      </section>
      <section class="panel top-card positions-summary" data-section="positions-summary" data-state="{positions_state}">
        <span class="top-card-icon top-card-icon--green">¥</span>
        <div class="top-card-copy">
          <div class="top-card-label">总收益（浮动）</div>
          <div class="top-card-value {pnl_class}">{_escape(_format_money(pnl_totals.get("total_pnl")))}</div>
          <div class="top-card-sub">收益率 {_escape(_number(pnl_totals.get("total_return_pct")))}% · 持仓 {_escape(_number(positions.get("count")))}</div>
        </div>
        <div class="mini-spark mini-spark--green" aria-hidden="true"></div>
      </section>
    </section>

    {_render_weekly_discussion(public_snapshot)}

    <section class="strategy-layout" aria-label="主策运营区">
      <section class="panel strategy-overview" data-section="agent-cards" data-state="{_section_state(count=visible_agent_count)}">
        <div class="section-heading">
          <h2 class="panel-title">主策卡片<span class="section-kicker">策略主策（{_escape(_number(visible_agent_count))}）</span></h2>
          {_state_badge(_section_state(count=visible_agent_count))}
        </div>
        <div class="strategy-grid">
          {_render_strategy_cards(public_snapshot)}
        </div>
      </section>
      <aside class="strategy-details" data-section="agent-details">
        {_render_strategy_details(public_snapshot)}
      </aside>
    </section>

  </main>
</body>
</html>
"""


__all__ = [
    "DASHBOARD_HTML_INTERFACE_VERSION",
    "DEFAULT_DASHBOARD_ACTIVITY_ROWS",
    "DEFAULT_DASHBOARD_SECTION_ROWS",
    "build_main_selection_agent_detail_pages",
    "render_main_selection_dashboard_html",
    "render_main_selection_agent_detail_html",
]
