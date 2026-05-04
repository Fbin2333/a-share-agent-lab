#!/usr/bin/env python3
"""Review pending branch proposals."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))


def main() -> None:
    proposals_root = REPO_ROOT / "runtime" / "branch_proposals"
    if not proposals_root.exists():
        print("No branch proposals directory found.")
        return

    proposals = []
    for agent_dir in sorted(proposals_root.iterdir()):
        if not agent_dir.is_dir():
            continue
        for proposal_file in sorted(agent_dir.glob("*.json")):
            try:
                data = json.loads(proposal_file.read_text(encoding="utf-8"))
                data["_file"] = str(proposal_file)
                proposals.append(data)
            except Exception:
                pass

    if not proposals:
        print("No branch proposals found.")
        return

    pending = [p for p in proposals if p.get("status") == "pending"]
    approved = [p for p in proposals if p.get("status") == "approved"]
    rejected = [p for p in proposals if p.get("status") == "rejected"]

    print(f"Branch Proposals Summary: {len(pending)} pending, {len(approved)} approved, {len(rejected)} rejected\n")

    for p in pending:
        print(f"[PENDING] {p.get('proposed_branch_id')}")
        print(f"  Parent: {p.get('parent_agent_id')}")
        print(f"  Weak condition: {p.get('weak_condition')}")
        print(f"  Rationale: {p.get('rationale')}")
        print(f"  Trial days: {p.get('trial_days_required')}  Retire below win rate: {p.get('retire_if_win_rate_below')}")
        print(f"  Created: {p.get('created_at')}")
        print(f"  File: {p.get('_file')}")
        print()


if __name__ == "__main__":
    main()
