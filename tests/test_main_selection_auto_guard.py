import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from wyckoff_quant.agents.main_selection_agents import (
    AgentRuntimeStore,
    MainSelectionAgentRegistry,
    MainSelectionOrchestrator,
)


class MainSelectionAutoGuardTest(unittest.TestCase):
    def test_run_auto_skips_non_trade_day_without_writing_phase_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_root = Path(tmp) / "runtime" / "selection_agents"
            store = AgentRuntimeStore(runtime_root)
            orchestrator = MainSelectionOrchestrator(
                registry=MainSelectionAgentRegistry(),
                store=store,
            )

            result = orchestrator.run_auto(
                now=datetime.fromisoformat("2026-04-26T09:52:00+08:00"),
            )

            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["reason"], "non_trade_day")
            self.assertEqual(result["executed_phases"], [])
            self.assertEqual(result["results"], [])
            self.assertFalse((runtime_root / "public" / "2026-04-26").exists())
            self.assertIn("非交易日", result["prompt_context"])


if __name__ == "__main__":
    unittest.main()
