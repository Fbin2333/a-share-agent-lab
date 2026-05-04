from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import date


TRACKER_ROOT = (
    pathlib.Path(__file__).resolve().parents[1]
    / "runtime"
    / "intel_cache"
    / "sse-etf-tracker"
)
sys.path.insert(0, str(TRACKER_ROOT))

from calendar_utils import is_candidate_trading_day  # type: ignore  # noqa: E402


class SseEtfCalendarTests(unittest.TestCase):
    def test_qingming_2026_trading_day_boundaries(self) -> None:
        self.assertTrue(is_candidate_trading_day(date(2026, 4, 3)))
        self.assertFalse(is_candidate_trading_day(date(2026, 4, 6)))


if __name__ == "__main__":
    unittest.main()
