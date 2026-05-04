from __future__ import annotations

from pathlib import Path

from wyckoff_quant.core.agent_data_requests import AgentDataRequestStore
from wyckoff_quant.core.agent_data_requests import DataRequest
from wyckoff_quant.core.agent_data_requests import create_data_request as create_agent_data_request


class ChainDataRequestStore(AgentDataRequestStore):
    """
    Backward-compatible wrapper for the old chain-specific request layout.
    Writes to chain_requests/ and mirrors to agent_data_requests/ via the base store.
    Private helpers (_path, _write, _load_many, _load_from_any, list_*) are inherited.
    """

    def __init__(self, runtime_root: str | Path) -> None:
        super().__init__(runtime_root)
        # Override storage root to legacy chain_requests/ directory.
        self.requests_root = self.runtime_root / "chain_requests"
        self.pending_root = self.requests_root / "pending"
        self.fulfilled_root = self.requests_root / "fulfilled"
        self.rejected_root = self.requests_root / "rejected"
        for path in (self.pending_root, self.fulfilled_root, self.rejected_root):
            path.mkdir(parents=True, exist_ok=True)

    def ensure_request(self, **kwargs) -> DataRequest:
        request = create_agent_data_request(
            runtime_root=self.runtime_root,
            requested_by=kwargs.get("requested_by") or "chain",
            data_type=kwargs.get("data_type") or "",
            params=kwargs.get("params") or {},
            priority=kwargs.get("priority") or "medium",
            notes=kwargs.get("notes") or "",
        )
        self._write(self._path(self.pending_root, request.request_id), request)
        return request

    def mark_fulfilled(self, request_id: str, *, notes: str | None = None) -> DataRequest:
        request = self._load_from_any(request_id)
        request.status = "fulfilled"
        if notes:
            request.notes = str(notes)
        try:
            AgentDataRequestStore(self.runtime_root).mark_fulfilled(
                request_id,
                notes=request.notes,
            )
        except Exception:
            pass
        pending_path = self._path(self.pending_root, request_id)
        if pending_path.exists():
            pending_path.unlink()
        self._write(self._path(self.fulfilled_root, request_id), request)
        return request

    def mark_rejected(self, request_id: str, *, notes: str | None = None) -> DataRequest:
        request = self._load_from_any(request_id)
        request.status = "rejected"
        if notes:
            request.notes = str(notes)
        try:
            AgentDataRequestStore(self.runtime_root).mark_rejected(
                request_id,
                notes=request.notes,
            )
        except Exception:
            pass
        pending_path = self._path(self.pending_root, request_id)
        if pending_path.exists():
            pending_path.unlink()
        self._write(self._path(self.rejected_root, request_id), request)
        return request
