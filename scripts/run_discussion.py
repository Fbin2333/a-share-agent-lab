#!/usr/bin/env python3
"""Run the multi-agent discussion engine."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.core.discussion_engine import DiscussionEngine


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one multi-agent discussion session.")
    parser.add_argument(
        "--runtime-root",
        default=str(REPO_ROOT / "runtime"),
        help="Project runtime root. The league registry is resolved under selection_agents/league.",
    )
    parser.add_argument(
        "--trade-date",
        default=None,
        help="Discussion date, defaults to today.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    engine = DiscussionEngine(runtime_root=args.runtime_root)
    result = engine.run_discussion(trade_date=args.trade_date)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("status") in {"ok", "no_entries"}:
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
