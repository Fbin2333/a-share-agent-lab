from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_agents import (
    AgentPhaseResult,
    AgentRuntimeStore,
    REFLECTION_PHASE,
    _load_shadow_specs,
)
from wyckoff_quant.core.agent_evolution_guard import (
    classify_evolution_write,
    merge_valid_shadow_specs,
    validate_shadow_experiment_spec,
)


class AgentEvolutionGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.runtime_root = Path(self.tempdir.name) / "runtime"
        self.selection_root = self.runtime_root / "selection_agents"
        self.store = AgentRuntimeStore(self.selection_root)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _result(self, agent_id: str, specs: list[dict]) -> AgentPhaseResult:
        return AgentPhaseResult(
            agent_id=agent_id,
            agent_name=agent_id,
            phase=REFLECTION_PHASE,
            trade_date="2026-04-29",
            generated_at="2026-04-29T20:00:00+08:00",
            status="ok",
            public_summary="test",
            evolution={"shadow_agents": specs},
        )

    def test_valid_shadow_spec_is_sanitized(self) -> None:
        result = validate_shadow_experiment_spec(
            "chan",
            {
                "shadow_agent_id": "chan_shadow_low_sentiment_weight",
                "base_agent_id": "chan",
                "summary": "lower threshold",
                "trial_days_required": "14",
                "retire_if_win_rate_below": "0.35",
                "config_overrides": {"open_total_threshold": "68"},
            },
            started_at="2026-04-29",
        )

        self.assertTrue(result.accepted)
        self.assertIsNotNone(result.sanitized)
        assert result.sanitized is not None
        self.assertEqual(result.sanitized["base_agent_id"], "chan")
        self.assertEqual(result.sanitized["config_overrides"]["open_total_threshold"], 68.0)
        self.assertEqual(result.sanitized["started_at"], "2026-04-29")

    def test_rejects_code_or_provider_style_override(self) -> None:
        result = validate_shadow_experiment_spec(
            "chan",
            {
                "shadow_agent_id": "chan_shadow_bad",
                "base_agent_id": "chan",
                "config_overrides": {
                    "open_total_threshold": 68,
                    "quote_provider": "evil.Provider",
                },
            },
        )

        self.assertFalse(result.accepted)
        self.assertIn("quote_provider", " ".join(result.errors))

    def test_rejects_non_branchable_or_nested_shadow_owner(self) -> None:
        nirvana = validate_shadow_experiment_spec(
            "nirvana",
            {
                "shadow_agent_id": "nirvana_shadow",
                "base_agent_id": "nirvana",
                "config_overrides": {"open_total_threshold": 68},
            },
        )
        nested = validate_shadow_experiment_spec(
            "chan_shadow_low_sentiment_weight",
            {
                "shadow_agent_id": "chan_shadow_nested",
                "base_agent_id": "chan_shadow_low_sentiment_weight",
                "config_overrides": {"open_total_threshold": 64},
            },
        )

        self.assertFalse(nirvana.accepted)
        self.assertFalse(nested.accepted)

    def test_merge_preserves_existing_and_caps_active_shadows(self) -> None:
        existing = [
            {
                "shadow_agent_id": "chan_shadow_a",
                "base_agent_id": "chan",
                "started_at": "2026-04-20",
                "retired": False,
                "config_overrides": {"open_total_threshold": 68},
            },
            {
                "shadow_agent_id": "chan_shadow_b",
                "base_agent_id": "chan",
                "started_at": "2026-04-21",
                "retired": False,
                "config_overrides": {"open_total_threshold": 72},
            },
        ]
        new_specs = [
            {
                "shadow_agent_id": "chan_shadow_c",
                "base_agent_id": "chan",
                "config_overrides": {"open_total_threshold": 76},
            },
            {
                "shadow_agent_id": "chan_shadow_d",
                "base_agent_id": "chan",
                "config_overrides": {"open_total_threshold": 80},
            },
        ]

        merged, rejections = merge_valid_shadow_specs(
            "chan",
            existing,
            new_specs,
            started_at="2026-04-29",
            max_active=3,
        )

        self.assertEqual(
            [item["shadow_agent_id"] for item in merged],
            ["chan_shadow_a", "chan_shadow_b", "chan_shadow_c"],
        )
        self.assertEqual(merged[0]["started_at"], "2026-04-20")
        self.assertTrue(any("active shadow limit" in " ".join(item["errors"]) for item in rejections))

    def test_store_rejects_malicious_evolution_and_logs(self) -> None:
        self.store.save_agent_result(
            self._result(
                "chan",
                [
                    {
                        "shadow_agent_id": "../chan_shadow_bad",
                        "base_agent_id": "chan",
                        "config_overrides": {
                            "open_total_threshold": 68,
                            "quote_provider": "evil.Provider",
                        },
                    }
                ],
            )
        )

        self.assertEqual(self.store.load_active_experiments("chan"), [])
        log_path = self.selection_root / "agents" / "chan" / "evolution_rejections.jsonl"
        self.assertTrue(log_path.exists())
        line = log_path.read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("quote_provider", line)

    def test_store_does_not_allow_shadow_to_spawn_nested_shadow(self) -> None:
        self.store.save_agent_result(
            self._result(
                "chan_shadow_low_sentiment_weight",
                [
                    {
                        "shadow_agent_id": "chan_shadow_nested",
                        "base_agent_id": "chan_shadow_low_sentiment_weight",
                        "config_overrides": {"open_total_threshold": 64},
                    }
                ],
            )
        )

        self.assertEqual(
            self.store.load_active_experiments("chan_shadow_low_sentiment_weight"),
            [],
        )

    def test_load_shadow_specs_filters_manual_unsafe_file(self) -> None:
        self.store.save_active_experiments(
            "chan",
            [
                {
                    "shadow_agent_id": "chan_shadow_ok",
                    "base_agent_id": "chan",
                    "config_overrides": {"open_total_threshold": 68},
                    "started_at": "2026-04-29",
                    "retired": False,
                },
                {
                    "shadow_agent_id": "chan_shadow_unsafe",
                    "base_agent_id": "chan",
                    "config_overrides": {"quote_provider": "evil.Provider"},
                    "started_at": "2026-04-29",
                    "retired": False,
                },
            ],
        )

        specs = _load_shadow_specs(self.store, "chan")

        self.assertEqual([item["shadow_agent_id"] for item in specs], ["chan_shadow_ok"])

    def test_write_classifier_keeps_code_and_other_agent_paths_out(self) -> None:
        self.assertEqual(
            classify_evolution_write(
                self.runtime_root / "agent_skills" / "chan" / "patterns.json",
                runtime_root=self.runtime_root,
                agent_id="chan",
            ),
            "auto_runtime_memory",
        )
        self.assertEqual(
            classify_evolution_write(
                self.selection_root / "agents" / "chan" / "active_experiments.json",
                runtime_root=self.runtime_root,
                agent_id="chan",
            ),
            "auto_shadow_config",
        )
        self.assertEqual(
            classify_evolution_write(
                self.runtime_root / "agent_evolution_proposals" / "chan" / "patch.diff",
                runtime_root=self.runtime_root,
                agent_id="chan",
            ),
            "proposal_only",
        )
        self.assertEqual(
            classify_evolution_write(
                Path(self.tempdir.name) / "wyckoff_quant" / "agents" / "main_selection_agents.py",
                runtime_root=self.runtime_root,
                agent_id="chan",
            ),
            "forbidden",
        )


if __name__ == "__main__":
    unittest.main()
