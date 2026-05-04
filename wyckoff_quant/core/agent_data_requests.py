from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.core.time_utils import now_iso as _now_iso


@dataclass
class DataRequest:
    request_id: str
    created_at: str
    requested_by: str
    data_type: str
    params: dict[str, Any]
    priority: str
    status: str
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DataRequest":
        return cls(
            request_id=str(payload.get("request_id") or ""),
            created_at=str(payload.get("created_at") or ""),
            requested_by=str(payload.get("requested_by") or ""),
            data_type=str(payload.get("data_type") or ""),
            params=dict(payload.get("params") or {}),
            priority=str(payload.get("priority") or "medium"),
            status=str(payload.get("status") or "pending"),
            notes=str(payload.get("notes") or ""),
        )


class AgentDataRequestStore:
    def __init__(self, runtime_root: str | Path) -> None:
        self.runtime_root = Path(runtime_root)
        self.requests_root = self.runtime_root / "agent_data_requests"
        self.pending_root = self.requests_root / "pending"
        self.fulfilled_root = self.requests_root / "fulfilled"
        self.rejected_root = self.requests_root / "rejected"
        for path in (self.pending_root, self.fulfilled_root, self.rejected_root):
            path.mkdir(parents=True, exist_ok=True)

    def _sync_obsidian_inbox(self) -> None:
        try:
            from wyckoff_quant.core.obsidian_agent_inbox import ObsidianAgentInbox

            ObsidianAgentInbox(runtime_root=self.runtime_root).sync()
        except Exception:
            pass

    def _path(self, root: Path, request_id: str) -> Path:
        return root / f"{request_id}.json"

    def _write(self, path: Path, request: DataRequest) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(request.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def _load_many(self, root: Path) -> list[DataRequest]:
        records: list[DataRequest] = []
        for path in sorted(root.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                records.append(DataRequest.from_dict(payload))
            except Exception:
                continue
        return records

    def list_pending(self) -> list[DataRequest]:
        return self._load_many(self.pending_root)

    def list_fulfilled(self) -> list[DataRequest]:
        return self._load_many(self.fulfilled_root)

    def list_rejected(self) -> list[DataRequest]:
        return self._load_many(self.rejected_root)

    def ensure_request(
        self,
        *,
        requested_by: str,
        data_type: str,
        params: Mapping[str, Any],
        priority: str = "medium",
        notes: str = "",
    ) -> DataRequest:
        normalized_by = str(requested_by or "").strip() or "unknown"
        normalized_type = str(data_type or "").strip()
        normalized_params = dict(params or {})
        for record in self.list_pending():
            if (
                record.requested_by == normalized_by
                and record.data_type == normalized_type
                and record.params == normalized_params
            ):
                return record
        request = DataRequest(
            request_id=str(uuid.uuid4()),
            created_at=_now_iso(),
            requested_by=normalized_by,
            data_type=normalized_type,
            params=normalized_params,
            priority=str(priority or "medium"),
            status="pending",
            notes=str(notes or ""),
        )
        self._write(self._path(self.pending_root, request.request_id), request)
        self._sync_obsidian_inbox()
        return request

    def mark_fulfilled(self, request_id: str, *, notes: str | None = None) -> DataRequest:
        request = self._load_from_any(request_id)
        request.status = "fulfilled"
        if notes:
            request.notes = str(notes)
        pending_path = self._path(self.pending_root, request_id)
        if pending_path.exists():
            pending_path.unlink()
        self._write(self._path(self.fulfilled_root, request_id), request)
        self._sync_obsidian_inbox()
        return request

    def mark_rejected(self, request_id: str, *, notes: str | None = None) -> DataRequest:
        request = self._load_from_any(request_id)
        request.status = "rejected"
        if notes:
            request.notes = str(notes)
        pending_path = self._path(self.pending_root, request_id)
        if pending_path.exists():
            pending_path.unlink()
        self._write(self._path(self.rejected_root, request_id), request)
        self._sync_obsidian_inbox()
        return request

    def _load_from_any(self, request_id: str) -> DataRequest:
        for root in (self.pending_root, self.fulfilled_root, self.rejected_root):
            path = self._path(root, request_id)
            if not path.exists():
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            return DataRequest.from_dict(payload)
        raise FileNotFoundError(f"未找到 request_id={request_id}")


def create_data_request(
    *,
    runtime_root: str | Path,
    requested_by: str,
    data_type: str,
    params: Mapping[str, Any],
    notes: str,
    priority: str = "medium",
) -> DataRequest:
    store = AgentDataRequestStore(runtime_root)
    return store.ensure_request(
        requested_by=requested_by,
        data_type=data_type,
        params=params,
        notes=notes,
        priority=priority,
    )
