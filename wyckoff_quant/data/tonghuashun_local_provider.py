"""
同花顺本地数据提供层。

对上层暴露一个稳定的 Python API：
- probe(code): 可选触发 UI 刷新后采集本地缓存
- read_cached(code): 只读当前已有缓存
"""

from __future__ import annotations

import json
import plistlib
import re
import sqlite3
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

APP_BUNDLE_ID = "cn.com.10jqka.macstockPro"
PROCESS_NAME = "同花顺"
DEFAULT_SEGMENT = "沪深"
SUPPORTED_SEGMENTS = ("沪深", "港股", "美股", "期货", "问AI")
UUID_LIKE_RE = re.compile(r"^[A-F0-9-]{36}$")
JSONP_RE = re.compile(r"^[^(]+\((.*)\)\s*;?\s*$", re.DOTALL)
TITLE_NAME_RE = re.compile(r"^([\u4e00-\u9fffA-Za-z0-9\-*()（）]+)[：:]")
APPLESCRIPT_UNSAFE_RE = re.compile(r'["\\\r\n\t]')

MARKET_LABELS = {
    "USHA": "沪市A股",
    "USZA": "深市A股",
    "USHI": "上证指数",
    "USZI": "深证指数",
    "HK": "港股",
    "US": "美股",
}

REQUEST_MARKET_HINTS = {
    "/17/": ("USHA", "沪市A股"),
    "/33/": ("USZA", "深市A股"),
}


@dataclass
class SearchHistoryItem:
    code: str
    name: str
    market: str
    market_label: str
    raw: str


@dataclass
class CacheEntry:
    entry_id: int
    request_key: str
    time_stamp: str | None
    is_data_on_fs: bool
    source_path: str | None
    payload_type: str
    payload_size: int


