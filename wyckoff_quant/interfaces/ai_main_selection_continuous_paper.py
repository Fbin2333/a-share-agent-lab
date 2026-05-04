"""Stable interface for continuous paper migration and archive preparation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_continuous_paper import (
    CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION,
    build_continuous_paper_migration_plan,
    build_continuous_paper_state_from_legacy,
    build_deferred_live_execution_record,
    build_historical_data_manifest,
    build_main_strategy_actor_manifest,
    create_legacy_project_archive,
    ContinuousPaperExecutionEntry,
    write_continuous_paper_state,
)
from wyckoff_quant.core.paper_trading_engine import PaperTradingEngine


CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION = (
    "main-selection-continuous-paper-command/v1"
)
CONTINUOUS_PAPER_ACTION_PLAN = "build_continuous_paper_migration_plan"
CONTINUOUS_PAPER_ACTION_MIGRATE = "migrate_continuous_paper_state"
CONTINUOUS_PAPER_ACTION_EXECUTE = "execute_continuous_paper_order"
CONTINUOUS_PAPER_ACTION_ARCHIVE = "create_legacy_project_archive"
CONTINUOUS_PAPER_ACTION_ALIASES = {
    CONTINUOUS_PAPER_ACTION_PLAN,
    "continuous_paper_migration_plan",
    CONTINUOUS_PAPER_ACTION_MIGRATE,
    "load_continuous_paper_state",
    "migrate_main_strategies_to_continuous_paper",
    CONTINUOUS_PAPER_ACTION_EXECUTE,
    "continuous_paper_execute",
    CONTINUOUS_PAPER_ACTION_ARCHIVE,
    "archive_legacy_project",
}


def _normalize_action(value: Any) -> str:
    action = str(value or CONTINUOUS_PAPER_ACTION_PLAN).strip().lower()
    if action in {
        CONTINUOUS_PAPER_ACTION_PLAN,
        "continuous_paper_migration_plan",
    }:
        return CONTINUOUS_PAPER_ACTION_PLAN
    if action in {
        CONTINUOUS_PAPER_ACTION_MIGRATE,
        "load_continuous_paper_state",
        "migrate_main_strategies_to_continuous_paper",
    }:
        return CONTINUOUS_PAPER_ACTION_MIGRATE
    if action in {CONTINUOUS_PAPER_ACTION_EXECUTE, "continuous_paper_execute"}:
        return CONTINUOUS_PAPER_ACTION_EXECUTE
    if action in {CONTINUOUS_PAPER_ACTION_ARCHIVE, "archive_legacy_project"}:
        return CONTINUOUS_PAPER_ACTION_ARCHIVE
    raise ValueError(f"unsupported continuous paper action: {action}")


def _bool(value: Any, *, default: bool = False) -> bool:
    if value in ("", None):
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _json_value_from_file(path_value: Any, *, field_name: str) -> Any:
    path = Path(str(path_value)).expanduser()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"{field_name} 文件不存在或不可读取。") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field_name} 文件内容必须是合法 JSON。") from exc


def _json_value_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> Any | None:
    inline_values = [
        command[key]
        for key in inline_keys
        if key in command and command[key] not in ("", None)
    ]
    file_values = [
        command[key]
        for key in file_keys
        if key in command and command[key] not in ("", None)
    ]
    if inline_values and file_values:
        raise ValueError(f"{field_name} 只能传 JSON payload 或 file 其中一种。")
    if file_values:
        return _json_value_from_file(file_values[0], field_name=field_name)
    if not inline_values:
        return None
    payload = inline_values[0]
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{field_name} 必须是合法 JSON。") from exc
    return payload


def _optional_mapping_from_command(
    command: Mapping[str, Any],
    *,
    inline_keys: tuple[str, ...],
    file_keys: tuple[str, ...],
    field_name: str,
) -> dict[str, Any] | None:
    payload = _json_value_from_command(
        command,
        inline_keys=inline_keys,
        file_keys=file_keys,
        field_name=field_name,
    )
    if payload is None:
        return None
    if not isinstance(payload, Mapping):
        raise ValueError(f"{field_name} 必须是 JSON object。")
    return dict(payload)


def _runtime_base(runtime_root: str | Path | None) -> Path:
    if runtime_root is None:
        runtime_root = DEFAULT_RUNTIME_ROOT
    root = Path(runtime_root)
    return root.parent if root.name == "selection_agents" else root


def _continuous_paper_state_path(
    state_path: Any,
    *,
    runtime_root: str | Path | None,
) -> Path:
    if state_path in ("", None):
        return _runtime_base(runtime_root) / "continuous_paper_trading" / "state.json"
    path = Path(str(state_path)).expanduser()
    if path.name != "state.json" or path.parent.name != "continuous_paper_trading":
        raise ValueError("continuous paper state_path 必须指向隔离连续模拟盘 state。")
    if "paper_trading" in {part.lower() for part in path.parts}:
        raise ValueError("continuous paper state_path 不能指向旧模拟盘账本。")
    return path


def _load_legacy_state(
    command: Mapping[str, Any],
    *,
    runtime_root: str | Path | None,
) -> dict[str, Any]:
    inline = _optional_mapping_from_command(
        command,
        inline_keys=("legacy_state", "paper_state"),
        file_keys=("legacy_state_file", "paper_state_file"),
        field_name="legacy_state",
    )
    if inline is not None:
        return inline
    default_path = _runtime_base(runtime_root) / "paper_trading" / "state.json"
    if not default_path.exists():
        return {
            "store_version": "paper-trading-store/v1",
            "strategies": {},
        }
    try:
        payload = json.loads(default_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("legacy_state 文件不存在或不可读取。") from exc
    if not isinstance(payload, Mapping):
        raise ValueError("legacy_state 文件内容必须是 JSON object。")
    return dict(payload)


def _build_history_manifest(
    command: Mapping[str, Any],
    *,
    runtime_root: str | Path | None,
    now: Any,
) -> dict[str, Any]:
    supplied = _optional_mapping_from_command(
        command,
        inline_keys=("historical_data_manifest", "history_manifest"),
        file_keys=("historical_data_manifest_file", "history_manifest_file"),
        field_name="historical_data_manifest",
    )
    if supplied is not None:
        return supplied
    scan_history = _bool(command.get("scan_historical_data"), default=True)
    if not scan_history:
        return build_historical_data_manifest(
            disabled=True,
            now=now,
        )
    kline_root = command.get("kline_root")
    if kline_root in ("", None):
        kline_root = _runtime_base(runtime_root) / "market_cache" / "tdx" / "kline"
    scan_limit = command.get("history_scan_limit")
    return build_historical_data_manifest(
        kline_root=kline_root,
        scan_limit=int(scan_limit) if scan_limit not in ("", None) else None,
        now=now,
    )


def format_continuous_paper_prompt(result: Mapping[str, Any]) -> str:
    lines = [
        "连续模拟盘迁移",
        (
            f"状态: {result.get('status') or '-'} | "
            f"actor={result.get('actor_count') or 0} | "
            f"imported={result.get('imported_strategy_count') or 0} | "
            f"initialized={result.get('initialized_strategy_count') or 0}"
        ),
        (
            f"历史数据: {result.get('history_status') or '-'} | "
            f"symbols={result.get('history_symbols_loaded') or 0} | "
            f"bars={result.get('history_bars_loaded') or 0}"
        ),
        (
            f"实盘: {result.get('live_execution_status') or 'record_only'} | "
            f"enabled={bool(result.get('live_execution_enabled'))}"
        ),
    ]
    if result.get("persisted"):
        lines.append("新连续模拟盘 state 已写入隔离 runtime。")
    blockers = result.get("live_activation_blockers") or []
    if blockers:
        lines.append("实盘保留项: " + ", ".join(str(item) for item in blockers[:6]))
    return "\n".join(lines)


def run_ai_main_selection_continuous_paper_command(
    command: dict[str, Any] | None = None,
    *,
    runtime_root: str | Path | None = None,
    **_: Any,
) -> dict[str, Any]:
    payload = dict(command or {})
    action = _normalize_action(payload.get("action"))
    now = payload.get("now") or payload.get("generated_at")

    if action == CONTINUOUS_PAPER_ACTION_ARCHIVE:
        backup_root = payload.get("backup_root")
        if backup_root in ("", None) and runtime_root is not None:
            runtime_path = Path(runtime_root).resolve()
            repo_root = (
                runtime_path.parent
                if runtime_path.name == "selection_agents"
                else runtime_path
            )
            if repo_root.name == "runtime":
                repo_root = repo_root.parent
            backup_root = repo_root.parent / "backups"
        archive_kwargs: dict[str, Any] = {
            "label": str(payload.get("label") or "legacy-before-continuous-paper"),
            "include_runtime": _bool(payload.get("include_runtime"), default=True),
            "include_git": _bool(payload.get("include_git"), default=True),
            "include_venv": _bool(payload.get("include_venv"), default=False),
            "now": now,
        }
        if backup_root not in ("", None):
            archive_kwargs["backup_root"] = backup_root
        archive = create_legacy_project_archive(
            **archive_kwargs,
        )
        result = {
            **archive,
            "action": action,
            "command_interface_version": CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
            "status": "archived",
        }
        result["prompt_context"] = (
            f"旧项目归档完成: {result.get('archive_ref')} | "
            f"bytes={result.get('bytes')}"
        )
        return result

    if action == CONTINUOUS_PAPER_ACTION_EXECUTE:
        request = _optional_mapping_from_command(
            payload,
            inline_keys=("order_request", "request"),
            file_keys=("order_request_file", "request_file"),
            field_name="order_request",
        )
        if request is None:
            request = payload
        state_path = payload.get("state_path")
        idempotency_path = payload.get("idempotency_path")
        engine = _.get("continuous_paper_engine")
        if engine is None:
            state_path = _continuous_paper_state_path(
                state_path,
                runtime_root=runtime_root,
            )
            engine_kwargs = {"state_path": state_path}
            if _.get("quote_provider") is not None:
                engine_kwargs["quote_provider"] = _["quote_provider"]
            if _.get("now_provider") is not None:
                engine_kwargs["now_provider"] = _["now_provider"]
            engine = PaperTradingEngine(**engine_kwargs)
        if idempotency_path in ("", None):
            base = _runtime_base(runtime_root)
            idempotency_path = base / "continuous_paper_trading" / "idempotency.json"
        entry = ContinuousPaperExecutionEntry(
            engine=engine,
            idempotency_path=idempotency_path,
        )
        result = entry.execute_order(request)
        result["action"] = action
        result["command_interface_version"] = CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION
        result["prompt_context"] = (
            f"连续模拟盘执行: {result.get('status')} | "
            f"{result.get('account_id') or '-'} {result.get('symbol') or '-'} "
            f"{result.get('side') or '-'} | reason={result.get('reason_code') or '-'}"
        )
        return result

    legacy_state = _load_legacy_state(payload, runtime_root=runtime_root)
    actor_manifest = build_main_strategy_actor_manifest(now=now)
    history_manifest = _build_history_manifest(payload, runtime_root=runtime_root, now=now)
    live_record = build_deferred_live_execution_record(now=now)
    plan = build_continuous_paper_migration_plan(
        legacy_state,
        actor_manifest=actor_manifest,
        historical_data_manifest=history_manifest,
        live_execution_record=live_record,
        now=now,
    )
    result: dict[str, Any] = {
        **plan,
        "action": action,
        "command_interface_version": CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION,
    }
    if action == CONTINUOUS_PAPER_ACTION_MIGRATE:
        state = build_continuous_paper_state_from_legacy(
            legacy_state,
            actor_manifest=actor_manifest,
            historical_data_manifest=history_manifest,
            live_execution_record=live_record,
            now=now,
        )
        persist = _bool(payload.get("persist"), default=False)
        if persist:
            state_path = payload.get("state_path")
            state_path = _continuous_paper_state_path(
                state_path,
                runtime_root=runtime_root,
            )
            result.update(write_continuous_paper_state(state, state_path=state_path))
        if _bool(payload.get("include_state"), default=False):
            result["continuous_paper_state"] = state
    result["prompt_context"] = format_continuous_paper_prompt(result)
    result.setdefault("interface_version", CONTINUOUS_PAPER_MIGRATION_INTERFACE_VERSION)
    return result


__all__ = [
    "CONTINUOUS_PAPER_ACTION_ALIASES",
    "CONTINUOUS_PAPER_ACTION_ARCHIVE",
    "CONTINUOUS_PAPER_ACTION_EXECUTE",
    "CONTINUOUS_PAPER_ACTION_MIGRATE",
    "CONTINUOUS_PAPER_ACTION_PLAN",
    "CONTINUOUS_PAPER_COMMAND_INTERFACE_VERSION",
    "format_continuous_paper_prompt",
    "run_ai_main_selection_continuous_paper_command",
]
