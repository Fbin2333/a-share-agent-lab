from __future__ import annotations

import unittest
from datetime import date, timedelta

from wyckoff_quant.core.base_capability_digest import (
    collect_base_capability_digest,
    evaluate_agent_base_capabilities,
)
from wyckoff_quant.core.oversold_reversal_engine import (
    OversoldReversalEngine,
    aggregate_weekly_bars,
    detect_doji,
)


def _build_daily_bars_from_weekly_closes(weekly_closes: list[float]) -> list[dict[str, object]]:
    bars: list[dict[str, object]] = []
    current = date(2026, 1, 5)
    previous_close = weekly_closes[0] + 0.8
    for weekly_close in weekly_closes:
        week_open = previous_close + 0.3
        closes = [
            weekly_close + 0.8,
            weekly_close + 0.5,
            weekly_close + 0.2,
            weekly_close + 0.1,
            weekly_close,
        ]
        opens = [
            week_open,
            closes[0] + 0.1,
            closes[1] + 0.1,
            closes[2] + 0.1,
            weekly_close + 0.02,
        ]
        highs = [max(open_price, close) + 0.3 for open_price, close in zip(opens, closes, strict=False)]
        lows = [min(open_price, close) - 0.3 for open_price, close in zip(opens, closes, strict=False)]
        for index in range(5):
            while current.weekday() >= 5:
                current += timedelta(days=1)
            bars.append(
                {
                    "date": current.isoformat(),
                    "open": round(opens[index], 2),
                    "high": round(highs[index], 2),
                    "low": round(lows[index], 2),
                    "close": round(closes[index], 2),
                    "volume": 1_000,
                    "amount": 1_000.0,
                }
            )
            current += timedelta(days=1)
        previous_close = weekly_close
    return bars


class OversoldReversalEngineTest(unittest.TestCase):
    def test_aggregate_weekly_bars_keeps_last_close_and_week_count(self) -> None:
        daily = _build_daily_bars_from_weekly_closes([12.0, 11.0, 10.0])
        weekly = aggregate_weekly_bars(daily)
        self.assertEqual(len(weekly), 3)
        self.assertEqual(weekly[-1]["close"], 10.0)
        self.assertEqual(weekly[-1]["bar_count"], 5)

    def test_detect_doji_requires_small_body_and_both_shadows(self) -> None:
        result = detect_doji(
            {"open": 10.0, "high": 10.6, "low": 9.4, "close": 10.02},
            body_to_range_max=0.18,
            min_shadow_ratio=0.2,
        )
        self.assertTrue(result["is_doji"])
        self.assertLess(result["body_to_range_ratio"], 0.18)

    def test_evaluate_symbol_marks_buy_ready_on_four_hard_conditions(self) -> None:
        weekly_closes = [30, 29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18]
        daily = _build_daily_bars_from_weekly_closes(weekly_closes)
        daily[-1].update({"open": 18.05, "close": 18.02, "high": 18.32, "low": 17.72})

        card = OversoldReversalEngine().evaluate_symbol("000001", daily)

        self.assertEqual(card["status"], "ok")
        self.assertEqual(card["weekly"]["nine_turn_down_count"], 9)
        self.assertEqual(card["weekly"]["primary_rsi"], 0.0)
        self.assertTrue(card["weekly"]["buy_gate"])
        self.assertTrue(card["daily"]["boll"]["near_lower"])
        self.assertTrue(card["daily"]["doji"]["is_doji"])
        self.assertTrue(card["buy_signal"]["ready"])
        self.assertTrue(card["buy_signal"]["hard_conditions"]["weekly_nine_turn_7_8_9"])
        self.assertTrue(card["buy_signal"]["hard_conditions"]["weekly_rsi_le_5"])
        self.assertTrue(card["buy_signal"]["hard_conditions"]["daily_boll_near_lower"])
        self.assertTrue(card["buy_signal"]["hard_conditions"]["daily_doji"])

    def test_evaluate_symbol_marks_sell_ready_on_symmetric_conditions(self) -> None:
        weekly_closes = [18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30]
        daily = _build_daily_bars_from_weekly_closes(weekly_closes)
        daily[-1].update({"open": 30.25, "close": 30.28, "high": 30.58, "low": 29.98})

        card = OversoldReversalEngine().evaluate_symbol("000002", daily)

        self.assertEqual(card["status"], "ok")
        self.assertEqual(card["weekly"]["nine_turn_up_count"], 9)
        self.assertGreaterEqual(card["weekly"]["primary_rsi"], 95.0)
        self.assertTrue(card["weekly"]["sell_gate"])
        self.assertTrue(card["daily"]["boll"]["near_upper"])
        self.assertTrue(card["daily"]["doji"]["is_doji"])
        self.assertTrue(card["sell_signal"]["ready"])

    def test_base_capability_digest_knows_zihan_focus(self) -> None:
        digest = collect_base_capability_digest("/tmp/wyckoff-empty-runtime", trade_date="2026-04-26")
        decisions = evaluate_agent_base_capabilities(
            agent_id="zihan",
            mechanism="zihan_reversal",
            digest=digest,
        )
        by_id = {item["capability_id"]: item for item in decisions["decisions"]}

        self.assertEqual(by_id["market_regime"]["decision"], "needs_data")
        self.assertEqual(by_id["market_liquidity"]["decision"], "needs_data")
        self.assertEqual(by_id["structure_entry"]["decision"], "needs_data")
        self.assertEqual(by_id["execution_bridge"]["decision"], "needs_data")


if __name__ == "__main__":
    unittest.main()
