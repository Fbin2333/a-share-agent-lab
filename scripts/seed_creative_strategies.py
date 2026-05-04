#!/usr/bin/env python3
"""Seed aggressive creative exploration strategies for all main agents."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY
from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.agent_league import AgentLeague
from wyckoff_quant.core.creative_strategy_store import CreativeStrategyStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Seed active creative exploration sub-strategies for main agents."
    )
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="Main selection runtime root.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    runtime_root = Path(args.runtime_root)
    store = CreativeStrategyStore(runtime_root)
    league = AgentLeague(runtime_root)
    seeded: list[dict[str, object]] = []

    for spec in AGENT_REGISTRY:
        if spec.generation != 0:
            continue
        strategy = store.ensure_strategy(
            spec.agent_id,
            agent_name=spec.display_name,
            mechanism=spec.mechanism,
        )
        ledger = league.get_exploration_ledger(spec.agent_id)
        if str(ledger.get("last_claim_method_id") or "") != str(strategy.get("method_id") or ""):
            league.record_exploration_claim(
                spec.agent_id,
                method_id=str(strategy.get("method_id") or ""),
                description=str(strategy.get("difference_from_main") or ""),
                hypothesis=str(strategy.get("hypothesis") or ""),
            )
        seeded.append(
            {
                "agent_id": spec.agent_id,
                "method_id": strategy.get("method_id"),
                "subagent_id": strategy.get("subagent_id"),
                "style": strategy.get("style"),
            }
        )

    result = {
        "status": "ok",
        "runtime_root": str(runtime_root),
        "base_path": str(store.base_path),
        "seeded": seeded,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
