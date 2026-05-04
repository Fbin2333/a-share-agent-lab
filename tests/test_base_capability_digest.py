import json
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.core.base_capability_digest import (
    collect_base_capability_digest,
    evaluate_agent_base_capabilities,
)


class BaseCapabilityDigestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tmp.name) / "runtime"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_json(self, relative: str, payload: dict[str, object]) -> None:
        path = self.runtime_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_collect_digest_reads_dated_and_latest_caches(self) -> None:
        self._write_json(
            "market_regime/2026-04-23.json",
            {
                "trade_date": "2026-04-23",
                "market_permission": {
                    "attack_permission": True,
                    "attack_level": "focused",
                    "cycle_state": "markup",
                    "risk_flags": [],
                },
            },
        )
        self._write_json(
            "mainline_router/latest.json",
            {
                "trade_date": "2026-04-22",
                "mainline_decision": {
                    "mainline": "robotics",
                    "clarity": "high",
                    "tradability": "tradable",
                    "mapping_status": "partial",
                },
            },
        )
        self._write_json(
            "structure_entry_snapshots/2026-04-23.json",
            {
                "trade_date": "2026-04-23",
                "entries": [
                    {
                        "symbol": "600000.SH",
                        "structure_label": "sos_breakout",
                        "execution_mode": "breakout_buy",
                        "hard_failure": False,
                    }
                ],
            },
        )

        digest = collect_base_capability_digest(
            self.runtime_root,
            trade_date="2026-04-23",
        )
        by_id = {item["capability_id"]: item for item in digest["capabilities"]}

        self.assertEqual(by_id["market_regime"]["status"], "available")
        self.assertEqual(by_id["market_regime"]["snapshot"]["attack_level"], "focused")
        self.assertEqual(by_id["mainline_router"]["status"], "stale")
        self.assertEqual(by_id["structure_entry"]["snapshot"]["entry_count"], 1)
        self.assertEqual(digest["summary"]["total"], 7)

    def test_agent_evaluation_adopts_relevant_available_capabilities(self) -> None:
        self._write_json(
            "structure_entry_snapshots/2026-04-23.json",
            {
                "trade_date": "2026-04-23",
                "entries": [
                    {
                        "symbol": "600000.SH",
                        "structure_label": "sos_breakout",
                        "execution_mode": "breakout_buy",
                    }
                ],
            },
        )
        digest = collect_base_capability_digest(
            self.runtime_root,
            trade_date="2026-04-23",
        )

        decisions = evaluate_agent_base_capabilities(
            agent_id="pankou",
            mechanism="pankou",
            digest=digest,
        )
        by_id = {item["capability_id"]: item for item in decisions["decisions"]}

        self.assertEqual(by_id["structure_entry"]["decision"], "adopt")
        self.assertEqual(by_id["market_regime"]["decision"], "observe")
        self.assertEqual(by_id["intraday_confirmation"]["decision"], "needs_data")
        self.assertEqual(decisions["decision_counts"]["adopt"], 1)


if __name__ == "__main__":
    unittest.main()
