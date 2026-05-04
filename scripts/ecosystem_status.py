#!/usr/bin/env python3
"""Print all agents with their capital, generation, parent, discussion count."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))


def main() -> None:
    runtime_root = REPO_ROOT / "runtime"
    selection_runtime_root = runtime_root / "selection_agents"
    registry_path = selection_runtime_root / "league" / "registry.json"

    profiles: list[dict] = []
    if registry_path.exists():
        try:
            data = json.loads(registry_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                profiles = data
            elif isinstance(data, dict) and "agents" in data:
                profiles = list(data["agents"])
            elif isinstance(data, dict):
                profiles = list(data.values())
        except Exception:
            pass

    awards_path = selection_runtime_root / "league" / "discussion_awards.jsonl"
    discussion_counts: dict[str, int] = {}
    if awards_path.exists():
        try:
            for line in awards_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                aid = str(entry.get("agent_id") or "")
                if aid:
                    discussion_counts[aid] = discussion_counts.get(aid, 0) + 1
        except Exception:
            pass

    from wyckoff_quant.agents.agent_class_registry import AGENT_REGISTRY
    gen_map = {spec.agent_id: spec.generation for spec in AGENT_REGISTRY}

    if not profiles:
        print("No agents registered yet.")
        return

    print(f"{'Agent ID':<20} {'Name':<20} {'Capital':>12} {'Status':<10} {'Gen':>4} {'Parent':<15} {'Discussions':>12}")
    print("-" * 95)
    for p in sorted(profiles, key=lambda x: float(x.get("current_capital") or 0), reverse=True):
        aid = str(p.get("agent_id") or "")
        name = str(p.get("display_name") or aid)[:18]
        capital = float(p.get("current_capital") or 0)
        status = str(p.get("status") or "")
        generation = gen_map.get(aid, p.get("generation", 0))
        parent = str(p.get("parent_agent_id") or "")
        discussions = discussion_counts.get(aid, 0)
        print(f"{aid:<20} {name:<20} {capital:>12,.0f} {status:<10} {generation:>4} {parent:<15} {discussions:>12}")


if __name__ == "__main__":
    main()
