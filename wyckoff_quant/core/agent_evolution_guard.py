from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.agent_class_registry import (
    AGENT_REGISTRY,
    build_legacy_id_map,
)


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,79}$")
MAX_ACTIVE_SHADOWS_PER_AGENT = 3


@dataclass(frozen=True)
class OverrideRule:
    kind: str
    min_value: float
    max_value: float


@dataclass(frozen=True)
class EvolutionValidationResult:
    accepted: bool
    sanitized: dict[str, Any] | None
    errors: tuple[str, ...]
    decision: str


SAFE_CONFIG_OVERRIDES: dict[str, dict[str, OverrideRule]] = {
    "wyckoff": {
        "top_n": OverrideRule("int", 1, 20),
        "backup_count": OverrideRule("int", 0, 8),
        "open_local_score_threshold": OverrideRule("float", 0.5, 12.0),
        "open_buy_required_extra_hits": OverrideRule("int", 0, 8),
    },
    "chan": {
        "prefilter_top_n": OverrideRule("int", 1, 30),
        "open_total_threshold": OverrideRule("float", 50.0, 100.0),
    },
    "wkfnew": {
        "min_total_hits": OverrideRule("int", 1, 8),
        "top_n": OverrideRule("int", 1, 20),
        "review_top_n": OverrideRule("int", 1, 12),
        "open_score_threshold": OverrideRule("float", 60.0, 110.0),
    },
    "duanxian-king": {
        "top_n": OverrideRule("int", 1, 20),
        "review_top_n": OverrideRule("int", 1, 12),
        "open_score_threshold": OverrideRule("float", 70.0, 110.0),
    },
    "chain": {
        "max_narratives": OverrideRule("int", 1, 6),
        "max_candidates_per_narrative": OverrideRule("int", 1, 8),
        "open_confidence_threshold": OverrideRule("float", 0.5, 0.98),
    },
    "pankou": {
        "top_n": OverrideRule("int", 1, 20),
        "review_top_n": OverrideRule("int", 1, 12),
        "buy_threshold": OverrideRule("float", 45.0, 95.0),
        "watch_threshold": OverrideRule("float", 20.0, 80.0),
        "exclude_threshold": OverrideRule("float", 5.0, 70.0),
        "max_risk_count": OverrideRule("int", 1, 8),
        "evidence_min_count": OverrideRule("int", 0, 6),
    },
    "zihan": {
        "selection_pool_size": OverrideRule("int", 3, 30),
        "review_top_n": OverrideRule("int", 1, 12),
        "buy_position_pct": OverrideRule("float", 0.02, 0.2),
        "review_gap_limit_pct": OverrideRule("float", 0.5, 8.0),
    },
}


def _registry_by_id() -> dict[str, Any]:
    return {spec.agent_id: spec for spec in AGENT_REGISTRY}


def canonical_agent_id(agent_id: str) -> str:
    raw = str(agent_id or "").strip()
    return build_legacy_id_map().get(raw, raw)


def is_branchable_main_agent(agent_id: str) -> bool:
    spec = _registry_by_id().get(canonical_agent_id(agent_id))
    return bool(spec and spec.can_branch and int(spec.generation or 0) == 0)


def _safe_text(value: Any, *, max_len: int = 240) -> str:
    text = str(value or "").strip()
    return text[:max_len]


def _sanitize_value(key: str, value: Any, rule: OverrideRule) -> tuple[Any | None, str | None]:
    if isinstance(value, bool):
        return None, f"{key} must be numeric, got bool"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None, f"{key} must be numeric"
    if numeric < rule.min_value or numeric > rule.max_value:
        return None, (
            f"{key}={numeric:g} outside safe range "
            f"{rule.min_value:g}..{rule.max_value:g}"
        )
    if rule.kind == "int":
        if not numeric.is_integer():
            return None, f"{key} must be an integer"
        return int(numeric), None
    return round(float(numeric), 4), None


