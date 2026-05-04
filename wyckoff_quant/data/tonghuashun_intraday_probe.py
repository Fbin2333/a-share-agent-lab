"""
同花顺分钟线 / 盘口 / 逐笔缓存探测层。

用途不是直接给策略下结论，而是先回答两个基础问题：
1. 当前同花顺 Mac 客户端是否把这些数据落进本地缓存
2. 落地后的 request_key / payload 形状大概长什么样
"""

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .tonghuashun_local_provider import (
    DEFAULT_SEGMENT,
    SUPPORTED_SEGMENTS,
    TonghuashunLocalProvider,
)

CATEGORY_KEYWORDS = {
    "minute": (
        "minute",
        "minline",
        "mline",
        "timeline",
        "timeshare",
        "time_share",
        "trend",
        "trendline",
        "fen时",
        "分时",
        "走势",
        "kline",
    ),
    "orderbook": (
        "orderbook",
        "depth",
        "fivequote",
        "five_quote",
        "盘口",
        "委买",
        "委卖",
        "买一",
        "卖一",
        "bid",
        "ask",
        "bids",
        "asks",
        "buy1",
        "sell1",
        "level2",
    ),
    "ticks": (
        "tick",
        "ticks",
        "trade",
        "trades",
        "deal",
        "deals",
        "timeandsales",
        "逐笔",
        "成交明细",
        "成交",
    ),
}

