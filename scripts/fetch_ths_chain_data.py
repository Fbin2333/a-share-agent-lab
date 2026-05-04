from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_script_dir = Path(__file__).resolve().parent
_project_root = _script_dir.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.chain_data_requests import ChainDataRequestStore
from wyckoff_quant.data import TonghuashunScreenerProvider


def _resolve_payload(provider: TonghuashunScreenerProvider, data_type: str, params: dict) -> dict:
    query = str(params.get("query") or params.get("narrative") or "").strip()
    limit = int(params.get("limit") or 50)
    if data_type in {"ths_industry_stock_list", "ths_concept_list"}:
        if not query:
            raise ValueError(f"{data_type} 缺少 query")
        return provider.search_by_query(query, limit=limit)
    if data_type == "ths_code_lookup":
        if not query:
            raise ValueError("ths_code_lookup 缺少 query")
        return provider.lookup_codes(query)
    raise ValueError(f"暂不支持的数据类型: {data_type}")


def main() -> None:
    parser = argparse.ArgumentParser(description="读取 chain pending 请求并尽量用同花顺 provider 满足")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT.parent),
        help=f"runtime 根目录（默认: {DEFAULT_RUNTIME_ROOT.parent}）",
    )
    args = parser.parse_args()

    runtime_root = Path(args.runtime_root)
    store = ChainDataRequestStore(runtime_root)
    provider = TonghuashunScreenerProvider()
    cache_root = runtime_root / "chain_data"
    cache_root.mkdir(parents=True, exist_ok=True)

    pending = store.list_pending()
    if not pending:
        print("no pending requests")
        return

    fulfilled = 0
    rejected = 0
    for request in pending:
        try:
            payload = _resolve_payload(provider, request.data_type, request.params)
            cache_path = cache_root / f"{request.request_id}.json"
            cache_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            store.mark_fulfilled(
                request.request_id,
                notes=f"{request.notes} | cache={cache_path}".strip(" |"),
            )
            fulfilled += 1
            print(f"fulfilled {request.request_id} -> {cache_path}")
        except Exception as exc:
            store.mark_rejected(
                request.request_id,
                notes=f"{request.notes} | error={exc}".strip(" |"),
            )
            rejected += 1
            print(f"rejected {request.request_id}: {exc}")

    print(f"done: fulfilled={fulfilled}, rejected={rejected}")


if __name__ == "__main__":
    main()
