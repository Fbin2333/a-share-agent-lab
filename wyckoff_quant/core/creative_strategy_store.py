from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(payload), ensure_ascii=False) + "\n")


DEFAULT_CREATIVE_STRATEGIES: dict[str, dict[str, Any]] = {
    "wyckoff": {
        "method_id": "wyckoff_creative_breakout_chase_v1",
        "subagent_id": "wyckoff_creative_breakout_chase",
        "display_name": "创意子代理·突破追击",
        "style": "aggressive",
        "difference_from_main": "主策偏结构确认；创意策略允许在未完全确认前用小仓位追击放量突破和情绪扩散。",
        "hypothesis": "部分强势票在结构确认前已经完成换手，创意资金用小仓位提前试错可捕捉加速段。",
        "candidate_policy": "优先从主策未立即买入的候选中挑高分标的，强制转为 experimental buy_at_open。",
        "entry_plan": "buy_at_open",
        "position_pct": 0.08,
        "risk_level": "high",
        "change_policy": "若连续 3 次 review 认为无效、或探索池 realized_pnl 为负且无改善，则允许替换为新的创意策略。",
    },
    "chan": {
        "method_id": "chan_creative_sentiment_reversal_v1",
        "subagent_id": "chan_creative_sentiment_reversal",
        "display_name": "创意子代理·情绪反转突袭",
        "style": "aggressive",
        "difference_from_main": "主策依赖情绪融合确认；创意策略主动买情绪快速反转但结构尚未充分确认的票。",
        "hypothesis": "题材情绪由冷转热的第一段往往过快，低权重试错可以提前捕捉反转扩散。",
        "candidate_policy": "优先挑选主策标为复看/观察的情绪候选，转为 experimental buy_at_open。",
        "entry_plan": "buy_at_open",
        "position_pct": 0.07,
        "risk_level": "high",
        "change_policy": "若情绪反转样本连续失败，改测低情绪权重或盘中确认版本。",
    },
    "wkfnew": {
        "method_id": "wkfnew_creative_tail_squeeze_v1",
        "subagent_id": "wkfnew_creative_tail_squeeze",
        "display_name": "创意子代理·漏斗尾部挤压",
        "style": "aggressive",
        "difference_from_main": "主策重漏斗层层过滤；创意策略故意从尾部候选里挑可能被过度过滤的弹性票。",
        "hypothesis": "严格漏斗会错过早期弹性票，尾部高波动样本用创意资金试错可发现新触发器。",
        "candidate_policy": "优先从排名靠后的非立即买候选中挑一只，转为 experimental buy_at_open。",
        "entry_plan": "buy_at_open",
        "position_pct": 0.06,
        "risk_level": "high",
        "change_policy": "若尾部票持续无效，切换为更严格的盘中放量确认策略。",
    },
    "duanxian-king": {
        "method_id": "duanxian_creative_second_board_v1",
        "subagent_id": "duanxian_creative_second_board",
        "display_name": "创意子代理·二板接力",
        "style": "aggressive",
        "difference_from_main": "主策兼顾追涨和低吸；创意策略专注更激进的连板/强势接力。",
        "hypothesis": "短线强势股的二板和换手接力能提供高赔率，但必须用小仓位和高退出纪律。",
        "candidate_policy": "优先挑选强势但主策只要求复看的候选，转为 experimental buy_at_open。",
        "entry_plan": "buy_at_open",
        "position_pct": 0.09,
        "risk_level": "high",
        "change_policy": "若连续失败，改为首阴反包或低吸核按钮修复版本。",
    },
    "chain": {
        "method_id": "chain_creative_emerging_node_v1",
        "subagent_id": "chain_creative_emerging_node",
        "display_name": "创意子代理·新链路节点",
        "style": "aggressive",
        "difference_from_main": "主策偏产业链验证；创意策略允许在 official 证据不足时先试 candidate/observation 节点。",
        "hypothesis": "新主题最强弹性常出现在正式知识库确认前，创意资金先用小仓位验证叙事节点。",
        "candidate_policy": "优先选择仍需验证的产业链候选或非立即买候选，转为 experimental buy_at_open。",
        "entry_plan": "buy_at_open",
        "position_pct": 0.07,
        "risk_level": "high",
        "change_policy": "若叙事无法形成 NarrativePacket 或 ths_* 验证长期缺失，切换到更窄的链路节点假说。",
    },
    "pankou": {
        "method_id": "pankou_creative_orderbook_probe_v1",
        "subagent_id": "pankou_creative_orderbook_probe",
        "display_name": "创意子代理·盘口试探",
        "style": "aggressive",
        "difference_from_main": "主策重盘口证据完整；创意策略允许在证据未闭环但承接信号强时先探一笔。",
        "hypothesis": "盘口承接和洗盘回收信号出现时，小仓位提前试探能捕捉快速拉升前的低成本窗口。",
        "candidate_policy": "优先挑选盘口证据强但主策未立即买入的候选，转为 experimental buy_at_open。",
        "entry_plan": "buy_at_open",
        "position_pct": 0.07,
        "risk_level": "high",
        "change_policy": "若试探后经常转为派发风险，切换为只做回踩承接版本。",
    },
}


