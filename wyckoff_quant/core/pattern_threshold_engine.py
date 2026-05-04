from __future__ import annotations

from dataclasses import dataclass, field

from wyckoff_quant.core.agent_skill_store import AgentPattern, AgentSkillStore


@dataclass
class BehaviorAdjustment:
    threshold_delta: float = 0.0
    top_n_delta: int = 0
    extra_hits_delta: int = 0
    notes: list[str] = field(default_factory=list)


class PatternAwareThresholdEngine:
    """Translates confirmed AgentPatterns into runtime behavior adjustments."""

    MIN_SAMPLE = 5
    MIN_CONFIDENCE = 0.55
    CONDITION_KEY = "intel_posture={posture};market_condition={market_condition}"

    def __init__(self, store: AgentSkillStore, agent_id: str) -> None:
        self._store = store
        self._agent_id = agent_id
        self._patterns: list[AgentPattern] | None = None

    def _is_usable_pattern(self, pattern: AgentPattern) -> bool:
        return (
            pattern.status == "confirmed"
            and pattern.sample_count >= self.MIN_SAMPLE
            and pattern.confidence >= self.MIN_CONFIDENCE
        )

    def _patterns_cached(self) -> list[AgentPattern]:
        if self._patterns is None:
            self._patterns = [
                pattern
                for pattern in self._store.load_patterns(self._agent_id)
                if self._is_usable_pattern(pattern)
            ]
        return self._patterns

    def _apply_pattern(
        self,
        adjustment: BehaviorAdjustment,
        pattern: AgentPattern,
        condition_key: str,
    ) -> None:
        pattern_label = f"pattern {pattern.pattern_id[:8]}"
        if pattern.outcome == "loss" and pattern.outcome_pct < -2.0:
            adjustment.threshold_delta += 0.5
            adjustment.top_n_delta -= 1
            adjustment.notes.append(f"{pattern_label}: weak {condition_key}, tightening")
        elif pattern.outcome == "win" and pattern.outcome_pct > 2.0:
            adjustment.threshold_delta -= 0.3
            adjustment.notes.append(f"{pattern_label}: strong {condition_key}, relaxing")

    def get_adjustment(self, posture: str, market_condition: str) -> BehaviorAdjustment:
        condition_key = self.CONDITION_KEY.format(
            posture=posture,
            market_condition=market_condition,
        )
        adjustment = BehaviorAdjustment()
        for pattern in self._patterns_cached():
            if pattern.condition == condition_key:
                self._apply_pattern(adjustment, pattern, condition_key)
        return adjustment
