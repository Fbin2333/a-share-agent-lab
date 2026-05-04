"""
同花顺选股工具 CLI。
"""

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.data import TonghuashunScreenerProvider
from wyckoff_quant.interfaces.ai_screener_context import (
    build_ai_screener_context,
)
from wyckoff_quant.interfaces.stock_recommendation import (
    generate_stock_recommendations,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="调用同花顺条件选股/形态选股工具。")
    subparsers = parser.add_subparsers(dest="command", required=True)

    condition = subparsers.add_parser("condition", help="执行条件选股/一句话选股")
    condition.add_argument("query", help="例如：总市值大于1000亿、今日涨停")
    condition.add_argument("--limit", type=int, default=50, help="返回候选数量上限")
    condition.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 AI prompt 文本。",
    )

    shape_list = subparsers.add_parser("shape-list", help="列出可用形态选股策略")
    shape_list.add_argument("--label", help="按分类过滤，例如 短线形态")
    shape_list.add_argument("--keyword", help="按名称或摘要关键词过滤")
    shape_list.add_argument("--limit", type=int, default=20, help="展示数量上限")

    shape = subparsers.add_parser("shape", help="执行形态选股")
    shape_group = shape.add_mutually_exclusive_group(required=True)
    shape_group.add_argument("--strategy-id", type=int, help="形态策略 ID")
    shape_group.add_argument("--strategy-name", help="形态策略名称")
    shape.add_argument("--limit", type=int, default=50, help="返回候选数量上限")
    shape.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 AI prompt 文本。",
    )

    templates = subparsers.add_parser("templates", help="列出条件选股模板")
    templates.add_argument("--flat", action="store_true", help="展平输出")

    lookup = subparsers.add_parser("lookup", help="代码/问句搜索")
    lookup.add_argument("query", help="证券代码、简称或问句")

    recommend = subparsers.add_parser("recommend", help="执行正式的多阶段选股推荐流程")
    recommend.add_argument(
        "--base-query",
        action="append",
        default=[],
        help="额外指定主筛条件，可重复传入；不传则使用内置默认组合。",
    )
    recommend.add_argument(
        "--extra-query",
        action="append",
        default=[],
        help="额外指定强化条件，可重复传入；不传则使用内置默认组合。",
    )
    recommend.add_argument(
        "--shape-id",
        action="append",
        type=int,
        default=[],
        help="额外指定形态策略 ID，可重复传入；不传则使用内置默认组合。",
    )
    recommend.add_argument(
        "--limit-per-query",
        type=int,
        default=120,
        help="每条选股条件拉取的候选数量上限。",
    )
    recommend.add_argument(
        "--min-base-hits",
        type=int,
        default=3,
        help="进入候选池所需的主筛命中数。",
    )
    recommend.add_argument(
        "--top",
        type=int,
        default=8,
        help="最终输出的候选数量。",
    )
    recommend.add_argument(
        "--backup-count",
        type=int,
        default=2,
        help="备选股票数量。",
    )
    recommend.add_argument(
        "--skip-local-context",
        action="store_true",
        help="跳过同花顺本地上下文加分。",
    )
    recommend.add_argument(
        "--refresh-ui",
        action="store_true",
        help="获取本地上下文时主动触发 UI 刷新。",
    )
    recommend.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或 AI prompt 文本。",
    )

    return parser


def main() -> int:
    args = build_parser().parse_args()
    provider = TonghuashunScreenerProvider()

    if args.command == "condition":
        result = provider.search_by_query(args.query, limit=args.limit)
        if args.format == "prompt":
            print(build_ai_screener_context(result)["prompt_context"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "shape-list":
        result = provider.list_shape_strategies(
            label=args.label,
            keyword=args.keyword,
            limit=args.limit,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "shape":
        if args.strategy_id is not None:
            result = provider.search_by_shape(args.strategy_id, limit=args.limit)
        else:
            result = provider.search_by_shape_name(args.strategy_name, limit=args.limit)

        if args.format == "prompt":
            print(build_ai_screener_context(result)["prompt_context"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "templates":
        result = provider.list_condition_templates(flatten=args.flat)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "lookup":
        result = provider.lookup_codes(args.query)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "recommend":
        result = generate_stock_recommendations(
            base_queries=args.base_query or None,
            extra_queries=args.extra_query or None,
            shape_ids=args.shape_id or None,
            limit_per_query=args.limit_per_query,
            min_base_hits=args.min_base_hits,
            top_n=args.top,
            backup_count=args.backup_count,
            include_local_context=not args.skip_local_context,
            refresh_ui=args.refresh_ui,
        )
        if args.format == "prompt":
            print(result["prompt_context"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
