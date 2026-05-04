"""
OpenClaw 群通知器。

设计目标：
- 只做单向 outbound 通知，不把群消息回流给 agent
- 每个 agent 独立发自己的公共结果与执行结果，不做跨 agent 汇总
- 每个 agent 的通知留痕写到私有 outbox，便于追踪且不互相暴露
"""

from __future__ import annotations

import json
import mimetypes
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY


DEFAULT_OPENCLAW_HOME = Path.home() / ".openclaw"
DEFAULT_TARGET_CONFIG_NAME = "openclaw_group_target.json"
DEFAULT_BLACKBOX_MODE = "agent_isolated_outbound_only"
MAIN_AGENT_IDS = {
    spec.agent_id
    for spec in AGENT_REGISTRY
    if int(spec.generation or 0) == 0
}
AGENT_DISPLAY = {
    "wyckoff": {
        "codename": "主策一号·维科夫",
        "strategy_name": "维科夫结构主策略",
    },
    "chan": {
        "codename": "主策二号·缠策",
        "strategy_name": "缠路情绪主策略",
    },
    "wkfnew": {
        "codename": "主策三号·新维科夫",
        "strategy_name": "新维科夫漏斗主策略",
    },
    "chain": {
        "codename": "主策四号·产业链议价权",
        "strategy_name": "产业链议价权主策略",
    },
    "duanxian-king": {
        "codename": "主策五号·短线王",
        "strategy_name": "短线追涨与低吸主策略",
    },
    "pankou": {
        "codename": "主策六号·盘口解密",
        "strategy_name": "盘口解密主策略",
    },
    "zihan": {
        "codename": "主策七号·子涵反转",
        "strategy_name": "超跌反转共振主策略",
    },
    "oversold-hammer": {
        "codename": "主策八号·超跌锤子",
        "strategy_name": "超跌锤子反转主策略",
    },
    "oversold-engulf": {
        "codename": "主策九号·超跌吞没",
        "strategy_name": "超跌吞没反转主策略",
    },
    "stopping-volume-reversal": {
        "codename": "主策十号·止跌放量",
        "strategy_name": "放量止跌反转主策略",
    },
    "ma5-reclaim-reversal": {
        "codename": "主策十一号·五日线收复",
        "strategy_name": "五日线收复反转主策略",
    },
    "oversold-gap-reversal": {
        "codename": "主策十二号·跳空反包",
        "strategy_name": "跳空反包反转主策略",
    },
    "nirvana": {
        "codename": "主策十三号·涅槃",
        "strategy_name": "七层涅槃主策略",
    },
    "douyin-elite-signal": {
        "codename": "主策十四号·抖音高手",
        "strategy_name": "抖音高胜率荐股信号主策略",
    },
    "intel_sentinel": {
        "codename": "情报哨兵·灯塔",
        "strategy_name": "群情报监控与提醒",
    },
}
PHASE_LABELS = {
    "selection": "开盘前初选",
    "review": "10点复看",
    "close_review_prep": "14点资讯预取",
    "close_review": "14:45收盘前决策",
    "reflection": "20点复盘",
    "intel_watch": "盘中情报监控",
    "mention_reply": "群内问询回复",
    "daily_etf_summary": "每日ETF份额总结",
}
STATUS_LABELS = {
    "ok": "正常",
    "error": "异常",
    "skipped": "跳过",
    "blocked": "阻塞等待",
    "missing": "缺失",
}
ENTRY_PLAN_LABELS = {
    "buy_at_open": "开盘可买",
    "buy_now": "立即买入",
    "buy_before_close": "收盘前买入",
    "review_at_1000": "10点复看",
    "keep_waiting": "继续等待",
    "cancel": "取消/卖出",
    "watchlist": "观察",
    "no_action": "不动作",
    "prepared": "已预取",
}
RISK_LABELS = {
    "low": "低",
    "medium": "中",
    "high": "高",
}
POSTURE_LABELS = {
    "aggressive": "进攻",
    "balanced": "均衡",
    "defensive": "防守",
    "n/a": "无",
}
INTEL_SOURCE_LABELS = {
    "pizza_index": "披萨指数",
    "polymarket": "Polymarket",
    "treasury_yield": "美债收益率",
    "sse_etf_tracker": "国家队ETF份额",
    "openclaw_smoke_test": "通知链路烟测",
}


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _money(value: Any) -> str:
    return f"{_safe_float(value):,.2f}"


