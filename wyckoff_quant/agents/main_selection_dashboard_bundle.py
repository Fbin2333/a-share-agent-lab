"""Static web bundle exporter for public main-selection dashboard snapshots."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_dashboard import (
    DASHBOARD_SNAPSHOT_INTERFACE_VERSION,
)
from wyckoff_quant.agents.main_selection_dashboard_html import (
    DASHBOARD_HTML_INTERFACE_VERSION,
    build_main_selection_agent_detail_pages,
    render_main_selection_dashboard_html,
)


DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION = "main-selection-dashboard-web-bundle/v1"
DASHBOARD_WEB_BUNDLE_MANIFEST_FILE = "manifest.json"
DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE = "dashboard.json"
DASHBOARD_WEB_BUNDLE_HTML_FILE = "index.html"

_FORBIDDEN_BUNDLE_KEYS = {
    "runtime_root",
    "state_root",
    "state_path",
    "paper_state_path",
    "event_id",
    "source_event_id",
    "event_ids",
    "event_refs",
    "scheduler_event_refs",
    "phase_payload",
    "raw_payload",
    "raw_snapshot",
    "raw_live_snapshot",
    "raw_market_snapshot",
    "private_notes",
    "private_thesis",
    "candidate_metadata",
    "metadata",
    "bridge_actions",
    "command_record",
}
_FORBIDDEN_BUNDLE_TEXT = (
    "/users/",
    "\\users\\",
    "/private/",
    "/tmp/",
    "/var/",
    "file://",
    "selection_agents/agents",
    "selection_agents\\agents",
    "runtime_root",
    "state_path",
    "paper_state_path",
    "event_id",
    "source_event_id",
    "private_thesis",
    "private_notes",
    "metadata",
    "raw_snapshot",
    "raw_live_snapshot",
    "raw_market_snapshot",
    "phase_payload",
    "candidate_metadata",
)
_ALLOWED_BUNDLE_FILE_TEXT = {
    DASHBOARD_WEB_BUNDLE_HTML_FILE,
    DASHBOARD_WEB_BUNDLE_MANIFEST_FILE,
    DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE,
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json_text(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _looks_like_private_path_text(value: str) -> bool:
    text = value.strip()
    lowered = text.lower()
    if text in _ALLOWED_BUNDLE_FILE_TEXT:
        return False
    if "://" in lowered or "\\" in text:
        return True
    if text.startswith(("/", "~")):
        return True
    if len(text) >= 3 and text[1:3] in {":\\", ":/"} and text[0].isalpha():
        return True
    if ".json" in lowered or ".jsonl" in lowered:
        return True
    return False


def _assert_public_bundle_value(value: Any, *, path: str = "payload") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            normalized_key = key_text.strip().lower()
            compact_key = "".join(char for char in normalized_key if char.isalnum())
            if normalized_key in _FORBIDDEN_BUNDLE_KEYS or any(
                compact_key == forbidden.replace("_", "")
                for forbidden in _FORBIDDEN_BUNDLE_KEYS
            ):
                raise ValueError(f"dashboard web bundle cannot include private field: {key_text}")
            _assert_public_bundle_value(item, path=f"{path}.{key_text}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _assert_public_bundle_value(item, path=f"{path}[{index}]")
        return
    if isinstance(value, str):
        lowered = value.lower()
        if any(marker in lowered for marker in _FORBIDDEN_BUNDLE_TEXT):
            raise ValueError(f"dashboard web bundle cannot include private value at {path}")
        if _looks_like_private_path_text(value):
            raise ValueError(f"dashboard web bundle cannot include private value at {path}")


def build_main_selection_dashboard_web_bundle_manifest(
    snapshot: Mapping[str, Any],
    *,
    dashboard_json: str,
    html_text: str,
    agent_pages: Mapping[str, str] | None = None,
    generated_at: str = "",
) -> dict[str, Any]:
    """Build the public manifest for a dashboard web bundle."""

    snapshot_version = str(
        snapshot.get("interface_version") or DASHBOARD_SNAPSHOT_INTERFACE_VERSION
    )
    files = [
        {
            "path": DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE,
            "kind": "dashboard_snapshot_json",
            "contract": snapshot_version,
            "bytes": len(dashboard_json.encode("utf-8")),
            "sha256": _sha256(dashboard_json),
        },
        {
            "path": DASHBOARD_WEB_BUNDLE_HTML_FILE,
            "kind": "static_dashboard_html",
            "contract": DASHBOARD_HTML_INTERFACE_VERSION,
            "bytes": len(html_text.encode("utf-8")),
            "sha256": _sha256(html_text),
        },
    ]
    for path, page_html in sorted(dict(agent_pages or {}).items()):
        files.append(
            {
                "path": str(path),
                "kind": "static_agent_detail_html",
                "contract": DASHBOARD_HTML_INTERFACE_VERSION,
                "bytes": len(str(page_html).encode("utf-8")),
                "sha256": _sha256(str(page_html)),
            }
        )
    manifest = {
        "interface_version": DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
        "generated_at": generated_at or str(snapshot.get("generated_at") or "") or _now_iso(),
        "trade_date": str(snapshot.get("trade_date") or ""),
        "source": {
            "kind": "public_dashboard_snapshot",
            "dashboard_snapshot_contract": snapshot_version,
            "dashboard_html_contract": DASHBOARD_HTML_INTERFACE_VERSION,
        },
        "files": files,
        "privacy": {
            "public_only": True,
            "contains_runtime_paths": False,
            "contains_event_references": False,
            "execution_enabled": False,
        },
    }
    _assert_public_bundle_value(manifest)
    return manifest


def export_main_selection_dashboard_web_bundle(
    snapshot: Mapping[str, Any],
    output_dir: str | Path,
    *,
    generated_at: str = "",
) -> dict[str, Any]:
    """Write a static public dashboard bundle and return its public manifest."""

    if not isinstance(snapshot, Mapping):
        raise ValueError("dashboard web bundle snapshot must be an object")
    public_snapshot = dict(snapshot)
    _assert_public_bundle_value(public_snapshot)

    dashboard_json = _json_text(public_snapshot)
    html_text = render_main_selection_dashboard_html(public_snapshot)
    agent_pages = build_main_selection_agent_detail_pages(public_snapshot)
    manifest = build_main_selection_dashboard_web_bundle_manifest(
        public_snapshot,
        dashboard_json=dashboard_json,
        html_text=html_text,
        agent_pages=agent_pages,
        generated_at=generated_at,
    )
    manifest_json = _json_text(manifest)
    _assert_public_bundle_value(manifest)

    bundle_dir = Path(output_dir)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE).write_text(
        dashboard_json,
        encoding="utf-8",
    )
    (bundle_dir / DASHBOARD_WEB_BUNDLE_HTML_FILE).write_text(
        html_text,
        encoding="utf-8",
    )
    for relative_path, page_html in agent_pages.items():
        page_path = bundle_dir / relative_path
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(page_html, encoding="utf-8")
    (bundle_dir / DASHBOARD_WEB_BUNDLE_MANIFEST_FILE).write_text(
        manifest_json,
        encoding="utf-8",
    )
    return manifest


__all__ = [
    "DASHBOARD_WEB_BUNDLE_HTML_FILE",
    "DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION",
    "DASHBOARD_WEB_BUNDLE_MANIFEST_FILE",
    "DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE",
    "build_main_selection_dashboard_web_bundle_manifest",
    "export_main_selection_dashboard_web_bundle",
]
