import unittest

from wyckoff_quant.core.structure_entry_engine import generate_structure_entry_report


def _strong_breakout_card() -> dict:
    return {
        "trade_date": "2026-04-23",
        "mainline": "AI算力",
        "symbol": "AAA.SZ",
        "assigned_role": "leader",
        "decision_4th_layer": "confirm_attack",
        "operator_behavior": {
            "behavior_type": "LIFTING",
            "active_signals": ["main_inflow_trend"],
        },
        "turnover_cost": {
            "migration_direction": "up",
            "elevation_rate": 0.035,
            "high_turnover_with_hold": True,
        },
        "volume_price": {
            "daily_confirmation": "confirmed",
            "divergence_type": None,
            "stopping_volume": False,
            "climax_volume": False,
            "low_volume_test": False,
        },
        "distribution_warning": {
            "risk_level": "safe",
            "distribution_score": 0.0,
        },
        "relative_strength": {
            "rs_5d": 1.08,
            "rs_20d": 1.05,
            "rs_trend": "improving",
            "against_market": True,
        },
        "orderbook_behavior": {
            "pressure_ratio": 1.9,
            "key_level_defense": {"detected": True, "defense_strength": "strong"},
            "active_sweep": {"detected": True, "direction": "buy"},
            "session_phase_strength": "morning_strong",
        },
        "intraday_reclaim_score": 76,
        "intraday_pullback_quality": 62,
        "intraday_breakout_hold": 82,
        "wyckoff_triggers": ["SOS"],
        "pattern_id": "sos",
        "direction": "up",
        "close_strength": 84,
        "breakout_pct": 4.2,
    }


class StructureEntryEngineTests(unittest.TestCase):
    def test_generate_structure_entry_report_marks_sos_breakout(self) -> None:
        result = generate_structure_entry_report(_strong_breakout_card())

        self.assertEqual(result["structure_label"], "sos_breakout")
        self.assertEqual(result["execution_mode"], "breakout_buy")
        self.assertFalse(result["hard_failure"])
        self.assertIn("突破位跌回且无法快速收回", result["invalidation"])

    def test_generate_structure_entry_report_blocks_distribution_risk(self) -> None:
        card = _strong_breakout_card()
        card["distribution_warning"] = {"risk_level": "danger", "distribution_score": 1.0}

        result = generate_structure_entry_report(card)

        self.assertEqual(result["structure_label"], "distribution_risk")
        self.assertEqual(result["execution_mode"], "observe_only")
        self.assertTrue(result["hard_failure"])
        self.assertEqual(result["confidence"], "high")
        self.assertIn("distribution_warning_too_high", result["hard_failure_reasons"])

    def test_generate_structure_entry_report_blocks_false_breakout(self) -> None:
        card = _strong_breakout_card()
        card["volume_price"] = {
            "daily_confirmation": "divergent",
            "divergence_type": "price_up_volume_down",
            "stopping_volume": False,
            "climax_volume": True,
            "low_volume_test": False,
        }
        card["intraday_breakout_hold"] = 30
        card["breakout_pct"] = 3.5

        result = generate_structure_entry_report(card)

        self.assertEqual(result["structure_label"], "false_breakout")
        self.assertEqual(result["execution_mode"], "observe_only")
        self.assertTrue(result["hard_failure"])
        self.assertIn("price_up_volume_down_false_breakout", result["hard_failure_reasons"])


if __name__ == "__main__":
    unittest.main()