def _money_with_sign(value: Any) -> str:
    return f"{_safe_float(value):+,.2f}"


def _percent_text(value: Any) -> str:
    return f"{_safe_float(value) * 100:.0f}%"


def _trim_text(value: Any, limit: int = 160) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _display_text(mapping: Mapping[str, str], value: Any, default: str | None = None) -> str:
    text = str(value or "").strip()
    if not text:
        return default or ""
    return mapping.get(text, default or text)


def _resolve_runtime_config_path(runtime_root: str | Path) -> Path:
    runtime_root = Path(runtime_root)
    if runtime_root.name == "runtime":
        return runtime_root / DEFAULT_TARGET_CONFIG_NAME
    return runtime_root.parent / DEFAULT_TARGET_CONFIG_NAME


class OpenClawGroupNotifier:
    """把公共阶段结果和执行动作发到 OpenClaw 已接入的飞书群。"""

    def __init__(
        self,
        *,
        runtime_root: str | Path,
        chat_id: str,
        account_id: str = "main",
        openclaw_home: str | Path = DEFAULT_OPENCLAW_HOME,
        domain: str | None = None,
        blackbox_mode: str = DEFAULT_BLACKBOX_MODE,
        sender: Callable[[str], Mapping[str, Any]] | None = None,
        image_uploader: Callable[[Path], str] | None = None,
        image_sender: Callable[[str], Mapping[str, Any]] | None = None,
        file_uploader: Callable[[Path], str] | None = None,
        file_sender: Callable[[str], Mapping[str, Any]] | None = None,
    ) -> None:
        self.runtime_root = Path(runtime_root)
        self.chat_id = str(chat_id).strip()
        self.account_id = str(account_id).strip() or "main"
        self.openclaw_home = Path(openclaw_home).expanduser()
        self.blackbox_mode = str(blackbox_mode or DEFAULT_BLACKBOX_MODE)
        self._sender = sender or self._send_text_to_feishu
        self._image_uploader = image_uploader or self._upload_image_to_feishu
        self._image_sender = image_sender or self._send_image_to_feishu
        self._file_uploader = file_uploader or self._upload_file_to_feishu
        self._file_sender = file_sender or self._send_file_to_feishu
        self._token_cache: tuple[str, float] | None = None
        self._domain = self._normalize_domain(
            domain or self._load_account_config().get("domain")
        )

    @classmethod
    def from_runtime_root(
        cls,
        runtime_root: str | Path,
        *,
        sender: Callable[[str], Mapping[str, Any]] | None = None,
        image_uploader: Callable[[Path], str] | None = None,
        image_sender: Callable[[str], Mapping[str, Any]] | None = None,
        file_uploader: Callable[[Path], str] | None = None,
        file_sender: Callable[[str], Mapping[str, Any]] | None = None,
    ) -> "OpenClawGroupNotifier | None":
        config_path = _resolve_runtime_config_path(runtime_root)
        if not config_path.exists():
            return None
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        if not payload.get("enabled", True):
            return None
        chat_id = str(payload.get("chat_id") or "").strip()
        if not chat_id:
            raise ValueError(f"openclaw 群通知配置缺少 chat_id: {config_path}")
        return cls(
            runtime_root=runtime_root,
            chat_id=chat_id,
            account_id=str(payload.get("account_id") or "main"),
            openclaw_home=payload.get("openclaw_home") or DEFAULT_OPENCLAW_HOME,
            domain=payload.get("domain"),
            blackbox_mode=str(payload.get("blackbox_mode") or DEFAULT_BLACKBOX_MODE),
            sender=sender,
            image_uploader=image_uploader,
            image_sender=image_sender,
            file_uploader=file_uploader,
            file_sender=file_sender,
        )

    def notify_phase_result(self, agent_result: Mapping[str, Any]) -> dict[str, Any]:
        record = {
            "kind": "phase_result",
            "agent_id": str(agent_result.get("agent_id") or "unknown"),
            "trade_date": str(agent_result.get("trade_date") or ""),
            "phase": str(agent_result.get("phase") or ""),
            "status": "suppressed",
            "reason": "主策阶段文字播报已关闭，仅保留图片通知",
        }
        return record

    def notify_bridge_actions(
        self,
        phase_result: Mapping[str, Any],
        bridge_summary: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        del bridge_summary
        return [
            {
                "kind": "trade_execution",
                "trade_date": str(phase_result.get("trade_date") or ""),
                "phase": str(phase_result.get("phase") or ""),
                "status": "suppressed",
                "reason": "文字成交通知已关闭，仅发送主策持仓图",
            }
        ]

    def notify_league_settlement(self, settlement: Mapping[str, Any]) -> dict[str, Any]:
        """发送联赛月度结算通知到飞书群。"""
        content = self._format_league_settlement(settlement)
        return self._dispatch(
            kind="league_settlement",
            agent_id="league",
            trade_date=str(settlement.get("settlement_date") or ""),
            phase="settlement",
            content=content,
            payload=settlement,
        )

    def _format_league_settlement(self, settlement: Mapping[str, Any]) -> str:
        """格式化联赛月度结算消息。金额用万显示（保留1位小数）。"""
        settlement_date = str(settlement.get("settlement_date") or "")
        adjustments = list(settlement.get("adjustments") or [])

        # 解析年月用于标题
        try:
            from datetime import date as _date
            dt = _date.fromisoformat(settlement_date)
            # 结算月份是上一个月
            if dt.month == 1:
                month_str = f"{dt.year - 1}年12月"
            else:
                month_str = f"{dt.year}年{dt.month - 1}月"
        except Exception:
            month_str = settlement_date

        lines = [f"[联赛月报] {month_str}结算", ""]
        lines.append("排名 | Agent              | 月收益(估) | 资金变动")
        lines.append("─" * 45)

        rank_medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        winners = 0
        losers = 0

        for item in adjustments:
            rank = int(item.get("rank") or 0)
            medal = rank_medals.get(rank, f" {rank} ")
            display_name = str(item.get("display_name") or item.get("agent_id") or "unknown")
            monthly_pct = item.get("monthly_return_pct")
            capital_before = float(item.get("capital_before") or 0)
            capital_after = float(item.get("capital_after") or 0)
            adjustment = float(item.get("adjustment") or 0)

            # 月收益格式
            if monthly_pct is not None:
                pct_str = f"{monthly_pct:+.1f}%"
            else:
                pct_str = "   -   "

            # 金额格式（万，1位小数）
            def _wan(v: float) -> str:
                return f"¥{v / 10000:.1f}万"

            if adjustment > 0:
                change_str = f"{_wan(capital_before)} → {_wan(capital_after)} (+{int(adjustment):,})"
                winners += 1
            elif adjustment < 0:
                change_str = f"{_wan(capital_before)} → {_wan(capital_after)} ({int(adjustment):,})"
                losers += 1
            else:
                reason = str(item.get("reason") or "")
                if "未触线" in reason or reason in ("无调整", ""):
                    note = "未触线"
                else:
                    note = "无调整"
                change_str = f"{_wan(capital_before)} → {_wan(capital_after)} ({note})"

            lines.append(f" {medal}  {display_name[:10]:<10}  {pct_str:>8}   {change_str}")

        lines.append("")
        lines.append(f"本轮结算：{winners}人获奖，{losers}人受罚")
        lines.append("黑箱隔离: 已启用")
        return "\n".join(lines)

    def notify_exploration_graduation(self, graduation: Mapping[str, Any]) -> dict[str, Any]:
        """发送探索池毕业通知到飞书群。"""
        content = self._format_exploration_graduation(graduation)
        return self._dispatch(
            kind="exploration_graduation",
            agent_id=str(graduation.get("agent_id") or "unknown"),
            trade_date=str(graduation.get("graduation_date") or ""),
            phase="exploration",
            content=content,
            payload=graduation,
        )

    def _format_exploration_graduation(self, graduation: Mapping[str, Any]) -> str:
        """格式化探索池毕业消息。金额用万显示（保留1位小数）。"""
        agent_id = str(graduation.get("agent_id") or "unknown")
        display = self._agent_display(agent_id, graduation.get("display_name"))
        codename = display.get("codename") or agent_id
        method_id = str(graduation.get("method_id") or "（未声明）")
        total_pnl = float(graduation.get("total_pnl_at_graduation") or 0)
        bonus = float(graduation.get("graduation_bonus") or 0)
        capital_before = float(graduation.get("capital_before") or 0)
        capital_after = float(graduation.get("capital_after") or 0)

        def _wan(v: float) -> str:
            return f"¥{v / 10000:.1f}万"

        lines = [
            f"🎉 [探索池毕业] {codename}",
            "",
            f"方法: {method_id}",
            f"累积探索收益: ¥{total_pnl:,.0f}",
            "",
            f"毕业奖励: {_wan(bonus)} 已转入主池",
            f"主池: {_wan(capital_before)} → {_wan(capital_after)}",
            "探索池收益已归零，继续探索",
            "",
            "黑箱隔离: 已启用，仅单向播报",
        ]
        return "\n".join(lines)

    def notify_custom_message(
        self,
        *,
        agent_id: str,
        trade_date: str,
        phase: str,
        title: str,
        lines: list[str],
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        content_lines = [f"[{title}] {self._agent_display(agent_id, agent_id)['codename']} | {self._phase_text(phase)} | {trade_date}"]
        content_lines.extend(str(line) for line in lines if str(line).strip())
        content_lines.append("黑箱模式: 仅处理被点名问询与预警，不回流主选股私有推理")
        return self._dispatch(
            kind="custom_message",
            agent_id=agent_id,
            trade_date=trade_date,
            phase=phase,
            content="\n".join(content_lines),
            payload=payload or {},
        )

    def notify_portfolio_card(self, report: Mapping[str, Any]) -> dict[str, Any]:
        trade_date = str(report.get("trade_date") or "")
        phase = str(report.get("phase") or "")
        image_path = Path(str(report.get("image_path") or "")).expanduser()
        manifest_path = Path(str(report.get("manifest_path") or "")).expanduser()
        if not image_path.exists():
            raise FileNotFoundError(f"持仓总览图不存在: {image_path}")
        if not manifest_path.exists():
            raise FileNotFoundError(f"持仓总览清单不存在: {manifest_path}")

        record = {
            "kind": "portfolio_card",
            "agent_id": "group_portfolio_card",
            "trade_date": trade_date,
            "phase": phase,
            "chat_id": self.chat_id,
            "blackbox_mode": self.blackbox_mode,
            "content": str(report.get("summary_text") or ""),
            "image_path": str(image_path),
            "manifest_path": str(manifest_path),
        }
        try:
            image_key = str(self._image_uploader(image_path))
            resp = dict(self._image_sender(image_key) or {})
            record["status"] = "ok"
            record["image_key"] = image_key
            record["message_id"] = resp.get("message_id")
        except Exception as exc:
            record["status"] = "error"
            record["error"] = str(exc)
        self._append_public_outbox(trade_date=trade_date, record={**record, "payload": dict(report)})
        return record

    def notify_agent_portfolio_card(self, report: Mapping[str, Any]) -> dict[str, Any]:
        trade_date = str(report.get("trade_date") or "")
        phase = str(report.get("phase") or "")
        agent_id = str(report.get("agent_id") or "unknown")
        image_path = Path(str(report.get("image_path") or "")).expanduser()
        manifest_path = Path(str(report.get("manifest_path") or "")).expanduser()
        if not image_path.exists():
            raise FileNotFoundError(f"主策小图不存在: {image_path}")
        if not manifest_path.exists():
            raise FileNotFoundError(f"主策小图清单不存在: {manifest_path}")

        record = {
            "kind": "agent_portfolio_card",
            "agent_id": agent_id,
            "trade_date": trade_date,
            "phase": phase,
            "chat_id": self.chat_id,
            "blackbox_mode": self.blackbox_mode,
            "content": str(report.get("summary_text") or ""),
            "image_path": str(image_path),
            "manifest_path": str(manifest_path),
        }
        try:
            image_key = str(self._image_uploader(image_path))
            resp = dict(self._image_sender(image_key) or {})
            record["status"] = "ok"
            record["image_key"] = image_key
            record["message_id"] = resp.get("message_id")
        except Exception as exc:
            record["status"] = "error"
            record["error"] = str(exc)
        self._append_agent_card_outbox(
            trade_date=trade_date,
            record={**record, "payload": dict(report)},
        )
        return record

    def notify_file(
        self,
        *,
        agent_id: str,
        trade_date: str,
        phase: str,
        file_path: str | Path,
        title: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        file_obj = Path(file_path).expanduser()
        if not file_obj.exists():
            raise FileNotFoundError(f"待发送文件不存在: {file_obj}")

        record = {
            "kind": "file_message",
            "agent_id": str(agent_id or "unknown"),
            "trade_date": str(trade_date or ""),
            "phase": str(phase or ""),
            "chat_id": self.chat_id,
            "blackbox_mode": self.blackbox_mode,
            "title": str(title or file_obj.name),
            "file_path": str(file_obj),
        }
        try:
            file_key = str(self._file_uploader(file_obj))
            resp = dict(self._file_sender(file_key) or {})
            record["status"] = "ok"
            record["file_key"] = file_key
            record["message_id"] = resp.get("message_id")
        except Exception as exc:
            record["status"] = "error"
            record["error"] = str(exc)
        self._append_public_outbox(
            trade_date=str(trade_date or ""),
            record={**record, "payload": dict(payload or {})},
        )
        return record

    def fetch_recent_messages(self, *, page_size: int = 20) -> list[dict[str, Any]]:
        import requests

        token = self._get_tenant_access_token()
        response = requests.get(
            f"{self._domain}/open-apis/im/v1/messages",
            params={
                "container_id_type": "chat",
                "container_id": self.chat_id,
                "page_size": page_size,
                "sort_type": "ByCreateTimeDesc",
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu list messages failed")
        return list(((payload.get("data") or {}).get("items") or []))

    def fetch_chat_members(self, *, page_size: int = 100) -> list[dict[str, Any]]:
        import requests

        token = self._get_tenant_access_token()
        response = requests.get(
            f"{self._domain}/open-apis/im/v1/chats/{self.chat_id}/members",
            params={"page_size": page_size},
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu list chat members failed")
        return list(((payload.get("data") or {}).get("items") or []))

    def _format_phase_result(self, agent_result: Mapping[str, Any]) -> str:
        agent_id = str(agent_result.get("agent_id") or "unknown")
        phase = str(agent_result.get("phase") or "")
        trade_date = str(agent_result.get("trade_date") or "")
        display = self._agent_display(agent_id, agent_result.get("agent_name"))
        status = str(agent_result.get("status") or "ok")
        summary = _trim_text(agent_result.get("public_summary") or "无摘要", 220)
        metadata = dict(agent_result.get("metadata") or {})
        intel_posture = _display_text(
            POSTURE_LABELS,
            metadata.get("intel_posture"),
            "无",
        )
        intel_used = list(metadata.get("intel_used") or [])
        used_text = "、".join(self._intel_source_text(item) for item in intel_used[:4]) if intel_used else "无"
        all_candidates = list(agent_result.get("candidates", []) or [])
        candidates = all_candidates[:3]
        lines = [
            f"[主选股播报] {display['codename']} | {self._phase_text(phase)} | {trade_date}",
            f"策略: {display['strategy_name']} ({agent_id})",
            f"状态: {STATUS_LABELS.get(status, status)}",
            f"摘要: {summary}",
            f"资讯姿态: {intel_posture}",
            f"资讯采信: {used_text}",
        ]
        distribution = self._entry_plan_distribution(all_candidates)
        if distribution:
            lines.append(f"动作分布: {distribution}")
        if status == "error" and metadata.get("error"):
            lines.append(f"异常说明: {_trim_text(metadata.get('error'), 200)}")
        if candidates:
            lines.append("候选摘要:")
            for index, candidate in enumerate(candidates, start=1):
                lines.append(self._format_candidate_line(index, candidate))
        lines.append("黑箱隔离: 已启用，仅单向播报，不回读群消息")
        return "\n".join(lines)

    def _format_candidate_line(self, index: int, candidate: Mapping[str, Any]) -> str:
        symbol = str(candidate.get("symbol") or "unknown")
        plan = _display_text(ENTRY_PLAN_LABELS, candidate.get("entry_plan"), "观察")
        risk = _display_text(RISK_LABELS, candidate.get("risk_level"), "中")
        pct = _percent_text(candidate.get("suggested_position_pct") or 0.0)
        score = _safe_float(candidate.get("score"))
        quote = dict(candidate.get("metadata") or {}).get("quote") or {}
        quote_text = ""
        if quote:
            parts = []
            if quote.get("price") not in ("", None):
                parts.append(f"{_safe_float(quote.get('price')):.2f}")
            if quote.get("percent_change") not in ("", None):
                parts.append(f"{_safe_float(quote.get('percent_change')):+.2f}%")
            if parts:
                quote_text = " | 行情 " + " / ".join(parts)
        return f"{index}. {symbol} | 动作 {plan} | 风险 {risk} | 建议仓位 {pct} | 分数 {score:.1f}{quote_text}"

    def _agent_display(self, agent_id: str, agent_name: Any) -> dict[str, str]:
        payload = dict(AGENT_DISPLAY.get(agent_id) or {})
        if not payload:
            name_text = str(agent_name or agent_id or "unknown")
            payload = {
                "codename": f"主策·{name_text}",
                "strategy_name": name_text,
            }
        return payload

    def _phase_text(self, phase: str) -> str:
        return PHASE_LABELS.get(phase, phase or "未知阶段")

    def _intel_source_text(self, source: Any) -> str:
        return _display_text(INTEL_SOURCE_LABELS, source, str(source or "未知"))

    def _entry_plan_distribution(self, candidates: list[Mapping[str, Any]]) -> str:
        counts: dict[str, int] = {}
        for candidate in candidates:
            plan = _display_text(
                ENTRY_PLAN_LABELS,
                candidate.get("entry_plan"),
                str(candidate.get("entry_plan") or "观察"),
            )
            counts[plan] = counts.get(plan, 0) + 1
        parts = [f"{plan} {count}只" for plan, count in counts.items()]
        return " | ".join(parts)

    def _dispatch(
        self,
        *,
        kind: str,
        agent_id: str,
        trade_date: str,
        phase: str,
        content: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        record = {
            "kind": kind,
            "agent_id": agent_id,
            "trade_date": trade_date,
            "phase": phase,
            "chat_id": self.chat_id,
            "blackbox_mode": self.blackbox_mode,
            "content": content,
        }
        try:
            resp = dict(self._sender(content) or {})
            record["status"] = "ok"
            record["message_id"] = resp.get("message_id")
        except Exception as exc:
            record["status"] = "error"
            record["error"] = str(exc)
        self._append_outbox(agent_id=agent_id, trade_date=trade_date, record={**record, "payload": dict(payload)})
        return record

    def _append_outbox(self, *, agent_id: str, trade_date: str, record: Mapping[str, Any]) -> None:
        path = self.runtime_root / "agents" / agent_id / "openclaw_outbox" / f"{trade_date or 'unknown'}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _append_public_outbox(self, *, trade_date: str, record: Mapping[str, Any]) -> None:
        path = (
            self.runtime_root.parent
            / "reports"
            / "group_portfolio_cards"
            / "outbox"
            / f"{trade_date or 'unknown'}.jsonl"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _append_agent_card_outbox(self, *, trade_date: str, record: Mapping[str, Any]) -> None:
        path = (
            self.runtime_root.parent
            / "reports"
            / "agent_portfolio_cards"
            / "outbox"
            / f"{trade_date or 'unknown'}.jsonl"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _load_account_config(self) -> dict[str, Any]:
        config_path = self.openclaw_home / "openclaw.json"
        payload = json.loads(config_path.read_text(encoding="utf-8"))
        accounts = (((payload.get("channels") or {}).get("feishu") or {}).get("accounts") or {})
        account = dict(accounts.get(self.account_id) or {})
        if not account:
            raise ValueError(f"找不到 openclaw 飞书账号配置: {self.account_id}")
        return account

    def _normalize_domain(self, value: Any) -> str:
        text = str(value or "").strip()
        if text.startswith("http://") or text.startswith("https://"):
            return text.rstrip("/")
        return "https://open.feishu.cn"

    def _get_tenant_access_token(self) -> str:
        now = time.time()
        if self._token_cache and self._token_cache[1] > now:
            return self._token_cache[0]

        import requests

        account = self._load_account_config()
        response = requests.post(
            f"{self._domain}/open-apis/auth/v3/tenant_access_token/internal",
            json={
                "app_id": account.get("appId"),
                "app_secret": account.get("appSecret"),
            },
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu tenant token failed")
        token = str(payload.get("tenant_access_token") or "")
        if not token:
            raise RuntimeError("feishu tenant token missing")
        expire = max(int(payload.get("expire") or 0), 300)
        self._token_cache = (token, now + expire - 120)
        return token

    def _send_text_to_feishu(self, text: str) -> Mapping[str, Any]:
        import requests

        token = self._get_tenant_access_token()
        response = requests.post(
            f"{self._domain}/open-apis/im/v1/messages",
            params={"receive_id_type": "chat_id"},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            json={
                "receive_id": self.chat_id,
                "msg_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
            },
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu send message failed")
        return dict(payload.get("data") or {})

    def _upload_image_to_feishu(self, image_path: Path) -> str:
        import requests

        token = self._get_tenant_access_token()
        with image_path.open("rb") as fh:
            response = requests.post(
                f"{self._domain}/open-apis/im/v1/images",
                headers={"Authorization": f"Bearer {token}"},
                data={"image_type": "message"},
                files={"image": (image_path.name, fh, "image/png")},
                timeout=20,
            )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu upload image failed")
        image_key = str(((payload.get("data") or {}).get("image_key")) or "")
        if not image_key:
            raise RuntimeError("feishu image_key missing")
        return image_key

    def _send_image_to_feishu(self, image_key: str) -> Mapping[str, Any]:
        import requests

        token = self._get_tenant_access_token()
        response = requests.post(
            f"{self._domain}/open-apis/im/v1/messages",
            params={"receive_id_type": "chat_id"},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            json={
                "receive_id": self.chat_id,
                "msg_type": "image",
                "content": json.dumps({"image_key": image_key}, ensure_ascii=False),
            },
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu send image failed")
        return dict(payload.get("data") or {})

    def _upload_file_to_feishu(self, file_path: Path) -> str:
        import requests

        token = self._get_tenant_access_token()
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        with file_path.open("rb") as fh:
            response = requests.post(
                f"{self._domain}/open-apis/im/v1/files",
                headers={"Authorization": f"Bearer {token}"},
                data={
                    "file_type": "stream",
                    "file_name": file_path.name,
                },
                files={"file": (file_path.name, fh, content_type)},
                timeout=30,
            )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu upload file failed")
        file_key = str(((payload.get("data") or {}).get("file_key")) or "")
        if not file_key:
            raise RuntimeError("feishu file_key missing")
        return file_key

    def _send_file_to_feishu(self, file_key: str) -> Mapping[str, Any]:
        import requests

        token = self._get_tenant_access_token()
        response = requests.post(
            f"{self._domain}/open-apis/im/v1/messages",
            params={"receive_id_type": "chat_id"},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            json={
                "receive_id": self.chat_id,
                "msg_type": "file",
                "content": json.dumps({"file_key": file_key}, ensure_ascii=False),
            },
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") not in (0, None):
            raise RuntimeError(payload.get("msg") or "feishu send file failed")
        return dict(payload.get("data") or {})


__all__ = [
    "DEFAULT_BLACKBOX_MODE",
    "DEFAULT_OPENCLAW_HOME",
    "DEFAULT_TARGET_CONFIG_NAME",
    "OpenClawGroupNotifier",
]