EXCLUDED_REQUEST_HINTS = (
    "/base/news/",
    "/base/noticereport/",
    "/news/push/",
    "/field/",
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalize_text(value: Any) -> str:
    return str(value or "").strip().lower().replace("-", "").replace("_", "")


def _preview_payload(payload: Any, limit: int = 300) -> str:
    if isinstance(payload, str):
        text = payload
    else:
        try:
            text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        except TypeError:
            text = str(payload)
    text = text.replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _collect_payload_terms(payload: Any, *, limit: int = 120) -> list[str]:
    terms: list[str] = []

    def _walk(node: Any) -> None:
        if len(terms) >= limit:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                terms.append(_normalize_text(key))
                if len(terms) >= limit:
                    return
                if isinstance(value, (Mapping, list, tuple)):
                    _walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node[:12]:
                if isinstance(item, (Mapping, list, tuple)):
                    _walk(item)
                if len(terms) >= limit:
                    return

    _walk(payload)
    return [item for item in terms if item]


def _describe_payload(payload: Any) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        keys = [str(key) for key in list(payload.keys())[:12]]
        return {
            "shape": "mapping",
            "top_level_keys": keys,
            "size_hint": len(payload),
        }
    if isinstance(payload, list):
        sample_keys: list[str] = []
        for item in payload[:3]:
            if isinstance(item, Mapping):
                sample_keys.extend(str(key) for key in list(item.keys())[:6])
        return {
            "shape": "list",
            "size_hint": len(payload),
            "sample_keys": sample_keys[:12],
        }
    return {
        "shape": type(payload).__name__,
        "size_hint": None,
    }


def analyze_intraday_payload(
    *,
    entry_id: int | None,
    request_key: str,
    payload: Any,
    payload_type: str,
    source_path: str | None = None,
) -> dict[str, Any] | None:
    request_text = _normalize_text(request_key)
    if any(_normalize_text(item) in request_text for item in EXCLUDED_REQUEST_HINTS):
        return None
    payload_terms = _collect_payload_terms(payload)
    combined_terms = " ".join([request_text, *payload_terms])

    categories: list[dict[str, Any]] = []
    for category, keywords in CATEGORY_KEYWORDS.items():
        matched = sorted(
            {
                keyword
                for keyword in keywords
                if keyword and _normalize_text(keyword) in combined_terms
            }
        )
        if not matched:
            continue
        score = 0
        for keyword in matched:
            normalized = _normalize_text(keyword)
            if normalized in request_text:
                score += 3
            elif normalized in payload_terms:
                score += 2
            else:
                score += 1
        categories.append(
            {
                "category": category,
                "score": score,
                "matched_terms": matched,
            }
        )

    if not categories:
        return None

    categories.sort(key=lambda item: (-int(item["score"]), str(item["category"])))
    best = categories[0]
    score = int(best["score"])
    confidence = "high" if score >= 6 else ("medium" if score >= 3 else "low")
    return {
        "entry_id": entry_id,
        "request_key": request_key,
        "payload_type": payload_type,
        "category": best["category"],
        "confidence": confidence,
        "score": score,
        "matched_terms": best["matched_terms"],
        "source_path": source_path,
        "payload_preview": _preview_payload(payload),
        "payload_shape": _describe_payload(payload),
        "all_candidate_categories": categories,
    }


def _capture_rows(
    provider: TonghuashunLocalProvider,
    code: str,
    *,
    segment: str,
    refresh_ui: bool,
    timeout: float,
    poll_interval: float,
    stabilize_window: float,
    limit: int,
    watch_seconds: float,
) -> tuple[list[Any], list[Any], bool]:
    provider.ensure_available()
    if not refresh_ui:
        if watch_seconds > 0:
            after_entry = provider.get_max_entry_id()
            deadline = time.time() + watch_seconds
            collected: dict[int, Any] = {}
            while time.time() < deadline:
                rows = provider.fetch_cache_rows(code, after_entry=after_entry, limit=limit)
                for row in rows:
                    collected[int(row["entry_ID"])] = row
                time.sleep(poll_interval)
            rows = sorted(
                collected.values(),
                key=lambda row: int(row["entry_ID"]),
                reverse=True,
            )[:limit]
        else:
            rows = provider.fetch_cache_rows(code, after_entry=0, limit=limit)
        history = provider.read_search_history()
        return rows, history, False

    cache_marker = provider.get_max_entry_id()
    provider.launch_app()
    provider.submit_code(code, segment)
    rows = provider.wait_for_cache_rows(
        code=code,
        after_entry=cache_marker,
        timeout=timeout,
        poll_interval=poll_interval,
        stabilize_window=stabilize_window,
    )
    history = provider.wait_for_search_history(
        code=code,
        timeout=min(timeout, 3.0),
        poll_interval=poll_interval,
    )

    direct_input_used = False
    if not rows and not any(getattr(item, "code", "") == code for item in history):
        cache_marker = provider.get_max_entry_id()
        provider.submit_code_directly(code)
        rows = provider.wait_for_cache_rows(
            code=code,
            after_entry=cache_marker,
            timeout=timeout,
            poll_interval=poll_interval,
            stabilize_window=stabilize_window,
        )
        history = provider.wait_for_search_history(
            code=code,
            timeout=min(timeout, 3.0),
            poll_interval=poll_interval,
        )
        direct_input_used = True

    return rows[:limit], history, direct_input_used


def probe_tonghuashun_intraday(
    code: str,
    *,
    provider: TonghuashunLocalProvider | None = None,
    refresh_ui: bool = True,
    segment: str = DEFAULT_SEGMENT,
    timeout: float = 8.0,
    poll_interval: float = 0.5,
    stabilize_window: float = 1.5,
    limit: int = 80,
    watch_seconds: float = 0.0,
    save_dir: str | Path | None = None,
    dump_matches: bool = False,
) -> dict[str, Any]:
    if segment not in SUPPORTED_SEGMENTS:
        raise ValueError(f"不支持的 segment: {segment}")

    provider = provider or TonghuashunLocalProvider()
    rows, history, direct_input_used = _capture_rows(
        provider,
        code,
        segment=segment,
        refresh_ui=refresh_ui,
        timeout=timeout,
        poll_interval=poll_interval,
        stabilize_window=stabilize_window,
        limit=limit,
        watch_seconds=watch_seconds,
    )
    probe_context = provider.collect_probe_data(code, rows, history)

    matches: list[dict[str, Any]] = []
    dumped_files: list[str] = []
    for row in rows:
        raw_text, source_path = provider.receiver_data_to_text(row)
        payload_type, payload = provider.parse_payload(raw_text)
        analyzed = analyze_intraday_payload(
            entry_id=int(row["entry_ID"]),
            request_key=str(row["request_key"] or ""),
            payload=payload,
            payload_type=payload_type,
            source_path=source_path,
        )
        if analyzed is None:
            continue
        if dump_matches and save_dir is not None:
            target_dir = Path(save_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            path = target_dir / f"{int(row['entry_ID'])}_{analyzed['category']}.{payload_type}.txt"
            path.write_text(raw_text, encoding="utf-8")
            analyzed["raw_dump_path"] = str(path)
            dumped_files.append(str(path))
        matches.append(analyzed)

    matches.sort(
        key=lambda item: (
            -int(item["score"]),
            -int(item["entry_id"] or 0),
            str(item["category"]),
        )
    )

    category_counter = Counter(str(item["category"]) for item in matches)
    confidence_counter = Counter(str(item["confidence"]) for item in matches)
    result = {
        "interface_version": "tonghuashun-intraday-probe/v1",
        "code": code,
        "captured_at": _now_iso(),
        "refresh_ui": refresh_ui,
        "watch_seconds": watch_seconds if not refresh_ui else 0.0,
        "segment": segment if refresh_ui else None,
        "row_count": len(rows),
        "match_count": len(matches),
        "direct_input_fallback_used": direct_input_used,
        "resolved_stock": probe_context.get("resolved_stock"),
        "summary": {
            "categories": dict(category_counter),
            "confidence": dict(confidence_counter),
        },
        "matches": matches,
        "cache_entries": probe_context.get("cache_entries", []),
    }

    if dumped_files:
        result["dumped_files"] = dumped_files

    if save_dir is not None:
        target_dir = Path(save_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        summary_path = target_dir / f"{code}_summary.json"
        summary_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        result["summary_path"] = str(summary_path)

    return result


__all__ = [
    "SUPPORTED_SEGMENTS",
    "analyze_intraday_payload",
    "probe_tonghuashun_intraday",
]
