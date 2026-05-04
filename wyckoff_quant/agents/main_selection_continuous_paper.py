"""Continuous paper migration foundation for main-selection actors.

This module is intentionally non-destructive.  It can build a new isolated
continuous-paper state from the existing paper ledger, but it does not delete or
mutate the legacy five-phase runtime.
"""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import tarfile
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from wyckoff_quant.agents.agent_class_registry import (
    AGENT_REGISTRY,
    AgentSpec,
    build_legacy_id_map,
)
from wyckoff_quant.core.paper_trading_engine import (
    DEFAULT_CONSTRAINTS,
    DEFAULT_INITIAL_CASH,
    DEFAULT_PRICING,
    PaperTradingEngine,
)
from wyckoff_quant.data.a_share_quote_provider import normalize_a_share_symbol


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONTINUOUS_PAPER_ROOT = REPO_ROOT / "runtime" / "continuous_paper_trading"
DEFAULT_CONTINUOUS_PAPER_STATE_PATH = DEFAULT_CONTINUOUS_PAPER_ROOT / "state.json"
DEFAULT_TDX_KLINE_ROOT = REPO_ROOT / "runtime" / "market_cache" / "tdx" / "kline"
DEFAULT_BACKUP_ROOT = REPO_ROOT.parent / "backups"

CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION = (
    "main-selection-continuous-actor-manifest/v1"
)
CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION = (
    "main-selection-continuous-paper-history/v1"
)
CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION = (
    "main-selection-live-execution-record/v1"
)
CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION = (
    "main-selection-continuous-paper-migration/v1"
)
CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION = (
    "main-selection-continuous-paper-execution/v1"
)
CONTINUOUS_PAPER_STATE_VERSION = "continuous-paper-trading-store/v1"
LEGACY_PROJECT_ARCHIVE_INTERFACE_VERSION = "wyckoff-legacy-project-archive/v1"

IDEMPOTENCY_SCOPE_REQUIRED = [
    "account_id",
    "agent_id",
    "symbol",
    "side",
    "entry_plan",
    "source_decision_ref",
    "decision_revision",
    "trade_date",
    "time_bucket",
]
LIVE_ACTIVATION_BLOCKERS = [
    "missing_reviewed_live_executor",
    "missing_broker_adapter",
    "missing_user_approval",
    "missing_live_account_mapping",
    "missing_runtime_kill_switch_enforcement",
    "missing_full_order_idempotency",
]
SENSITIVE_ARCHIVE_NAMES = {".env", ".env.local", ".envrc", ".git-credentials", "credentials"}
SENSITIVE_ARCHIVE_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".token"}
SENSITIVE_ARCHIVE_PARTS = {
    "secret",
    "secrets",
    ".secrets",
    "credentials",
    "private_keys",
    ".ssh",
    ".aws",
}
SENSITIVE_ARCHIVE_PREFIXES = (".env.", "id_rsa", "id_ed25519")


def _now_iso(now: str | datetime | None = None) -> str:
    if isinstance(now, datetime):
        return now.astimezone().isoformat(timespec="seconds")
    if now:
        return str(now)
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _date_from_bar(bar: Any) -> str:
    if not isinstance(bar, Mapping):
        return ""
    value = str(bar.get("date") or bar.get("trade_date") or "").strip()
    if not value:
        return ""
    try:
        datetime.fromisoformat(value)
    except ValueError:
        try:
            datetime.strptime(value, "%Y%m%d")
        except ValueError:
            return ""
        return f"{value[:4]}-{value[4:6]}-{value[6:8]}"
    return value[:10]


def _clean_text(value: Any, *, limit: int = 160) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text[:limit]


def _stable_key_payload(payload: Mapping[str, Any]) -> str:
    return json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _scope_idempotency_key(scope: Mapping[str, Any]) -> str:
    return "cpaper_" + hashlib.sha256(
        _stable_key_payload(scope).encode("utf-8")
    ).hexdigest()


