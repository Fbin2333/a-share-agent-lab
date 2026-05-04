"""Event-driven static publishing for the web ops console."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from wyckoff_quant.interfaces.ai_main_selection_dashboard import (
    DASHBOARD_ACTION_EXPORT_BUNDLE,
    DASHBOARD_ACTIVITY_CACHE_BUILD,
    run_ai_main_selection_dashboard_command,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATIC_BUNDLE_DIR = (
    REPO_ROOT / "runtime" / "reports" / "main_selection_dashboard" / "web_ops_static_bundle"
)
DEFAULT_ORDER_SIGNATURE_FILE = (
    REPO_ROOT / "runtime" / "web_ops_console" / "last_published_order_signature.json"
)
DEFAULT_STATIC_REMOTE_ROOT = "/var/www/wyckoff-quant-console"
STATIC_PUBLISH_INTERFACE_VERSION = "main-selection-web-static-publish/v1"

CommandRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json_text(payload: Mapping[str, Any]) -> str:
    return json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _read_json_mapping(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(payload) if isinstance(payload, Mapping) else {}


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_fd, temp_path = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as handle:
            handle.write(_json_text(payload))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _stable_order_ref(order: Mapping[str, Any], *, account_id: str) -> dict[str, str]:
    return {
        "account_id": str(account_id or ""),
        "order_id": str(order.get("order_id") or ""),
        "side": str(order.get("side") or "").lower(),
        "symbol": str(order.get("symbol") or ""),
        "quantity": str(order.get("quantity") or ""),
        "fill_price": str(order.get("fill_price") or ""),
        "filled_at": str(order.get("filled_at") or ""),
    }


def build_continuous_paper_order_signature(
    state: Mapping[str, Any],
    *,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build a stable digest over public buy/sell order refs in continuous paper."""

    strategies = state.get("strategies") if isinstance(state.get("strategies"), Mapping) else {}
    refs: list[dict[str, str]] = []
    for account_id, strategy in sorted(dict(strategies).items()):
        if not isinstance(strategy, Mapping):
            continue
        orders = strategy.get("orders") if isinstance(strategy.get("orders"), list) else []
        for order in orders:
            if not isinstance(order, Mapping):
                continue
            side = str(order.get("side") or "").strip().lower()
            if side not in {"buy", "sell"}:
                continue
            refs.append(_stable_order_ref(order, account_id=str(account_id)))
    refs.sort(
        key=lambda item: (
            item["account_id"],
            item["filled_at"],
            item["order_id"],
            item["symbol"],
            item["side"],
            item["quantity"],
        )
    )
    digest = json.dumps(refs, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    import hashlib

    latest = refs[-1] if refs else {}
    return {
        "interface_version": STATIC_PUBLISH_INTERFACE_VERSION,
        "generated_at": generated_at or _now_iso(),
        "order_count": len(refs),
        "signature": hashlib.sha256(digest.encode("utf-8")).hexdigest(),
        "latest_order": latest,
    }


def build_continuous_paper_order_signature_from_file(state_path: str | Path) -> dict[str, Any]:
    return build_continuous_paper_order_signature(_read_json_mapping(Path(state_path)))


def _run_command(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args),
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _ssh_base_args(*, ssh_key: str | Path, ssh_port: int) -> list[str]:
    return [
        "ssh",
        "-i",
        str(Path(ssh_key).expanduser()),
        "-p",
        str(int(ssh_port)),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
    ]


def _remote_target(*, remote_user: str, remote_host: str) -> str:
    return f"{remote_user}@{remote_host}"


def _publish_bundle_to_remote(
    bundle_dir: Path,
    *,
    remote_host: str,
    remote_user: str,
    remote_root: str,
    ssh_key: str | Path,
    ssh_port: int,
    release_id: str,
    runner: CommandRunner,
) -> dict[str, Any]:
    release_root = f"{remote_root.rstrip('/')}/releases/{release_id}"
    target = _remote_target(remote_user=remote_user, remote_host=remote_host)
    ssh_args = _ssh_base_args(ssh_key=ssh_key, ssh_port=ssh_port)
    mkdir_cmd = (
        "mkdir -p "
        + shlex.quote(f"{remote_root.rstrip('/')}/releases")
        + " "
        + shlex.quote(release_root)
    )
    runner([*ssh_args, target, mkdir_cmd])
    runner(
        [
            "rsync",
            "-az",
            "--delete",
            "-e",
            " ".join(shlex.quote(part) for part in ssh_args),
            f"{str(bundle_dir).rstrip('/')}/",
            f"{target}:{release_root}/",
        ]
    )
    promote_cmd = " && ".join(
        [
            "test -f " + shlex.quote(f"{release_root}/index.html"),
            "ln -sfn " + shlex.quote(release_root) + " " + shlex.quote(f"{remote_root.rstrip('/')}/current"),
            "test -f " + shlex.quote(f"{remote_root.rstrip('/')}/current/index.html"),
        ]
    )
    runner([*ssh_args, target, promote_cmd])
    return {
        "remote_ref": "wyckoff_web_ops_static_current",
        "remote_host": remote_host,
        "remote_release": release_id,
    }


def publish_main_selection_web_static_bundle(
    *,
    runtime_root: str | Path,
    state_path: str | Path,
    bundle_dir: str | Path = DEFAULT_STATIC_BUNDLE_DIR,
    signature_file: str | Path = DEFAULT_ORDER_SIGNATURE_FILE,
    only_if_order_changed: bool = False,
    force: bool = False,
    remote_host: str = "",
    remote_user: str = "root",
    remote_root: str = DEFAULT_STATIC_REMOTE_ROOT,
    ssh_key: str | Path = "~/.ssh/id_ed25519_github",
    ssh_port: int = 22,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    """Build the public bundle and optionally publish it to the cloud entry."""

    signature_path = Path(signature_file)
    current_signature = build_continuous_paper_order_signature_from_file(state_path)
    previous_signature = _read_json_mapping(signature_path)
    order_changed = current_signature.get("signature") != previous_signature.get("signature")
    if only_if_order_changed and not force and not order_changed:
        return {
            "interface_version": STATIC_PUBLISH_INTERFACE_VERSION,
            "status": "skipped",
            "reason_code": "order_signature_unchanged",
            "published": False,
            "order_count": current_signature.get("order_count") or 0,
            "latest_order": current_signature.get("latest_order") or {},
        }

    bundle_path = Path(bundle_dir)
    result = run_ai_main_selection_dashboard_command(
        {
            "action": DASHBOARD_ACTION_EXPORT_BUNDLE,
            "bundle_output_dir": str(bundle_path),
            "activity_cache_mode": DASHBOARD_ACTIVITY_CACHE_BUILD,
            "position_scope": "main",
        },
        runtime_root=runtime_root,
        state_path=state_path,
    )
    manifest = dict((result.get("web_bundle") or {}).get("manifest") or {})
    remote_result: dict[str, Any] = {}
    if remote_host:
        safe_generated_at = (
            str(manifest.get("generated_at") or _now_iso())
            .replace(":", "")
            .replace("-", "")
            .replace("+", "")
        )
        release_id = f"{safe_generated_at}-{str(current_signature.get('signature') or '')[:12]}"
        remote_result = _publish_bundle_to_remote(
            bundle_path,
            remote_host=remote_host,
            remote_user=remote_user,
            remote_root=remote_root,
            ssh_key=ssh_key,
            ssh_port=ssh_port,
            release_id=release_id,
            runner=runner or _run_command,
        )

    signature_payload = {
        **current_signature,
        "published_at": _now_iso(),
        "bundle_manifest": {
            "interface_version": manifest.get("interface_version"),
            "generated_at": manifest.get("generated_at"),
            "trade_date": manifest.get("trade_date"),
            "file_count": len(manifest.get("files") or []),
        },
        "remote": remote_result,
    }
    _write_json_atomic(signature_path, signature_payload)
    return {
        "interface_version": STATIC_PUBLISH_INTERFACE_VERSION,
        "status": "published",
        "published": True,
        "order_changed": bool(order_changed),
        "order_count": current_signature.get("order_count") or 0,
        "latest_order": current_signature.get("latest_order") or {},
        "bundle": {
            "file_count": len(manifest.get("files") or []),
            "trade_date": manifest.get("trade_date"),
            "generated_at": manifest.get("generated_at"),
        },
        "remote": remote_result,
    }


__all__ = [
    "DEFAULT_ORDER_SIGNATURE_FILE",
    "DEFAULT_STATIC_BUNDLE_DIR",
    "DEFAULT_STATIC_REMOTE_ROOT",
    "STATIC_PUBLISH_INTERFACE_VERSION",
    "build_continuous_paper_order_signature",
    "build_continuous_paper_order_signature_from_file",
    "publish_main_selection_web_static_bundle",
]
