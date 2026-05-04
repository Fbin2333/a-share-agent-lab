"""
导出给 OpenClaw / Codex / 其他 AI 的股票上下文。
"""

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.data import DEFAULT_SEGMENT, SUPPORTED_SEGMENTS
from wyckoff_quant.interfaces import get_ai_stock_context


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="导出面向 AI 的同花顺本地股票上下文。"
    )
    parser.add_argument("code", help="证券代码，例如 600519 或 000001")
    parser.add_argument(
        "--segment",
        default=DEFAULT_SEGMENT,
        choices=SUPPORTED_SEGMENTS,
        help="刷新 UI 时使用的键盘精灵分组。",
    )
    parser.add_argument(
        "--skip-ui",
        action="store_true",
        help="跳过 UI 自动刷新，只读取现有缓存。",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=8.0,
        help="等待缓存刷新的超时时间，单位秒。",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=0.5,
        help="轮询缓存的时间间隔，单位秒。",
    )
    parser.add_argument(
        "--stabilize-window",
        type=float,
        default=1.5,
        help="发现新缓存后继续等待的稳定窗口，单位秒。",
    )
    parser.add_argument(
        "--include-probe-result",
        action="store_true",
        help="在输出中附带原始 probe 结果，便于调试或二次开发。",
    )
    parser.add_argument(
        "--skip-intraday",
        action="store_true",
        help="跳过 Fuyao 分钟线 / 盘口抓取，只输出缓存上下文与实时价。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 结构或适合直接塞给 AI 的 prompt 文本。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    context = get_ai_stock_context(
        args.code,
        refresh_ui=not args.skip_ui,
        segment=args.segment,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        stabilize_window=args.stabilize_window,
        include_probe_result=args.include_probe_result,
        include_intraday_quote=not args.skip_intraday,
    )

    if args.format == "prompt":
        print(context["prompt_context"])
    else:
        print(json.dumps(context, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
