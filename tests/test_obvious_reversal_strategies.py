from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta

from wyckoff_quant.agents.main_selection_agents import AgentRuntimeStore
from wyckoff_quant.agents.obvious_reversal_strategy_agents import OversoldHammerAgent
from wyckoff_quant.core.obvious_reversal_strategies import (
    ObviousReversalSignalEngine,
    backtest_strategy,
)


def _build_downtrend_bars(weekly_closes: list[float]) -> list[dict[str, object]]:
    bars: list[dict[str, object]] = []
    current = date(2026, 1, 5)
    previous_close = weekly_closes[0] + 1.0
    for weekly_close in weekly_closes:
        closes = [
            weekly_close + 0.8,
            weekly_close + 0.5,
            weekly_close + 0.2,
            weekly_close + 0.1,
            weekly_close,
        ]
        opens = [
            previous_close + 0.2,
            closes[0] + 0.1,
            closes[1] + 0.1,
            closes[2] + 0.1,
            weekly_close + 0.02,
        ]
        highs = [max(open_price, close) + 0.2 for open_price, close in zip(opens, closes, strict=False)]
        lows = [min(open_price, close) - 0.2 for open_price, close in zip(opens, closes, strict=False)]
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
                    "volume": 1_000_000,
                    "amount": 10_000_000.0,
                }
            )
            current += timedelta(days=1)
        previous_close = weekly_close
    return bars


def _make_hammer_signal_bars() -> list[dict[str, object]]:
    weekly_closes = [30, 29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18]
    bars = _build_downtrend_bars(weekly_closes)
    bars[-1].update({"open": 17.82, "high": 18.18, "low": 17.12, "close": 18.08})
    return bars


def _make_engulf_signal_bars() -> list[dict[str, object]]:
    bars = _make_hammer_signal_bars()
    bars[-2].update({"open": 18.35, "high": 18.40, "low": 17.88, "close": 17.95})
    bars[-1].update({"open": 17.86, "high": 18.52, "low": 17.54, "close": 18.46})
    return bars


class StaticQuoteProvider:
    def __init__(self, quotes: dict[str, dict[str, object]]) -> None:
        self._quotes = quotes

    def get_quotes(self, symbols):
        return {
            symbol: dict(self._quotes.get(symbol) or {})
            for symbol in symbols
        }


class FakeSignalEngine:
    def __init__(self, card: dict[str, object]) -> None:
        self.card = dict(card)

    def screen_buy_candidates(self, strategy_id, symbol_bars, *, limit=None):
        del strategy_id, symbol_bars, limit
        return [dict(self.card)]

    def evaluate_symbol(self, strategy_id, symbol, daily_bars, *, live_quote=None, trade_date=None):
        del strategy_id, symbol, daily_bars, live_quote, trade_date
        return dict(self.card)


class OversoldReversalStrategiesTest(unittest.TestCase):
    def test_hammer_signal_detected(self) -> None:
        engine = ObviousReversalSignalEngine()
        card = engine.evaluate_symbol("oversold-hammer", "000001", _make_hammer_signal_bars())
        self.assertEqual(card["status"], "ok")
        self.assertTrue(card["signal_ready"])
        self.assertGreater(card["signal_fields"]["lower_shadow_ratio"], 0.45)

    def test_engulf_signal_detected(self) -> None:
        engine = ObviousReversalSignalEngine()
        card = engine.evaluate_symbol("oversold-engulf", "000001", _make_engulf_signal_bars())
        self.assertEqual(card["status"], "ok")
        self.assertTrue(card["signal_ready"])
        self.assertTrue(card["signal_fields"]["bullish_engulf"])

    def test_backtest_returns_one_trade_for_simple_series(self) -> None:
        bars = _make_hammer_signal_bars()
        last = bars[-1]
        current = date.fromisoformat(str(last["date"]))
        close_price = float(last["close"])
        for offset in range(1, 24):
            current += timedelta(days=1)
            while current.weekday() >= 5:
                current += timedelta(days=1)
            open_price = close_price + 0.05 * offset
            close_price = open_price + 0.08
            bars.append(
                {
                    "date": current.isoformat(),
                    "open": round(open_price, 2),
                    "high": round(close_price + 0.1, 2),
                    "low": round(open_price - 0.08, 2),
                    "close": round(close_price, 2),
                    "volume": 1_100_000,
                    "amount": 11_000_000.0,
                }
            )
        result = backtest_strategy(
            "oversold-hammer",
            {"000001": bars},
            start_date="2026-01-01",
            end_date="2026-12-31",
        )
        self.assertEqual(result["summary"]["trade_count"], 1)
        self.assertGreater(result["summary"]["win_rate"], 0.0)

    def test_agent_selection_and_review_use_signal_engine_cards(self) -> None:
        card = {
            "symbol": "000001.SZ",
            "effective_trade_date": "2026-04-24",
            "score": 82.0,
            "signal_fields": {
                "down_count": 8,
                "primary_rsi": 4.2,
                "near_lower_pct": 0.012,
                "lower_shadow_ratio": 0.52,
                "macd_green_shrinking": True,
                "stopping_volume": False,
                "bullish_engulf": False,
                "gap_down": False,
                "ret10_pct": -13.4,
                "ma5_reclaim": False,
            },
            "metadata": {
                "signal_close": 18.0,
                "signal_low": 17.2,
                "signal_open": 17.8,
            },
        }
        quote_provider = StaticQuoteProvider(
            {
                "000001.SZ": {
                    "symbol": "000001.SZ",
                    "price": 18.35,
                    "name": "平安银行",
                    "as_of": "2026-04-27T10:00:00+08:00",
                }
            }
        )
        agent = OversoldHammerAgent(
            signal_engine=FakeSignalEngine(card),
            quote_provider=quote_provider,
            stock_context_getter=lambda *_args, **_kwargs: {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = AgentRuntimeStore(tmp)
            selection = agent.run_selection(
                trade_date="2026-04-27",
                store=store,
            )
            self.assertEqual(selection.status, "ok")
            self.assertEqual(selection.candidates[0].entry_plan, "buy_at_open")

            review = agent.run_review(
                trade_date="2026-04-27",
                selection_result=selection,
                store=store,
            )
            self.assertEqual(review.status, "ok")
            self.assertEqual(review.candidates[0].entry_plan, "buy_now")


if __name__ == "__main__":
    unittest.main()
