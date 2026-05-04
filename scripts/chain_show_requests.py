from __future__ import annotations

import argparse
import sys
from pathlib import Path

_script_dir = Path(__file__).resolve().parent
_project_root = _script_dir.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.chain_data_requests import ChainDataRequestStore


def main() -> None:
    parser = argparse.ArgumentParser(description="查看 chain agent 的待处理数据请求")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT.parent),
        help=f"runtime 根目录（默认: {DEFAULT_RUNTIME_ROOT.parent}）",
    )
    parser.add_argument(
        "--include-fulfilled",
        action="store_true",
        help="同时打印已 fulfilled 的请求",
    )
    args = parser.parse_args()

    store = ChainDataRequestStore(Path(args.runtime_root))
    pending = store.list_pending()
    if not pending:
        print("pending requests: 0")
    else:
        print(f"pending requests: {len(pending)}")
        for item in pending:
            print(
                f"- [{item.priority}] {item.request_id} | {item.data_type} | "
                f"{item.requested_by} | params={item.params}"
            )
            if item.notes:
                print(f"  notes: {item.notes}")

    if args.include_fulfilled:
        fulfilled = store.list_fulfilled()
        print(f"\nfulfilled requests: {len(fulfilled)}")
        for item in fulfilled:
            print(
                f"- {item.request_id} | {item.data_type} | "
                f"{item.requested_by} | params={item.params}"
            )


if __name__ == "__main__":
    main()
