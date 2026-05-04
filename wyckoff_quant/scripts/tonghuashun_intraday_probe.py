"""
同花顺分钟线 / 盘口 / 逐笔缓存探测 CLI。
"""

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.data import DEFAULT_SEGMENT, SUPPORTED_SEGMENTS
from wyckoff_quant.data.tonghuashun_intraday_probe import (
    probe_tonghuashun_intraday,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="探测同花顺本地缓存里是否存在分钟线 / 五档盘口 / 逐笔成交。"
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
        help="跳过 UI 自动刷新，只扫描现有缓存。",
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
        "--limit",
        type=int,
        default=80,
        help="最多扫描多少条缓存记录。",
    )
    parser.add_argument(
        "--watch-seconds",
        type=float,
        default=0.0,
        help="仅在 --skip-ui 下生效：先记住当前缓存位置，再后台观察多少秒，等待你手动切到分时/盘口页。",
    )
    parser.add_argument(
        "--save-dir",
        help="把探测结果写到指定目录。",
    )
    parser.add_argument(
        "--dump-matches",
        action="store_true",
        help="把命中的原始 payload 文本也单独落盘。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或紧凑摘要。",
    )
    return parser


def _prompt_text(result: dict[str, object]) -> str:
    lines = [
        f"代码: {result.get('code')}",
        f"抓取时间: {result.get('captured_at')}",
        f"扫描行数: {result.get('row_count')}",
        f"命中条数: {result.get('match_count')}",
    ]
    resolved = result.get("resolved_stock") or {}
    if isinstance(resolved, dict) and resolved:
        lines.append(
            f"标的: {resolved.get('code')} {resolved.get('name') or ''} ({resolved.get('market_label') or '未知'})"
        )
    summary = result.get("summary") or {}
    if isinstance(summary, dict):
        categories = summary.get("categories") or {}
        if isinstance(categories, dict) and categories:
            lines.append(
                "分类汇总: "
                + ", ".join(f"{key}={value}" for key, value in categories.items())
            )
    lines.append("")
    lines.append("Top matches:")
    matches = list(result.get("matches") or [])
    if not matches:
        lines.append("- 无分钟/盘口/逐笔相关命中")
    else:
        for item in matches[:10]:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- [{item.get('category')}/{item.get('confidence')}] "
                f"entry={item.get('entry_id')} score={item.get('score')} "
                f"terms={','.join(item.get('matched_terms') or [])}"
            )
            lines.append(f"  {item.get('request_key')}")
    if result.get("summary_path"):
        lines.append("")
        lines.append(f"结果已写入: {result.get('summary_path')}")
    return "\n".join(lines)


def main() -> int:
    args = build_parser().parse_args()
    result = probe_tonghuashun_intraday(
        args.code,
        refresh_ui=not args.skip_ui,
        segment=args.segment,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        stabilize_window=args.stabilize_window,
        limit=args.limit,
        watch_seconds=args.watch_seconds,
        save_dir=args.save_dir,
        dump_matches=args.dump_matches,
    )
    if args.format == "prompt":
        print(_prompt_text(result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
