from __future__ import annotations

import unittest

from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY, get_agent_class


class AgentClassRegistryTest(unittest.TestCase):
    def test_registry_includes_zihan(self) -> None:
        spec = next(item for item in AGENT_REGISTRY if item.agent_id == "zihan")
        self.assertEqual(spec.display_name, "子涵主策")
        self.assertEqual(spec.agent_class, "ZihanReversalAgent")
        cls = get_agent_class(spec.agent_class)
        self.assertEqual(cls.__name__, "ZihanReversalAgent")

    def test_registry_includes_new_obvious_reversal_strategies(self) -> None:
        expected = {
            "oversold-hammer": "OversoldHammerAgent",
            "oversold-engulf": "OversoldEngulfAgent",
            "stopping-volume-reversal": "StoppingVolumeReversalAgent",
            "ma5-reclaim-reversal": "Ma5ReclaimReversalAgent",
            "oversold-gap-reversal": "OversoldGapReversalAgent",
        }
        by_id = {item.agent_id: item for item in AGENT_REGISTRY}
        for agent_id, class_name in expected.items():
            self.assertIn(agent_id, by_id)
            self.assertEqual(by_id[agent_id].agent_class, class_name)
            self.assertEqual(get_agent_class(class_name).__name__, class_name)

    def test_registry_includes_nirvana_master_strategy(self) -> None:
        spec = next(item for item in AGENT_REGISTRY if item.agent_id == "nirvana")
        self.assertEqual(spec.display_name, "涅槃主策")
        self.assertEqual(spec.agent_class, "NirvanaMasterStrategyAgent")
        self.assertEqual(spec.mechanism, "nirvana_master_strategy_auto_v1")
        self.assertFalse(spec.can_branch)
        self.assertEqual(get_agent_class(spec.agent_class).__name__, "NirvanaMasterStrategyAgent")

    def test_registry_includes_douyin_elite_signal_strategy(self) -> None:
        spec = next(item for item in AGENT_REGISTRY if item.agent_id == "douyin-elite-signal")
        self.assertEqual(spec.display_name, "抖音高手信号主策")
        self.assertEqual(spec.agent_class, "DouyinEliteSignalAgent")
        self.assertEqual(spec.mechanism, "douyin_elite_signal_v1")
        self.assertFalse(spec.can_branch)
        self.assertEqual(get_agent_class(spec.agent_class).__name__, "DouyinEliteSignalAgent")


if __name__ == "__main__":
    unittest.main()
