from __future__ import annotations

from datetime import datetime, timedelta
from threading import Lock
from typing import Any

from wyckoff_quant.intel.bulletin_board import AgentBulletinBoard
from wyckoff_quant.intel.sse_etf_snapshot import (
    get_latest_sse_etf_snapshot,
    render_sse_etf_snapshot,
)
from wyckoff_quant.intel.snapshot import IntelSnapshot


_snapshot_cache: dict[str, Any] | None = None
_snapshot_cached_at: datetime | None = None
_snapshot_lock = Lock()


def get_intel_snapshot(max_age_minutes: int = 15) -> dict[str, Any]:
    """
    Returns current macro intel snapshot.
    Refreshes if older than max_age_minutes.
    Guaranteed to return a dict — never raises.
    """
    global _snapshot_cache, _snapshot_cached_at

    now = datetime.now().astimezone()
    with _snapshot_lock:
        if (
            _snapshot_cache is not None
            and _snapshot_cached_at is not None
            and now - _snapshot_cached_at <= timedelta(minutes=max_age_minutes)
        ):
            return _snapshot_cache

        snapshot = IntelSnapshot().generate()
        _snapshot_cache = snapshot
        _snapshot_cached_at = now
        return snapshot


def get_intel_summary(max_age_minutes: int = 15) -> str:
    """
    Returns AI-readable text summary of macro signals.
    Use this in agent prompts.
    """
    snapshot = get_intel_snapshot(max_age_minutes=max_age_minutes)
    return IntelSnapshot().render_for_ai(snapshot)


def get_sse_etf_snapshot(as_of_date: str | None = None) -> dict[str, Any]:
    """Returns the latest SSE ETF tracker snapshot at or before as_of_date."""
    return get_latest_sse_etf_snapshot(as_of_date=as_of_date)


def get_sse_etf_summary(as_of_date: str | None = None) -> str:
    """Returns AI-readable SSE ETF tracker summary."""
    return render_sse_etf_snapshot(get_sse_etf_snapshot(as_of_date=as_of_date))


def get_agent_intel_board(agent_id: str) -> dict[str, Any]:
    """Returns agent's bulletin board as dict."""
    return AgentBulletinBoard(agent_id).get_board()


def get_agent_intel_board_text(agent_id: str) -> str:
    """Returns agent's bulletin board as formatted text for AI prompts."""
    return AgentBulletinBoard(agent_id).render_for_ai()


def write_agent_intel_note(agent_id: str, key: str, content: str) -> None:
    """Write or overwrite a note on agent's bulletin board."""
    AgentBulletinBoard(agent_id).write_note(key, content)


def delete_agent_intel_note(agent_id: str, key: str) -> bool:
    """Delete a note from agent's bulletin board. Returns True if deleted."""
    return AgentBulletinBoard(agent_id).delete_note(key)


def list_agent_intel_notes(agent_id: str) -> list[str]:
    """List all note keys for an agent."""
    return AgentBulletinBoard(agent_id).list_keys()


__all__ = [
    "get_intel_snapshot",
    "get_intel_summary",
    "get_sse_etf_snapshot",
    "get_sse_etf_summary",
    "get_agent_intel_board",
    "get_agent_intel_board_text",
    "write_agent_intel_note",
    "delete_agent_intel_note",
    "list_agent_intel_notes",
]
