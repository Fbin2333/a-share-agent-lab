"""Public dashboard snapshot read model for main-selection operations."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_events import (
    EVENT_STREAM,
    INTENT_STREAM,
    REJECTION_STREAM,
)
from wyckoff_quant.agents.main_selection_read_model import (
    CONTINUOUS_EXECUTION_PROPOSAL_EVENT,
    CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT,
    MainSelectionStrategyActivityReadModel,
)
from wyckoff_quant.agents.main_selection_readiness import READINESS_STATUSES
from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH


DASHBOARD_SNAPSHOT_INTERFACE_VERSION = "main-selection-dashboard-snapshot/v1"
DEFAULT_DASHBOARD_ACTIVITY_LIMIT = 100
DEFAULT_DASHBOARD_POSITION_SCOPE = "main"
DEFAULT_DASHBOARD_READINESS_REASON_LIMIT = 8
DEFAULT_DASHBOARD_REHEARSAL_REASON_LIMIT = 8
DEFAULT_DASHBOARD_CHART_BAR_LIMIT = 32
DEFAULT_DASHBOARD_DISCUSSION_ITEM_LIMIT = 3
STRATEGY_LOGIC_PHASES = (
    "intraday_check",
    "close_review",
    "review",
    "close_review_prep",
    "selection",
    "reflection",
)

ACTIVITY_TIMELINE_FIELDS = (
    "generated_at",
    "stream",
    "type",
    "activity_kind",
    "observation_type",
    "trade_date",
    "agent_id",
    "agent_name",
    "phase",
    "status",
    "symbol",
    "side",
    "entry_plan",
    "reason_code",
    "reason",
    "summary",
    "candidate_count",
    "actionable_candidate_count",
)
PROPOSAL_CANDIDATE_SUMMARY_FIELDS = (
    "rank",
    "symbol",
    "code",
    "name",
    "score",
    "confidence",
    "entry_plan",
    "suggested_position_pct",
    "risk_level",
    "public_summary",
    "experimental",
    "review_required",
)
SCHEDULER_SKIP_SUMMARY_FIELDS = (
    "stage",
    "reason_code",
    "event_index",
    "payload_index",
    "result_index",
    "index",
    "agent_id",
)
PNL_TOTAL_FIELDS = (
    "scope",
    "scope_label",
    "generated_at",
    "requested_strategy_count",
    "configured_strategy_count",
    "missing_strategy_count",
    "positions_count",
    "initial_cash",
    "cash",
    "market_value",
    "equity",
    "realized_pnl",
    "unrealized_pnl",
    "total_pnl",
    "total_return_pct",
)
STRATEGY_TOTAL_FIELDS = (
    "positions_count",
    "initial_cash",
    "cash",
    "market_value",
    "equity",
    "realized_pnl",
    "unrealized_pnl",
    "total_pnl",
    "total_return_pct",
)
POSITION_ROW_FIELDS = (
    "symbol",
    "name",
    "quantity",
    "sellable_quantity",
    "avg_cost",
    "latest_price",
    "market_value",
    "unrealized_pnl",
    "unrealized_return_pct",
)
LAST_OPERATION_FIELDS = (
    "filled_at",
    "side",
    "symbol",
    "name",
    "quantity",
)
KLINE_BAR_FIELDS = (
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
)
READINESS_REASON_FIELDS = (
    "agent_id",
    "agent_name",
    "symbol",
    "entry_plan",
    "status",
    "reason_code",
    "reason",
    "request_source",
    "source_status",
    "candidate_index",
    "estimated_budget",
    "minimum_budget",
)
REHEARSAL_REASON_FIELDS = (
    "agent_id",
    "agent_name",
    "symbol",
    "entry_plan",
    "status",
    "reason_code",
    "reason",
    "request_source",
    "source_status",
    "candidate_index",
)

PositionsContextBuilder = Callable[..., dict[str, Any]]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_private_or_path_like(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    lowered = text.lower()
    private_markers = (
        "selection_agents/agents",
        "selection_agents\\agents",
        "/agents/",
        "\\agents\\",
        "private",
        "raw_",
        "raw-",
        "snapshot",
        "phase_payload",
        "metadata",
        "runtime_root",
        "state_path",
        "event_id",
        "source_event_id",
        "bridge_actions",
        "command_record",
        ".json",
        ".jsonl",
    )
    path_markers = ("/", "\\", "~", "://")
    return any(marker in lowered for marker in private_markers) or any(
        marker in text for marker in path_markers
    )


def _public_label(value: Any, *, default: str = "") -> str:
    text = str(value or "").strip()
    fallback = str(default or "").strip()
    if not text or _is_private_or_path_like(text):
        return fallback
    safe = "".join(
        char
        for char in text
        if char.isalnum() or char in {"_", "-", "."}
    ).strip("._-")
    if not safe:
        return fallback
    return safe[:80]


def _public_text(value: Any, *, limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text or _is_private_or_path_like(text):
        return ""
    lowered = text.lower()
    private_markers = (
        "private_thesis",
        "private_notes",
        "raw_snapshot",
        "raw_live_snapshot",
        "raw_market_snapshot",
        "phase_payload",
        "metadata",
        "bridge_actions",
    )
    if any(marker in lowered for marker in private_markers):
        return ""
    return text[:limit]


def _public_number(value: Any) -> Any:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 6)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number.is_integer():
        return int(number)
    return round(number, 6)


def _public_scalar(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return _public_number(value)
    return _public_text(value)


def _public_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    public_values = {
        _public_label(item)
        for item in value
        if _public_label(item)
    }
    return sorted(public_values)


def _public_text_list(value: Any, *, limit: int = DEFAULT_DASHBOARD_DISCUSSION_ITEM_LIMIT) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = _public_text(item, limit=320)
        if text:
            items.append(text)
        if len(items) >= max(1, int(limit or DEFAULT_DASHBOARD_DISCUSSION_ITEM_LIMIT)):
            break
    return items


def _project_runtime_root(runtime_root: str | Path | None) -> Path | None:
    if runtime_root is None:
        return None
    root = Path(runtime_root)
    if root.name == "selection_agents":
        return root.parent
    return root


def _compact_mapping(
    value: Mapping[str, Any],
    fields: tuple[str, ...],
) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for field in fields:
        if field not in value:
            continue
        field_value = value.get(field)
        if field_value in (None, ""):
            continue
        if isinstance(field_value, (int, float, bool)):
            compact[field] = _public_number(field_value)
            continue
        text = _public_text(field_value)
        if text:
            compact[field] = text
    return compact


def _compact_candidate_summaries(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    candidates: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        candidate = {
            field: _public_scalar(item.get(field))
            for field in PROPOSAL_CANDIDATE_SUMMARY_FIELDS
            if item.get(field) not in (None, "")
        }
        candidate = {
            field: field_value
            for field, field_value in candidate.items()
            if field_value not in (None, "")
        }
        if candidate:
            candidates.append(candidate)
    return candidates


def _compact_skip_summary(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    skips: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        skip = _compact_mapping(item, SCHEDULER_SKIP_SUMMARY_FIELDS)
        if skip:
            skips.append(skip)
    return skips


def _compact_count_mapping(
    value: Any,
    *,
    allowed_keys: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    if allowed_keys is not None:
        compact = {key: 0 for key in allowed_keys}
    if not isinstance(value, Mapping):
        return compact
    for raw_key, raw_value in value.items():
        key = _public_label(raw_key)
        if not key:
            continue
        if allowed_keys is not None and key not in allowed_keys:
            continue
        count = _public_number(raw_value)
        if count is None or isinstance(count, bool) or not isinstance(count, (int, float)):
            continue
        compact[key] = count
    return compact


def _compact_last_operation(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    operation: dict[str, Any] = {}
    for field in LAST_OPERATION_FIELDS:
        if field not in value:
            continue
        raw_value = value.get(field)
        if raw_value in (None, ""):
            continue
        if field == "quantity":
            number = _public_number(raw_value)
            if number is not None and not isinstance(number, bool):
                operation[field] = number
            continue
        if field in {"side", "symbol"}:
            label = _public_label(raw_value)
            if label:
                operation[field] = label
            continue
        text = _public_text(raw_value)
        if text:
            operation[field] = text
    return operation


def _public_float(value: Any) -> float | None:
    number = _public_number(value)
    if number is None or isinstance(number, bool):
        return None
    if not isinstance(number, (int, float)):
        return None
    return float(number)


def _kline_cache_code(symbol: Any) -> str:
    label = _public_label(symbol)
    if not label:
        return ""
    code = label.split(".", 1)[0]
    if not code or not all(char.isalnum() for char in code):
        return ""
    return code[:16]


def _compact_kline_bar(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    bar: dict[str, Any] = {}
    date = _public_text(value.get("date"), limit=16)
    if date:
        bar["date"] = date
    for field in KLINE_BAR_FIELDS:
        if field == "date":
            continue
        number = _public_number(value.get(field))
        if number is not None and not isinstance(number, bool):
            bar[field] = number
    if not {"date", "open", "high", "low", "close"}.issubset(bar):
        return {}
    return bar


def _load_public_kline_bars(
    runtime_root: str | Path | None,
    symbol: Any,
    *,
    limit: int = DEFAULT_DASHBOARD_CHART_BAR_LIMIT,
) -> list[dict[str, Any]]:
    code = _kline_cache_code(symbol)
    if not code or runtime_root is None:
        return []
    root = Path(runtime_root)
    cache_candidates = [
        root / "market_cache" / "tdx" / "kline" / f"{code}.json",
    ]
    if root.name == "selection_agents":
        cache_candidates.append(
            root.parent / "market_cache" / "tdx" / "kline" / f"{code}.json"
        )
    cache_file = next((path for path in cache_candidates if path.exists()), cache_candidates[0])
    try:
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    if not isinstance(payload, Mapping):
        return []
    raw_bars = payload.get("bars")
    if not isinstance(raw_bars, list):
        return []
    compact_bars = [
        _compact_kline_bar(item)
        for item in raw_bars[-max(1, int(limit or DEFAULT_DASHBOARD_CHART_BAR_LIMIT)) :]
    ]
    return [item for item in compact_bars if item]


def _operation_action_label(side: Any) -> str:
    text = str(side or "").strip().lower()
    if text in {"buy", "buy_now", "buy_at_open", "buy_before_close", "scale_in"}:
        return "买入"
    if text in {"sell", "sell_now", "exit", "take_profit", "stop_loss"}:
        return "卖出"
    if text == "reduce":
        return "减仓"
    if text in {"cancel", "cancel_order"}:
        return "撤单"
    if text:
        return _public_text(text, limit=16) or "操作"
    return "操作"


def _operation_summary_text(operation: Mapping[str, Any]) -> str:
    action = _operation_action_label(operation.get("side"))
    symbol = _public_label(operation.get("symbol"))
    name = _public_text(operation.get("name"), limit=32)
    quantity = _public_number(operation.get("quantity"))
    parts = [action]
    if symbol:
        parts.append(symbol)
    if name:
        parts.append(name)
    if quantity is not None and not isinstance(quantity, bool):
        if isinstance(quantity, float) and not quantity.is_integer():
            parts.append(f"{quantity:.2f}".rstrip("0").rstrip(".") + "股")
        else:
            parts.append(f"{int(quantity)}股")
    return " ".join(parts).strip()


def _symbol_matches(left: Any, right: Any) -> bool:
    left_label = _public_label(left)
    right_label = _public_label(right)
    if not left_label or not right_label:
        return False
    return left_label == right_label or _kline_cache_code(left_label) == _kline_cache_code(right_label)


def _append_public_note(notes: list[str], value: Any, *, prefix: str = "") -> None:
    text = _public_text(value, limit=180)
    if not text:
        return
    note = f"{prefix}{text}" if prefix else text
    if note not in notes:
        notes.append(note)


def _humanize_strategy_text(value: Any, *, limit: int = 180) -> str:
    text = _public_text(value, limit=limit)
    if not text:
        return ""
    replacements = (
        ("第四层盘中确认取消进攻，自治减半风险敞口", "盘中走势转弱，主策选择先降低风险"),
        ("第四层盘中确认取消进攻", "盘中走势转弱，不再追涨"),
        ("第四层降级且持仓转弱", "盘中走势降级，持仓表现转弱"),
        ("盘中确认取消进攻", "盘中走势转弱，不再追涨"),
        ("accumulation轨 | 通道 潜伏通道 | 扳机 无 | 本地分 0.0", "处在吸筹观察阶段，但还没有明确触发信号"),
        ("accumulation轨", "吸筹观察阶段"),
        ("扳机 无", "还没有明确触发信号"),
        ("本地分", "本地评分"),
        ("证据分", "综合证据评分"),
        ("涨跌", "当日涨跌"),
        ("出货 ", "出货风险 "),
        ("压比", "买卖压力比"),
        ("可追价区间", "可接受买入区间"),
        ("允许收盘前执行", "可以考虑尾盘买入"),
        ("允许执行", "可以执行"),
        ("自治减半风险敞口", "先把风险仓位降下来"),
        ("减半风险敞口", "把风险仓位减半"),
        ("降低风险敞口", "降低仓位风险"),
        ("取消进攻", "不再追涨"),
        ("cancel_attack", "不再追涨"),
        ("confirm_attack", "可以继续进攻"),
        ("downgrade_to_light", "只保留轻仓"),
        ("observe_only", "继续观察"),
        ("buy_before_close", "尾盘买入"),
        ("buy_at_open", "次日开盘买入"),
        ("buy_now", "现在买入"),
        ("watchlist", "继续观察"),
        ("scale_in", "允许加仓"),
        ("no_trade", "暂不交易"),
        ("exit", "退出"),
        ("safe", "未见明显出货"),
        ("medium", "中等"),
        ("low", "偏低"),
        ("high", "偏高"),
    )
    for source, target in replacements:
        text = text.replace(source, target)
    for layer in ("一", "二", "三", "四", "五", "六", "七", "1", "2", "3", "4", "5", "6", "7"):
        text = text.replace(f"第{layer}层", "")
    text = text.replace("前六层", "前面的判断")
    text = text.replace("盘中确认", "盘中观察")
    text = text.replace("风险敞口", "仓位风险")
    text = text.replace(" | ", "；")
    for stale in ("  ", "，，", "；；", "。。", "，；", "；，"):
        while stale in text:
            text = text.replace(stale, stale[0])
    return text.strip(" ，；。")[:limit]


def _append_human_note(notes: list[str], value: Any, *, prefix: str = "") -> None:
    text = _humanize_strategy_text(value)
    if not text:
        return
    note = f"{prefix}{text}" if prefix else text
    if note not in notes:
        notes.append(note)


def _human_action_label(value: Any) -> str:
    label = _public_label(value)
    mapping = {
        "buy_now": "现在买入",
        "buy_before_close": "尾盘买入",
        "buy_at_open": "次日开盘买入",
        "scale_in": "加仓",
        "watchlist": "继续观察",
        "observe": "继续观察",
        "cancel": "撤出或不再进攻",
        "sell": "卖出",
        "sell_now": "卖出",
        "reduce": "减仓",
        "no_trade": "暂不交易",
    }
    return mapping.get(label, _humanize_strategy_text(label, limit=40) or label)


def _human_risk_label(value: Any) -> str:
    label = _public_label(value)
    mapping = {
        "low": "偏低",
        "medium": "中等",
        "high": "偏高",
        "critical": "很高",
    }
    return mapping.get(label, _humanize_strategy_text(label, limit=40) or label)


def _translated_private_logic_tags(value: Any) -> str:
    text = _public_text(value, limit=240)
    if not text:
        return ""
    lowered = text.lower()
    tags: list[str] = []

    def add(label: str) -> None:
        if label not in tags:
            tags.append(label)

    keyword_map = (
        ("量能到位", "量能到位"),
        ("放量", "放量确认"),
        ("缩量", "缩量观察"),
        ("触及支撑", "触及支撑"),
        ("回踩支撑", "回踩支撑"),
        ("支撑", "支撑附近"),
        ("压力", "压力位观察"),
        ("突破", "突破确认"),
        ("承接", "承接改善"),
        ("主线", "主线相关"),
        ("情绪", "情绪确认"),
        ("盘口", "盘口证据"),
        ("试探买入", "试探买入"),
        ("允许买入", "允许买入"),
        ("取消进攻", "不再追涨"),
        ("cancel_attack", "不再追涨"),
        ("减半风险敞口", "降低仓位风险"),
        ("降低风险敞口", "降低仓位风险"),
        ("止损", "防守止损"),
        ("止盈", "兑现利润"),
    )
    for needle, label in keyword_map:
        if needle == "支撑" and any("支撑" in tag for tag in tags):
            continue
        if needle.lower() in lowered:
            add(label)
    if "买入" in text and "试探买入" not in tags and ("允许" in text or "试探" in text):
        add("试探买入")
    if "卖出" in text and "止盈风控" not in tags and "止损风控" not in tags:
        add("卖出风控")
    if not tags:
        return ""
    return "、".join(tags[:6])


def _strategy_logic_from_activity(
    activity_payload: Mapping[str, Any],
    *,
    agent_id: str,
    operation: Mapping[str, Any],
) -> dict[str, Any]:
    symbol = operation.get("symbol")
    if not agent_id or not symbol:
        return {}
    notes: list[str] = []
    source_records = 0
    records = [
        item
        for item in (activity_payload.get("activity") or [])
        if isinstance(item, Mapping)
        and str(item.get("agent_id") or "") == agent_id
    ]
    for item in reversed(records):
        if len(notes) >= 3:
            break
        matched = _symbol_matches(item.get("symbol"), symbol)
        for candidate in item.get("proposal_candidate_summary") or []:
            if not isinstance(candidate, Mapping) or not _symbol_matches(candidate.get("symbol") or candidate.get("code"), symbol):
                continue
            source_records += 1
            _append_human_note(
                notes,
                candidate.get("public_summary"),
                prefix="主策判断：",
            )
            if candidate.get("entry_plan"):
                _append_human_note(
                    notes,
                    f"计划{_human_action_label(candidate.get('entry_plan'))}",
                    prefix="执行想法：",
                )
            matched = True
        if not matched:
            continue
        source_records += 1
        _append_human_note(notes, item.get("summary"), prefix="主策记录：")
        _append_human_note(notes, item.get("reason"), prefix="原因：")
        if item.get("reason_code"):
            _append_human_note(notes, item.get("reason_code"), prefix="风控状态：")
    if not notes:
        return {
            "state": "not_available",
            "notes": [],
        }
    return {
        "state": "matched_public_reason",
        "source": "latest_strategy_activity",
        "matched_symbol": _public_label(symbol),
        "source_record_count": source_records,
        "notes": notes[:3],
    }


def _operation_trade_date(operation: Mapping[str, Any]) -> str:
    text = _public_text(operation.get("filled_at"), limit=32)
    if "T" in text:
        return text.split("T", 1)[0]
    if " " in text:
        return text.split(" ", 1)[0]
    return text[:10] if len(text) >= 10 else ""


def _runtime_logic_files(
    runtime_root: str | Path | None,
    *,
    agent_id: str,
    trade_date: str,
) -> list[tuple[str, Path]]:
    if runtime_root is None:
        return []
    public_agent_id = _public_label(agent_id)
    if not public_agent_id:
        return []
    agent_root = Path(runtime_root) / "agents" / public_agent_id
    candidates: list[tuple[str, Path]] = []
    if trade_date:
        for phase in STRATEGY_LOGIC_PHASES:
            candidates.append((phase, agent_root / trade_date / f"{phase}.json"))
    for phase in STRATEGY_LOGIC_PHASES:
        candidates.append((phase, agent_root / f"latest_{phase}.json"))
    seen: set[Path] = set()
    files: list[tuple[str, Path]] = []
    for phase, path in candidates:
        if path in seen:
            continue
        seen.add(path)
        files.append((phase, path))
    return files


def _candidate_logic_notes(candidate: Mapping[str, Any]) -> list[str]:
    notes: list[str] = []
    _append_human_note(notes, candidate.get("public_summary"), prefix="主策判断：")
    _append_human_note(notes, candidate.get("reason"), prefix="原因：")
    translated_thesis = _translated_private_logic_tags(candidate.get("private_thesis"))
    if translated_thesis:
        _append_human_note(notes, translated_thesis, prefix="理由拆解：")
    metadata = candidate.get("metadata")
    if isinstance(metadata, Mapping):
        _append_human_note(notes, metadata.get("risk_trigger"), prefix="风险提醒：")
        intraday = metadata.get("intraday_confirmation")
        if isinstance(intraday, Mapping):
            _append_human_note(
                notes,
                intraday.get("decision"),
                prefix="盘中判断：",
            )
            risk_flags = intraday.get("risk_flags")
            if isinstance(risk_flags, list):
                flags = [
                    _humanize_strategy_text(item, limit=40)
                    for item in risk_flags[:4]
                    if _humanize_strategy_text(item, limit=40)
                ]
                if flags:
                    _append_human_note(notes, "、".join(flags), prefix="需要留意：")
        context = metadata.get("context_summary")
        if isinstance(context, Mapping):
            bullish = _public_number(context.get("bullish_count"))
            risk = _public_number(context.get("risk_count"))
            if bullish is not None or risk is not None:
                _append_human_note(
                    notes,
                    f"偏多线索 {bullish if bullish is not None else 0} 个，风险线索 {risk if risk is not None else 0} 个",
                    prefix="背景：",
                )
    entry_plan = _public_label(candidate.get("entry_plan"))
    risk_level = _public_label(candidate.get("risk_level"))
    score = _public_number(candidate.get("score"))
    compact_parts = []
    if entry_plan:
        compact_parts.append(f"计划{_human_action_label(entry_plan)}")
    if risk_level:
        compact_parts.append(f"风险{_human_risk_label(risk_level)}")
    if score is not None and not isinstance(score, bool):
        compact_parts.append(f"把握度 {score}")
    if compact_parts:
        _append_human_note(notes, "，".join(compact_parts), prefix="执行想法：")
    return notes


def _strategy_logic_from_runtime(
    runtime_root: str | Path | None,
    *,
    agent_id: str,
    operation: Mapping[str, Any],
) -> dict[str, Any]:
    trade_date = _operation_trade_date(operation)
    notes: list[str] = []
    source_refs: list[dict[str, Any]] = []
    for phase, path in _runtime_logic_files(
        runtime_root,
        agent_id=agent_id,
        trade_date=trade_date,
    ):
        if len(notes) >= 4:
            break
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, Mapping):
            continue
        for candidate in payload.get("candidates") or []:
            if not isinstance(candidate, Mapping):
                continue
            if not _symbol_matches(candidate.get("symbol") or candidate.get("code"), operation.get("symbol")):
                continue
            source_refs.append(
                {
                    "phase": _public_label(phase),
                    "trade_date": _public_text(payload.get("trade_date") or trade_date, limit=16),
                }
            )
            for note in _candidate_logic_notes(candidate):
                if note not in notes:
                    notes.append(note)
                if len(notes) >= 4:
                    break
            break
    if not notes:
        return {}
    return {
        "state": "matched_strategy_runtime",
        "source": "strategy_logic_translator_readonly",
        "matched_symbol": _public_label(operation.get("symbol")),
        "source_refs": source_refs[:3],
        "notes": notes[:4],
    }


def _merge_strategy_logic(*items: Mapping[str, Any]) -> dict[str, Any]:
    notes: list[str] = []
    source_refs: list[dict[str, Any]] = []
    sources: list[str] = []
    state = "not_available"
    matched_symbol = ""
    for item in items:
        if not item:
            continue
        if state == "not_available" and item.get("state") and item.get("state") != "not_available":
            state = str(item.get("state"))
        source = _public_label(item.get("source"))
        if source and source not in sources:
            sources.append(source)
        matched_symbol = matched_symbol or _public_label(item.get("matched_symbol"))
        for ref in item.get("source_refs") or []:
            if isinstance(ref, Mapping):
                compact_ref = _compact_mapping(ref, ("phase", "trade_date"))
                if compact_ref and compact_ref not in source_refs:
                    source_refs.append(compact_ref)
        for note in item.get("notes") or []:
            public_note = _public_text(note, limit=180)
            if public_note and public_note not in notes:
                notes.append(public_note)
    return {
        "state": state,
        "source": "+".join(sources) if sources else "",
        "matched_symbol": matched_symbol,
        "source_refs": source_refs[:3],
        "notes": notes[:4],
    }


def _price_distance_pct(price: float | None, level: float | None) -> float | None:
    if price is None or level is None or level <= 0:
        return None
    return round((price - level) / level * 100, 2)


def _build_last_decision(
    operation: Mapping[str, Any],
    *,
    runtime_root: str | Path | None,
    strategy_logic: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not operation:
        return {}
    bars = _load_public_kline_bars(runtime_root, operation.get("symbol"))
    side = str(operation.get("side") or "").lower()
    summary_text = _operation_summary_text(operation)
    notes = [f"最近一次操作：{summary_text}。"] if summary_text else []
    decision: dict[str, Any] = {
        "source": "tdx_kline_cache",
        "explanation_kind": "public_kline_context",
        "data_state": "real_kline" if bars else "missing_kline",
        "operation": dict(operation),
    }
    if strategy_logic:
        decision["strategy_logic"] = {
            key: value
            for key, value in dict(strategy_logic).items()
            if value not in (None, "", {})
        }
    if not bars:
        notes.append("暂无公开K线缓存，当前只展示操作摘要。")
        decision["notes"] = [_public_text(note, limit=180) for note in notes if note]
        return decision

    lookback = bars[-min(20, len(bars)) :]
    latest = bars[-1]
    latest_close = _public_float(latest.get("close"))
    latest_open = _public_float(latest.get("open"))
    latest_volume = _public_float(latest.get("volume")) or 0.0
    lows = [
        value
        for value in (_public_float(item.get("low")) for item in lookback)
        if value is not None
    ]
    highs = [
        value
        for value in (_public_float(item.get("high")) for item in lookback)
        if value is not None
    ]
    support = min(lows) if lows else None
    resistance = max(highs) if highs else None
    prior_volumes = [
        value
        for value in (_public_float(item.get("volume")) for item in lookback[:-1])
        if value is not None and value > 0
    ]
    average_volume = (
        sum(prior_volumes) / len(prior_volumes)
        if prior_volumes
        else latest_volume
    )
    volume_ratio = (
        round(latest_volume / average_volume, 2)
        if average_volume and average_volume > 0
        else None
    )
    support_distance = _price_distance_pct(latest_close, support)
    resistance_distance = _price_distance_pct(latest_close, resistance)
    levels = {
        "latest_close": _public_number(latest_close),
        "support": _public_number(support),
        "resistance": _public_number(resistance),
        "support_distance_pct": _public_number(support_distance),
        "resistance_distance_pct": _public_number(resistance_distance),
        "volume_ratio": _public_number(volume_ratio),
        "lookback_days": len(lookback),
    }
    decision["bars"] = bars
    decision["levels"] = {
        key: value
        for key, value in levels.items()
        if value not in (None, "")
    }

    if latest_close is not None and support is not None and resistance is not None:
        if side in {"buy", "buy_now", "buy_at_open", "buy_before_close", "scale_in"}:
            if latest_close <= support * 1.03:
                notes.append(
                    f"价格靠近近{len(lookback)}日支撑位 {_public_number(support)}，属于回踩确认区。"
                )
            elif latest_close >= resistance * 0.97:
                notes.append(
                    f"价格贴近近{len(lookback)}日压力位 {_public_number(resistance)}，买入后重点看是否有效突破。"
                )
            else:
                notes.append(
                    f"价格位于近{len(lookback)}日支撑 {_public_number(support)} 与压力 {_public_number(resistance)} 之间。"
                )
        elif side in {"sell", "sell_now", "reduce", "exit", "take_profit", "stop_loss"}:
            if latest_close >= resistance * 0.97:
                notes.append(
                    f"价格接近近{len(lookback)}日压力位 {_public_number(resistance)}，卖出后观察是否重新突破压力位。"
                )
            elif latest_close <= support * 1.03:
                notes.append(
                    f"价格回落到近{len(lookback)}日支撑位 {_public_number(support)} 附近，卖出后观察支撑是否守住。"
                )
            else:
                notes.append(
                    f"价格处在近{len(lookback)}日区间中段，卖出后继续观察方向选择。"
                )
    if volume_ratio is not None:
        if volume_ratio >= 1.5:
            notes.append(f"量能约为近{len(lookback)}日均量 {volume_ratio} 倍，明显放大。")
        elif volume_ratio >= 1.1:
            notes.append(f"量能约为近{len(lookback)}日均量 {volume_ratio} 倍，略有放大。")
        else:
            notes.append(f"量能约为近{len(lookback)}日均量 {volume_ratio} 倍，未明显放量。")
    if latest_close is not None and latest_open is not None:
        candle = "收阳" if latest_close >= latest_open else "收阴"
        notes.append(
            f"最新日K{candle}，收盘价 {_public_number(latest_close)}。"
        )
    decision["notes"] = [
        note
        for note in (_public_text(item, limit=180) for item in notes[:5])
        if note
    ]
    return decision


def _compact_readiness_item(item: Mapping[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for field in READINESS_REASON_FIELDS:
        if field not in item:
            continue
        value = item.get(field)
        if value in (None, ""):
            continue
        if isinstance(value, (int, float, bool)):
            compact[field] = _public_number(value)
            continue
        if field in {
            "agent_id",
            "symbol",
            "entry_plan",
            "status",
            "reason_code",
            "request_source",
            "source_status",
        }:
            label = _public_label(value)
            if label:
                compact[field] = label
            continue
        text = _public_text(value)
        if text:
            compact[field] = text
    return compact


def _compact_readiness_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    items = [
        _compact_readiness_item(item)
        for item in (value.get("items") or [])
        if isinstance(item, Mapping)
    ]
    items = [item for item in items if item]
    recent_reasons = [
        item
        for item in items
        if item.get("reason_code") and item.get("reason_code") != "ready"
    ]
    if not recent_reasons:
        recent_reasons = items

    market: dict[str, Any] = {}
    raw_market = value.get("market")
    if isinstance(raw_market, Mapping):
        for field in ("trade_day", "trading_session"):
            if field in raw_market:
                market[field] = bool(raw_market.get(field))

    candidate_count = _public_number(value.get("candidate_count"))
    if candidate_count is None:
        candidate_count = len(items)
    summary = {
        "source_version": _public_text(value.get("interface_version")),
        "mode": _public_label(value.get("mode")),
        "phase": _public_label(value.get("phase")),
        "trade_date": _public_text(value.get("trade_date")),
        "generated_at": _public_text(value.get("generated_at")),
        "candidate_count": candidate_count,
        "account_context_evaluated": bool(value.get("account_context_evaluated")),
        "market": market,
        "status_counts": _compact_count_mapping(
            value.get("status_counts"),
            allowed_keys=READINESS_STATUSES,
        ),
        "reason_counts": _compact_count_mapping(value.get("reason_counts")),
        "recent_reasons": recent_reasons[:DEFAULT_DASHBOARD_READINESS_REASON_LIMIT],
    }
    return {
        key: item_value
        for key, item_value in summary.items()
        if item_value not in (None, "", [], {})
    }


def _compact_rehearsal_item(item: Mapping[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for field in REHEARSAL_REASON_FIELDS:
        if field not in item:
            continue
        value = item.get(field)
        if value in (None, ""):
            continue
        if isinstance(value, (int, float, bool)):
            compact[field] = _public_number(value)
            continue
        if field in {
            "agent_id",
            "symbol",
            "entry_plan",
            "status",
            "reason_code",
            "request_source",
            "source_status",
        }:
            label = _public_label(value)
            if label:
                compact[field] = label
            continue
        text = _public_text(value)
        if text:
            compact[field] = text
    return compact


def _compact_rehearsal_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    items = [
        _compact_rehearsal_item(item)
        for item in (value.get("item_summaries") or [])
        if isinstance(item, Mapping)
    ]
    items = [item for item in items if item]
    recent_reasons = [
        item
        for item in items
        if item.get("reason_code") and item.get("reason_code") != "ready"
    ]
    if not recent_reasons:
        recent_reasons = items

    market: dict[str, Any] = {}
    raw_market = value.get("market")
    if isinstance(raw_market, Mapping):
        for field in ("trade_day", "trading_session"):
            if field in raw_market:
                market[field] = bool(raw_market.get(field))
        session_state = _public_label(raw_market.get("session_state"))
        if session_state:
            market["session_state"] = session_state

    raw_candidate_counts = value.get("candidate_counts")
    candidate_counts = _compact_count_mapping(raw_candidate_counts)
    candidate_count = candidate_counts.get("total")
    if candidate_count is None:
        candidate_count = _public_number(value.get("candidate_count"))
    if candidate_count is None:
        candidate_count = len(items)

    summary = {
        "source_version": _public_text(value.get("interface_version")),
        "mode": _public_label(value.get("mode")),
        "phase": _public_label(value.get("phase")),
        "trade_date": _public_text(value.get("trade_date")),
        "generated_at": _public_text(value.get("generated_at")),
        "overall_status": _public_label(value.get("overall_status")),
        "candidate_count": candidate_count,
        "account_context_evaluated": bool(value.get("account_context_evaluated")),
        "market": market,
        "candidate_counts": candidate_counts,
        "action_counts": _compact_count_mapping(value.get("action_counts")),
        "status_counts": _compact_count_mapping(
            value.get("status_counts"),
            allowed_keys=READINESS_STATUSES,
        ),
        "reason_counts": _compact_count_mapping(value.get("reason_counts")),
        "recent_reasons": recent_reasons[:DEFAULT_DASHBOARD_REHEARSAL_REASON_LIMIT],
    }
    return {
        key: item_value
        for key, item_value in summary.items()
        if item_value not in (None, "", [], {})
    }


def _count_synced_discussion_memories(project_root: Path, discussion_date: str) -> int:
    if not discussion_date:
        return 0
    agent_skills_root = project_root / "agent_skills"
    if not agent_skills_root.exists():
        return 0
    count = 0
    for memory_path in agent_skills_root.glob("*/discussion_memory.json"):
        try:
            payload = json.loads(memory_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(payload, Mapping) and payload.get("last_discussion_date") == discussion_date:
            count += 1
    return count


def _latest_weekly_discussion_summary(runtime_root: str | Path | None) -> dict[str, Any]:
    project_root = _project_runtime_root(runtime_root)
    if project_root is None:
        return {"status": "missing", "reason": "runtime_unavailable"}
    discussion_dir = project_root / "shared_notebook" / "discussions"
    try:
        discussion_files = sorted(
            (
                path
                for path in discussion_dir.glob("*.json")
                if path.is_file() and _public_text(path.stem, limit=16)
            ),
            key=lambda path: path.stem,
            reverse=True,
        )
    except OSError:
        discussion_files = []
    for discussion_path in discussion_files:
        try:
            payload = json.loads(discussion_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(payload, Mapping):
            continue
        discussion = payload.get("discussion")
        if not isinstance(discussion, Mapping):
            discussion = {}
        discussion_date = _public_text(payload.get("date") or discussion_path.stem, limit=16)
        participants = _public_string_list(payload.get("participating_agents"))
        consensus = _public_text_list(discussion.get("consensus"))
        disputes = _public_text_list(discussion.get("disputes"), limit=2)
        graduation_candidates = _public_string_list(discussion.get("graduation_candidates"))
        memory_synced_count = _count_synced_discussion_memories(project_root, discussion_date)
        return {
            "status": "ok",
            "date": discussion_date,
            "participant_count": len(participants),
            "participants": participants[:24],
            "consensus_count": len(discussion.get("consensus") or []),
            "dispute_count": len(discussion.get("disputes") or []),
            "consensus": consensus,
            "disputes": disputes,
            "graduation_candidates": graduation_candidates,
            "graduation_candidate_count": len(graduation_candidates),
            "memory_synced_count": memory_synced_count,
            "memory_sync_status": (
                "synced"
                if memory_synced_count >= len(participants) and participants
                else ("partial" if memory_synced_count else "missing")
            ),
        }
    return {"status": "missing", "reason": "no_discussion_record"}


def _activity_kind(item: Mapping[str, Any]) -> str:
    kind = _public_label(item.get("activity_kind"))
    if kind:
        return kind
    event_type = str(item.get("type") or "")
    if event_type == CONTINUOUS_EXECUTION_PROPOSAL_EVENT:
        return "continuous_execution_proposal"
    if event_type == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT:
        return "continuous_execution_scheduler"
    return _public_label(item.get("stream"))


def _compact_activity_item(item: Mapping[str, Any]) -> dict[str, Any]:
    compact = _compact_mapping(item, ACTIVITY_TIMELINE_FIELDS)
    compact["activity_kind"] = _activity_kind(item)
    source = _public_label(item.get("source"))
    if source:
        compact["source"] = source
    request_source = _public_label(item.get("request_source"))
    if request_source:
        compact["request_source"] = request_source
    if compact.get("type") == CONTINUOUS_EXECUTION_PROPOSAL_EVENT:
        compact["proposal_candidate_count"] = _public_number(
            item.get("proposal_candidate_count")
        )
        compact["proposal_actionable_candidate_count"] = _public_number(
            item.get("proposal_actionable_candidate_count")
        )
    if compact.get("type") == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT:
        for field in (
            "scheduler_mode",
            "scheduler_request_source",
            "phase_payload_source",
            "execution_bridge_source",
        ):
            value = _public_label(item.get(field))
            if value:
                compact[field] = value
        for field in (
            "scheduled_count",
            "request_count",
            "dispatch_count",
            "proposal_count",
            "skipped_count",
        ):
            compact[field] = _public_number(item.get(field))
    return {
        key: value
        for key, value in compact.items()
        if value not in (None, "")
    }


def _proposal_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    summary = _compact_activity_item(item)
    summary["candidates"] = _compact_candidate_summaries(
        item.get("proposal_candidate_summary")
    )
    return {
        key: value
        for key, value in summary.items()
        if value not in (None, "", [])
    }


def _scheduler_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    summary = _compact_activity_item(item)
    summary["agent_ids"] = _public_string_list(item.get("scheduler_agent_ids"))
    summary["symbols"] = _public_string_list(item.get("scheduler_symbols"))
    reason_counts = item.get("scheduler_skip_reason_counts")
    if isinstance(reason_counts, Mapping):
        summary["skip_reason_counts"] = _compact_count_mapping(reason_counts)
    summary["skip_summary"] = _compact_skip_summary(item.get("scheduler_skip_summary"))
    return {
        key: value
        for key, value in summary.items()
        if value not in (None, "", [], {})
    }


def _position_rows(positions_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for strategy in positions_payload.get("strategies") or []:
        if not isinstance(strategy, Mapping) or not strategy.get("exists"):
            continue
        strategy_id = _public_label(strategy.get("strategy_id"))
        if not strategy_id:
            continue
        strategy_label = _public_text(strategy.get("label")) or strategy_id
        for position in strategy.get("positions") or []:
            if not isinstance(position, Mapping):
                continue
            row = _compact_mapping(position, POSITION_ROW_FIELDS)
            symbol = _public_label(row.get("symbol"))
            if not symbol:
                continue
            row["symbol"] = symbol
            row["strategy_id"] = strategy_id
            row["strategy_label"] = strategy_label
            rows.append(row)
    return rows


def _pnl_totals(positions_payload: Mapping[str, Any]) -> dict[str, Any]:
    summary = positions_payload.get("summary")
    if not isinstance(summary, Mapping):
        return {}
    return _compact_mapping(summary, PNL_TOTAL_FIELDS)


def _agents_section(
    activity_payload: Mapping[str, Any],
    positions_payload: Mapping[str, Any],
    *,
    runtime_root: str | Path | None = None,
) -> list[dict[str, Any]]:
    activity_by_agent = {
        str(agent_id): dict(agent)
        for agent_id, agent in (activity_payload.get("by_agent") or {}).items()
        if isinstance(agent, Mapping)
    }
    position_by_agent = {
        str(strategy.get("strategy_id")): dict(strategy)
        for strategy in (positions_payload.get("strategies") or [])
        if isinstance(strategy, Mapping) and strategy.get("strategy_id")
    }
    agent_ids = sorted(set(activity_by_agent) | set(position_by_agent))
    agents: list[dict[str, Any]] = []
    for agent_id in agent_ids:
        public_agent_id = _public_label(agent_id)
        if not public_agent_id:
            continue
        activity = activity_by_agent.get(agent_id, {})
        position = position_by_agent.get(agent_id, {})
        totals = position.get("totals") if isinstance(position.get("totals"), Mapping) else {}
        agent = {
            "agent_id": public_agent_id,
            "agent_name": _public_text(activity.get("agent_name"))
            or _public_text(position.get("display_name"))
            or public_agent_id,
            "label": _public_text(position.get("label")) or public_agent_id,
            "account_status": "configured" if position.get("exists") else "missing",
            "registration_status": _public_label(position.get("registration_status")),
            "is_shadow": bool(position.get("is_shadow")),
            "activity_count": _public_number(activity.get("event_count") or 0),
            "intent_count": _public_number(activity.get("intent_count") or 0),
            "rejection_count": _public_number(activity.get("rejection_count") or 0),
            "last_event_at": _public_text(activity.get("last_event_at")),
            "last_phase": _public_label(activity.get("last_phase")),
            "last_status": _public_label(activity.get("last_status")),
        }
        if totals:
            for field in STRATEGY_TOTAL_FIELDS:
                if field in totals:
                    agent[field] = _public_number(totals.get(field))
        last_operation = _compact_last_operation(position.get("last_order"))
        if last_operation:
            agent["last_operation"] = last_operation
            strategy_logic = _merge_strategy_logic(
                _strategy_logic_from_runtime(
                    runtime_root,
                    agent_id=public_agent_id,
                    operation=last_operation,
                ),
                _strategy_logic_from_activity(
                    activity_payload,
                    agent_id=public_agent_id,
                    operation=last_operation,
                ),
            )
            last_decision = _build_last_decision(
                last_operation,
                runtime_root=runtime_root,
                strategy_logic=strategy_logic,
            )
            if last_decision:
                agent["last_decision"] = last_decision
        agents.append(
            {
                key: value
                for key, value in agent.items()
                if value not in (None, "")
            }
        )
    return agents


def _intent_rejection_counts(activity_payload: Mapping[str, Any]) -> dict[str, Any]:
    stream_counts = activity_payload.get("stream_counts")
    if not isinstance(stream_counts, Mapping):
        stream_counts = {}
    by_agent: dict[str, dict[str, Any]] = {}
    for agent_id, agent in (activity_payload.get("by_agent") or {}).items():
        if not isinstance(agent, Mapping):
            continue
        public_agent_id = _public_label(agent_id)
        if not public_agent_id:
            continue
        by_agent[public_agent_id] = {
            "agent_id": public_agent_id,
            "intent_count": _public_number(agent.get("intent_count") or 0),
            "rejection_count": _public_number(agent.get("rejection_count") or 0),
        }
    return {
        "event_count": _public_number(stream_counts.get(EVENT_STREAM) or 0),
        "intent_count": _public_number(stream_counts.get(INTENT_STREAM) or 0),
        "rejection_count": _public_number(stream_counts.get(REJECTION_STREAM) or 0),
        "by_agent": by_agent,
    }


def _default_positions_context_builder(**kwargs: Any) -> dict[str, Any]:
    from wyckoff_quant.interfaces.ai_main_positions import build_ai_main_positions_context

    return build_ai_main_positions_context(**kwargs)


class MainSelectionDashboardSnapshotBuilder:
    """Build a compact dashboard snapshot from public read models only."""

    def __init__(
        self,
        *,
        runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
        state_path: str | Path = DEFAULT_STATE_PATH,
        activity_read_model: MainSelectionStrategyActivityReadModel | None = None,
        positions_context_builder: PositionsContextBuilder = _default_positions_context_builder,
    ) -> None:
        self.runtime_root = Path(runtime_root)
        self.state_path = Path(state_path)
        self.activity_read_model = activity_read_model or MainSelectionStrategyActivityReadModel(
            root=self.runtime_root
        )
        self.positions_context_builder = positions_context_builder

    def _build_activity(
        self,
        *,
        trade_date: str | None,
        limit: int,
        activity_payload: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        if activity_payload is not None:
            return dict(activity_payload)
        return self.activity_read_model.build_latest_activity(trade_date, limit=limit)

    def _build_positions(
        self,
        *,
        position_scope: str,
        positions_payload: Mapping[str, Any] | None,
        quote_provider: Any | None,
        list_agents_fn: Callable[..., dict[str, Any]] | None,
    ) -> dict[str, Any]:
        if positions_payload is not None:
            return dict(positions_payload)
        kwargs: dict[str, Any] = {
            "scope": position_scope,
            "state_path": self.state_path,
            "runtime_root": self.runtime_root,
        }
        if quote_provider is not None:
            kwargs["quote_provider"] = quote_provider
        if list_agents_fn is not None:
            kwargs["list_agents_fn"] = list_agents_fn
        return self.positions_context_builder(**kwargs)

    def build_snapshot(
        self,
        *,
        trade_date: str | None = None,
        activity_limit: int = DEFAULT_DASHBOARD_ACTIVITY_LIMIT,
        position_scope: str = DEFAULT_DASHBOARD_POSITION_SCOPE,
        activity_payload: Mapping[str, Any] | None = None,
        positions_payload: Mapping[str, Any] | None = None,
        readiness_snapshot: Mapping[str, Any] | None = None,
        rehearsal_snapshot: Mapping[str, Any] | None = None,
        quote_provider: Any | None = None,
        list_agents_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        limit = int(activity_limit or DEFAULT_DASHBOARD_ACTIVITY_LIMIT)
        activity = self._build_activity(
            trade_date=trade_date,
            limit=limit,
            activity_payload=activity_payload,
        )
        positions = self._build_positions(
            position_scope=position_scope,
            positions_payload=positions_payload,
            quote_provider=quote_provider,
            list_agents_fn=list_agents_fn,
        )
        activity_records = [
            _compact_activity_item(item)
            for item in (activity.get("activity") or [])
            if isinstance(item, Mapping)
        ]
        proposal_records = [
            _proposal_summary(item)
            for item in (activity.get("activity") or [])
            if isinstance(item, Mapping)
            and item.get("type") == CONTINUOUS_EXECUTION_PROPOSAL_EVENT
        ]
        scheduler_records = [
            _scheduler_summary(item)
            for item in (activity.get("activity") or [])
            if isinstance(item, Mapping)
            and item.get("type") == CONTINUOUS_EXECUTION_SCHEDULER_ACTIVITY_EVENT
        ]
        position_rows = _position_rows(positions)
        pnl_totals = _pnl_totals(positions)
        readiness = _compact_readiness_summary(readiness_snapshot)
        rehearsal = _compact_rehearsal_summary(rehearsal_snapshot)
        weekly_discussion = _latest_weekly_discussion_summary(self.runtime_root)
        latest_activity_at = max(
            (str(item.get("generated_at") or "") for item in activity_records),
            default="",
        )
        sections = [
            "activity_timeline",
            "scheduler",
            "proposals",
            "weekly_discussion",
            "intent_rejection_counts",
            "agents",
            "positions",
            "pnl_totals",
        ]
        if readiness:
            sections.insert(3, "readiness")
        if rehearsal:
            insert_index = sections.index("readiness") + 1 if "readiness" in sections else 3
            sections.insert(insert_index, "rehearsal")
        snapshot = {
            "interface_version": DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
            "trade_date": _public_text(activity.get("trade_date") or trade_date),
            "generated_at": _now_iso(),
            "activity_source_version": _public_text(activity.get("interface_version")),
            "positions_source_version": _public_text(positions.get("interface_version")),
            "sections": sections,
            "health": {
                "latest_activity_at": latest_activity_at,
                "activity_count": len(activity_records),
                "proposal_count": len(proposal_records),
                "scheduler_summary_count": len(scheduler_records),
                "position_count": len(position_rows),
                "total_pnl": pnl_totals.get("total_pnl", 0),
                "total_return_pct": pnl_totals.get("total_return_pct", 0),
                "weekly_discussion_date": weekly_discussion.get("date"),
                "weekly_discussion_participant_count": weekly_discussion.get("participant_count", 0),
                "weekly_discussion_memory_synced_count": weekly_discussion.get("memory_synced_count", 0),
            },
            "activity_timeline": activity_records,
            "scheduler": {
                "summary_count": len(scheduler_records),
                "scheduled_count": sum(
                    int(item.get("scheduled_count") or 0) for item in scheduler_records
                ),
                "proposal_count": sum(
                    int(item.get("proposal_count") or 0) for item in scheduler_records
                ),
                "skipped_count": sum(
                    int(item.get("skipped_count") or 0) for item in scheduler_records
                ),
                "items": scheduler_records,
            },
            "proposals": {
                "record_count": len(proposal_records),
                "candidate_count": sum(
                    int(item.get("proposal_candidate_count") or 0)
                    for item in proposal_records
                ),
                "actionable_candidate_count": sum(
                    int(item.get("proposal_actionable_candidate_count") or 0)
                    for item in proposal_records
                ),
                "items": proposal_records,
            },
            "weekly_discussion": weekly_discussion,
            "readiness": readiness,
            "rehearsal": rehearsal,
            "intent_rejection_counts": _intent_rejection_counts(activity),
            "agents": _agents_section(
                activity,
                positions,
                runtime_root=self.runtime_root,
            ),
            "positions": {
                "scope": _public_label(positions.get("scope") or position_scope),
                "count": len(position_rows),
                "items": position_rows,
            },
            "pnl_totals": pnl_totals,
        }
        return snapshot


def build_main_selection_dashboard_snapshot(
    *,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    state_path: str | Path = DEFAULT_STATE_PATH,
    trade_date: str | None = None,
    activity_limit: int = DEFAULT_DASHBOARD_ACTIVITY_LIMIT,
    position_scope: str = DEFAULT_DASHBOARD_POSITION_SCOPE,
    activity_payload: Mapping[str, Any] | None = None,
    positions_payload: Mapping[str, Any] | None = None,
    readiness_snapshot: Mapping[str, Any] | None = None,
    rehearsal_snapshot: Mapping[str, Any] | None = None,
    quote_provider: Any | None = None,
    list_agents_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return MainSelectionDashboardSnapshotBuilder(
        runtime_root=runtime_root,
        state_path=state_path,
    ).build_snapshot(
        trade_date=trade_date,
        activity_limit=activity_limit,
        position_scope=position_scope,
        activity_payload=activity_payload,
        positions_payload=positions_payload,
        readiness_snapshot=readiness_snapshot,
        rehearsal_snapshot=rehearsal_snapshot,
        quote_provider=quote_provider,
        list_agents_fn=list_agents_fn,
    )


__all__ = [
    "DASHBOARD_SNAPSHOT_INTERFACE_VERSION",
    "DEFAULT_DASHBOARD_ACTIVITY_LIMIT",
    "DEFAULT_DASHBOARD_POSITION_SCOPE",
    "DEFAULT_DASHBOARD_READINESS_REASON_LIMIT",
    "DEFAULT_DASHBOARD_REHEARSAL_REASON_LIMIT",
    "MainSelectionDashboardSnapshotBuilder",
    "build_main_selection_dashboard_snapshot",
]
