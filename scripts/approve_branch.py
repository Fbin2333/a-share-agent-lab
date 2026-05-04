#!/usr/bin/env python3
"""Approve a branch proposal and register it as an active experiment."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: approve_branch.py <proposed_branch_id>")
        print("       approve_branch.py <path-to-proposal-file.json>")
        sys.exit(1)

    target = sys.argv[1]
    proposals_root = REPO_ROOT / "runtime" / "branch_proposals"

    proposal_file: Path | None = None
    proposal_data: dict = {}

    if Path(target).exists():
        proposal_file = Path(target)
        proposal_data = json.loads(proposal_file.read_text(encoding="utf-8"))
    else:
        for agent_dir in proposals_root.iterdir():
            if not agent_dir.is_dir():
                continue
            for f in agent_dir.glob("*.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    if data.get("proposed_branch_id") == target:
                        proposal_file = f
                        proposal_data = data
                        break
                except Exception:
                    pass
            if proposal_file:
                break

    if not proposal_file or not proposal_data:
        print(f"Proposal not found: {target}")
        sys.exit(1)

    parent_id = str(proposal_data.get("parent_agent_id") or "")
    branch_id = str(proposal_data.get("proposed_branch_id") or "")
    if not parent_id or not branch_id:
        print("Invalid proposal: missing parent_agent_id or proposed_branch_id")
        sys.exit(1)

    from wyckoff_quant.agents.main_selection_agents import AgentRuntimeStore, DEFAULT_RUNTIME_ROOT
    store = AgentRuntimeStore(DEFAULT_RUNTIME_ROOT)
    experiments = store.load_active_experiments(parent_id)

    existing_ids = {str(e.get("shadow_agent_id") or e.get("experiment_id") or "") for e in experiments}
    if branch_id in existing_ids:
        print(f"Branch {branch_id!r} already registered.")
    else:
        experiment_spec = {
            "shadow_agent_id": branch_id,
            "display_name": str(proposal_data.get("display_name") or branch_id),
            "parent_agent_id": parent_id,
            "config_overrides": dict(proposal_data.get("config_overrides") or {}),
            "trial_days_required": int(proposal_data.get("trial_days_required") or 20),
            "retire_if_win_rate_below": float(proposal_data.get("retire_if_win_rate_below") or 0.38),
            "weak_condition": str(proposal_data.get("weak_condition") or ""),
            "rationale": str(proposal_data.get("rationale") or ""),
        }
        experiments.append(experiment_spec)
        store.save_active_experiments(parent_id, experiments)
        print(f"Branch {branch_id!r} registered under {parent_id!r}.")

    proposal_data["status"] = "approved"
    proposal_file.write_text(json.dumps(proposal_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Proposal marked as approved: {proposal_file}")


if __name__ == "__main__":
    main()