class TonghuashunLocalProvider:
    """同花顺原生 Mac 客户端的本地缓存提供器。"""

    def __init__(
        self,
        *,
        container_root: str | Path = Path.home()
        / "Library/Containers/cn.com.10jqka.macstockPro",
        app_bundle_id: str = APP_BUNDLE_ID,
        process_name: str = PROCESS_NAME,
    ) -> None:
        self.container_root = Path(container_root)
        self.app_bundle_id = app_bundle_id
        self.process_name = process_name
        self.preferences_path = (
            self.container_root
            / "Data/Library/Preferences/cn.com.10jqka.macstockPro.plist"
        )
        self.cache_db_path = (
            self.container_root
            / "Data/Library/Caches/cn.com.10jqka.macstockPro/Cache.db"
        )
        self.fs_cache_dir = (
            self.container_root
            / "Data/Library/Caches/cn.com.10jqka.macstockPro/fsCachedData"
        )

    def ensure_available(self) -> None:
        missing = [
            str(path)
            for path in (self.preferences_path, self.cache_db_path, self.fs_cache_dir)
            if not path.exists()
        ]
        if missing:
            raise FileNotFoundError(
                "未找到同花顺本地数据目录，请先打开一次同花顺 2。\n"
                + "\n".join(missing)
            )

    def probe(
        self,
        code: str,
        *,
        segment: str = DEFAULT_SEGMENT,
        refresh_ui: bool = True,
        timeout: float = 8.0,
        poll_interval: float = 0.5,
        stabilize_window: float = 1.5,
    ) -> dict[str, Any]:
        self.ensure_available()
        self._validate_segment(segment)

        if refresh_ui:
            cache_marker = self.get_max_entry_id()
            self.launch_app()
            self.submit_code(code, segment)
            rows = self.wait_for_cache_rows(
                code=code,
                after_entry=cache_marker,
                timeout=timeout,
                poll_interval=poll_interval,
                stabilize_window=stabilize_window,
            )
            history = self.wait_for_search_history(
                code=code,
                timeout=min(timeout, 3.0),
                poll_interval=poll_interval,
            )

            direct_input_used = False
            if not rows and not any(item.code == code for item in history):
                cache_marker = self.get_max_entry_id()
                self.submit_code_directly(code)
                rows = self.wait_for_cache_rows(
                    code=code,
                    after_entry=cache_marker,
                    timeout=timeout,
                    poll_interval=poll_interval,
                    stabilize_window=stabilize_window,
                )
                history = self.wait_for_search_history(
                    code=code,
                    timeout=min(timeout, 3.0),
                    poll_interval=poll_interval,
                )
                direct_input_used = True

            if not rows and not any(item.code == code for item in history):
                raise RuntimeError(
                    "未捕获到该代码的本地缓存记录。请确认同花顺窗口位于前台，且当前页面支持代码跳转。"
                )

            result = self.collect_probe_data(code, rows, history)
            result["meta"] = {
                "provider": "tonghuashun_local",
                "interface_version": "probe/v1",
                "refresh_ui": True,
                "segment": segment,
                "direct_input_fallback_used": direct_input_used,
                "cache_entry_count": len(result["cache_entries"]),
            }
            return result

        rows = self.fetch_cache_rows(code, after_entry=0)
        history = self.read_search_history()
        result = self.collect_probe_data(code, rows, history)
        result["meta"] = {
            "provider": "tonghuashun_local",
            "interface_version": "probe/v1",
            "refresh_ui": False,
            "segment": None,
            "direct_input_fallback_used": False,
            "cache_entry_count": len(result["cache_entries"]),
        }
        return result

    def read_cached(self, code: str) -> dict[str, Any]:
        return self.probe(code, refresh_ui=False)

    def get_max_entry_id(self) -> int:
        with sqlite3.connect(self.cache_db_path) as connection:
            value = connection.execute(
                "SELECT COALESCE(MAX(entry_ID), 0) FROM cfurl_cache_response"
            ).fetchone()[0]
        return int(value or 0)

    def launch_app(self) -> None:
        subprocess.run(
            ["open", "-b", self.app_bundle_id],
            check=True,
            capture_output=True,
        )
        time.sleep(1.2)

    def submit_code(self, code: str, segment: str) -> None:
        safe_code = self._validate_ui_text(code, label="code")
        safe_segment = self._validate_ui_text(segment, label="segment")
        bundle_id = self._applescript_string(self.app_bundle_id)
        process_name = self._applescript_string(self.process_name)
        script = f'''
tell application id {bundle_id} to activate
delay 0.8
tell application "System Events"
    if not (exists process {process_name}) then
        error "同花顺进程未启动"
    end if
    tell process {process_name}
        set frontmost to true
        click menu item "键盘精灵" of menu 1 of menu bar item "快捷键" of menu bar 1
        delay 0.4
        try
            click button {self._applescript_string(safe_segment)} of window 1
        end try
        delay 0.1
        keystroke "a" using {{command down}}
        key code 51
        keystroke {self._applescript_string(safe_code)}
        delay 0.2
        key code 36
    end tell
end tell
'''
        self.run_osascript(script)

    def submit_code_directly(self, code: str) -> None:
        safe_code = self._validate_ui_text(code, label="code")
        bundle_id = self._applescript_string(self.app_bundle_id)
        process_name = self._applescript_string(self.process_name)
        script = f'''
tell application id {bundle_id} to activate
delay 0.8
tell application "System Events"
    if not (exists process {process_name}) then
        error "同花顺进程未启动"
    end if
    tell process {process_name}
        set frontmost to true
        key code 53
        delay 0.1
        keystroke {self._applescript_string(safe_code)}
        delay 0.2
        key code 36
    end tell
end tell
'''
        self.run_osascript(script)

    def read_search_history(self) -> list[SearchHistoryItem]:
        with self.preferences_path.open("rb") as handle:
            data = plistlib.load(handle)

        items: list[SearchHistoryItem] = []
        for raw in data.get("searchHistoryArrayKey", []):
            parts = raw.split("|")
            if len(parts) < 3:
                continue
            code, name, market = parts[:3]
            items.append(
                SearchHistoryItem(
                    code=code,
                    name=name,
                    market=market,
                    market_label=MARKET_LABELS.get(market, market),
                    raw=raw,
                )
            )
        return items

    def fetch_cache_rows(
        self,
        code: str,
        *,
        after_entry: int = 0,
        limit: int = 30,
    ) -> list[sqlite3.Row]:
        query = """
            SELECT
                r.entry_ID,
                r.request_key,
                r.time_stamp,
                d.isDataOnFS,
                d.receiver_data
            FROM cfurl_cache_response AS r
            JOIN cfurl_cache_receiver_data AS d
                ON r.entry_ID = d.entry_ID
            WHERE r.request_key LIKE ?
              AND r.entry_ID > ?
            ORDER BY r.entry_ID DESC
            LIMIT ?
        """
        with sqlite3.connect(self.cache_db_path) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                query,
                (f"%{code}%", after_entry, limit),
            ).fetchall()
        return rows

    def wait_for_cache_rows(
        self,
        *,
        code: str,
        after_entry: int,
        timeout: float,
        poll_interval: float,
        stabilize_window: float,
    ) -> list[sqlite3.Row]:
        deadline = time.time() + timeout
        latest_rows: list[sqlite3.Row] = []
        last_change_at: float | None = None

        while time.time() < deadline:
            rows = self.fetch_cache_rows(code, after_entry=after_entry)
            if rows:
                current_signature = [row["entry_ID"] for row in rows]
                latest_signature = [row["entry_ID"] for row in latest_rows]
                if current_signature != latest_signature:
                    latest_rows = rows
                    last_change_at = time.time()
                elif last_change_at and time.time() - last_change_at >= stabilize_window:
                    return latest_rows
            time.sleep(poll_interval)

        return latest_rows or self.fetch_cache_rows(code, after_entry=0)

    def wait_for_search_history(
        self,
        *,
        code: str,
        timeout: float,
        poll_interval: float,
    ) -> list[SearchHistoryItem]:
        deadline = time.time() + timeout
        last_history: list[SearchHistoryItem] = []

        while time.time() < deadline:
            last_history = self.read_search_history()
            if any(item.code == code for item in last_history):
                return last_history
            time.sleep(poll_interval)

        return last_history or self.read_search_history()

    def collect_probe_data(
        self,
        code: str,
        rows: list[sqlite3.Row],
        history: list[SearchHistoryItem],
    ) -> dict[str, Any]:
        latest_match = next((item for item in history if item.code == code), None)
        entries: list[CacheEntry] = []
        highlight_tags: list[dict[str, Any]] = []
        news_items: list[dict[str, Any]] = []
        notice_items: list[dict[str, Any]] = []
        other_payloads: list[dict[str, Any]] = []

        seen_tag_keys: set[tuple[Any, ...]] = set()
        seen_news_keys: set[str] = set()
        seen_notice_keys: set[str] = set()

        for row in rows:
            raw_text, source_path = self.receiver_data_to_text(row)
            payload_type, payload = self.parse_payload(raw_text)

            entries.append(
                CacheEntry(
                    entry_id=int(row["entry_ID"]),
                    request_key=row["request_key"],
                    time_stamp=row["time_stamp"],
                    is_data_on_fs=bool(row["isDataOnFS"]),
                    source_path=source_path,
                    payload_type=payload_type,
                    payload_size=len(raw_text.encode("utf-8")),
                )
            )

            request_key = row["request_key"]
            if "highlight/tag/get" in request_key and isinstance(payload, dict):
                for item in payload.get("data", []):
                    normalized = self.normalize_tag(item)
                    dedupe_key = (
                        normalized["tag_name"],
                        normalized["type"],
                        normalized["query"],
                    )
                    if dedupe_key in seen_tag_keys:
                        continue
                    seen_tag_keys.add(dedupe_key)
                    highlight_tags.append(normalized)
                continue

            if "/base/news/" in request_key and isinstance(payload, dict):
                for item in payload.get("data", []):
                    normalized = self.normalize_feed_item(item)
                    dedupe_key = str(normalized["item_id"] or normalized["title"])
                    if dedupe_key in seen_news_keys:
                        continue
                    seen_news_keys.add(dedupe_key)
                    news_items.append(normalized)
                continue

            if "/base/noticeReport/" in request_key and isinstance(payload, dict):
                for item in payload.get("data", []):
                    normalized = self.normalize_feed_item(item)
                    dedupe_key = str(normalized["item_id"] or normalized["title"])
                    if dedupe_key in seen_notice_keys:
                        continue
                    seen_notice_keys.add(dedupe_key)
                    notice_items.append(normalized)
                continue

            preview = payload[:300] if isinstance(payload, str) else payload
            other_payloads.append(
                {
                    "entry_id": row["entry_ID"],
                    "request_key": request_key,
                    "payload_type": payload_type,
                    "payload_preview": preview,
                }
            )

        if latest_match:
            resolved_stock = asdict(latest_match)
            resolved_stock["source"] = "search_history"
        else:
            inferred_market, inferred_market_label = self.infer_market_from_request_keys(
                [entry.request_key for entry in entries]
            )
            inferred_name = self.infer_name_from_feeds(notice_items, news_items)
            resolved_stock = None
            if inferred_name or inferred_market:
                resolved_stock = {
                    "code": code,
                    "name": inferred_name,
                    "market": inferred_market,
                    "market_label": inferred_market_label,
                    "raw": None,
                    "source": "cache_inference",
                }

        return {
            "code": code,
            "resolved_stock": resolved_stock,
            "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "highlight_tags": highlight_tags,
            "latest_news": news_items[:10],
            "latest_notices": notice_items[:10],
            "cache_entries": [asdict(entry) for entry in entries],
            "other_payloads": other_payloads[:5],
        }

    def receiver_data_to_text(self, row: sqlite3.Row) -> tuple[str, str | None]:
        payload = row["receiver_data"]
        if isinstance(payload, str):
            raw_text = payload
        else:
            raw_text = bytes(payload).decode("utf-8", errors="replace")

        source_path: str | None = None
        if row["isDataOnFS"] and UUID_LIKE_RE.match(raw_text):
            cache_path = self.fs_cache_dir / raw_text
            if cache_path.exists():
                raw_text = cache_path.read_text("utf-8")
                source_path = str(cache_path)
        return raw_text, source_path

    @staticmethod
    def parse_payload(raw_text: str) -> tuple[str, Any]:
        stripped = raw_text.strip()
        if not stripped:
            return "empty", {}

        if stripped.startswith("{") or stripped.startswith("["):
            try:
                return "json", json.loads(stripped)
            except json.JSONDecodeError:
                return "text", stripped

        jsonp_match = JSONP_RE.match(stripped)
        if jsonp_match:
            try:
                return "jsonp", json.loads(jsonp_match.group(1))
            except json.JSONDecodeError:
                return "text", stripped

        return "text", stripped

    @staticmethod
    def normalize_tag(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "tag_name": item.get("tagName"),
            "type": item.get("type"),
            "is_bull": item.get("isBull"),
            "query": item.get("query"),
            "abstract": item.get("abstractText") or item.get("keyMsg"),
        }

    @classmethod
    def normalize_feed_item(cls, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "item_id": item.get("itemId"),
            "title": item.get("title"),
            "tag": item.get("tag"),
            "date": item.get("date"),
            "time": item.get("time"),
            "local_time": cls.format_epoch(item.get("time")),
            "abstract": item.get("abstract"),
            "url": item.get("jumpUrl") or item.get("tagUrl"),
        }

    @staticmethod
    def infer_market_from_request_keys(
        request_keys: list[str],
    ) -> tuple[str | None, str | None]:
        for request_key in request_keys:
            for marker, market_info in REQUEST_MARKET_HINTS.items():
                if marker in request_key:
                    return market_info
        return None, None

    @staticmethod
    def infer_name_from_feeds(*feed_groups: list[dict[str, Any]]) -> str | None:
        for feed_group in feed_groups:
            for item in feed_group:
                title = item.get("title") or ""
                match = TITLE_NAME_RE.match(title)
                if match:
                    return match.group(1)
        return None

    @staticmethod
    def format_epoch(value: Any) -> str | None:
        if not isinstance(value, (int, float)):
            return None
        try:
            return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, OSError):
            return None

    def run_osascript(self, script: str) -> str:
        result = subprocess.run(
            ["osascript"],
            input=script,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            error_text = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                "AppleScript 执行失败。请确认 Codex/Terminal 已获得“辅助功能”权限。\n"
                f"原始错误: {error_text}"
            )
        return result.stdout.strip()

    @staticmethod
    def _validate_segment(segment: str) -> None:
        if segment not in SUPPORTED_SEGMENTS:
            raise ValueError(
                f"不支持的 segment: {segment}。可选值: {', '.join(SUPPORTED_SEGMENTS)}"
            )

    @staticmethod
    def _validate_ui_text(value: str, *, label: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError(f"{label} 不能为空")
        if len(text) > 64 or APPLESCRIPT_UNSAFE_RE.search(text):
            raise ValueError(f"{label} 包含不安全的 UI 自动化字符")
        return text

    @staticmethod
    def _applescript_string(value: str) -> str:
        text = str(value)
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
