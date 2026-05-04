"""
第五层个股角色识别稳定接口。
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

from wyckoff_quant.core.symbol_role_classifier import (
    AI_REFEREE_POLICY,
    ROLE_ORDER,
    classify_symbol_roles,
)
from wyckoff_quant.interfaces.ai_intraday_confirmation import load_cached_intraday_confirmation
from wyckoff_quant.interfaces.ai_mainline_router import load_cached_mainline_router

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
SYMBOL_ROLE_CACHE_DIRNAME = "symbol_role_snapshots"
SYMBOL_ROLE_CACHE_LATEST = "latest.json"
DEFAULT_CODEX_MINI_MODEL = "gpt-5.4-mini"
DEFAULT_CODEX_MINI_TIMEOUT_SECONDS = 45
CodexRefereeRunner = Callable[[Sequence[Mapping[str, Any]], str, int], Mapping[str, Any]]


CODEX_MINI_REFEREE_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decisions", "notes"],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["symbol", "final_role", "confidence", "reason", "risk_flags"],
                "properties": {
                    "symbol": {"type": "string"},
                    "final_role": {
                        "type": "string",
                        "enum": [
                            "leader",
                            "co_leader",
                            "core_midcap",
                            "best_follower",
                            "old_leader_return",
                            "follower",
                            "noise",
                        ],
                    },
                    "confidence": {
                        "type": "string",
                        "enum": ["high", "medium", "low"],
                    },
                    "reason": {"type": "string"},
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


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    return Path(runtime_root) if runtime_root is not None else DEFAULT_RUNTIME_ROOT


def get_symbol_role_cache_dir(runtime_root: str | Path | None = None) -> Path:
    return _resolve_runtime_root(runtime_root) / SYMBOL_ROLE_CACHE_DIRNAME


def _dated_cache_path(runtime_root: str | Path | None, trade_date: str) -> Path:
    return get_symbol_role_cache_dir(runtime_root) / f"{trade_date}.json"


def _latest_cache_path(runtime_root: str | Path | None) -> Path:
    return get_symbol_role_cache_dir(runtime_root) / SYMBOL_ROLE_CACHE_LATEST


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


def _confidence_rank(value: Any) -> int:
    return {"low": 1, "medium": 2, "high": 3}.get(str(value or "").strip().lower(), 0)


def _bounded_reason(value: Any, *, limit: int = 80) -> str:
    text = str(value or "").strip().replace("\n", " ")
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _normalize_candidate_features(candidate_features: Mapping[str, Any] | Sequence[Any] | None) -> dict[str, dict[str, Any]]:
    if not candidate_features:
        return {}
    normalized: dict[str, dict[str, Any]] = {}
    if isinstance(candidate_features, Mapping):
        for raw_symbol, raw_card in candidate_features.items():
            symbol = str(raw_symbol or "").strip().upper()
            if not symbol or not isinstance(raw_card, Mapping):
                continue
            normalized[symbol] = dict(raw_card)
    elif isinstance(candidate_features, Sequence) and not isinstance(candidate_features, (str, bytes)):
        for raw_card in candidate_features:
            if not isinstance(raw_card, Mapping):
                continue
            symbol = str(raw_card.get("symbol") or raw_card.get("code") or "").strip().upper()
            if not symbol:
                continue
            normalized[symbol] = dict(raw_card)
    return normalized


def _proxy_feature_card(
    *,
    rank: int,
    bucket: str,
    orderbook_support_score: float | None,
    board_profile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if bucket == "core":
        leader_score = max(58.0, 92.0 - (rank - 1) * 8.0)
        relative = max(56.0, 88.0 - (rank - 1) * 6.0)
        line_drive = max(50.0, 84.0 - (rank - 1) * 7.0)
        line_follow = max(56.0, 82.0 - (rank - 1) * 5.0)
        cumulative_turnover = max(55.0, 78.0 - (rank - 1) * 4.0)
    elif bucket == "supporting":
        leader_score = max(42.0, 70.0 - (rank - 1) * 4.0)
        relative = max(46.0, 68.0 - (rank - 1) * 3.0)
        line_drive = max(38.0, 58.0 - (rank - 1) * 2.5)
        line_follow = max(48.0, 70.0 - (rank - 1) * 2.5)
        cumulative_turnover = max(44.0, 64.0 - (rank - 1) * 2.0)
    else:
        leader_score = max(36.0, 62.0 - (rank - 1) * 5.0)
        relative = max(38.0, 58.0 - (rank - 1) * 4.0)
        line_drive = max(32.0, 48.0 - (rank - 1) * 3.0)
        line_follow = max(36.0, 55.0 - (rank - 1) * 3.0)
        cumulative_turnover = max(38.0, 54.0 - (rank - 1) * 2.0)

    card = {
        "leader_rank_within_line": rank,
        "leader_score": round(leader_score, 2),
        "relative_strength_within_line": round(relative, 2),
        "board_height": 1 if rank <= 3 else 0,
        "is_limit_up": rank == 1 and bucket == "core",
        "recent_consecutive_boards": 1 if rank <= 2 and bucket == "core" else 0,
        "period_return": round(9.0 - rank * 1.1, 2) if bucket == "core" else round(5.0 - rank * 0.6, 2),
        "cumulative_turnover": round(cumulative_turnover, 2),
        "turnover_rate": round(max(35.0, cumulative_turnover - 8.0), 2),
        "main_inflow": round(max(35.0, cumulative_turnover - 4.0), 2),
        "volume_ratio": 2.1 if bucket == "core" else 1.5,
        "orderbook_support_score": orderbook_support_score,
        "line_following_strength": round(line_follow, 2),
        "line_drive_strength": round(line_drive, 2),
        "cross_time_alive_score": 72.0 if bucket == "core" else 58.0,
        "is_first_mover_today": rank == 1 and bucket == "core",
        "is_continuation_from_yesterday": False,
        "historical_leader_flag": False,
        "historical_mainline_tags": [],
        "historical_recognition_score": 0.0,
        "return_from_old_leader_flag": False,
    }
    if board_profile:
        card.update(board_profile)
    return card


def _symbol_set_from_query(
    mainline_router_context: Mapping[str, Any],
    key: str,
) -> set[str]:
    query_results = mainline_router_context.get("query_results")
    if not isinstance(query_results, Mapping):
        return set()
    entry = query_results.get(key)
    if not isinstance(entry, Mapping):
        return set()
    return set(_dedup_symbols(entry.get("symbols")))


def _board_profile_for_symbol(
    symbol: str,
    mainline_router_context: Mapping[str, Any],
    *,
    rank: int,
    bucket: str,
) -> dict[str, Any] | None:
    query_results = mainline_router_context.get("query_results")
    if not isinstance(query_results, Mapping):
        return None
    today_limit_up = _symbol_set_from_query(mainline_router_context, "today_limit_up")
    two_board = _symbol_set_from_query(mainline_router_context, "two_board")
    three_board = _symbol_set_from_query(mainline_router_context, "three_board")
    four_board = _symbol_set_from_query(mainline_router_context, "four_board")
    prev_limit_up_red = _symbol_set_from_query(mainline_router_context, "prev_limit_up_red")
    normalized_symbol = str(symbol or "").strip().upper()
    board_height = 0
    if normalized_symbol in four_board:
        board_height = 4
    elif normalized_symbol in three_board:
        board_height = 3
    elif normalized_symbol in two_board:
        board_height = 2
    elif normalized_symbol in today_limit_up:
        board_height = 1
    is_limit_up = board_height > 0 or normalized_symbol in today_limit_up
    recent_consecutive_boards = board_height if board_height >= 2 else 1 if is_limit_up else 0
    return {
        "board_height": board_height,
        "is_limit_up": is_limit_up,
        "recent_consecutive_boards": recent_consecutive_boards,
        "is_first_mover_today": rank == 1 and bucket == "core" and is_limit_up,
        "is_continuation_from_yesterday": normalized_symbol in prev_limit_up_red,
    }


def _mapping_status_from_mainline(raw: Any) -> str:
    normalized = str(raw or "").strip().lower()
    if normalized == "full":
        return "ok"
    if normalized in {"partial", "missing"}:
        return normalized
    return "partial"


def _derive_orderbook_support(intraday_confirmation_context: Mapping[str, Any] | None) -> float | None:
    if not intraday_confirmation_context:
        return None
    input_card = intraday_confirmation_context.get("input_card") or {}
    if isinstance(input_card, Mapping):
        return (
            _safe_float(input_card.get("orderbook_support_score_1000"))
            or _safe_float(input_card.get("orderbook_support_score_0935"))
        )
    return None


def build_symbol_role_input_card(
    *,
    trade_date: str,
    mainline_router_context: Mapping[str, Any],
    intraday_confirmation_context: Mapping[str, Any] | None = None,
    candidate_features: Mapping[str, Any] | Sequence[Any] | None = None,
) -> dict[str, Any]:
    mainline = dict(mainline_router_context.get("mainline") or {})
    secondary = dict(mainline_router_context.get("secondary_mainline") or {})
    decision = dict(mainline_router_context.get("mainline_decision") or {})
    feature_overrides = _normalize_candidate_features(candidate_features)
    orderbook_support = _derive_orderbook_support(intraday_confirmation_context)

    mainline_name = str(mainline.get("sector_name") or mainline_router_context.get("mainline") or "").strip()
    runner_up_name = str(secondary.get("sector_name") or mainline_router_context.get("runner_up") or "").strip()
    core_symbols = _dedup_symbols(mainline.get("core_symbols"))
    supporting_symbols = _dedup_symbols(mainline.get("supporting_symbols"))
    runner_up_symbols = _dedup_symbols(secondary.get("core_symbols"))

    fourth_layer_decision = None
    continued_symbols: set[str] = set()
    if intraday_confirmation_context:
        fourth_layer_decision = str(intraday_confirmation_context.get("decision") or "").strip() or None
        preopen_contract = intraday_confirmation_context.get("preopen_contract") or {}
        if isinstance(preopen_contract, Mapping):
            continued_symbols.update(_dedup_symbols(preopen_contract.get("core_symbols")))

    candidate_symbols = _dedup_symbols(
        core_symbols
        + supporting_symbols
        + list(feature_overrides.keys())
        + runner_up_symbols[:2]
    )
    membership: dict[str, str] = {}
    features: dict[str, dict[str, Any]] = {}

    rank = 1
    for symbol in core_symbols:
        membership[symbol] = mainline_name or "mainline"
        features[symbol] = _proxy_feature_card(
            rank=rank,
            bucket="core",
            orderbook_support_score=orderbook_support,
            board_profile=_board_profile_for_symbol(
                symbol,
                mainline_router_context,
                rank=rank,
                bucket="core",
            ),
        )
        rank += 1

    for symbol in supporting_symbols:
        membership[symbol] = mainline_name or "mainline"
        features[symbol] = _proxy_feature_card(
            rank=rank,
            bucket="supporting",
            orderbook_support_score=orderbook_support,
            board_profile=_board_profile_for_symbol(
                symbol,
                mainline_router_context,
                rank=rank,
                bucket="supporting",
            ),
        )
        rank += 1

    runner_rank = 1
    for symbol in runner_up_symbols[:2]:
        membership.setdefault(symbol, runner_up_name or "runner_up")
        features.setdefault(
            symbol,
            _proxy_feature_card(
                rank=runner_rank,
                bucket="runner_up",
                orderbook_support_score=orderbook_support,
                board_profile=_board_profile_for_symbol(
                    symbol,
                    mainline_router_context,
                    rank=runner_rank,
                    bucket="runner_up",
                ),
            ),
        )
        runner_rank += 1

    for symbol, override in feature_overrides.items():
        membership.setdefault(symbol, str(override.get("candidate_line_membership") or override.get("line_membership") or mainline_name or "mainline"))
        base = dict(features.get(symbol) or {})
        base.update(override)
        features[symbol] = base

    for symbol in continued_symbols:
        if symbol in features:
            features[symbol]["is_continuation_from_yesterday"] = True

    assumptions: list[str] = []
    missing_fields: list[str] = []
    if not feature_overrides:
        assumptions.append("candidate_features_derived_from_mainline_router")
    elif any(symbol not in feature_overrides for symbol in candidate_symbols):
        assumptions.append("partial_candidate_features_derived_from_mainline_router")
    if not intraday_confirmation_context:
        assumptions.append("intraday_confirmation_missing")
    if not mainline_name:
        missing_fields.append("mainline")
    if not candidate_symbols:
        missing_fields.append("candidate_symbols")

    return {
        "trade_date": trade_date,
        "mainline": mainline_name,
        "runner_up": runner_up_name,
        "candidate_symbols": candidate_symbols,
        "candidate_line_membership": membership,
        "candidate_features": features,
        "mapping_status": _mapping_status_from_mainline(decision.get("mapping_status")),
        "fourth_layer_decision": fourth_layer_decision,
        "data_quality": {
            "missing_fields": missing_fields,
            "assumptions": assumptions,
        },
    }


def build_ai_symbol_role_context(result: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(result)
    role_summary = payload.get("role_summary") or {}
    data_quality = payload.get("data_quality") or {}

    lines = [
        f"交易日: {payload.get('trade_date') or '未知'}",
        f"主线/次主线: {payload.get('mainline') or '未知'} / {payload.get('runner_up') or '未知'}",
        f"第五层映射状态: {payload.get('mapping_status') or '未知'}",
        f"第四层状态: {payload.get('fourth_layer_decision') or '未接入'}",
        (
            "AI裁判策略: "
            f"{AI_REFEREE_POLICY['recommended_ai_profile']}，只裁判边界样本，"
            "不接管全量角色初判"
        ),
        "角色摘要:",
    ]
    for role in ROLE_ORDER:
        symbols = role_summary.get(role) or []
        lines.append(f"- {role}: {', '.join(symbols) or 'N/A'}")

    lines.append("个股角色:")
    for item in payload.get("symbol_roles") or []:
        evidence = "; ".join(str(entry) for entry in item.get("evidence") or [])
        risk_flags = ", ".join(str(entry) for entry in item.get("risk_flags") or [])
        lines.append(
            f"- {item.get('symbol')}: {item.get('assigned_role')} | "
            f"{item.get('confidence')} | 证据: {evidence or 'N/A'} | 风险: {risk_flags or 'N/A'}"
        )

    queue = payload.get("ai_referee_queue") or []
    if queue:
        lines.append("AI裁判队列:")
        for item in queue:
            lines.append(
                f"- {item.get('symbol')}: {item.get('reason')} | "
                f"候选角色 {', '.join(item.get('candidate_roles') or [])}"
            )
    else:
        lines.append("AI裁判队列: N/A")

    referee_result = payload.get("ai_referee_result") or {}
    if referee_result:
        lines.append(
            "本机Codex mini裁判: "
            f"{referee_result.get('status') or 'unknown'} | "
            f"model={referee_result.get('model') or 'N/A'}"
        )
        applied = referee_result.get("applied") or []
        for item in applied:
            lines.append(
                f"- {item.get('symbol')}: {item.get('previous_role')} -> "
                f"{item.get('final_role')} ({item.get('status')})"
            )

    missing_fields = data_quality.get("missing_fields") or []
    assumptions = data_quality.get("assumptions") or []
    if missing_fields or assumptions:
        lines.append("数据质量:")
        if missing_fields:
            lines.append(f"- 缺失字段: {', '.join(str(item) for item in missing_fields)}")
        if assumptions:
            lines.append(f"- 使用假设: {', '.join(str(item) for item in assumptions)}")

    payload["interface_version"] = "symbol-role-classifier/v1"
    payload["prompt_context"] = "\n".join(lines)
    return payload


def _build_codex_mini_referee_prompt(queue: Sequence[Mapping[str, Any]]) -> str:
    payload = {
        "task": "wyckoff_symbol_role_boundary_referee",
        "rules": [
            "你只做第五层个股角色边界裁判，不做选股推荐，不做主线发现。",
            "每个 symbol 只能在 candidate_roles 中选择 final_role；证据不足时保留 assigned_role_by_rules。",
            "不要调用工具，不要读取文件，不要输出散文，只输出符合 schema 的 JSON。",
            "reason 必须短，说明为什么保留或修正。",
        ],
        "boundary_cases": [
            "co_leader_vs_best_follower",
            "core_midcap_vs_follower",
            "old_leader_return_vs_strong_rebound",
        ],
        "queue": list(queue),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _run_local_codex_mini_referee(
    queue: Sequence[Mapping[str, Any]],
    model: str,
    timeout_seconds: int,
) -> Mapping[str, Any]:
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("codex CLI not found in PATH")
    if not queue:
        return {"decisions": []}

    prompt = _build_codex_mini_referee_prompt(queue)
    with tempfile.TemporaryDirectory(prefix="wyckoff-codex-mini-") as tmpdir:
        tmp_path = Path(tmpdir)
        schema_path = tmp_path / "schema.json"
        output_path = tmp_path / "last_message.json"
        schema_path.write_text(
            json.dumps(CODEX_MINI_REFEREE_OUTPUT_SCHEMA, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        command = [
            executable,
            "exec",
            "--model",
            model,
            "-c",
            'model_reasoning_effort="low"',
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
            raise RuntimeError(f"codex mini referee failed: {stderr[:500]}")
        raw_text = output_path.read_text(encoding="utf-8") if output_path.exists() else proc.stdout
    try:
        payload = json.loads(raw_text)
    except Exception as exc:
        raise RuntimeError(f"codex mini referee returned invalid JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise RuntimeError("codex mini referee returned non-object JSON")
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
        role = str(item.get("final_role") or "").strip()
        if not symbol or role not in ROLE_ORDER:
            continue
        confidence = str(item.get("confidence") or "medium").strip().lower()
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        decisions[symbol] = {
            "symbol": symbol,
            "final_role": role,
            "confidence": confidence,
            "reason": str(item.get("reason") or "").strip(),
            "risk_flags": _dedup_texts(
                item.get("risk_flags")
                if isinstance(item.get("risk_flags"), Sequence)
                and not isinstance(item.get("risk_flags"), (str, bytes))
                else []
            ),
        }
    return decisions


def _apply_codex_mini_referee_result(
    result: dict[str, Any],
    payload: Mapping[str, Any],
    *,
    model: str,
) -> dict[str, Any]:
    updated = copy.deepcopy(result)
    decisions = _normalize_referee_decisions(payload)
    applied: list[dict[str, Any]] = []

    for item in updated.get("symbol_roles") or []:
        symbol = str(item.get("symbol") or "").strip().upper()
        decision = decisions.get(symbol)
        ai_referee = item.get("ai_referee")
        if not isinstance(ai_referee, dict):
            continue
        candidate_roles = [str(role) for role in ai_referee.get("candidate_roles") or []]
        if not decision:
            if ai_referee.get("required"):
                ai_referee["status"] = "no_decision"
                item["risk_flags"] = _dedup_texts(list(item.get("risk_flags") or []) + ["ai_referee_failed"])
            continue
        final_role = decision["final_role"]
        if final_role not in candidate_roles:
            ai_referee["status"] = "invalid_decision"
            ai_referee["verdict"] = decision
            item["risk_flags"] = _dedup_texts(list(item.get("risk_flags") or []) + ["ai_referee_failed"])
            continue

        previous_role = str(item.get("assigned_role") or "")
        item["assigned_role"] = final_role
        item["assigned_role_label"] = {
            "leader": "龙头",
            "co_leader": "准龙头",
            "core_midcap": "最强中军",
            "best_follower": "最强补涨",
            "old_leader_return": "老龙回流",
            "follower": "跟风",
            "noise": "杂毛",
        }[final_role]
        if _confidence_rank(decision["confidence"]) >= _confidence_rank(item.get("confidence")):
            item["confidence"] = decision["confidence"]
            item["confidence_label"] = {"high": "高", "medium": "中", "low": "低"}[decision["confidence"]]
        item["evidence"] = _dedup_texts(
            list(item.get("evidence") or [])
            + ([f"codex_mini_referee={_bounded_reason(decision.get('reason'))}"] if decision.get("reason") else [])
        )[:5]
        item["risk_flags"] = _dedup_texts(
            list(item.get("risk_flags") or [])
            + list(decision.get("risk_flags") or [])
            + ["ai_referee_applied"]
        )
        ai_referee["status"] = "applied" if final_role != previous_role else "kept_rule_role"
        ai_referee["provider"] = "local_codex_cli"
        ai_referee["model"] = model
        ai_referee["verdict"] = decision
        applied.append(
            {
                "symbol": symbol,
                "previous_role": previous_role,
                "final_role": final_role,
                "status": ai_referee["status"],
            }
        )

    role_summary = {role: [] for role in ROLE_ORDER}
    for item in updated.get("symbol_roles") or []:
        role = str(item.get("assigned_role") or "")
        symbol = str(item.get("symbol") or "").strip().upper()
        if role in role_summary and symbol:
            role_summary[role].append(symbol)
    updated["role_summary"] = role_summary
    updated["ai_referee_result"] = {
        "enabled": True,
        "provider": "local_codex_cli",
        "model": model,
        "status": "completed",
        "applied": applied,
        "raw_decisions": list(decisions.values()),
    }
    return updated


def apply_codex_mini_referee(
    result: dict[str, Any],
    *,
    model: str | None = None,
    timeout_seconds: int = DEFAULT_CODEX_MINI_TIMEOUT_SECONDS,
    runner: CodexRefereeRunner | None = None,
) -> dict[str, Any]:
    resolved_model = model or os.environ.get("WYCKOFF_CODEX_MINI_MODEL") or DEFAULT_CODEX_MINI_MODEL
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
        payload = (runner or _run_local_codex_mini_referee)(queue, resolved_model, timeout_seconds)
        return _apply_codex_mini_referee_result(result, payload, model=resolved_model)
    except Exception as exc:
        updated = copy.deepcopy(result)
        for item in updated.get("symbol_roles") or []:
            ai_referee = item.get("ai_referee")
            if isinstance(ai_referee, dict) and ai_referee.get("required"):
                ai_referee["status"] = "failed"
                ai_referee["provider"] = "local_codex_cli"
                ai_referee["model"] = resolved_model
                ai_referee["error"] = str(exc)
                item["risk_flags"] = _dedup_texts(list(item.get("risk_flags") or []) + ["ai_referee_failed"])
        updated["ai_referee_result"] = {
            "enabled": True,
            "provider": "local_codex_cli",
            "model": resolved_model,
            "status": "failed",
            "error": str(exc),
            "applied": [],
        }
        return updated


def load_cached_symbol_roles(
    runtime_root: str | Path | None = None,
    *,
    trade_date: str | None = None,
) -> dict[str, Any] | None:
    path = _dated_cache_path(runtime_root, trade_date) if trade_date else _latest_cache_path(runtime_root)
    payload = _load_json(path)
    if not payload:
        return None
    return build_ai_symbol_role_context(payload)


def write_cached_symbol_roles(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    trade_date = str(result.get("trade_date") or "").strip()
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入 symbol role 缓存")
    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    cache_dir = get_symbol_role_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / SYMBOL_ROLE_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def collect_symbol_roles(
    *,
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    mainline_router_context: Mapping[str, Any] | None = None,
    intraday_confirmation_context: Mapping[str, Any] | None = None,
    candidate_features: Mapping[str, Any] | Sequence[Any] | None = None,
    input_card: Mapping[str, Any] | None = None,
    use_codex_mini_referee: bool = False,
    codex_model: str | None = None,
    codex_timeout_seconds: int = DEFAULT_CODEX_MINI_TIMEOUT_SECONDS,
    codex_referee_runner: CodexRefereeRunner | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    resolved_trade_date = trade_date or datetime.now().astimezone().date().isoformat()
    runtime_root = _resolve_runtime_root(runtime_root)
    if input_card is None:
        mainline_router_context = mainline_router_context or load_cached_mainline_router(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        intraday_confirmation_context = intraday_confirmation_context or load_cached_intraday_confirmation(
            runtime_root=runtime_root,
            trade_date=resolved_trade_date,
        )
        if not mainline_router_context:
            raise ValueError("缺少第三层缓存，无法构建第五层个股角色识别")
        input_card = build_symbol_role_input_card(
            trade_date=resolved_trade_date,
            mainline_router_context=mainline_router_context,
            intraday_confirmation_context=intraday_confirmation_context,
            candidate_features=candidate_features,
        )

    report = classify_symbol_roles(input_card)
    if use_codex_mini_referee:
        report = apply_codex_mini_referee(
            report,
            model=codex_model,
            timeout_seconds=codex_timeout_seconds,
            runner=codex_referee_runner,
        )
    else:
        report["ai_referee_result"] = {
            "enabled": False,
            "provider": "local_codex_cli",
            "model": codex_model or os.environ.get("WYCKOFF_CODEX_MINI_MODEL") or DEFAULT_CODEX_MINI_MODEL,
            "status": "disabled",
            "applied": [],
        }
    context = build_ai_symbol_role_context(report)
    if persist:
        write_cached_symbol_roles(context, runtime_root=runtime_root)
    return context


__all__ = [
    "DEFAULT_CODEX_MINI_MODEL",
    "DEFAULT_CODEX_MINI_TIMEOUT_SECONDS",
    "SYMBOL_ROLE_CACHE_DIRNAME",
    "SYMBOL_ROLE_CACHE_LATEST",
    "apply_codex_mini_referee",
    "build_ai_symbol_role_context",
    "build_symbol_role_input_card",
    "collect_symbol_roles",
    "get_symbol_role_cache_dir",
    "load_cached_symbol_roles",
    "write_cached_symbol_roles",
]
