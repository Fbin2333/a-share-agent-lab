import unittest

from wyckoff_quant.core.execution_bridge_engine import generate_execution_bridge_entry


def _base_card() -> dict[str, object]:
    return {
        "trade_date": "2026-04-23",
        "symbol": "600000",
        "mainline": "robotics",
        "attack_permission": True,
        "attack_level": "focused",
        "capital_permission_hint": "focused",
        "liquidity_score": 86.0,
        "clarity": "high",
        "tradability": "tradable",
        "fourth_layer_decision": "confirm_attack",
        "assigned_role": "leader",
        "role_confidence": "high",
        "structure_label": "sos_breakout",
        "execution_mode": "breakout_buy",
        "confidence": "high",
        "invalidation": ["breakout failed"],
        "risk_flags": [],
        "hard_failure": False,
    }


class ExecutionBridgeEngineTests(unittest.TestCase):
    def test_strong_breakout_translates_to_buy_now(self) -> None:
        entry = generate_execution_bridge_entry(_base_card())

        self.assertTrue(entry["allow_new_position"])
        self.assertEqual(entry["buy_action"], "buy_now")
        self.assertEqual(entry["sell_action"], "hold")
        self.assertGreater(entry["max_total_exposure"], 0.6)
        self.assertAlmostEqual(entry["max_position_size"], 0.22, places=2)

    def test_market_block_disables_new_position(self) -> None:
        card = _base_card()
        card["attack_permission"] = False
        card["attack_level"] = "forbid"

        entry = generate_execution_bridge_entry(card)

        self.assertFalse(entry["allow_new_position"])
        self.assertEqual(entry["buy_action"], "skip")
        self.assertEqual(entry["max_total_exposure"], 0)
        self.assertIn("market_or_intraday_block", entry["risk_flags"])

    def test_bad_structure_triggers_exit_if_held(self) -> None:
        card = _base_card()
        card["structure_label"] = "distribution_risk"
        card["execution_mode"] = "observe_only"
        card["hard_failure"] = True

        entry = generate_execution_bridge_entry(card)

        self.assertEqual(entry["buy_action"], "skip")
        self.assertEqual(entry["sell_action"], "exit")
        self.assertEqual(entry["downgrade_action"], "exit_all_candidates")

    def test_follower_role_is_not_tradable(self) -> None:
        card = _base_card()
        card["assigned_role"] = "follower"

        entry = generate_execution_bridge_entry(card)

        self.assertFalse(entry["allow_new_position"])
        self.assertEqual(entry["buy_action"], "skip")
        self.assertIn("role_not_tradable:follower", entry["risk_flags"])

    def test_downgrade_caps_position_and_marks_reduce(self) -> None:
        card = _base_card()
        card["fourth_layer_decision"] = "downgrade_to_light"

        entry = generate_execution_bridge_entry(card)

        self.assertEqual(entry["sell_action"], "reduce")
        self.assertEqual(entry["downgrade_action"], "halve")
        self.assertLessEqual(entry["max_total_exposure"], 0.20)
        self.assertLessEqual(entry["max_position_size"], 0.08)

    def test_news_verification_hook_is_carried_without_execution_impact(self) -> None:
        card = _base_card()
        card["news_verification"] = {
            "enabled": True,
            "status": "verified",
            "provider": "future_news_verifier",
            "summary": "news catalyst verified",
            "risk_flags": ["news_lag_risk"],
        }

        entry = generate_execution_bridge_entry(card)

        self.assertEqual(entry["buy_action"], "buy_now")
        self.assertAlmostEqual(entry["max_position_size"], 0.22, places=2)
        self.assertEqual(entry["news_verification"]["status"], "verified")
        self.assertEqual(entry["news_verification"]["decision_impact"], "none")
        self.assertIn("news_verification provided but not applied in v0", entry["notes"])


if __name__ == "__main__":
    unittest.main()