def _canonical_symbol(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        return normalize_a_share_symbol(raw)[2]
    except ValueError:
        return raw.upper()


def _main_agent_specs(
    agent_specs: Sequence[AgentSpec] | None = None,
    *,
    include_shadow: bool = False,
) -> list[AgentSpec]:
    specs = list(agent_specs or AGENT_REGISTRY)
    if include_shadow:
        return specs
    return [spec for spec in specs if int(spec.generation or 0) == 0]


def _empty_strategy_from_actor(actor: Mapping[str, Any], *, now: str) -> dict[str, Any]:
    agent_id = str(actor.get("agent_id") or actor.get("actor_id") or "").strip()
    display_name = str(actor.get("display_name") or agent_id).strip() or agent_id
    mechanism = str(actor.get("mechanism") or agent_id).strip() or agent_id
    initial_cash = float(actor.get("initial_cash") or DEFAULT_INITIAL_CASH)
    return {
        "strategy_id": agent_id,
        "display_name": display_name,
        "mechanism": mechanism,
        "initial_cash": round(initial_cash, 2),
        "cash": round(initial_cash, 2),
        "realized_pnl": 0.0,
        "fees_paid": 0.0,
        "positions": {},
        "orders": [],
        "metadata": {
            "continuous_paper_migration": {
                "status": "initialized_empty_account",
                "legacy_account_present": False,
                "preserves_legacy_trading_logic": True,
            }
        },
        "constraints": dict(DEFAULT_CONSTRAINTS),
        "pricing": dict(DEFAULT_PRICING),
        "created_at": now,
        "updated_at": now,
    }


def _strategy_copy_for_continuous_paper(
    strategy: Mapping[str, Any],
    *,
    actor: Mapping[str, Any],
    legacy_account_id: str,
    now: str,
) -> dict[str, Any]:
    copied = copy.deepcopy(dict(strategy))
    agent_id = str(actor.get("agent_id") or actor.get("actor_id") or "").strip()
    copied["strategy_id"] = agent_id
    copied["display_name"] = str(
        copied.get("display_name") or actor.get("display_name") or agent_id
    )
    copied["mechanism"] = str(
        copied.get("mechanism") or actor.get("mechanism") or agent_id
    )
    copied.setdefault("positions", {})
    copied.setdefault("orders", [])
    copied.setdefault("constraints", dict(DEFAULT_CONSTRAINTS))
    copied.setdefault("pricing", dict(DEFAULT_PRICING))
    copied.setdefault("initial_cash", DEFAULT_INITIAL_CASH)
    copied.setdefault("cash", copied.get("initial_cash") or DEFAULT_INITIAL_CASH)
    copied.setdefault("realized_pnl", 0.0)
    copied.setdefault("fees_paid", 0.0)
    metadata = dict(copied.get("metadata") or {})
    metadata["continuous_paper_migration"] = {
        "status": "imported_existing_account",
        "legacy_account_present": True,
        "legacy_account_id": str(legacy_account_id or agent_id),
        "preserves_legacy_trading_logic": True,
        "imported_at": now,
    }
    copied["metadata"] = metadata
    copied["updated_at"] = str(copied.get("updated_at") or now)
    return copied


def build_main_strategy_actor_manifest(
    *,
    agent_specs: Sequence[AgentSpec] | None = None,
    include_shadow: bool = False,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Build the canonical main-strategy to continuous-actor mapping."""

    generated_at = _now_iso(now)
    actors: list[dict[str, Any]] = []
    for spec in _main_agent_specs(agent_specs, include_shadow=include_shadow):
        actors.append(
            {
                "actor_id": spec.agent_id,
                "agent_id": spec.agent_id,
                "display_name": spec.display_name,
                "agent_class": spec.agent_class,
                "mechanism": spec.mechanism,
                "generation": int(spec.generation or 0),
                "legacy_account_ids": list(spec.legacy_ids),
                "can_branch": bool(spec.can_branch),
                "continuous_actor_status": "legacy_logic_adapter",
                "legacy_phase_fallback_enabled": True,
                "preserves_legacy_trading_logic": True,
                "continuous_paper_account_id": spec.agent_id,
                "paper_state_scope": "isolated_continuous_paper_state",
                "live_execution_status": "record_only",
            }
        )
    return {
        "interface_version": CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION,
        "generated_at": generated_at,
        "actor_count": len(actors),
        "include_shadow": bool(include_shadow),
        "actors": actors,
    }


def build_deferred_live_execution_record(
    *,
    now: str | datetime | None = None,
    required_future_prd: str = "continuous-live-execution-entry",
    required_feature_flag: str = "enable_live_execution",
) -> dict[str, Any]:
    """Return a record-only live execution backlog.

    The record is deliberately not an adapter and not an execution entry.
    """

    return {
        "interface_version": CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION,
        "generated_at": _now_iso(now),
        "status": "record_only",
        "execution_authorized": False,
        "live_execution_enabled": False,
        "broker_adapter": "none",
        "live_state_path": "not_created",
        "paper_live_shared_state": False,
        "required_future_prd": required_future_prd,
        "required_feature_flag": required_feature_flag,
        "kill_switch_required": True,
        "idempotency_scope_required": list(IDEMPOTENCY_SCOPE_REQUIRED),
        "activation_blockers": list(LIVE_ACTIVATION_BLOCKERS),
    }


def _sanitize_live_execution_record(
    live_execution_record: Mapping[str, Any] | None,
    *,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Force live execution to stay a record-only backlog."""

    supplied = dict(live_execution_record or {})
    record = build_deferred_live_execution_record(
        now=supplied.get("generated_at") or now,
        required_future_prd=str(
            supplied.get("required_future_prd") or "continuous-live-execution-entry"
        ),
        required_feature_flag=str(
            supplied.get("required_feature_flag") or "enable_live_execution"
        ),
    )
    blockers = list(record["activation_blockers"])
    supplied_blockers = supplied.get("activation_blockers")
    if isinstance(supplied_blockers, Sequence) and not isinstance(
        supplied_blockers, (str, bytes)
    ):
        for blocker in supplied_blockers:
            text = str(blocker or "").strip()
            if text and text not in blockers:
                blockers.append(text)
    record["activation_blockers"] = blockers
    return record


def build_historical_data_manifest(
    *,
    kline_root: str | Path = DEFAULT_TDX_KLINE_ROOT,
    scan_limit: int | None = None,
    now: str | datetime | None = None,
    disabled: bool = False,
) -> dict[str, Any]:
    """Scan local TDX kline cache and build a path-free history manifest."""

    generated_at = _now_iso(now)
    if disabled:
        return {
            "interface_version": CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION,
            "generated_at": generated_at,
            "status": "disabled",
            "source_type": "tdx_kline_cache",
            "schema": "tdx-kline-bars/v1",
            "symbols_loaded": 0,
            "bars_loaded": 0,
            "invalid_file_count": 0,
            "date_range": {"start": "", "end": ""},
            "sample_symbols": [],
            "storage_mode": "referenced_cache_manifest",
            "bars_copied_into_ledger": False,
        }
    root = Path(kline_root)
    if not root.exists():
        return {
            "interface_version": CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION,
            "generated_at": generated_at,
            "status": "missing",
            "source_type": "tdx_kline_cache",
            "schema": "tdx-kline-bars/v1",
            "symbols_loaded": 0,
            "bars_loaded": 0,
            "invalid_file_count": 0,
            "date_range": {"start": "", "end": ""},
            "sample_symbols": [],
            "storage_mode": "referenced_cache_manifest",
            "bars_copied_into_ledger": False,
        }

    symbols_loaded = 0
    bars_loaded = 0
    invalid_file_count = 0
    start_date = ""
    end_date = ""
    sample_symbols: list[str] = []
    files = sorted(path for path in root.glob("*.json") if path.is_file())
    if scan_limit is not None:
        files = files[: max(int(scan_limit), 0)]
    for path in files:
        symbol = path.stem
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            invalid_file_count += 1
            continue
        bars = payload.get("bars") if isinstance(payload, Mapping) else None
        if not isinstance(bars, list):
            invalid_file_count += 1
            continue
        symbols_loaded += 1
        bars_loaded += len(bars)
        if len(sample_symbols) < 5:
            sample_symbols.append(symbol)
        dates = [_date_from_bar(bar) for bar in bars]
        dates = [date for date in dates if date]
        if dates:
            local_start = min(dates)
            local_end = max(dates)
            start_date = local_start if not start_date else min(start_date, local_start)
            end_date = local_end if not end_date else max(end_date, local_end)

    return {
        "interface_version": CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION,
        "generated_at": generated_at,
        "status": "loaded" if symbols_loaded else "empty",
        "source_type": "tdx_kline_cache",
        "schema": "tdx-kline-bars/v1",
        "symbols_loaded": symbols_loaded,
        "bars_loaded": bars_loaded,
        "invalid_file_count": invalid_file_count,
        "date_range": {"start": start_date, "end": end_date},
        "sample_symbols": sample_symbols,
        "storage_mode": "referenced_cache_manifest",
        "bars_copied_into_ledger": False,
    }


def build_continuous_paper_state_from_legacy(
    legacy_state: Mapping[str, Any] | None,
    *,
    actor_manifest: Mapping[str, Any] | None = None,
    historical_data_manifest: Mapping[str, Any] | None = None,
    live_execution_record: Mapping[str, Any] | None = None,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Build an isolated continuous-paper state without mutating legacy state."""

    generated_at = _now_iso(now)
    manifest = dict(actor_manifest or build_main_strategy_actor_manifest(now=generated_at))
    history = dict(
        historical_data_manifest
        or build_historical_data_manifest(now=generated_at, scan_limit=0)
    )
    live_record = _sanitize_live_execution_record(
        live_execution_record,
        now=generated_at,
    )
    legacy = dict(legacy_state or {})
    legacy_strategies = (
        legacy.get("strategies") if isinstance(legacy.get("strategies"), Mapping) else {}
    )
    actors = [
        actor for actor in manifest.get("actors") or [] if isinstance(actor, Mapping)
    ]
    target_ids: set[str] = set()
    strategies: dict[str, dict[str, Any]] = {}
    imported: list[str] = []
    initialized: list[str] = []
    legacy_aliases = build_legacy_id_map()
    for actor in actors:
        agent_id = str(actor.get("agent_id") or actor.get("actor_id") or "").strip()
        if not agent_id:
            continue
        lookup_ids = [agent_id]
        for legacy_id in actor.get("legacy_account_ids") or []:
            legacy_text = str(legacy_id or "").strip()
            if legacy_text and legacy_text not in lookup_ids:
                lookup_ids.append(legacy_text)
        for legacy_id, canonical_id in legacy_aliases.items():
            if canonical_id == agent_id and legacy_id not in lookup_ids:
                lookup_ids.append(legacy_id)
        target_ids.update(lookup_ids)
        legacy_account_id = ""
        legacy_strategy = None
        for lookup_id in lookup_ids:
            candidate = legacy_strategies.get(lookup_id)
            if isinstance(candidate, Mapping):
                legacy_account_id = lookup_id
                legacy_strategy = candidate
                break
        if isinstance(legacy_strategy, Mapping):
            strategies[agent_id] = _strategy_copy_for_continuous_paper(
                legacy_strategy,
                actor=actor,
                legacy_account_id=legacy_account_id,
                now=generated_at,
            )
            imported.append(agent_id)
        else:
            strategies[agent_id] = _empty_strategy_from_actor(actor, now=generated_at)
            initialized.append(agent_id)

    skipped_legacy_strategy_ids = sorted(
        str(strategy_id)
        for strategy_id in legacy_strategies.keys()
        if str(strategy_id) not in target_ids
    )
    return {
        "store_version": CONTINUOUS_PAPER_STATE_VERSION,
        "created_at": str(legacy.get("created_at") or generated_at),
        "updated_at": generated_at,
        "execution_mode": "paper",
        "legacy_phase_fallback_enabled": True,
        "preserves_legacy_trading_logic": True,
        "live_execution_enabled": False,
        "source_legacy_store": {
            "store_version": legacy.get("store_version"),
            "strategy_count": len(legacy_strategies),
        },
        "migration": {
            "interface_version": CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION,
            "generated_at": generated_at,
            "status": "ready",
            "imported_strategy_count": len(imported),
            "initialized_strategy_count": len(initialized),
            "skipped_legacy_strategy_count": len(skipped_legacy_strategy_ids),
            "imported_strategy_ids": imported,
            "initialized_strategy_ids": initialized,
            "skipped_legacy_strategy_ids": skipped_legacy_strategy_ids,
        },
        "actor_manifest": manifest,
        "historical_data": history,
        "live_execution_record": live_record,
        "strategies": strategies,
    }


def build_continuous_paper_migration_plan(
    legacy_state: Mapping[str, Any] | None = None,
    *,
    actor_manifest: Mapping[str, Any] | None = None,
    historical_data_manifest: Mapping[str, Any] | None = None,
    live_execution_record: Mapping[str, Any] | None = None,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Return a compact operator-facing plan for the migration."""

    state = build_continuous_paper_state_from_legacy(
        legacy_state,
        actor_manifest=actor_manifest,
        historical_data_manifest=historical_data_manifest,
        live_execution_record=live_execution_record,
        now=now,
    )
    migration = dict(state.get("migration") or {})
    history = dict(state.get("historical_data") or {})
    live_record = _sanitize_live_execution_record(
        state.get("live_execution_record")
        if isinstance(state.get("live_execution_record"), Mapping)
        else None,
        now=state.get("updated_at"),
    )
    return {
        "interface_version": CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION,
        "generated_at": migration.get("generated_at") or state.get("updated_at"),
        "status": "ready",
        "actor_count": (state.get("actor_manifest") or {}).get("actor_count") or 0,
        "imported_strategy_count": migration.get("imported_strategy_count") or 0,
        "initialized_strategy_count": migration.get("initialized_strategy_count") or 0,
        "skipped_legacy_strategy_count": (
            migration.get("skipped_legacy_strategy_count") or 0
        ),
        "imported_strategy_ids": migration.get("imported_strategy_ids") or [],
        "initialized_strategy_ids": migration.get("initialized_strategy_ids") or [],
        "skipped_legacy_strategy_ids": migration.get("skipped_legacy_strategy_ids") or [],
        "history_status": history.get("status") or "unknown",
        "history_symbols_loaded": history.get("symbols_loaded") or 0,
        "history_bars_loaded": history.get("bars_loaded") or 0,
        "history_date_range": history.get("date_range") or {"start": "", "end": ""},
        "live_execution_status": live_record.get("status") or "record_only",
        "live_execution_enabled": bool(live_record.get("live_execution_enabled")),
        "live_activation_blockers": live_record.get("activation_blockers") or [],
        "preserves_legacy_trading_logic": True,
        "legacy_phase_fallback_enabled": True,
        "web_out_of_scope": True,
    }


def write_continuous_paper_state(
    state: Mapping[str, Any],
    *,
    state_path: str | Path = DEFAULT_CONTINUOUS_PAPER_STATE_PATH,
) -> dict[str, Any]:
    """Persist a continuous-paper state atomically and return a path-free summary."""

    target = Path(state_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_fd, temp_path = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(state), ensure_ascii=False, indent=2))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    strategies = state.get("strategies") if isinstance(state.get("strategies"), Mapping) else {}
    return {
        "interface_version": CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION,
        "persisted": True,
        "state_ref": "continuous_paper_trading_state",
        "strategy_count": len(strategies),
        "store_version": state.get("store_version"),
    }


def _paper_side_from_request(request: Mapping[str, Any]) -> str:
    side = str(request.get("side") or "").strip().lower()
    if side in {"buy", "sell"}:
        return side
    entry_plan = str(request.get("entry_plan") or "").strip().lower()
    if entry_plan in {"buy_now", "buy_before_close", "buy_at_open"}:
        return "buy"
    return ""


def _idempotency_scope_from_request(request: Mapping[str, Any]) -> dict[str, str]:
    side = _paper_side_from_request(request)
    account_id = str(
        request.get("account_id") or request.get("strategy_id") or request.get("agent_id") or ""
    ).strip()
    return {
        "account_id": account_id,
        "agent_id": str(request.get("agent_id") or account_id).strip(),
        "symbol": _canonical_symbol(request.get("symbol") or request.get("code")),
        "side": side,
        "entry_plan": str(request.get("entry_plan") or "").strip().lower(),
        "source_decision_ref": str(request.get("source_decision_ref") or "").strip(),
        "decision_revision": str(request.get("decision_revision") or "").strip(),
        "trade_date": str(request.get("trade_date") or "").strip(),
        "time_bucket": str(request.get("time_bucket") or "").strip(),
    }


def _missing_idempotency_fields(scope: Mapping[str, str]) -> list[str]:
    return [field for field in IDEMPOTENCY_SCOPE_REQUIRED if not scope.get(field)]


class ContinuousPaperExecutionEntry:
    """Explicit isolated paper execution entry for continuous actors.

    It delegates final ledger checks to PaperTradingEngine and keeps a separate
    idempotency store.  It does not use AgentTradingBridge, notifier, league, or
    legacy phase workflow side effects.
    """

    def __init__(
        self,
        *,
        engine: PaperTradingEngine | None = None,
        idempotency_path: str | Path | None = None,
    ) -> None:
        self.engine = engine or PaperTradingEngine(
            state_path=DEFAULT_CONTINUOUS_PAPER_STATE_PATH
        )
        if not isinstance(self.engine, PaperTradingEngine):
            raise TypeError("continuous paper execution requires PaperTradingEngine")
        if idempotency_path is None:
            idempotency_path = DEFAULT_CONTINUOUS_PAPER_ROOT / "idempotency.json"
        self.idempotency_path = Path(idempotency_path)

    def execute_order(self, request: Mapping[str, Any]) -> dict[str, Any]:
        scope = _idempotency_scope_from_request(request)
        entry_plan = str(request.get("entry_plan") or "").strip().lower()
        if entry_plan == "cancel":
            return {
                "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                "status": "blocked",
                "reason_code": "cancel_not_supported_in_paper_entry",
                "execution_authorized": False,
            }
        if entry_plan and not scope.get("side"):
            return {
                "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                "status": "blocked",
                "reason_code": "unsupported_entry_plan",
                "execution_authorized": False,
            }
        missing = _missing_idempotency_fields(scope)
        if missing:
            return {
                "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                "status": "blocked",
                "reason_code": "idempotency_scope_incomplete",
                "missing_scope_fields": missing,
                "execution_authorized": False,
            }
        account_id = scope["account_id"]
        symbol = scope["symbol"]
        side = scope["side"]
        key = _scope_idempotency_key(scope)
        client_key = str(request.get("idempotency_key") or "").strip()

        command: dict[str, Any] = {
            "action": side,
            "strategy_id": account_id,
            "symbol": symbol,
            "note": _clean_text(
                request.get("note")
                or f"{account_id} continuous_paper {side} {scope['entry_plan']}"
            ),
        }
        if side == "buy":
            if request.get("quantity") not in ("", None):
                command["quantity"] = int(request["quantity"])
            elif request.get("budget") not in ("", None):
                command["budget"] = float(request["budget"])
            else:
                return {
                    "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                    "status": "blocked",
                    "reason_code": "missing_buy_budget_or_quantity",
                    "execution_authorized": False,
                    "idempotency_key": key,
                }
        else:
            if request.get("quantity") not in ("", None):
                command["quantity"] = int(request["quantity"])
            elif request.get("percentage") not in ("", None):
                command["percentage"] = float(request["percentage"])

        with self._idempotency_lock():
            store = self._load_idempotency_store()
            if key in store.get("orders", {}):
                existing = store["orders"][key]
                return {
                    "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                    "status": "duplicate",
                    "reason_code": "idempotency_duplicate",
                    "execution_authorized": True,
                    "idempotency_key": key,
                    "client_idempotency_key": existing.get("client_idempotency_key"),
                    "order_ref": existing.get("order_ref"),
                    "side": existing.get("side"),
                    "symbol": existing.get("symbol"),
                    "account_id": existing.get("account_id"),
                }
            store.setdefault("orders", {})[key] = {
                "recorded_at": _now_iso(),
                "status": "reserved",
                "account_id": account_id,
                "agent_id": scope["agent_id"],
                "symbol": symbol,
                "side": side,
                "scope": scope,
                "client_idempotency_key": client_key,
                "order_ref": {},
            }
            self._save_idempotency_store(store)
            try:
                response = self.engine.handle_command(command)
            except Exception:
                store = self._load_idempotency_store()
                store.get("orders", {}).pop(key, None)
                self._save_idempotency_store(store)
                raise
            order = dict(response.get("order") or {})
            order_ref = {
                "order_id": order.get("order_id"),
                "strategy_id": order.get("strategy_id"),
                "side": order.get("side"),
                "symbol": order.get("symbol"),
                "quantity": order.get("quantity"),
                "fill_price": order.get("fill_price"),
                "filled_at": order.get("filled_at"),
            }
            store = self._load_idempotency_store()
            store.setdefault("orders", {})[key] = {
                "recorded_at": _now_iso(),
                "status": "executed",
                "account_id": account_id,
                "agent_id": scope["agent_id"],
                "symbol": symbol,
                "side": side,
                "scope": scope,
                "client_idempotency_key": client_key,
                "order_ref": order_ref,
            }
            self._save_idempotency_store(store)
        return {
            "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
            "status": "executed",
            "execution_authorized": True,
            "idempotency_key": key,
            "client_idempotency_key": client_key,
            "account_id": account_id,
            "agent_id": scope["agent_id"],
            "symbol": symbol,
            "side": side,
            "order_ref": order_ref,
        }

    def _load_idempotency_store(self) -> dict[str, Any]:
        if not self.idempotency_path.exists():
            return {
                "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                "store_version": "continuous-paper-idempotency-store/v1",
                "orders": {},
            }
        try:
            payload = json.loads(self.idempotency_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {
                "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                "store_version": "continuous-paper-idempotency-store/v1",
                "orders": {},
            }
        if not isinstance(payload, Mapping):
            return {
                "interface_version": CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION,
                "store_version": "continuous-paper-idempotency-store/v1",
                "orders": {},
            }
        store = dict(payload)
        if not isinstance(store.get("orders"), Mapping):
            store["orders"] = {}
        else:
            store["orders"] = dict(store["orders"])
        return store

    @contextmanager
    def _idempotency_lock(self):
        self.idempotency_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.idempotency_path.with_name(f"{self.idempotency_path.name}.lock")
        with lock_path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _save_idempotency_store(self, store: Mapping[str, Any]) -> None:
        self.idempotency_path.parent.mkdir(parents=True, exist_ok=True)
        temp_fd, temp_path = tempfile.mkstemp(
            dir=str(self.idempotency_path.parent),
            prefix=f".{self.idempotency_path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(dict(store), ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.idempotency_path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)


def create_legacy_project_archive(
    *,
    project_root: str | Path = REPO_ROOT,
    backup_root: str | Path | None = DEFAULT_BACKUP_ROOT,
    label: str = "legacy-before-continuous-paper",
    include_runtime: bool = True,
    include_git: bool = True,
    include_venv: bool = False,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Create a non-destructive tar.gz archive and return a path-free summary."""

    generated_at = _now_iso(now)
    timestamp = generated_at.replace(":", "").replace("-", "").split("+", 1)[0]
    safe_label = "".join(
        char for char in str(label or "legacy").strip() if char.isalnum() or char in "-_"
    ) or "legacy"
    root = Path(project_root).resolve()
    backup_dir = Path(backup_root or DEFAULT_BACKUP_ROOT)
    backup_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"wyckoff-quant-{safe_label}-{timestamp}.tar.gz"
    archive_path = backup_dir / archive_name

    def should_skip(path: Path) -> bool:
        rel = path.relative_to(root)
        parts = set(rel.parts)
        lowered_parts = {part.lower() for part in rel.parts}
        lowered_name = path.name.lower()
        try:
            path.resolve().relative_to(backup_dir.resolve())
        except ValueError:
            pass
        else:
            return True
        if "__pycache__" in parts:
            return True
        if lowered_parts & SENSITIVE_ARCHIVE_PARTS:
            return True
        if len(rel.parts) >= 2 and rel.parts[0] == ".git" and rel.parts[1] in {
            "config",
            "credentials",
        }:
            return True
        if lowered_name in SENSITIVE_ARCHIVE_NAMES:
            return True
        if any(lowered_name.startswith(prefix) for prefix in SENSITIVE_ARCHIVE_PREFIXES):
            return True
        if path.suffix.lower() in SENSITIVE_ARCHIVE_SUFFIXES:
            return True
        if path.name in {".DS_Store"}:
            return True
        if not include_runtime and "runtime" in parts:
            return True
        if not include_git and ".git" in parts:
            return True
        if not include_venv and ".venv" in parts:
            return True
        return False

    with tarfile.open(archive_path, "w:gz") as archive:
        for current_root, dirs, files in os.walk(root):
            current = Path(current_root)
            dirs[:] = sorted(
                dirname
                for dirname in dirs
                if not should_skip(current / dirname)
            )
            for filename in sorted(files):
                path = current / filename
                if should_skip(path):
                    continue
                archive.add(path, arcname=str(Path(root.name) / path.relative_to(root)))

    return {
        "interface_version": LEGACY_PROJECT_ARCHIVE_INTERFACE_VERSION,
        "archive_created": True,
        "archive_ref": archive_name,
        "generated_at": generated_at,
        "include_runtime": bool(include_runtime),
        "include_git": bool(include_git),
        "include_venv": bool(include_venv),
        "bytes": archive_path.stat().st_size,
    }


__all__ = [
    "CONTINUOUS_PAPER_ACTOR_MANIFEST_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_HISTORY_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_LIVE_RECORD_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_EXECUTION_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION",
    "CONTINUOUS_PAPER_STATE_VERSION",
    "ContinuousPaperExecutionEntry",
    "DEFAULT_CONTINUOUS_PAPER_ROOT",
    "DEFAULT_CONTINUOUS_PAPER_STATE_PATH",
    "DEFAULT_TDX_KLINE_ROOT",
    "IDEMPOTENCY_SCOPE_REQUIRED",
    "LEGACY_PROJECT_ARCHIVE_INTERFACE_VERSION",
    "LIVE_ACTIVATION_BLOCKERS",
    "build_continuous_paper_migration_plan",
    "build_continuous_paper_state_from_legacy",
    "build_deferred_live_execution_record",
    "build_historical_data_manifest",
    "build_main_strategy_actor_manifest",
    "create_legacy_project_archive",
    "write_continuous_paper_state",
]
