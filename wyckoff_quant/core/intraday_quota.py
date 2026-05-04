"""
盘中信息获取配额管理器。

规则：
- watched 股票（≤5只）：每只每 30 分钟可刷新一次，无次数上限
- 非 watched 股票：全天共享 4 次配额
- 配额耗尽后仍可执行买卖，使用缓存数据
- 每个 agent 每个交易日独立配额
- 持久化到 runtime/intraday_quota/{agent_id}_{date}.json
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WATCHED_COOLDOWN_SECONDS = 30 * 60  # 30 分钟
NON_WATCHED_DAILY_QUOTA = 4
MAX_WATCHED_COUNT = 5


class IntradayQuotaManager:

    def __init__(self, agent_id: str, runtime_root: str | Path, trade_date: str | None = None) -> None:
        self.agent_id = agent_id
        self.root = Path(runtime_root)
        self.trade_date = trade_date or datetime.now().astimezone().date().isoformat()
        self._quota_dir = self.root / "intraday_quota"
        self._quota_dir.mkdir(parents=True, exist_ok=True)
        self._state = self._load()

    # ── 公开接口 ──────────────────────────────────────────────────────────────

    def declare_watched(self, symbols: list[str]) -> None:
        """Agent 声明它关注的股票列表（最多 MAX_WATCHED_COUNT 只）。"""
        self._state["watched"] = [s.split(".")[0] for s in symbols[:MAX_WATCHED_COUNT]]
        self._save()

    def can_fetch(self, symbol: str) -> bool:
        """判断当前是否可以为该股票发起新的信息获取。"""
        code = symbol.split(".")[0]
        if code in self._state.get("watched", []):
            return self._watched_cooldown_ok(code)
        return self._state.get("non_watched_used", 0) < NON_WATCHED_DAILY_QUOTA

    def consume(self, symbol: str) -> None:
        """记录一次信息获取消耗。"""
        code = symbol.split(".")[0]
        now_iso = datetime.now(timezone.utc).isoformat()
        if code in self._state.get("watched", []):
            log = self._state.setdefault("fetch_log", [])
            log.append({"symbol": code, "ts": now_iso, "type": "watched"})
        else:
            self._state["non_watched_used"] = self._state.get("non_watched_used", 0) + 1
            log = self._state.setdefault("fetch_log", [])
            log.append({"symbol": code, "ts": now_iso, "type": "non_watched"})
        self._save()

    def status(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "trade_date": self.trade_date,
            "watched": self._state.get("watched", []),
            "non_watched_used": self._state.get("non_watched_used", 0),
            "non_watched_remaining": max(0, NON_WATCHED_DAILY_QUOTA - self._state.get("non_watched_used", 0)),
        }

    # ── 内部 ──────────────────────────────────────────────────────────────────

    def _watched_cooldown_ok(self, code: str) -> bool:
        log = self._state.get("fetch_log", [])
        now_ts = datetime.now(timezone.utc).timestamp()
        for entry in reversed(log):
            if entry.get("symbol") == code and entry.get("type") == "watched":
                try:
                    last_ts = datetime.fromisoformat(entry["ts"]).timestamp()
                    return (now_ts - last_ts) >= WATCHED_COOLDOWN_SECONDS
                except Exception:
                    return True
        return True  # 从未获取过，可以获取

    def _load(self) -> dict[str, Any]:
        path = self._quota_dir / f"{self.agent_id}_{self.trade_date}.json"
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"watched": [], "non_watched_used": 0, "fetch_log": []}

    def _save(self) -> None:
        path = self._quota_dir / f"{self.agent_id}_{self.trade_date}.json"
        path.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")


__all__ = ["IntradayQuotaManager", "WATCHED_COOLDOWN_SECONDS", "NON_WATCHED_DAILY_QUOTA", "MAX_WATCHED_COUNT"]
