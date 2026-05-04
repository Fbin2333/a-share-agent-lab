from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentSpec:
    agent_id: str
    display_name: str
    agent_class: str  # class name as string
    mechanism: str
    generation: int = 0  # 0 = main agent, 1 = branch
    can_branch: bool = True
    default_config: dict[str, Any] = field(default_factory=dict)
    legacy_ids: tuple[str, ...] = ()


AGENT_REGISTRY: list[AgentSpec] = [
    AgentSpec(
        agent_id="wyckoff",
        display_name="维科夫主策",
        agent_class="FormalRecommendationAgent",
        mechanism="wyckoff",
        legacy_ids=("formal_recommendation",),
    ),
    AgentSpec(
        agent_id="chan",
        display_name="缠论情绪策",
        agent_class="SentimentSelectionAgent",
        mechanism="chan",
        legacy_ids=("sentiment_selection",),
    ),
    AgentSpec(
        agent_id="wkfnew",
        display_name="维科夫新漏斗",
        agent_class="WkfNewFunnelAgent",
        mechanism="wkfnew",
    ),
    AgentSpec(
        agent_id="duanxian-king",
        display_name="duanxian-king",
        agent_class="DuanxianKingAgent",
        mechanism="duanxian_king",
    ),
    AgentSpec(
        agent_id="chain",
        display_name="资讯流主策",
        agent_class="ChainAnalystAgent",
        mechanism="chain",
    ),
    AgentSpec(
        agent_id="pankou",
        display_name="盘口解密主策",
        agent_class="PankouEvidenceAgent",
        mechanism="pankou",
    ),
    AgentSpec(
        agent_id="zihan",
        display_name="子涵主策",
        agent_class="ZihanReversalAgent",
        mechanism="zihan_reversal",
    ),
    AgentSpec(
        agent_id="oversold-hammer",
        display_name="超跌锤子主策",
        agent_class="OversoldHammerAgent",
        mechanism="oversold_hammer_reversal",
        can_branch=False,
    ),
    AgentSpec(
        agent_id="oversold-engulf",
        display_name="超跌吞没主策",
        agent_class="OversoldEngulfAgent",
        mechanism="oversold_engulf_reversal",
        can_branch=False,
    ),
    AgentSpec(
        agent_id="stopping-volume-reversal",
        display_name="止跌放量主策",
        agent_class="StoppingVolumeReversalAgent",
        mechanism="stopping_volume_reversal",
        can_branch=False,
    ),
    AgentSpec(
        agent_id="ma5-reclaim-reversal",
        display_name="五日线收复主策",
        agent_class="Ma5ReclaimReversalAgent",
        mechanism="ma5_reclaim_reversal",
        can_branch=False,
    ),
    AgentSpec(
        agent_id="oversold-gap-reversal",
        display_name="跳空反包主策",
        agent_class="OversoldGapReversalAgent",
        mechanism="oversold_gap_reversal",
        can_branch=False,
    ),
    AgentSpec(
        agent_id="nirvana",
        display_name="涅槃主策",
        agent_class="NirvanaMasterStrategyAgent",
        mechanism="nirvana_master_strategy_auto_v1",
        can_branch=False,
    ),
    AgentSpec(
        agent_id="douyin-elite-signal",
        display_name="抖音高手信号主策",
        agent_class="DouyinEliteSignalAgent",
        mechanism="douyin_elite_signal_v1",
        can_branch=False,
    ),
]


def _class_map() -> dict[str, type]:
    from wyckoff_quant.agents.main_selection_agents import (
        ChainAnalystAgent,
        DuanxianKingAgent,
        FormalRecommendationAgent,
        PankouEvidenceAgent,
        NirvanaMasterStrategyAgent,
        SentimentSelectionAgent,
        WkfNewFunnelAgent,
        ZihanReversalAgent,
    )
    from wyckoff_quant.agents.obvious_reversal_strategy_agents import (
        Ma5ReclaimReversalAgent,
        OversoldEngulfAgent,
        OversoldGapReversalAgent,
        OversoldHammerAgent,
        StoppingVolumeReversalAgent,
    )
    from wyckoff_quant.agents.douyin_signal_strategy_agent import DouyinEliteSignalAgent
    return {
        cls.__name__: cls
        for cls in (
            FormalRecommendationAgent,
            SentimentSelectionAgent,
            WkfNewFunnelAgent,
            DuanxianKingAgent,
            ChainAnalystAgent,
            PankouEvidenceAgent,
            NirvanaMasterStrategyAgent,
            ZihanReversalAgent,
            OversoldHammerAgent,
            OversoldEngulfAgent,
            StoppingVolumeReversalAgent,
            Ma5ReclaimReversalAgent,
            OversoldGapReversalAgent,
            DouyinEliteSignalAgent,
        )
    }


def get_agent_class(class_name: str) -> type:
    class_map = _class_map()
    if class_name not in class_map:
        raise KeyError(f"Unknown agent class: {class_name!r}")
    return class_map[class_name]


def build_legacy_id_map() -> dict[str, str]:
    """Returns {legacy_id: canonical_agent_id} for backward compatibility."""
    return {
        legacy_id: spec.agent_id
        for spec in AGENT_REGISTRY
        for legacy_id in spec.legacy_ids
    }
