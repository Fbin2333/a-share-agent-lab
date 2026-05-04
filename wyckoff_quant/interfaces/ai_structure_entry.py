"""
第六层结构确认与买点确认稳定接口。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from wyckoff_quant.core.structure_entry_engine import (
    AI_REFEREE_POLICY,
    EXECUTION_MODES,
    STRUCTURE_LABELS,
    generate_structure_entry_batch,
)
from wyckoff_quant.interfaces.ai_intraday_confirmation import load_cached_intraday_confirmation
from wyckoff_quant.interfaces.ai_symbol_role_classifier import load_cached_symbol_roles

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
STRUCTURE_ENTRY_CACHE_DIRNAME = "structure_entry_snapshots"
STRUCTURE_ENTRY_CACHE_LATEST = "latest.json"
DEFAULT_CODEX_STRUCTURE_MODEL = "gpt-5.4"
DEFAULT_CODEX_STRUCTURE_TIMEOUT_SECONDS = 90
CodexStructureRefereeRunner = Callable[[Sequence[Mapping[str, Any]], str, int], Mapping[str, Any]]


CODEX_STRUCTURE_REFEREE_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decisions", "notes"],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "symbol",
                    "structure_label",
                    "execution_mode",
                    "confidence",
                    "hard_failure",
                    "reason",
                    "evidence",
                    "invalidation",
                    "risk_flags",
                ],
                "properties": {
                    "symbol": {"type": "string"},
                    "structure_label": {
                        "type": "string",
                        "enum": list(STRUCTURE_LABELS),
                    },
                    "execution_mode": {
                        "type": "string",
                        "enum": list(EXECUTION_MODES),
                    },
                    "confidence": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                    "hard_failure": {"type": "boolean"},
                    "reason": {"type": "string"},
                    "evidence": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "invalidation": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "risk_flags": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
            },
        },
        "notes": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}

STRUCTURE_LABEL_TEXT = {
    "sos_breakout": "SOS突破确认",
    "lps_pullback": "LPS回踩确认",
    "markup_continuation": "主升延续",
    "spring_reclaim": "Spring收回",
    "false_breakout": "假突破",
    "distribution_risk": "分发风险",
    "no_trade": "不交易",
}

EXECUTION_MODE_TEXT = {
    "breakout_buy": "半路/突破买",
    "pullback_buy": "回踩买",
    "board_buy": "打板/排板",
    "observe_only": "只观察",
}

CONFIDENCE_LABELS = {
    "high": "高",
    "medium": "中",
    "low": "低",
}


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_structure_entry_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / STRUCTURE_ENTRY_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_structure_entry_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_structure_entry_cache_dir(runtime_root) / STRUCTURE_ENTRY_CACHE_LATEST


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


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


def _bounded_reason(value: Any, *, limit: int = 90) -> str:
    text = str(value or "").strip().replace("\n", " ")
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _confidence_rank(value: Any) -> int:
    return {"low": 1, "medium": 2, "high": 3}.get(str(value or "").strip().lower(), 0)


def _normalize_cards(raw: Mapping[str, Any] | Sequence[Any] | None) -> dict[str, dict[str, Any]]:
    if not raw:
        return {}
    normalized: dict[str, dict[str, Any]] = {}
    if isinstance(raw, Mapping):
        raw_items = raw.get("items") or raw.get("entries") or raw.get("symbols")
        if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes)):
            for raw_card in raw_items:
                if not isinstance(raw_card, Mapping):
                    continue
                symbol = str(raw_card.get("symbol") or raw_card.get("code") or "").strip().upper()
                if symbol:
                    normalized[symbol] = dict(raw_card)
            return normalized
        for raw_symbol, raw_card in raw.items():
            if raw_symbol in {"interface_version", "provider", "checked_at", "status", "summary"}:
                continue
            symbol = str(raw_symbol or "").strip().upper()
            if symbol and isinstance(raw_card, Mapping):
                normalized[symbol] = dict(raw_card)
    elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        for raw_card in raw:
            if not isinstance(raw_card, Mapping):
                continue
            symbol = str(raw_card.get("symbol") or raw_card.get("code") or "").strip().upper()
            if symbol:
                normalized[symbol] = dict(raw_card)
    return normalized


def _news_verification_for_symbol(
    *,
    symbol: str,
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None,
) -> dict[str, Any]:
    mapped = _normalize_cards(news_verification_context)
    item = dict(mapped.get(symbol) or {})
    if not item:
        return {
            "enabled": False,
            "status": "reserved_not_connected",
            "provider": None,
            "notes": ["Reserved for future news verification provider."],
        }
    return {
        "enabled": True,
        "status": item.get("status") or item.get("verification_status") or "provided_not_applied",
        "provider": item.get("provider") or (
            news_verification_context.get("provider")
            if isinstance(news_verification_context, Mapping)
            else None
        ),
        "checked_at": item.get("checked_at") or (
            news_verification_context.get("checked_at")
            if isinstance(news_verification_context, Mapping)
            else None
        ),
        "summary": item.get("summary"),
        "evidence": item.get("evidence") or item.get("news_items") or [],
        "risk_flags": item.get("risk_flags") or [],
        "notes": item.get("notes") or ["Provided news verification is carried only; no structure impact in v0."],
    }


def _merge_news_verification_into_cards(
    input_cards: Sequence[Mapping[str, Any]],
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None,
) -> list[dict[str, Any]]:
    if not news_verification_context:
        return [dict(card) for card in input_cards]
    merged: list[dict[str, Any]] = []
    for card in input_cards:
        item = dict(card)
        symbol = str(item.get("symbol") or item.get("code") or "").strip().upper()
        if symbol and not item.get("news_verification"):
            item["news_verification"] = _news_verification_for_symbol(
                symbol=symbol,
                news_verification_context=news_verification_context,
            )
        merged.append(item)
    return merged


def _stock_context_to_structure_fields(stock_context: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "operator_behavior": stock_context.get("operator_behavior"),
        "turnover_cost": stock_context.get("turnover_cost"),
        "volume_price": stock_context.get("volume_price"),
        "distribution_warning": stock_context.get("distribution_warning"),
        "relative_strength": stock_context.get("relative_strength"),
    }


def build_structure_entry_input_cards(
    *,
    trade_date: str,
    symbol_role_context: Mapping[str, Any],
    intraday_confirmation_context: Mapping[str, Any] | None = None,
    stock_contexts: Mapping[str, Any] | Sequence[Any] | None = None,
    structure_inputs: Mapping[str, Any] | Sequence[Any] | None = None,
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None = None,
) -> list[dict[str, Any]]:
    stock_context_map = _normalize_cards(stock_contexts)
    structure_input_map = _normalize_cards(structure_inputs)
    fourth_layer_decision = (
        str((intraday_confirmation_context or {}).get("decision") or "").strip()
        or str(symbol_role_context.get("fourth_layer_decision") or "").strip()
        or None
    )
    cards: list[dict[str, Any]] = []
    for role_item in symbol_role_context.get("symbol_roles") or []:
        if not isinstance(role_item, Mapping):
            continue
        symbol = str(role_item.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        card: dict[str, Any] = {
            "trade_date": trade_date,
            "mainline": symbol_role_context.get("mainline"),
            "symbol": symbol,
            "assigned_role": role_item.get("assigned_role"),
            "decision_4th_layer": fourth_layer_decision,
            "news_verification": _news_verification_for_symbol(
                symbol=symbol,
                news_verification_context=news_verification_context,
            ),
        }
        stock_context = stock_context_map.get(symbol)
        if stock_context:
            card.update(_stock_context_to_structure_fields(stock_context))
        override = structure_input_map.get(symbol)
        if override:
            card.update(override)
        assumptions: list[str] = []
        if not stock_context:
            assumptions.append("stock_context_missing")
        if not override:
            assumptions.append("structure_input_missing")
        if assumptions:
            card["data_quality"] = {"assumptions": assumptions}
        cards.append(card)
    return cards


def _build_codex_structure_referee_prompt(queue: Sequence[Mapping[str, Any]]) -> str:
    payload = {
        "task": "wyckoff_structure_entry_boundary_referee",
        "rules": [
            "你只做 Wyckoff 主策第六层结构确认与买点确认，不做主线发现，不做角色识别。",
            "硬失效优先；如果规则已经 hard_failure，不要反向放行。",
            "每个 symbol 只能围绕 candidate_structure_labels 和 candidate_execution_modes 做灰区裁判。",
            "输出固定 JSON；不要调用工具，不要读取文件，不要输出散文。",
            "invalidation 必须给出可执行失效条件。",
        ],
        "structure_labels": list(STRUCTURE_LABELS),
        "execution_modes": list(EXECUTION_MODES),
        "queue": list(queue),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _run_local_codex_structure_referee(
    queue: Sequence[Mapping[str, Any]],
    model: str,
    timeout_seconds: int,
) -> Mapping[str, Any]:
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("codex CLI not found in PATH")
    if not queue:
        return {"decisions": [], "notes": []}

    prompt = _build_codex_structure_referee_prompt(queue)
    with tempfile.TemporaryDirectory(prefix="wyckoff-codex-structure-") as tmpdir:
        tmp_path = Path(tmpdir)
        schema_path = tmp_path / "schema.json"
        output_path = tmp_path / "last_message.json"
        schema_path.write_text(
            json.dumps(CODEX_STRUCTURE_REFEREE_OUTPUT_SCHEMA, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        command = [
            executable,
            "exec",
            "--model",
            model,
            "-c",
            'model_reasoning_effort="medium"',
            "--sandbox",
            "read-only",
            "--ephemeral",
            "--cd",
            str(REPO_ROOT),
            "--output-schema",
            str(schema_path),
            "--output-last-message",
            str(output_path),
            "-",
        ]
        proc = subprocess.run(
            command,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            stderr = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"codex structure referee failed: {stderr[:500]}")
        raw_text = output_path.read_text(encoding="utf-8") if output_path.exists() else proc.stdout
    try:
        payload = json.loads(raw_text)
    except Exception as exc:
        raise RuntimeError(f"codex structure referee returned invalid JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise RuntimeError("codex structure referee returned non-object JSON")
    return payload


def _normalize_referee_decisions(payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    decisions: dict[str, dict[str, Any]] = {}
    raw_decisions = payload.get("decisions") or []
    if not isinstance(raw_decisions, Sequence) or isinstance(raw_decisions, (str, bytes)):
        return decisions
    for item in raw_decisions:
        if not isinstance(item, Mapping):
            continue
        symbol = str(item.get("symbol") or "").strip().upper()
        label = str(item.get("structure_label") or "").strip()
        mode = str(item.get("execution_mode") or "").strip()
        confidence = str(item.get("confidence") or "medium").strip().lower()
        if not symbol or label not in STRUCTURE_LABELS or mode not in EXECUTION_MODES:
            continue
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        decisions[symbol] = {
            "symbol": symbol,
            "structure_label": label,
            "execution_mode": mode,
            "confidence": confidence,
            "hard_failure": bool(item.get("hard_failure")),
            "reason": str(item.get("reason") or "").strip(),
            "evidence": _dedup_texts(item.get("evidence") if isinstance(item.get("evidence"), Sequence) and not isinstance(item.get("evidence"), (str, bytes)) else []),
            "invalidation": _dedup_texts(item.get("invalidation") if isinstance(item.get("invalidation"), Sequence) and not isinstance(item.get("invalidation"), (str, bytes)) else []),
            "risk_flags": _dedup_texts(item.get("risk_flags") if isinstance(item.get("risk_flags"), Sequence) and not isinstance(item.get("risk_flags"), (str, bytes)) else []),
        }
    return decisions


def _refresh_summaries(payload: dict[str, Any]) -> None:
    entry_summary = {label: [] for label in STRUCTURE_LABELS}
    execution_summary = {mode: [] for mode in EXECUTION_MODES}
    for entry in payload.get("entries") or []:
        symbol = str(entry.get("symbol") or "")
        label = str(entry.get("structure_label") or "")
        mode = str(entry.get("execution_mode") or "")
        if symbol and label in entry_summary:
            entry_summary[label].append(symbol)
        if symbol and mode in execution_summary:
            execution_summary[mode].append(symbol)
    payload["entry_summary"] = entry_summary
    payload["execution_summary"] = execution_summary


def _apply_codex_structure_referee_result(
    result: dict[str, Any],
    payload: Mapping[str, Any],
    *,
    model: str,
) -> dict[str, Any]:
    updated = copy.deepcopy(result)
    decisions = _normalize_referee_decisions(payload)
    applied: list[dict[str, Any]] = []
    for entry in updated.get("entries") or []:
        symbol = str(entry.get("symbol") or "").strip().upper()
        decision = decisions.get(symbol)
        ai_referee = entry.get("ai_referee")
        if not isinstance(ai_referee, dict) or not ai_referee.get("required"):
            continue
        if entry.get("hard_failure"):
            ai_referee["status"] = "skipped_hard_failure"
            continue
        if not decision:
            ai_referee["status"] = "no_decision"
            entry["risk_flags"] = _dedup_texts(list(entry.get("risk_flags") or []) + ["ai_referee_failed"])
            continue

        candidate_labels = [str(label) for label in ai_referee.get("candidate_structure_labels") or []]
        candidate_modes = [str(mode) for mode in ai_referee.get("candidate_execution_modes") or []]
        if decision["structure_label"] not in candidate_labels or decision["execution_mode"] not in candidate_modes:
            ai_referee["status"] = "invalid_decision"
            ai_referee["verdict"] = decision
            entry["risk_flags"] = _dedup_texts(list(entry.get("risk_flags") or []) + ["ai_referee_failed"])
            continue

        previous_label = str(entry.get("structure_label") or "")
        previous_mode = str(entry.get("execution_mode") or "")
        entry["structure_label"] = decision["structure_label"]
        entry["structure_label_text"] = STRUCTURE_LABEL_TEXT[decision["structure_label"]]
        entry["execution_mode"] = decision["execution_mode"]
        entry["execution_mode_text"] = EXECUTION_MODE_TEXT[decision["execution_mode"]]
        if _confidence_rank(decision["confidence"]) >= _confidence_rank(entry.get("confidence")):
            entry["confidence"] = decision["confidence"]
            entry["confidence_label"] = CONFIDENCE_LABELS[decision["confidence"]]
        entry["hard_failure"] = bool(decision["hard_failure"])
        entry["evidence"] = _dedup_texts(
            list(entry.get("evidence") or [])
            + list(decision.get("evidence") or [])
            + ([f"codex_54_referee={_bounded_reason(decision.get('reason'))}"] if decision.get("reason") else [])
        )[:6]
        if decision.get("invalidation"):
            entry["invalidation"] = list(decision["invalidation"])
        entry["risk_flags"] = _dedup_texts(
            list(entry.get("risk_flags") or [])
            + list(decision.get("risk_flags") or [])
            + ["ai_referee_applied"]
        )
        ai_referee["status"] = (
            "applied"
            if decision["structure_label"] != previous_label or decision["execution_mode"] != previous_mode
            else "kept_rule_structure"
        )
        ai_referee["provider"] = "local_codex_cli"
        ai_referee["model"] = model
        ai_referee["verdict"] = decision
        applied.append(
            {
                "symbol": symbol,
                "previous_structure_label": previous_label,
                "final_structure_label": decision["structure_label"],
                "previous_execution_mode": previous_mode,
                "final_execution_mode": decision["execution_mode"],
                "status": ai_referee["status"],
            }
        )
    _refresh_summaries(updated)
    updated["ai_referee_result"] = {
        "enabled": True,
        "provider": "local_codex_cli",
        "model": model,
        "status": "completed",
        "applied": applied,
        "raw_decisions": list(decisions.values()),
    }
    return updated


def apply_codex_54_structure_referee(
    result: dict[str, Any],
    *,
    model: str | None = None,
    timeout_seconds: int = DEFAULT_CODEX_STRUCTURE_TIMEOUT_SECONDS,
    runner: CodexStructureRefereeRunner | None = None,
) -> dict[str, Any]:
    resolved_model = model or os.environ.get("WYCKOFF_CODEX_STRUCTURE_MODEL") or DEFAULT_CODEX_STRUCTURE_MODEL
    queue = list(result.get("ai_referee_queue") or [])
    if not queue:
        updated = copy.deepcopy(result)
        updated["ai_referee_result"] = {
            "enabled": True,
            "provider": "local_codex_cli",
            "model": resolved_model,
            "status": "skipped_no_queue",
            "applied": [],
        }
        return updated
    try:
        payload = (runner or _run_local_codex_structure_referee)(queue, resolved_model, timeout_seconds)
        return _apply_codex_structure_referee_result(result, payload, model=resolved_model)
    except Exception as exc:
        updated = copy.deepcopy(result)
        for entry in updated.get("entries") or []:
            ai_referee = entry.get("ai_referee")
            if isinstance(ai_referee, dict) and ai_referee.get("required"):
                ai_referee["status"] = "failed"
                ai_referee["provider"] = "local_codex_cli"
                ai_referee["model"] = resolved_model
                ai_referee["error"] = str(exc)
                entry["risk_flags"] = _dedup_texts(list(entry.get("risk_flags") or []) + ["ai_referee_failed"])
        updated["ai_referee_result"] = {
            "enabled": True,
            "provider": "local_codex_cli",
            "model": resolved_model,
            "status": "failed",
            "error": str(exc),
            "applied": [],
        }
        return updated


def build_ai_structure_entry_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        "第六层结论摘要:",
    ]
    for label in STRUCTURE_LABELS:
        symbols = (payload.get("entry_summary") or {}).get(label) or []
        lines.append(f"- {label}: {', '.join(symbols) or 'N/A'}")
    lines.append("执行方式摘要:")
    for mode in EXECUTION_MODES:
        symbols = (payload.get("execution_summary") or {}).get(mode) or []
        lines.append(f"- {mode}: {', '.join(symbols) or 'N/A'}")
    lines.append("结构明细:")
    for entry in payload.get("entries") or []:
        lines.append(
            f"- {entry.get('symbol')}: {entry.get('structure_label')} / {entry.get('execution_mode')} | "
            f"{entry.get('confidence')} | hard_failure={entry.get('hard_failure')}"
        )
        evidence = "; ".join(str(item) for item in entry.get("evidence") or [])
        invalidation = "; ".join(str(item) for item in entry.get("invalidation") or [])
        risk_flags = ", ".join(str(item) for item in entry.get("risk_flags") or [])
        news_verification = entry.get("news_verification") or {}
        lines.append(f"  证据: {evidence or 'N/A'}")
        lines.append(f"  失效: {invalidation or 'N/A'}")
        lines.append(f"  风险: {risk_flags or 'N/A'}")
        if news_verification:
            lines.append(
                "  新闻认证预留: "
                f"{news_verification.get('status') or 'reserved_not_connected'} | "
                f"impact={news_verification.get('decision_impact') or 'none'}"
            )
    queue = payload.get("ai_referee_queue") or []
    if queue:
        lines.append("AI裁判队列:")
        for item in queue:
            lines.append(
                f"- {item.get('symbol')}: {item.get('reason')} | "
                f"结构候选 {', '.join(item.get('candidate_structure_labels') or [])}"
            )
    else:
        lines.append("AI裁判队列: N/A")
    referee_result = payload.get("ai_referee_result") or {}
    if referee_result:
        lines.append(
            "本机Codex 5.4结构裁判: "
            f"{referee_result.get('status') or 'unknown'} | "
            f"model={referee_result.get('model') or 'N/A'}"
        )
        for item in referee_result.get("applied") or []:
            lines.append(
                f"- {item.get('symbol')}: {item.get('previous_structure_label')} -> "
                f"{item.get('final_structure_label')} / "
                f"{item.get('previous_execution_mode')} -> {item.get('final_execution_mode')}"
            )
    data_quality = payload.get("data_quality") or {}
    if data_quality.get("missing_fields") or data_quality.get("assumptions"):
        lines.append("数据质量:")
        if data_quality.get("missing_fields"):
            lines.append(f"- 缺失字段: {', '.join(str(item) for item in data_quality.get('missing_fields') or [])}")
        if data_quality.get("assumptions"):
            lines.append(f"- 使用假设: {', '.join(str(item) for item in data_quality.get('assumptions') or [])}")
    payload["interface_version"] = "structure-entry/v1"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def write_cached_structure_entries(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 structure entry 缓存")
    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_structure_entry_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / STRUCTURE_ENTRY_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def load_cached_structure_entries(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_structure_entry_context(payload)


def collect_structure_entries(
    *,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    symbol_role_context: Mapping[str, Any] | None = None,
    intraday_confirmation_context: Mapping[str, Any] | None = None,
    stock_contexts: Mapping[str, Any] | Sequence[Any] | None = None,
    structure_inputs: Mapping[str, Any] | Sequence[Any] | None = None,
    news_verification_context: Mapping[str, Any] | Sequence[Any] | None = None,
    input_cards: Sequence[Mapping[str, Any]] | None = None,
    use_codex_54_referee: bool = False,
    codex_model: str | None = None,
    codex_timeout_seconds: int = DEFAULT_CODEX_STRUCTURE_TIMEOUT_SECONDS,
    codex_referee_runner: CodexStructureRefereeRunner | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    runtime_root = _resolve_runtime_root(runtime_root)
    if input_cards is None:
        symbol_role_context = symbol_role_context or load_cached_symbol_roles(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        intraday_confirmation_context = intraday_confirmation_context or load_cached_intraday_confirmation(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        if not symbol_role_context:
            raise ValueError("缺少第五层缓存，无法构建第六层结构确认")
        input_cards = build_structure_entry_input_cards(
            trade_date=resolved_trade_date,
            symbol_role_context=symbol_role_context,
            intraday_confirmation_context=intraday_confirmation_context,
            stock_contexts=stock_contexts,
            structure_inputs=structure_inputs,
            news_verification_context=news_verification_context,
        )
    else:
        input_cards = _merge_news_verification_into_cards(
            input_cards,
            news_verification_context,
        )
    report = generate_structure_entry_batch(input_cards, trade_date=resolved_trade_date)
    if use_codex_54_referee:
        report = apply_codex_54_structure_referee(
            report,
            model=codex_model,
            timeout_seconds=codex_timeout_seconds,
            runner=codex_referee_runner,
        )
    else:
        report["ai_referee_result"] = {
            "enabled": False,
            "provider": "local_codex_cli",
            "model": codex_model or os.environ.get("WYCKOFF_CODEX_STRUCTURE_MODEL") or DEFAULT_CODEX_STRUCTURE_MODEL,
            "status": "disabled",
            "applied": [],
        }
    context = build_ai_structure_entry_context(report)
    if persist:
        write_cached_structure_entries(context, runtime_root=runtime_root)
    return context


__all__ = [
    "DEFAULT_CODEX_STRUCTURE_MODEL",
    "DEFAULT_CODEX_STRUCTURE_TIMEOUT_SECONDS",
    "STRUCTURE_ENTRY_CACHE_DIRNAME",
    "STRUCTURE_ENTRY_CACHE_LATEST",
    "apply_codex_54_structure_referee",
    "build_ai_structure_entry_context",
    "build_structure_entry_input_cards",
    "collect_structure_entries",
    "get_structure_entry_cache_dir",
    "load_cached_structure_entries",
    "write_cached_structure_entries",
]
