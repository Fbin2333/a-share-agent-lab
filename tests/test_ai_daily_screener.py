from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_daily_screener import (
    format_result,
    is_complete_daily_screener_result,
    load_cached_daily_screener,
    write_cached_daily_screener,
)


class DailyScreenerFormatTests(unittest.TestCase):
    def test_format_result_prioritizes_error_message(self) -> None:
        text = format_result(
            {
                "trade_date": None,
                "market_breadth": None,
                "market_ok": False,
                "force_screen": False,
                "combined": [],
                "error": "TDX 缓存为空，请先下载日线缓存",
            }
        )

        self.assertIn("选股异常", text)
        self.assertIn("TDX 缓存为空", text)
        self.assertNotIn("今日暂不操作", text)

    def test_format_result_handles_missing_market_breadth_in_force_mode(self) -> None:
        text = format_result(
            {
                "trade_date": "2026-04-08",
                "market_breadth": None,
                "market_ok": True,
                "force_screen": True,
                "warnings": ["市场快照暂时获取失败，已忽略大盘门槛继续执行；若缺少市值数据，本次会跳过选股方法二。"],
                "combined": [],
                "error": None,
            }
        )

        self.assertIn("大盘统计暂不可用", text)
        self.assertIn("市场快照暂时获取失败", text)
        self.assertNotIn("今日暂不操作", text)

    def test_format_result_includes_action_summary_and_refined_reason(self) -> None:
        text = format_result(
            {
                "trade_date": "2026-04-08",
                "market_breadth": {"up": 3200, "down": 1800, "flat": 200},
                "market_ok": True,
                "force_screen": False,
                "warnings": [],
                "action_summary": {
                    "buy_at_open": 1,
                    "review_at_1000": 0,
                    "observe": 0,
                },
                "combined": [
                    {
                        "code": "301309",
                        "trigger_method": "一+二",
                        "close": 40.4,
                        "change_pct": 6.18,
                        "action_hint": "buy_at_open",
                        "action_label": "开盘优先",
                        "refined_score": 76.2,
                        "selection_reason": "双规则共振；成本上移；逆市走强",
                        "risk_flags": [],
                    }
                ],
                "error": None,
            }
        )

        self.assertIn("分层：开盘优先 1 只", text)
        self.assertIn("建议：开盘优先", text)
        self.assertIn("精排分：76.2", text)
        self.assertIn("双规则共振", text)

    def test_write_and_load_cached_result_respects_market_gate_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir)
            result = {
                "trade_date": "2026-04-08",
                "market_breadth": {"up": 1200, "down": 3800, "flat": 200},
                "market_ok": False,
                "force_screen": True,
                "force_requested": True,
                "skip_market_snapshot": False,
                "method_b_enabled": True,
                "warnings": [],
                "combined": [
                    {
                        "code": "301309",
                        "trigger_method": "一",
                        "close": 40.4,
                        "change_pct": 9.46,
                    }
                ],
                "error": None,
                "formatted_text": "placeholder",
            }

            write_cached_daily_screener(result, runtime_root=runtime_root)
            loaded = load_cached_daily_screener(runtime_root=runtime_root, force_screen=False)

            assert loaded is not None
            self.assertFalse(loaded["force_screen"])
            self.assertIn("今日暂不操作", loaded["formatted_text"])

    def test_is_complete_daily_screener_result_rejects_quick_or_partial_runs(self) -> None:
        self.assertFalse(
            is_complete_daily_screener_result(
                {
                    "error": None,
                    "skip_market_snapshot": True,
                    "method_b_enabled": True,
                    "market_breadth": {"up": 1, "down": 1, "flat": 0},
                    "warnings": [],
                }
            )
        )
        self.assertFalse(
            is_complete_daily_screener_result(
                {
                    "error": None,
                    "skip_market_snapshot": False,
                    "method_b_enabled": True,
                    "market_breadth": {"up": 1, "down": 1, "flat": 0},
                    "warnings": ["市场快照暂时获取失败，已忽略大盘门槛继续执行"],
                }
            )
        )
        self.assertTrue(
            is_complete_daily_screener_result(
                {
                    "error": None,
                    "skip_market_snapshot": False,
                    "method_b_enabled": True,
                    "market_breadth": {"up": 1, "down": 1, "flat": 0},
                    "warnings": [],
                }
            )
        )


if __name__ == "__main__":
    unittest.main()
