"""
市场数据预取脚本。

设计为非交易时段（每天 20:00 收盘后）运行，将历史 K 线和主力资金流向
缓存到 runtime/market_cache/，供交易时段直接读取，避免实时拉取拖慢速度。

用法
----
    python scripts/prefetch_market_data.py
    python scripts/prefetch_market_data.py --symbols 600519,000001
    python scripts/prefetch_market_data.py --sectors-only
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

# 确保从项目根能 import
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider
from wyckoff_quant.data.tonghuashun_screener_provider import TonghuashunScreenerProvider

RUNTIME_DIR = ROOT / "runtime"
CACHE_DIR = RUNTIME_DIR / "market_cache"
PUBLIC_DIR = RUNTIME_DIR / "selection_agents" / "public"

# 候选股票上限
MAX_SYMBOLS = 100

# 每次请求间隔（秒），避免限速
REQUEST_INTERVAL = 0.3

# 默认预取 K 线天数
KLINE_DAYS = 30
FUND_FLOW_DAYS = 10

# 用于筛选候选股票池的条件查询
DEFAULT_SCREENER_QUERIES = [
    "连续5日主力净流入",
    "近5日涨幅超过5%",
]


def _log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")


def _ensure_dirs() -> None:
    """确保缓存目录结构存在。"""
    for sub in ("kline", "fund_flow", "sectors"):
        (CACHE_DIR / sub).mkdir(parents=True, exist_ok=True)


def _collect_symbols_from_public() -> list[str]:
    """从最近一次公共选股结果中提取股票代码。"""
    symbols: list[str] = []
    for json_file in sorted(PUBLIC_DIR.glob("*.json"), reverse=True)[:3]:
        try:
            with json_file.open("r", encoding="utf-8") as f:
                data = json.load(f)
            for result in data.get("results", []):
                for candidate in result.get("candidates", []):
                    code = candidate.get("code") or ""
                    if code and code.isdigit():
                        symbols.append(code)
        except Exception:
            pass
    return symbols


def _collect_symbols_from_screener(
    screener: TonghuashunScreenerProvider,
) -> list[str]:
    """从同花顺条件选股获取候选股票。"""
    symbols: list[str] = []
    for query in DEFAULT_SCREENER_QUERIES:
        try:
            result = screener.search_by_query(query, limit=50)
            for c in result.get("candidates", []):
                code = c.get("code") or ""
                if code and code.isdigit():
                    symbols.append(code)
            _log(f"  THS 条件选股「{query}」: {len(result.get('candidates', []))} 只")
        except Exception as exc:
            _log(f"  THS 条件选股「{query}」失败，跳过: {exc}")
    return symbols


def _deduplicate(symbols: list[str], limit: int) -> list[str]:
    """去重并限制数量。"""
    seen: set[str] = set()
    result: list[str] = []
    for s in symbols:
        if s not in seen:
            seen.add(s)
            result.append(s)
        if len(result) >= limit:
            break
    return result


def _prefetch_symbol(
    provider: EastmoneyProvider,
    code: str,
    *,
    kline_days: int,
    flow_days: int,
) -> tuple[bool, str | None]:
    """预取单只股票的 K 线和资金流向，写入缓存。返回 (success, error_msg)。"""
    prefetch_time = datetime.now().isoformat(timespec="seconds")

    # K 线
    try:
        klines = provider.get_daily_kline(code, days=kline_days)
        kline_path = CACHE_DIR / "kline" / f"{code}.json"
        with kline_path.open("w", encoding="utf-8") as f:
            json.dump(
                {
                    "symbol": code,
                    "prefetch_time": prefetch_time,
                    "days": kline_days,
                    "bars": klines,
                },
                f,
                ensure_ascii=False,
            )
    except Exception as exc:
        return False, f"kline 失败: {exc}"

    # 资金流向
    try:
        flows = provider.get_stock_fund_flow(code, days=flow_days)
        flow_path = CACHE_DIR / "fund_flow" / f"{code}.json"
        with flow_path.open("w", encoding="utf-8") as f:
            json.dump(
                {
                    "symbol": code,
                    "prefetch_time": prefetch_time,
                    "days": flow_days,
                    "bars": flows,
                },
                f,
                ensure_ascii=False,
            )
    except Exception as exc:
        return False, f"fund_flow 失败: {exc}"

    return True, None


def _prefetch_sectors(provider: EastmoneyProvider) -> tuple[int, list[str]]:
    """预取全部板块快照，写入缓存。返回 (sectors_count, errors)。"""
    prefetch_time = datetime.now().isoformat(timespec="seconds")
    errors: list[str] = []
    total = 0

    for stype in ("industry", "concept"):
        try:
            snapshots = provider.get_sector_snapshot(stype)
            path = CACHE_DIR / "sectors" / f"{stype}.json"
            with path.open("w", encoding="utf-8") as f:
                json.dump(
                    {
                        "sector_type": stype,
                        "prefetch_time": prefetch_time,
                        "bars": snapshots,
                    },
                    f,
                    ensure_ascii=False,
                )
            _log(f"  板块[{stype}] 写入 {len(snapshots)} 条")
            total += len(snapshots)
        except Exception as exc:
            errors.append(f"sectors/{stype}: {exc}")
            _log(f"  板块[{stype}] 失败: {exc}")

    return total, errors


def _write_manifest(
    *,
    prefetch_time: str,
    symbols: list[str],
    symbols_count: int,
    sectors_count: int,
    errors: list[str],
) -> None:
    """写入 manifest.json 记录本次预取元信息。"""
    path = CACHE_DIR / "manifest.json"
    with path.open("w", encoding="utf-8") as f:
        json.dump(
            {
                "prefetch_time": prefetch_time,
                "symbols": symbols,
                "symbols_count": symbols_count,
                "sectors_count": sectors_count,
                "errors": errors,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )


def run_prefetch(
    *,
    symbols: list[str] | None = None,
    sectors_only: bool = False,
) -> None:
    """执行预取主流程。"""
    _ensure_dirs()
    provider = EastmoneyProvider()
    prefetch_time = datetime.now().isoformat(timespec="seconds")

    # ── 板块数据 ──────────────────────────────────────────────────────────────
    _log("开始预取板块快照...")
    sectors_count, sector_errors = _prefetch_sectors(provider)

    if sectors_only:
        _write_manifest(
            prefetch_time=prefetch_time,
            symbols=[],
            symbols_count=0,
            sectors_count=sectors_count,
            errors=sector_errors,
        )
        _log(f"仅板块模式完成。板块数: {sectors_count}，错误: {len(sector_errors)}")
        return

    # ── 股票池 ────────────────────────────────────────────────────────────────
    all_symbols: list[str]
    if symbols:
        all_symbols = [s.split(".")[0] for s in symbols]
        _log(f"使用命令行指定股票 {len(all_symbols)} 只")
    else:
        _log("从公共选股结果收集候选股票...")
        public_symbols = _collect_symbols_from_public()
        _log(f"  公共选股结果: {len(public_symbols)} 只")

        _log("从同花顺条件选股补充候选股票...")
        screener = TonghuashunScreenerProvider()
        screener_symbols = _collect_symbols_from_screener(screener)
        _log(f"  THS 筛选总计: {len(screener_symbols)} 只")

        all_symbols = _deduplicate(
            public_symbols + screener_symbols, MAX_SYMBOLS
        )
        _log(f"合并去重后: {len(all_symbols)} 只（上限 {MAX_SYMBOLS}）")

    # ── 逐只预取 ──────────────────────────────────────────────────────────────
    success_count = 0
    stock_errors: list[str] = []

    for idx, code in enumerate(all_symbols, start=1):
        _log(f"  [{idx}/{len(all_symbols)}] 预取 {code} ...")
        ok, err = _prefetch_symbol(
            provider,
            code,
            kline_days=KLINE_DAYS,
            flow_days=FUND_FLOW_DAYS,
        )
        if ok:
            success_count += 1
        else:
            stock_errors.append(f"{code}: {err}")
            _log(f"    {code} 失败: {err}")
        time.sleep(REQUEST_INTERVAL)

    # ── 写入 manifest ─────────────────────────────────────────────────────────
    all_errors = sector_errors + stock_errors
    _write_manifest(
        prefetch_time=prefetch_time,
        symbols=all_symbols,
        symbols_count=success_count,
        sectors_count=sectors_count,
        errors=all_errors,
    )

    _log(
        f"\n预取完成。"
        f"股票成功 {success_count}/{len(all_symbols)}，"
        f"板块 {sectors_count}，"
        f"错误 {len(all_errors)} 条。"
    )
    if all_errors:
        _log("错误列表:")
        for e in all_errors:
            _log(f"  - {e}")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="市场数据预取脚本，建议在收盘后（20:00）运行"
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default=None,
        help="逗号分隔的股票代码，如 600519,000001；不指定则自动构建股票池",
    )
    parser.add_argument(
        "--sectors-only",
        action="store_true",
        help="仅预取板块快照，跳过个股数据",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    symbol_list: list[str] | None = None
    if args.symbols:
        symbol_list = [s.strip() for s in args.symbols.split(",") if s.strip()]

    run_prefetch(
        symbols=symbol_list,
        sectors_only=args.sectors_only,
    )
