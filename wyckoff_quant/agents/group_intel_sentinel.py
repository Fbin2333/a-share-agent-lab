from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

from wyckoff_quant.interfaces.ai_intel_context import (
    get_intel_snapshot,
    get_sse_etf_snapshot,
)
from wyckoff_quant.interfaces.openclaw_group_notifier import OpenClawGroupNotifier
from wyckoff_quant.intel.sse_etf_snapshot import render_sse_etf_snapshot


AGENT_ID = "intel_sentinel"
WATCH_PHASE = "intel_watch"
MENTION_PHASE = "mention_reply"
ETF_SUMMARY_PHASE = "daily_etf_summary"
MENTION_PATTERN = re.compile(r"@_user_\d+")
PROCESSED_MESSAGE_LIMIT = 200
MENTION_LOOKBACK_MINUTES = 30
PIZZA_EXTREME_THRESHOLD = 7.0
PIZZA_SPIKE_DELTA = 1.5
PIZZA_SPECIAL_SPIKE_DELTA = 1.0
PIZZA_SPECIAL_HIGH_REARM_DELTA = 0.5


def _now_local() -> datetime:
    return datetime.now().astimezone()


class GroupIntelSentinel:
    def __init__(
        self,
        *,
        runtime_root: str | Path,
        notifier: OpenClawGroupNotifier | None = None,
        intel_getter: Callable[[int], dict[str, Any]] = get_intel_snapshot,
        etf_getter: Callable[..., dict[str, Any]] = get_sse_etf_snapshot,
        now_provider: Callable[[], datetime] = _now_local,
    ) -> None:
        self.runtime_root = Path(runtime_root)
        self.notifier = notifier or OpenClawGroupNotifier.from_runtime_root(runtime_root)
        self.intel_getter = intel_getter
        self.etf_getter = etf_getter
        self.now_provider = now_provider

    @property
    def state_path(self) -> Path:
        return self.runtime_root / "agents" / AGENT_ID / "sentinel_state.json"

    def run_auto(self) -> dict[str, Any]:
        state = self._load_state()
        now = self.now_provider()
        trade_date = now.date().isoformat()
        snapshot = self._safe_intel_snapshot()
        etf_snapshot = self._safe_etf_snapshot(trade_date=trade_date)

        alerts = []
        alerts.extend(self._check_pizza_alerts(snapshot, state, trade_date))
        alerts.extend(self._check_treasury_alerts(snapshot, state, trade_date))
        etf_reports = self._safe_daily_etf_summary(etf_snapshot, state, trade_date)
        mention_replies = self._safe_reply_to_mentions(snapshot, etf_snapshot, state, trade_date)

        self._save_state(state)
        return {
            "agent_id": AGENT_ID,
            "trade_date": trade_date,
            "generated_at": now.isoformat(timespec="seconds"),
            "alerts": alerts,
            "mention_replies": mention_replies,
            "daily_etf_reports": etf_reports,
            "state_path": str(self.state_path),
        }

    def _safe_daily_etf_summary(
        self,
        etf_snapshot: Mapping[str, Any],
        state: dict[str, Any],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        try:
            reports = self._maybe_send_daily_etf_summary(etf_snapshot, state, trade_date)
        except Exception as exc:
            state["last_daily_etf_error"] = {
                "trade_date": trade_date,
                "error": str(exc),
            }
            return []
        state.pop("last_daily_etf_error", None)
        return reports

    def _safe_reply_to_mentions(
        self,
        snapshot: Mapping[str, Any],
        etf_snapshot: Mapping[str, Any],
        state: dict[str, Any],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        try:
            replies = self._reply_to_mentions(snapshot, etf_snapshot, state, trade_date)
        except Exception as exc:
            state["last_mention_reply_error"] = {
                "trade_date": trade_date,
                "error": str(exc),
            }
            return []
        state.pop("last_mention_reply_error", None)
        return replies

    def _safe_intel_snapshot(self) -> dict[str, Any]:
        try:
            return dict(self.intel_getter(5) or {})
        except Exception as exc:
            return {"error": str(exc)}

    def _safe_etf_snapshot(self, *, trade_date: str) -> dict[str, Any]:
        try:
            return dict(self.etf_getter(as_of_date=trade_date) or {})
        except TypeError:
            try:
                return dict(self.etf_getter(trade_date=trade_date) or {})
            except Exception as exc:
                return {"error": str(exc), "source": "sse_etf_tracker"}
        except Exception as exc:
            return {"error": str(exc), "source": "sse_etf_tracker"}

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {
                "processed_message_ids": [],
                "last_alert_keys": {},
                "last_observed": {},
                "last_daily_etf_key": "",
            }
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {
                "processed_message_ids": [],
                "last_alert_keys": {},
                "last_observed": {},
                "last_daily_etf_key": "",
            }

    def _save_state(self, state: Mapping[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _check_pizza_alerts(
        self,
        snapshot: Mapping[str, Any],
        state: dict[str, Any],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        pizza = snapshot.get("pizza_index")
        if not isinstance(pizza, Mapping) or pizza.get("error"):
            return []
        value = self._safe_float(pizza.get("value"))
        previous = self._safe_float(((state.get("last_observed") or {}).get("pizza_index") or {}).get("value"))
        delta = round(value - previous, 2) if previous else 0.0
        now = self.now_provider()
        in_special_window = self._is_special_pizza_window(now)
        condition = ""
        crossed_into_extreme = (not previous) or (previous < PIZZA_EXTREME_THRESHOLD <= value)
        if (
            in_special_window
            and value >= PIZZA_EXTREME_THRESHOLD
            and (crossed_into_extreme or delta >= PIZZA_SPECIAL_HIGH_REARM_DELTA)
        ):
            condition = "special_high"
        elif previous and delta >= PIZZA_SPIKE_DELTA:
            condition = "spike"
        elif previous and delta >= PIZZA_SPECIAL_SPIKE_DELTA and in_special_window and value >= 5.0:
            condition = "offhours_spike"
        state.setdefault("last_observed", {})["pizza_index"] = {
            "value": value,
            "fetched_at": str(pizza.get("fetched_at") or ""),
        }
        if not condition or self.notifier is None:
            return []
        window_tag = self._pizza_window_tag(now)
        alert_key = f"pizza:{condition}:{trade_date}:{window_tag}:{value:.2f}"
        if ((state.get("last_alert_keys") or {}).get("pizza_index")) == alert_key:
            return []
        lines = [
            f"披萨指数当前 {value:.2f}，状态 {pizza.get('interpretation') or 'unknown'}。",
            f"来源口径: {pizza.get('source_note') or 'PizzINT 的 Pentagon Pizza Index（五角大楼附近披萨店）'}。",
        ]
        if previous:
            lines.append(f"相对上次变化 {delta:+.2f}。")
        if condition == "special_high":
            lines.append("当前处于特殊时间窗口里的高位信号，建议重点留意外盘风险偏好和突发事件。")
        elif condition == "offhours_spike":
            lines.append("处于非交易/深夜时段的异常抬升，属于需要额外留意的特殊时间飙升。")
        else:
            lines.append("短时快速抬升，建议留意是否需要提前进入风险防守。")
        record = self.notifier.notify_custom_message(
            agent_id=AGENT_ID,
            trade_date=trade_date,
            phase=WATCH_PHASE,
            title="异常情报提醒",
            lines=lines,
            payload={"source": "pizza_index", "condition": condition, "value": value, "delta": delta},
        )
        state.setdefault("last_alert_keys", {})["pizza_index"] = alert_key
        return [record]

    def _is_special_pizza_window(self, current: datetime) -> bool:
        return current.hour < 8 or current.hour >= 21

    def _pizza_window_tag(self, current: datetime) -> str:
        if current.hour < 8:
            return "pre_open"
        if current.hour >= 21:
            return "night"
        return "regular"

    def _check_treasury_alerts(
        self,
        snapshot: Mapping[str, Any],
        state: dict[str, Any],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        treasury = snapshot.get("treasury_yield")
        if not isinstance(treasury, Mapping) or treasury.get("error"):
            return []
        value = self._safe_float(treasury.get("value"))
        previous = self._safe_float(((state.get("last_observed") or {}).get("treasury_yield") or {}).get("value"))
        delta = round(value - previous, 3) if previous else 0.0
        condition = ""
        if value >= 4.45:
            condition = "yield_high"
        elif value <= 4.20:
            condition = "yield_low"
        elif previous and abs(delta) >= 0.08:
            condition = "yield_jump"
        state.setdefault("last_observed", {})["treasury_yield"] = {
            "value": value,
            "fetched_at": str(treasury.get("fetched_at") or ""),
        }
        if not condition or self.notifier is None:
            return []
        alert_key = f"treasury:{condition}:{value:.3f}:{str(treasury.get('fetched_at') or '')[:16]}"
        if ((state.get("last_alert_keys") or {}).get("treasury_yield")) == alert_key:
            return []
        lines = [
            f"美国10年期国债收益率当前 {value:.3f}% ，来源 {treasury.get('resolved_via') or 'unknown'}。",
        ]
        if previous:
            lines.append(f"相对上次变化 {delta:+.3f}。")
        lines.append(str(treasury.get("interpretation") or "暂无解读"))
        if condition == "yield_high":
            lines.append("已经进入高位区，A股成长/科技承压风险上升。")
        elif condition == "yield_low":
            lines.append("已经进入偏低区，风险偏好有望改善。")
        else:
            lines.append("短时波动明显，建议留意盘前和开盘后的情绪扩散。")
        record = self.notifier.notify_custom_message(
            agent_id=AGENT_ID,
            trade_date=trade_date,
            phase=WATCH_PHASE,
            title="异常情报提醒",
            lines=lines,
            payload={"source": "treasury_yield", "condition": condition, "value": value, "delta": delta},
        )
        state.setdefault("last_alert_keys", {})["treasury_yield"] = alert_key
        return [record]

    def _reply_to_mentions(
        self,
        snapshot: Mapping[str, Any],
        etf_snapshot: Mapping[str, Any],
        state: dict[str, Any],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        if self.notifier is None:
            return []
        messages = self.notifier.fetch_recent_messages(page_size=20)
        members = {
            str(item.get("member_id") or ""): str(item.get("name") or "群友")
            for item in self.notifier.fetch_chat_members(page_size=50)
        }
        processed = list(state.get("processed_message_ids") or [])
        processed_set = set(processed)
        replies: list[dict[str, Any]] = []

        for item in reversed(messages):
            msg_id = str(item.get("message_id") or "")
            if not msg_id or msg_id in processed_set:
                continue
            message_time = self._message_time(item)
            if message_time is not None and self.now_provider() - message_time > timedelta(minutes=MENTION_LOOKBACK_MINUTES):
                processed.append(msg_id)
                continue
            if str((item.get("sender") or {}).get("sender_type") or "") != "user":
                processed.append(msg_id)
                continue
            if str(item.get("msg_type") or "") != "text":
                processed.append(msg_id)
                continue
            text = self._extract_text_body(item)
            if not MENTION_PATTERN.search(text):
                processed.append(msg_id)
                continue
            query = MENTION_PATTERN.sub("", text).strip()
            sender_id = str((item.get("sender") or {}).get("id") or "")
            sender_name = members.get(sender_id, "群友")
            lines = self._build_mention_reply_lines(
                sender_name=sender_name,
                query=query,
                snapshot=snapshot,
                etf_snapshot=etf_snapshot,
            )
            replies.append(
                self.notifier.notify_custom_message(
                    agent_id=AGENT_ID,
                    trade_date=trade_date,
                    phase=MENTION_PHASE,
                    title="群内情报回复",
                    lines=lines,
                    payload={
                        "message_id": msg_id,
                        "sender_id": sender_id,
                        "sender_name": sender_name,
                        "query": query,
                    },
                )
            )
            processed.append(msg_id)

        state["processed_message_ids"] = processed[-PROCESSED_MESSAGE_LIMIT:]
        return replies

    def _maybe_send_daily_etf_summary(
        self,
        etf_snapshot: Mapping[str, Any],
        state: dict[str, Any],
        trade_date: str,
    ) -> list[dict[str, Any]]:
        now = self.now_provider()
        if now.hour < 20 or self.notifier is None:
            return []
        if not isinstance(etf_snapshot, Mapping) or etf_snapshot.get("error"):
            return []
        if self._should_skip_stale_etf_summary(etf_snapshot, trade_date=trade_date):
            state["last_daily_etf_skip_reason"] = {
                "trade_date": trade_date,
                "stat_date": str(etf_snapshot.get("stat_date") or ""),
                "db_path": str(etf_snapshot.get("db_path") or ""),
                "reason": "snapshot_too_stale_for_auto_summary",
            }
            return []
        summary_key = f"{trade_date}:{etf_snapshot.get('stat_date')}"
        if str(state.get("last_daily_etf_key") or "") == summary_key:
            return []
        lines = [render_sse_etf_snapshot(dict(etf_snapshot))]
        top_moves = self._top_etf_moves(etf_snapshot)
        if top_moves:
            lines.append("重点份额变动:")
            lines.extend(top_moves)
        lines.append("这条晚报默认在晚间自动发送一次。")
        record = self.notifier.notify_custom_message(
            agent_id=AGENT_ID,
            trade_date=trade_date,
            phase=ETF_SUMMARY_PHASE,
            title="ETF份额晚报",
            lines=lines,
            payload=dict(etf_snapshot),
        )
        state["last_daily_etf_key"] = summary_key
        state.pop("last_daily_etf_skip_reason", None)
        return [record]

    def _should_skip_stale_etf_summary(
        self,
        etf_snapshot: Mapping[str, Any],
        *,
        trade_date: str,
    ) -> bool:
        stat_date = str(etf_snapshot.get("stat_date") or "").strip()
        if not stat_date:
            return True
        try:
            requested = date.fromisoformat(trade_date)
            actual = date.fromisoformat(stat_date)
        except ValueError:
            return False
        return (requested - actual).days > 1

    def _build_mention_reply_lines(
        self,
        *,
        sender_name: str,
        query: str,
        snapshot: Mapping[str, Any],
        etf_snapshot: Mapping[str, Any],
    ) -> list[str]:
        normalized = query.lower()
        lines = [f"{sender_name}，收到你的情报查询。"]
        appended = False
        if any(keyword in normalized for keyword in ("美债", "国债", "10年", "10y", "us10y", "treasury")):
            lines.extend(self._treasury_lines(snapshot.get("treasury_yield")))
            appended = True
        if any(keyword in normalized for keyword in ("披萨", "pizza")):
            lines.extend(self._pizza_lines(snapshot.get("pizza_index")))
            appended = True
        if any(keyword in normalized for keyword in ("etf", "份额", "国家队")):
            lines.append(render_sse_etf_snapshot(dict(etf_snapshot)))
            lines.extend(self._top_etf_moves(etf_snapshot))
            appended = True
        if any(keyword in normalized for keyword in ("宏观", "情报", "资讯", "总结")):
            if not appended:
                lines.extend(self._pizza_lines(snapshot.get("pizza_index")))
                lines.extend(self._treasury_lines(snapshot.get("treasury_yield")))
                lines.append(render_sse_etf_snapshot(dict(etf_snapshot)))
                appended = True
        if not appended:
            lines.append("目前支持直接问：美债、披萨指数、ETF份额、宏观总结。")
            lines.extend(self._pizza_lines(snapshot.get("pizza_index")))
            lines.extend(self._treasury_lines(snapshot.get("treasury_yield")))
        return lines

    def _pizza_lines(self, payload: Any) -> list[str]:
        if not isinstance(payload, Mapping) or payload.get("error"):
            return ["披萨指数当前暂不可用。"]
        return [
            f"披萨指数: {self._safe_float(payload.get('value')):.2f}",
            f"状态: {payload.get('interpretation') or 'unknown'}",
            f"口径: {payload.get('source_note') or 'PizzINT 的 Pentagon Pizza Index（五角大楼附近披萨店）'}",
        ]

    def _treasury_lines(self, payload: Any) -> list[str]:
        if not isinstance(payload, Mapping) or payload.get("error"):
            return ["美国10年期国债收益率当前暂不可用。"]
        return [
            f"美国10年期国债收益率: {self._safe_float(payload.get('value')):.3f}%",
            f"解读: {payload.get('interpretation') or '暂无解读'}",
        ]

    def _top_etf_moves(self, snapshot: Mapping[str, Any]) -> list[str]:
        items = list(snapshot.get("by_code") or [])
        ranked = sorted(
            (
                item for item in items
                if self._safe_float(item.get("delta")) != 0.0
            ),
            key=lambda item: abs(self._safe_float(item.get("delta"))),
            reverse=True,
        )[:3]
        lines = []
        for item in ranked:
            lines.append(
                f"- {item.get('sec_code')} {item.get('sec_name') or ''} | 变动 {self._safe_float(item.get('delta')):+.2f} 万份"
            )
        return lines

    def _extract_text_body(self, item: Mapping[str, Any]) -> str:
        body = item.get("body") or {}
        raw = str((body or {}).get("content") or "")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return raw
        return str(payload.get("text") or "").strip()

    def _message_time(self, item: Mapping[str, Any]) -> datetime | None:
        raw = str(item.get("create_time") or "").strip()
        if not raw:
            return None
        try:
            return datetime.fromtimestamp(int(raw) / 1000).astimezone()
        except (TypeError, ValueError, OSError):
            return None

    def _safe_float(self, value: Any, default: float = 0.0) -> float:
        try:
            if value in ("", None):
                return default
            return float(value)
        except (TypeError, ValueError):
            return default
