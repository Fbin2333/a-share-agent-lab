"""Append-only runtime streams for main-selection agents."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT


EVENT_INTERFACE_VERSION = "main-selection-runtime-events/v1"
EVENT_STREAM = "events"
INTENT_STREAM = "intents"
REJECTION_STREAM = "rejections"


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class MainSelectionRuntimeEventRepository:
    def __init__(self, root: str | Path = DEFAULT_RUNTIME_ROOT) -> None:
        self.root = Path(root)
        self.stream_root = self.root / "events"

    def _stream_path(self, trade_date: str, stream: str) -> Path:
        normalized_stream = str(stream or "").strip()
        if normalized_stream not in {EVENT_STREAM, INTENT_STREAM, REJECTION_STREAM}:
            raise ValueError(f"unsupported main selection runtime stream: {stream}")
        return self.stream_root / trade_date / f"{normalized_stream}.jsonl"

    def _append(
        self,
        *,
        trade_date: str,
        stream: str,
        record_type: str,
        payload: Mapping[str, Any],
        generated_at: str | None = None,
    ) -> dict[str, Any]:
        event = {
            "interface_version": EVENT_INTERFACE_VERSION,
            "event_id": uuid.uuid4().hex,
            "trade_date": str(trade_date),
            "stream": stream,
            "type": record_type,
            "generated_at": generated_at or _now_iso(),
            "payload": dict(payload),
        }
        path = self._stream_path(str(trade_date), stream)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        return event

    def append_event(
        self,
        *,
        trade_date: str,
        event_type: str,
        payload: Mapping[str, Any],
        generated_at: str | None = None,
    ) -> dict[str, Any]:
        return self._append(
            trade_date=trade_date,
            stream=EVENT_STREAM,
            record_type=event_type,
            payload=payload,
            generated_at=generated_at,
        )

    def append_intent(
        self,
        *,
        trade_date: str,
        intent_type: str,
        payload: Mapping[str, Any],
        generated_at: str | None = None,
    ) -> dict[str, Any]:
        return self._append(
            trade_date=trade_date,
            stream=INTENT_STREAM,
            record_type=intent_type,
            payload=payload,
            generated_at=generated_at,
        )

    def append_rejection(
        self,
        *,
        trade_date: str,
        rejection_type: str,
        payload: Mapping[str, Any],
        generated_at: str | None = None,
    ) -> dict[str, Any]:
        return self._append(
            trade_date=trade_date,
            stream=REJECTION_STREAM,
            record_type=rejection_type,
            payload=payload,
            generated_at=generated_at,
        )

    def load_stream(self, trade_date: str, stream: str = EVENT_STREAM) -> list[dict[str, Any]]:
        path = self._stream_path(str(trade_date), stream)
        if not path.exists():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def list_trade_dates(self) -> list[str]:
        if not self.stream_root.exists():
            return []
        return sorted(
            path.name
            for path in self.stream_root.iterdir()
            if path.is_dir()
        )

    def load_all_streams(self, trade_date: str) -> dict[str, list[dict[str, Any]]]:
        return {
            EVENT_STREAM: self.load_stream(trade_date, EVENT_STREAM),
            INTENT_STREAM: self.load_stream(trade_date, INTENT_STREAM),
            REJECTION_STREAM: self.load_stream(trade_date, REJECTION_STREAM),
        }


__all__ = [
    "EVENT_INTERFACE_VERSION",
    "EVENT_STREAM",
    "INTENT_STREAM",
    "MainSelectionRuntimeEventRepository",
    "REJECTION_STREAM",
]
