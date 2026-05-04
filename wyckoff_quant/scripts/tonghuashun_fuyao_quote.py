"""
同花顺 Fuyao 行情抓取 CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.data import TonghuashunFuyaoQuoteProvider


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="抓取同花顺 Fuyao 分时/快照/盘口。")
    parser.add_argument("symbol", help="证券代码，例如 600519 或 600519.SH")
    parser.add_argument(
        "--json",
        action="store_true",
        help="仅输出 JSON。",
    )
    parser.add_argument(
        "--skip-order-queue",
        action="store_true",
        help="跳过买卖队列抓取。",
    )
    parser.add_argument(
        "--save",
        help="把完整结果保存到指定文件。",
    )
    return parser


def _print_prompt(result: dict) -> None:
    snapshot_items = result.get("snapshot", {}).get("items", [])
    snapshot = snapshot_items[0] if snapshot_items else {}
    trend = result.get("trend", {})
    buy_queue = result.get("buy_queue", {})
    sell_queue = result.get("sell_queue", {})

    print("=" * 72)
    print(f"同花顺 Fuyao 行情: {result.get('symbol')}")
    print("=" * 72)
    print(f"Project: {result.get('auth', {}).get('project_id')}")
    print(f"Source mode: {result.get('auth', {}).get('source_mode')}")
    print(f"Price: {snapshot.get('price')}")
    print(f"Prev close: {snapshot.get('previous_close')}")
    print(f"Open: {snapshot.get('open_price')}")
    print(f"High/Low: {snapshot.get('high')} / {snapshot.get('low')}")
    print(f"Percent change: {snapshot.get('percent_change')}")
    print(f"Trend points: {trend.get('point_count')}")
    if trend.get("points"):
        print(f"Trend last point: {trend['points'][-1].get('as_of')}")
    if buy_queue:
        print(f"Buy queue levels: {len(buy_queue.get('levels') or [])}")
    if sell_queue:
        print(f"Sell queue levels: {len(sell_queue.get('levels') or [])}")


def main() -> int:
    args = _build_parser().parse_args()
    provider = TonghuashunFuyaoQuoteProvider()
    result = provider.capture_intraday_bundle(
        args.symbol,
        include_order_queue=not args.skip_order_queue,
    )

    if args.save:
        output_path = Path(args.save)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_prompt(result)
        print("\n[JSON]")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
