#!/usr/bin/env python3
"""
每日选股 Agent CLI 入口。

用法：
  python wyckoff_quant/scripts/daily_screener.py              # 只打印结果，不推送
  python wyckoff_quant/scripts/daily_screener.py --send       # 打印 + 推送到飞书群
  python wyckoff_quant/scripts/daily_screener.py --force      # 大盘不满足时也强制选股
  python wyckoff_quant/scripts/daily_screener.py --send --force
  python wyckoff_quant/scripts/daily_screener.py --cache-only # 直接读取离线完整缓存

触发时机（推荐）：
  每日 17:00-18:00，TDX 数据下载完成后执行。
  也可以手动执行随时查看最新 TDX 缓存的选股结果。

依赖：
  - scripts/download_tdx_daily.py 必须已执行且缓存存在
  - --send 需要 OpenClaw CLI 已配置，且 runtime/openclaw_group_target.json 存在
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="每日选股 Agent（候选池生成）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--send", action="store_true",
        help="执行完毕后推送结果到飞书群（需要 OpenClaw 配置）"
    )
    parser.add_argument(
        "--force", action="store_true",
        help="即使大盘上涨家数不足3000也继续选股（结果附带警告）"
    )
    parser.add_argument(
        "--skip-market-snapshot", action="store_true",
        help="跳过全市场涨跌家数/市值快照，直接执行快速选股"
    )
    parser.add_argument(
        "--method-a-only", action="store_true",
        help="只运行选股方法一（放量上影线），适合交互式快速返回"
    )
    parser.add_argument(
        "--json-out", metavar="FILE",
        help="将结构化结果写入指定 JSON 文件"
    )
    parser.add_argument(
        "--cache-only", action="store_true",
        help="只读取已经预计算好的离线完整缓存，不实时重跑"
    )
    parser.add_argument(
        "--cache-date",
        help="读取指定交易日的离线缓存（默认 latest）"
    )
    parser.add_argument(
        "--write-cache", action="store_true",
        help="执行实时选股后，将结果写入离线完整缓存"
    )
    parser.add_argument(
        "--require-complete", action="store_true",
        help="要求结果必须是完整全量结果（市场快照+方法二齐全），否则返回非零退出码"
    )
    args = parser.parse_args()

    from wyckoff_quant.interfaces.ai_daily_screener import send_screener_result
    from wyckoff_quant.interfaces.ai_daily_screener import (
        is_complete_daily_screener_result,
        load_cached_daily_screener,
        write_cached_daily_screener,
    )

    runtime_root = REPO_ROOT / "runtime"
    if args.cache_only:
        result = load_cached_daily_screener(
            runtime_root=runtime_root,
            trade_date=args.cache_date,
            force_screen=args.force,
        )
        if not result:
            print("未找到每日选股离线缓存，请等待收盘后预计算完成。", file=sys.stderr)
            sys.exit(1)
        print(result.get("formatted_text", ""))
    else:
        result = send_screener_result(
            runtime_root=runtime_root,
            force_screen=args.force,
            dry_run=not args.send,  # dry_run=True 时只打印不推送
            skip_market_snapshot=args.skip_market_snapshot,
            method_b_enabled=not args.method_a_only,
        )

        # dry_run 时 send_screener_result 内部已经 print，这里补打印状态
        if args.send:
            print(result.get("formatted_text", ""))
            sent = result.get("sent", False)
            if sent:
                print("\n✅ 已推送到飞书群")
            else:
                err = result.get("send_error", "未知错误")
                print(f"\n❌ 推送失败：{err}", file=sys.stderr)

        if args.write_cache:
            if args.require_complete and not is_complete_daily_screener_result(result):
                warnings = result.get("warnings") or []
                detail = "；".join(str(item) for item in warnings) or result.get("error") or "结果不完整"
                print(f"每日选股完整缓存未写入：{detail}", file=sys.stderr)
                sys.exit(2)
            cache_path = write_cached_daily_screener(result, runtime_root=runtime_root)
            print(f"离线完整缓存已写入：{cache_path}")

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # formatted_text 不写入 json（冗余）
        out_data = {k: v for k, v in result.items() if k != "formatted_text"}
        out_path.write_text(json.dumps(out_data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结构化结果已写入：{out_path}")

    if result.get("error"):
        sys.exit(1)


if __name__ == "__main__":
    main()
