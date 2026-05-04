"""
同花顺本地缓存探针 CLI。
"""

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.data import (
    DEFAULT_SEGMENT,
    SUPPORTED_SEGMENTS,
    TonghuashunLocalProvider,
)


def print_report(result: dict) -> None:
    resolved = result.get("resolved_stock") or {}
    name = resolved.get("name") or "未知"
    market = resolved.get("market_label") or "未知市场"

    print("=" * 72)
    print("同花顺本地缓存探针")
    print("=" * 72)
    print(f"股票: {result['code']} {name} ({market})")
    print(f"抓取时间: {result['captured_at']}")
    print(f"缓存命中: {len(result['cache_entries'])} 条")

    print("\n[高亮标签]")
    if result["highlight_tags"]:
        for item in result["highlight_tags"][:8]:
            bias = item["is_bull"]
            print(
                f"- {item['tag_name']} | 类型: {item['type']} | 倾向: {bias} | "
                f"摘要: {item.get('abstract') or 'N/A'}"
            )
    else:
        print("- 未解析到高亮标签")

    print("\n[最新新闻]")
    if result["latest_news"]:
        for item in result["latest_news"][:5]:
            print(
                f"- {item['date']} {item['title']} "
                f"[{item.get('tag') or '新闻'}]"
            )
    else:
        print("- 未解析到新闻列表")

    print("\n[最新公告/研报]")
    if result["latest_notices"]:
        for item in result["latest_notices"][:5]:
            print(
                f"- {item['date']} {item['title']} "
                f"[{item.get('tag') or '公告'}]"
            )
    else:
        print("- 未解析到公告列表")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="通过同花顺 2 输入证券代码并从本地缓存提取结构化数据。"
    )
    parser.add_argument("code", help="证券代码，例如 600519 或 000001")
    parser.add_argument(
        "--segment",
        default=DEFAULT_SEGMENT,
        choices=SUPPORTED_SEGMENTS,
        help="键盘精灵中的市场分组，默认沪深。",
    )
    parser.add_argument(
        "--skip-ui",
        action="store_true",
        help="跳过 UI 自动输入，只读取现有缓存。",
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
        "--json",
        action="store_true",
        help="仅输出 JSON 结果。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    provider = TonghuashunLocalProvider()
    result = provider.probe(
        args.code,
        segment=args.segment,
        refresh_ui=not args.skip_ui,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        stabilize_window=args.stabilize_window,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_report(result)
        print("\n[JSON]")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