def validate_shadow_experiment_spec(
    owner_agent_id: str,
    spec: Mapping[str, Any],
    *,
    started_at: str | None = None,
) -> EvolutionValidationResult:
    owner_id = canonical_agent_id(owner_agent_id)
    errors: list[str] = []
    if not is_branchable_main_agent(owner_id):
        errors.append(f"{owner_id} is not a branchable generation-0 agent")

    base_id = canonical_agent_id(str(spec.get("base_agent_id") or owner_id))
    if base_id != owner_id:
        errors.append(f"base_agent_id must equal owner agent {owner_id}")

    if bool(spec.get("requires_approval")):
        errors.append("requires_approval=true specs must stay in proposal review")

    shadow_id = str(spec.get("shadow_agent_id") or spec.get("experiment_id") or "").strip()
    if not shadow_id:
        errors.append("shadow_agent_id is required")
    elif not _SAFE_ID_RE.match(shadow_id) or "/" in shadow_id or "\\" in shadow_id or ".." in shadow_id:
        errors.append(f"unsafe shadow_agent_id: {shadow_id!r}")
    elif shadow_id == owner_id:
        errors.append("shadow_agent_id must differ from owner agent")

    config = spec.get("config_overrides") or {}
    if not isinstance(config, Mapping):
        errors.append("config_overrides must be an object")
        config = {}
    if not config:
        errors.append("config_overrides must not be empty")

    rules = SAFE_CONFIG_OVERRIDES.get(owner_id, {})
    sanitized_config: dict[str, Any] = {}
    for key, value in dict(config).items():
        if key not in rules:
            errors.append(f"config override {key!r} is not allowed for {owner_id}")
            continue
        sanitized_value, error = _sanitize_value(key, value, rules[key])
        if error:
            errors.append(error)
        else:
            sanitized_config[key] = sanitized_value

    trial_days = int(spec.get("trial_days_required") or 14)
    if trial_days < 5 or trial_days > 90:
        errors.append("trial_days_required must be between 5 and 90")

    try:
        retire_floor = float(spec.get("retire_if_win_rate_below", 0.35))
    except (TypeError, ValueError):
        retire_floor = 0.35
        errors.append("retire_if_win_rate_below must be numeric")
    if retire_floor < 0.0 or retire_floor > 0.8:
        errors.append("retire_if_win_rate_below must be between 0.0 and 0.8")

    if errors:
        return EvolutionValidationResult(
            accepted=False,
            sanitized=None,
            errors=tuple(errors),
            decision="reject",
        )

    sanitized = {
        "shadow_agent_id": shadow_id,
        "base_agent_id": owner_id,
        "summary": _safe_text(spec.get("summary")),
        "trial_days_required": trial_days,
        "retire_if_win_rate_below": round(retire_floor, 4),
        "config_overrides": sanitized_config,
        "started_at": str(spec.get("started_at") or started_at or ""),
        "retired": bool(spec.get("retired", False)),
    }
    display_name = _safe_text(spec.get("display_name"))
    if display_name:
        sanitized["display_name"] = display_name
    return EvolutionValidationResult(
        accepted=True,
        sanitized=sanitized,
        errors=(),
        decision="auto_apply_shadow",
    )


def merge_valid_shadow_specs(
    owner_agent_id: str,
    existing_specs: Sequence[Mapping[str, Any]],
    new_specs: Sequence[Mapping[str, Any]],
    *,
    started_at: str,
    max_active: int = MAX_ACTIVE_SHADOWS_PER_AGENT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    existing_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    rejections: list[dict[str, Any]] = []
    for spec in existing_specs:
        shadow_id = str(spec.get("shadow_agent_id") or spec.get("experiment_id") or "").strip()
        if not shadow_id or shadow_id in existing_by_id:
            continue
        result = validate_shadow_experiment_spec(owner_agent_id, spec)
        if not result.accepted or result.sanitized is None:
            rejections.append({"spec": dict(spec), "errors": list(result.errors)})
            continue
        existing_by_id[shadow_id] = result.sanitized
        ordered_ids.append(shadow_id)

    for raw_spec in new_specs:
        if not isinstance(raw_spec, Mapping):
            rejections.append({"spec": repr(raw_spec), "errors": ["spec must be an object"]})
            continue
        shadow_id = str(raw_spec.get("shadow_agent_id") or raw_spec.get("experiment_id") or "").strip()
        base = existing_by_id.get(shadow_id, {})
        candidate = {**base, **dict(raw_spec)}
        result = validate_shadow_experiment_spec(
            owner_agent_id,
            candidate,
            started_at=base.get("started_at") or started_at,
        )
        if not result.accepted or result.sanitized is None:
            rejections.append({"spec": dict(raw_spec), "errors": list(result.errors)})
            continue
        if shadow_id not in existing_by_id:
            ordered_ids.append(shadow_id)
        existing_by_id[shadow_id] = result.sanitized

    merged = [existing_by_id[shadow_id] for shadow_id in ordered_ids if shadow_id in existing_by_id]
    active_count = 0
    limited: list[dict[str, Any]] = []
    for spec in merged:
        if spec.get("retired"):
            limited.append(spec)
            continue
        if active_count >= max_active:
            rejected = dict(spec)
            rejections.append(
                {
                    "spec": rejected,
                    "errors": [f"active shadow limit exceeded: {max_active}"],
                }
            )
            continue
        active_count += 1
        limited.append(spec)
    return limited, rejections


def classify_evolution_write(
    path: str | Path,
    *,
    runtime_root: str | Path,
    agent_id: str,
) -> str:
    target = Path(path).resolve()
    runtime = Path(runtime_root).resolve()
    agent = canonical_agent_id(agent_id)
    try:
        relative = target.relative_to(runtime)
    except ValueError:
        return "forbidden"

    parts = relative.parts
    if len(parts) >= 2 and parts[0] == "agent_skills" and parts[1] == agent:
        return "auto_runtime_memory"
    if (
        len(parts) >= 4
        and parts[0] == "selection_agents"
        and parts[1] == "agents"
        and parts[2] == agent
        and parts[3] == "active_experiments.json"
    ):
        return "auto_shadow_config"
    if len(parts) >= 2 and parts[0] in {"branch_proposals", "agent_evolution_proposals"}:
        return "proposal_only"
    return "forbidden"
