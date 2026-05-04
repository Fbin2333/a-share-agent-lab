"""
主策持仓 / 全部持仓 CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH
from wyckoff_quant.interfaces.ai_main_positions import (
    SCOPE_ALL,
    SCOPE_MAIN,
    SCOPE_REGISTERED,
    build_ai_main_positions_context,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="输出主策持仓、主策+shadow 持仓或全部模拟盘账户持仓。"
    )
    parser.add_argument(
        "--scope",
        choices=(SCOPE_MAIN, SCOPE_REGISTERED, SCOPE_ALL),
        default=SCOPE_MAIN,
        help="main=主策（不含 shadow），registered=主策+活跃shadow，all=全部模拟盘账户。",
    )
    parser.add_argument(
        "--state-path",
        default=str(DEFAULT_STATE_PATH),
        help="模拟盘状态文件路径。",
    )
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主选股运行状态目录。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt", "delivery"),
        default="json",
        help="输出 JSON、完整文本或简版文本。",
    )
    parser.add_argument(
        "--json-out",
        help="把 JSON 结果写到指定文件。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = build_ai_main_positions_context(
            scope=args.scope,
            state_path=args.state_path,
            runtime_root=args.runtime_root,
        )
    except Exception as exc:
        error = {
            "ok": False,
            "error": str(exc),
        }
        print(json.dumps(error, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    if args.format == "prompt":
        print(result["formatted_text"])
    elif args.format == "delivery":
        print(result["delivery_text"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