class CreativeStrategyStore:
    """Persistent base for per-agent aggressive exploration strategies."""

    def __init__(self, runtime_root: str | Path) -> None:
        self.runtime_root = Path(runtime_root)
        if self.runtime_root.name == "selection_agents":
            self.project_runtime_root = self.runtime_root.parent
        else:
            self.project_runtime_root = self.runtime_root

    @property
    def base_path(self) -> Path:
        return self.project_runtime_root / "creative_strategies" / "base.json"

    def agent_strategy_path(self, agent_id: str) -> Path:
        return self.project_runtime_root / "agent_skills" / agent_id / "creative_strategy.json"

    def agent_reviews_path(self, agent_id: str) -> Path:
        return self.project_runtime_root / "agent_skills" / agent_id / "creative_strategy_reviews.jsonl"

    def load_base(self) -> dict[str, Any]:
        payload = _read_json(self.base_path, {})
        if not isinstance(payload, dict):
            payload = {}
        payload.setdefault("interface_version", "creative-strategy-base/v1")
        payload.setdefault("updated_at", _now_iso())
        payload.setdefault("strategies", {})
        return payload

    def save_base(self, payload: Mapping[str, Any]) -> None:
        data = dict(payload)
        data["updated_at"] = _now_iso()
        _write_json(self.base_path, data)

    def default_strategy(
        self,
        agent_id: str,
        *,
        agent_name: str = "",
        mechanism: str = "",
    ) -> dict[str, Any]:
        preset = dict(DEFAULT_CREATIVE_STRATEGIES.get(agent_id) or {})
        if not preset:
            preset = {
                "method_id": f"{agent_id}_creative_aggressive_probe_v1",
                "subagent_id": f"{agent_id}_creative_aggressive_probe",
                "display_name": "创意子代理·激进试错",
                "style": "aggressive",
                "difference_from_main": "与当前主策保持不同触发器，用小仓位测试更激进的提前买入。",
                "hypothesis": "创意资金应该承担更高试错率，用来发现主策尚未覆盖的高赔率模式。",
                "candidate_policy": "优先选择主策未立即买入的候选，转为 experimental buy_at_open。",
                "entry_plan": "buy_at_open",
                "position_pct": 0.06,
                "risk_level": "high",
                "change_policy": "若连续多次无效，替换为新的创意策略。",
            }
        return {
            "agent_id": agent_id,
            "agent_name": agent_name or agent_id,
            "mechanism": mechanism,
            "status": "active",
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "version": 1,
            **preset,
        }

    def ensure_strategy(
        self,
        agent_id: str,
        *,
        agent_name: str = "",
        mechanism: str = "",
    ) -> dict[str, Any]:
        path = self.agent_strategy_path(agent_id)
        strategy = _read_json(path, None)
        if not isinstance(strategy, dict) or not strategy.get("method_id"):
            strategy = self.default_strategy(
                agent_id,
                agent_name=agent_name,
                mechanism=mechanism,
            )
            _write_json(path, strategy)

        base = self.load_base()
        strategies = dict(base.get("strategies") or {})
        existing = dict(strategies.get(agent_id) or {})
        if existing.get("method_id") != strategy.get("method_id"):
            strategies[agent_id] = dict(strategy)
            base["strategies"] = strategies
            self.save_base(base)
        return dict(strategy)

    def replace_strategy(
        self,
        agent_id: str,
        strategy: Mapping[str, Any],
        *,
        reason: str,
    ) -> dict[str, Any]:
        current = _read_json(self.agent_strategy_path(agent_id), {})
        current_version = int(dict(current or {}).get("version") or 0)
        payload = {
            **dict(strategy),
            "agent_id": agent_id,
            "status": "active",
            "version": current_version + 1,
            "updated_at": _now_iso(),
        }
        payload.setdefault("created_at", _now_iso())
        payload.setdefault("change_reason", reason)
        _write_json(self.agent_strategy_path(agent_id), payload)

        base = self.load_base()
        strategies = dict(base.get("strategies") or {})
        strategies[agent_id] = payload
        base["strategies"] = strategies
        self.save_base(base)
        return dict(payload)

    def review_strategy(
        self,
        agent_id: str,
        *,
        trade_date: str,
        phase_status: str,
        performance: Mapping[str, Any] | None = None,
        strategy: Mapping[str, Any] | None = None,
        source: str = "agent_reflection",
    ) -> dict[str, Any]:
        active = dict(strategy or self.ensure_strategy(agent_id))
        perf = dict(performance or {})
        total_pnl = float(perf.get("total_pnl") or 0.0)
        total_return_pct = float(perf.get("total_return_pct") or 0.0)
        position_count = int(perf.get("position_count") or 0)
        if phase_status != "ok":
            decision = "hold"
            reason = "主策 reflection 未正常完成，创意子策略仅保留不切换。"
        elif total_pnl < 0 or total_return_pct < 0:
            decision = "watch_for_change"
            reason = "探索/主池表现转弱，下一轮需要重点检查是否替换创意策略。"
        elif position_count == 0:
            decision = "needs_live_sample"
            reason = "尚无持仓样本，先保持创意策略并继续寻找试错入口。"
        else:
            decision = "keep"
            reason = "当前没有证据要求替换创意策略。"

        review = {
            "agent_id": agent_id,
            "trade_date": trade_date,
            "reviewed_at": _now_iso(),
            "method_id": active.get("method_id"),
            "subagent_id": active.get("subagent_id"),
            "source": source,
            "decision": decision,
            "reason": reason,
            "can_replace_anytime": True,
            "performance": perf,
        }
        _append_jsonl(self.agent_reviews_path(agent_id), review)
        return review
