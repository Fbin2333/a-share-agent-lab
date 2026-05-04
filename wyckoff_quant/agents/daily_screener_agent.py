"""
每日选股 Agent（规则1-3，离线候选池生成）。

数据来源：
  - TDX 日线缓存：runtime/market_cache/tdx/kline/{symbol}.json（全市场历史K线）
  - 东方财富 API：当日涨跌家数 + 市值（批量）+ 资金流向（候选个股）

运行时机：每日收盘后（TDX 数据下载完成之后）
输出：候选池 A（放量上影线）、候选池 B（涨停回调）以及合并结果
"""
from __future__ import annotations

import concurrent.futures
import json
import logging
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# 常量（对应提示词参数速查表）
# ─────────────────────────────────────────────────────────────────────────────
MARKET_UP_THRESHOLD = 3000        # 大盘上涨家数阈值
TOP_N_SHADOW = 50                 # 放量上影排名取前N
AVG_VOL_DAYS = 60                 # 均量基准周期
DOUBLE_VOL_RATIO = 2.0            # 倍量标准
RANGE_PERIOD = 60                 # 横盘振幅判断周期
RANGE_PCT_MAX = 0.20              # 横盘振幅阈值
BREAKOUT_PCT_MAX = 0.10           # 突破幅度上限
MARKET_CAP_MAX_YI = 100.0         # 市值上限（亿元）
LIMIT_UP_DAYS = 15                # 涨停回溯天数
LIMIT_UP_PCT = 9.8                # 涨停判定涨幅（%）
FUND_FLOW_CV_MAX = 1.5            # 资金流变异系数上限
PULLBACK_RANGE_PCT = 0.02         # 回调低点极差
SHRINK_VOL_RATIO = 0.5            # 缩量标准（相对涨停日）
LOWER_SHADOW_MIN = 0.02           # 底部承接下影线阈值（2%）
UPPER_SHADOW_MAX_NODOWN = 0.005   # "无下影线"容忍上限（0.5%）
RECENT_ANOMALY_DAYS = 30          # 异动回溯天数（2-A 条件）

MIN_BARS_FOR_SCREENING = 60       # 参与选股所需最少K线条数
TDX_BOOTSTRAP_TIMEOUT_SECONDS = 30 * 60
TDX_LOOKBACK_BARS = 180
TDX_SCREENER_SNAPSHOT_NAME = "screener_snapshot.json"
METHOD_B_FUND_FLOW_TIMEOUT_SECONDS = 4.0
METHOD_B_FUND_FLOW_MAX_RETRIES = 1
METHOD_B_FUND_FLOW_RETRY_DELAY_SECONDS = 0.2
METHOD_B_FUND_FLOW_MAX_WORKERS = 12
METHOD_B_FUND_FLOW_CACHE_DIRNAME = "fund_flow"
THS_REFINED_BASE_QUERIES = (
    "今日涨停",
    "近20日涨幅大于10%",
    "价升量涨",
    "平台突破",
    "股价创60日新高",
    "均线多头排列",
)
THS_REFINED_EXTRA_QUERIES = (
    "个股热度排名小于100",
    "近5日跑赢大盘5%",
    "主力净流入大于5000",
    "成交额大于10亿",
)
THS_REFINED_SHAPE_IDS = (4,)
THS_REFINED_QUERY_LIMIT = 240
THS_REFINED_QUERY_MAX_WORKERS = 6
THS_LOCAL_CONTEXT_LIMIT = 80
REFINED_BUY_THRESHOLD = 84.0
REFINED_REVIEW_THRESHOLD = 68.0


# ─────────────────────────────────────────────────────────────────────────────
# 主类
# ─────────────────────────────────────────────────────────────────────────────

class DailyScreenerAgent:
    """每日选股 Agent，负责生成候选池 A 和候选池 B。"""

    def __init__(
        self,
        runtime_root: str | Path | None = None,
        force_screen: bool = False,
        auto_bootstrap_tdx: bool = True,
        skip_market_snapshot: bool = False,
        method_b_enabled: bool = True,
    ) -> None:
        """
        runtime_root: wyckoff-quant 的 runtime 目录，默认自动推断。
        force_screen: 若为 True，即使大盘不满足条件也继续选股（结果会注明警告）。
        """
        if runtime_root is None:
            runtime_root = Path(__file__).resolve().parents[2] / "runtime"
        self.repo_root = Path(__file__).resolve().parents[2]
        self.runtime_root = Path(runtime_root)
        self.tdx_kline_dir = self.runtime_root / "market_cache" / "tdx" / "kline"
        self.tdx_snapshot_path = self.runtime_root / "market_cache" / "tdx" / TDX_SCREENER_SNAPSHOT_NAME
        self.eastmoney_cache_root = self.runtime_root / "market_cache" / "eastmoney"
        self.fund_flow_cache_root = self.eastmoney_cache_root / METHOD_B_FUND_FLOW_CACHE_DIRNAME
        self.tdx_bootstrap_script = self.repo_root / "scripts" / "download_tdx_daily.py"
        self.force_screen = force_screen
        self.auto_bootstrap_tdx = auto_bootstrap_tdx
        self.skip_market_snapshot = skip_market_snapshot
        self.method_b_enabled = method_b_enabled

    # ─────────────────────────────────────────────────────────────────────────
    # 公开入口
    # ─────────────────────────────────────────────────────────────────────────

    def run(self) -> dict[str, Any]:
        """执行完整选股流程，返回结构化结果。

        返回字段：
          trade_date        - 选股日期（TDX 数据最新交易日）
          market_breadth    - {up, down, flat, total, pass}
          market_ok         - 大盘条件是否满足
          force_screen      - 是否强制选股（大盘不满足时为 True）
          warnings          - 非致命告警（如市场快照缺失）
          candidate_a       - 候选池 A（放量上影线）列表
          candidate_b       - 候选池 B（涨停回调确认）列表
          combined          - A ∪ B 去重合并列表
          error             - 错误信息（正常时为 None）
        """
        try:
            return self._run()
        except Exception as exc:
            log.exception("选股流程异常")
            return {
                "trade_date": None,
                "market_breadth": None,
                "market_ok": False,
                "force_screen": False,
                "warnings": [],
                "candidate_a": [],
                "candidate_b": [],
                "combined": [],
                "error": str(exc),
            }

    # ─────────────────────────────────────────────────────────────────────────
    # 内部流程
    # ─────────────────────────────────────────────────────────────────────────

    def _run(self) -> dict[str, Any]:
        from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider

        em = EastmoneyProvider()
        warnings: list[str] = []

        # ── 加载 TDX 全市场 K 线 ──────────────────────────────────────────────
        log.info("加载 TDX 日线缓存...")
        all_bars = self._ensure_tdx_klines()
        if not all_bars:
            raise RuntimeError(
                f"TDX 缓存为空，请先运行 scripts/download_tdx_daily.py\n"
                f"缓存目录：{self.tdx_kline_dir}"
            )

        # 确定选股日期（取所有股票最新交易日的众数）
        trade_date = self._infer_trade_date(all_bars)
        log.info(f"选股日期：{trade_date}，共 {len(all_bars)} 只股票")

        # ── 步骤1：大盘环境检查 ────────────────────────────────────────────────
        log.info("获取大盘涨跌家数...")
        market_list: list[dict[str, Any]] = []
        breadth: dict[str, int] | None = None
        market_ok = self.force_screen
        if self.skip_market_snapshot:
            warning = "交互快速模式已启用：跳过大盘统计，直接执行选股。"
            warnings.append(warning)
            log.info(warning)
        else:
            try:
                market_list = em.get_a_share_list()
                breadth = _compute_market_breadth(market_list)
                market_ok = breadth["up"] >= MARKET_UP_THRESHOLD
                log.info(
                    f"大盘：上涨 {breadth['up']} 家，下跌 {breadth['down']} 家，"
                    f"平盘 {breadth['flat']} 家 → {'满足' if market_ok else '不满足'}"
                )
            except Exception as exc:
                if not self.force_screen:
                    raise
                warning = (
                    "市场快照暂时获取失败，已忽略大盘门槛继续执行；"
                    "若缺少市值数据，本次会跳过选股方法二。"
                )
                warnings.append(warning)
                log.warning("%s %s", warning, exc)

        # 构建市值索引（code → market_cap_yi）
        market_cap_index: dict[str, float | None] = {
            item["code"]: item["market_cap_yi"] for item in market_list
        }

        if not market_ok and not self.force_screen:
            return {
                "trade_date": trade_date,
                "market_breadth": breadth,
                "market_ok": False,
                "force_screen": False,
                "warnings": warnings,
                "candidate_a": [],
                "candidate_b": [],
                "combined": [],
                "error": None,
            }

        # ── 步骤2：选股方法一（放量上影线）────────────────────────────────────
        log.info("运行选股方法一：放量上影线...")
        candidate_a = self._screen_method_a(all_bars, trade_date)
        log.info(f"候选池 A：{len(candidate_a)} 只")

        # ── 步骤3：选股方法二（涨停回调确认）─────────────────────────────────
        candidate_b: list[dict[str, Any]] = []
        method_b_stats = _empty_method_b_stats()
        if self.method_b_enabled and market_cap_index:
            log.info("运行选股方法二：涨停回调确认...")
            candidate_b, method_b_stats = self._screen_method_b(
                all_bars,
                trade_date,
                market_cap_index,
                em,
            )
            log.info(f"候选池 B：{len(candidate_b)} 只")
            if method_b_stats["fund_flow_failures"] > 0:
                log.warning(
                    "方法二资金流接口本轮失败 %s 次，已自动退化为纯本地规则继续完成预计算。",
                    method_b_stats["fund_flow_failures"],
                )
        elif not self.method_b_enabled:
            warning = "交互快速模式已启用：跳过选股方法二，优先返回方法一结果。"
            warnings.append(warning)
            log.info(warning)
        elif self.force_screen:
            warning = "缺少全市场市值快照，本次跳过选股方法二，仅返回方法一结果。"
            warnings.append(warning)
            log.warning(warning)
        else:
            raise RuntimeError("缺少全市场市值快照，无法执行选股方法二")

        # ── 步骤4：合并去重 ────────────────────────────────────────────────────
        seen: set[str] = set()
        combined: list[dict[str, Any]] = []
        for item in candidate_a + candidate_b:
            code = item["code"]
            if code not in seen:
                seen.add(code)
                combined.append(item)

        # 标注同时出现在两个池子里的股票
        codes_a = {c["code"] for c in candidate_a}
        codes_b = {c["code"] for c in candidate_b}
        for item in combined:
            if item["code"] in codes_a and item["code"] in codes_b:
                item["trigger_method"] = "一+二"
            elif item["code"] in codes_a:
                item["trigger_method"] = "一"
            else:
                item["trigger_method"] = "二"

        combined = self._refine_candidates(combined, all_bars)
        action_summary = _summarize_action_hints(combined)

        return {
            "trade_date": trade_date,
            "market_breadth": breadth,
            "market_ok": market_ok,
            "force_screen": self.force_screen and not market_ok,
            "warnings": warnings,
            "candidate_a": candidate_a,
            "candidate_b": candidate_b,
            "method_b_stats": method_b_stats,
            "action_summary": action_summary,
            "combined": combined,
            "error": None,
        }

    # ─────────────────────────────────────────────────────────────────────────
    # 方法一：放量上影线
    # ─────────────────────────────────────────────────────────────────────────

    def _screen_method_a(
        self, all_bars: dict[str, list[dict]], trade_date: str
    ) -> list[dict[str, Any]]:
        scored: list[tuple[float, str, dict]] = []

        for symbol, bars in all_bars.items():
            if len(bars) < MIN_BARS_FOR_SCREENING:
                continue
            # 确保最后一条是选股日
            if bars[-1]["date"] != trade_date:
                continue

            today = bars[-1]
            hist60 = bars[-AVG_VOL_DAYS - 1: -1]  # 今日之前60条
            if len(hist60) < AVG_VOL_DAYS:
                continue

            vol_today = today["volume"]
            avg_vol_60 = statistics.mean(b["volume"] for b in hist60)
            if avg_vol_60 <= 0:
                continue

            vol_ratio = vol_today / avg_vol_60

            # 上影线长度 = (最高 - max(开,收)) / 收 * 100%
            body_top = max(today["open"], today["close"])
            upper_shadow_pct = (today["high"] - body_top) / today["close"] if today["close"] > 0 else 0.0

            # 初筛：放量 + 有上影线
            if vol_ratio <= 1.0 or upper_shadow_pct <= 0:
                continue

            score = upper_shadow_pct * vol_ratio
            scored.append((score, symbol, {"bars": bars, "today": today,
                                            "vol_ratio": vol_ratio,
                                            "upper_shadow_pct": upper_shadow_pct,
                                            "avg_vol_60": avg_vol_60}))

        # 取前50名
        scored.sort(key=lambda x: x[0], reverse=True)
        top50 = scored[:TOP_N_SHADOW]

        # 形态过滤
        result: list[dict[str, Any]] = []
        for rank, (score, symbol, ctx) in enumerate(top50, 1):
            bars = ctx["bars"]
            today = ctx["today"]
            hist30 = bars[-RECENT_ANOMALY_DAYS - 1: -1]

            # 2-A：近30日有涨停 OR 倍量
            has_limit_up_30 = any(
                _change_pct(bars, i) >= LIMIT_UP_PCT
                for i in range(max(0, len(bars) - RECENT_ANOMALY_DAYS - 1), len(bars) - 1)
            )
            has_double_vol_30 = any(
                bars[i]["volume"] >= bars[i - 1]["volume"] * DOUBLE_VOL_RATIO
                for i in range(max(1, len(bars) - RECENT_ANOMALY_DAYS - 1), len(bars) - 1)
            )
            cond_2a = has_limit_up_30 or has_double_vol_30
            if not cond_2a:
                continue

            # 2-B：横盘 OR 上涨初期
            recent60 = bars[-RANGE_PERIOD - 1: -1]
            if len(recent60) < 20:
                continue
            hi60 = max(b["high"] for b in recent60)
            lo60 = min(b["low"] for b in recent60)
            range_pct = (hi60 - lo60) / lo60 if lo60 > 0 else 1.0
            sideways = range_pct <= RANGE_PCT_MAX

            close_today = today["close"]
            breakout_pct = (close_today - hi60) / hi60 if hi60 > 0 else 1.0
            early_uptrend = 0 <= breakout_pct <= BREAKOUT_PCT_MAX

            cond_2b = sideways or early_uptrend
            if not cond_2b:
                continue

            # 加分项
            stars: list[str] = []

            # 2-D：打到前高且放量
            all_highs_before = [b["high"] for b in bars[:-1]]
            max_high_before = max(all_highs_before) if all_highs_before else 0
            hit_high = today["high"] >= max_high_before * 0.98
            # 找上次触及该高点时的成交量
            prev_high_vol = _vol_at_prev_high(bars[:-1], max_high_before)
            if hit_high and (prev_high_vol is None or today["volume"] > prev_high_vol):
                stars.append("⭐ 打到前高放量")

            # 2-E：近30日有涨停后出现上影线（加分）
            if has_limit_up_30:
                limit_up_idx = _last_limit_up_idx(bars[:-1], RECENT_ANOMALY_DAYS)
                if limit_up_idx is not None:
                    for b in bars[limit_up_idx + 1: -1]:
                        body_top_b = max(b["open"], b["close"])
                        if b["close"] > 0 and (b["high"] - body_top_b) / b["close"] > 0:
                            stars.append("⭐ 涨停后回调上影")
                            break

            # 2-F：底部承接强（历史K线中有长下影）
            for b in hist30:
                body_bot = min(b["open"], b["close"])
                if b["close"] > 0:
                    lower_shadow = (body_bot - b["low"]) / b["close"]
                    if lower_shadow >= LOWER_SHADOW_MIN:
                        stars.append("⭐ 底部承接强")
                        break

            # 2-G：今日无下影线
            body_bot_today = min(today["open"], today["close"])
            lower_shadow_today = (body_bot_today - today["low"]) / today["close"] if today["close"] > 0 else 1.0
            if lower_shadow_today <= UPPER_SHADOW_MAX_NODOWN:
                stars.append("⭐ 无下影线")

            # 近期涨停日
            last_lu = _last_limit_up_date(bars[:-1], RECENT_ANOMALY_DAYS)

            result.append({
                "code": symbol,
                "trade_date": trade_date,
                "method": "一",
                "rank_a": rank,
                "close": close_today,
                "change_pct": _change_pct(bars, len(bars) - 1),
                "upper_shadow_pct": round(ctx["upper_shadow_pct"] * 100, 2),
                "vol_ratio_60d": round(ctx["vol_ratio"], 2),
                "score_a": round(score, 4),
                "sideways": sideways,
                "early_uptrend": early_uptrend,
                "last_limit_up_date": last_lu,
                "stars": stars,
                "star_count": len(stars),
            })

        return result

    # ─────────────────────────────────────────────────────────────────────────
    # 方法二：涨停回调确认
    # ─────────────────────────────────────────────────────────────────────────

    def _screen_method_b(
        self,
        all_bars: dict[str, list[dict]],
        trade_date: str,
        market_cap_index: dict[str, float | None],
        em: Any,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        result: list[dict[str, Any]] = []
        prepared: list[dict[str, Any]] = []

        for symbol, bars in all_bars.items():
            if len(bars) < LIMIT_UP_DAYS + 5:
                continue
            if bars[-1]["date"] != trade_date:
                continue

            # 3-A：市值 ≤ 100亿
            cap = market_cap_index.get(symbol)
            if cap is None or cap > MARKET_CAP_MAX_YI:
                continue

            # 3-B：15日内有涨停
            limit_up_idx = _last_limit_up_idx(bars[:-1], LIMIT_UP_DAYS)
            if limit_up_idx is None:
                continue
            limit_up_bar = bars[limit_up_idx]

            # 3-C：涨停日之后所有日最低价 ≥ 涨停日最低价
            lu_low = limit_up_bar["low"]
            post_lu = bars[limit_up_idx + 1:]  # 包含今日
            if any(b["low"] < lu_low for b in post_lu):
                continue
            prepared.append(
                {
                    "symbol": symbol,
                    "bars": bars,
                    "cap": cap,
                    "limit_up_bar": limit_up_bar,
                    "lu_low": lu_low,
                    "limit_up_idx": limit_up_idx,
                }
            )

        method_b_stats = _empty_method_b_stats()
        method_b_stats["eligible_count"] = len(prepared)
        if not prepared:
            return result, method_b_stats

        fund_flow_index, fund_flow_stats = self._load_or_fetch_method_b_fund_flows(
            [item["symbol"] for item in prepared],
            trade_date,
            em,
        )
        method_b_stats.update(fund_flow_stats)
        method_b_stats["eligible_count"] = len(prepared)
        log.info(
            "方法二资金流校验：候选 %s 只，缓存命中 %s，只联网补齐 %s，失败 %s",
            method_b_stats["eligible_count"],
            method_b_stats["fund_flow_cache_hits"],
            method_b_stats["fund_flow_network_fetches"],
            method_b_stats["fund_flow_failures"],
        )

        failed_symbols = {
            item["symbol"]
            for item in prepared
            if item["symbol"] not in fund_flow_index
        }

        for item in prepared:
            symbol = item["symbol"]
            bars = item["bars"]
            cap = item["cap"]
            limit_up_bar = item["limit_up_bar"]
            lu_low = item["lu_low"]
            limit_up_idx = item["limit_up_idx"]
            fund_flow_verified = symbol not in failed_symbols

            # 3-D：资金流入流出平稳（变异系数 ≤ 1.5）
            fund_flow = fund_flow_index.get(symbol) or []
            if len(fund_flow) >= 3:
                inflows = [
                    f["main_net_inflow"]
                    for f in fund_flow
                    if f["main_net_inflow"] is not None
                ]
                if inflows and not _cv_ok(inflows):
                    continue

            # 加分项
            fires: list[str] = []

            # 3-E：横盘突破涨停
            hist_before_lu = bars[max(0, limit_up_idx - 60): limit_up_idx]
            if hist_before_lu:
                prev_hi = max(b["high"] for b in hist_before_lu)
                if limit_up_bar["high"] > prev_hi:
                    fires.append("🔥 横盘突破涨停")

            # 3-F：涨停破前高（120日）
            hist120 = bars[max(0, limit_up_idx - 120): limit_up_idx]
            if hist120:
                prev_hi120 = max(b["high"] for b in hist120)
                if limit_up_bar["high"] > prev_hi120:
                    fires.append("🔥 涨停破前高")

            # 3-G：缩量回调确认底部
            post_pullback = bars[limit_up_idx + 1: -1]  # 涨停后到今日前
            if len(post_pullback) >= 2:
                lu_vol = limit_up_bar["volume"]
                avg_pullback_vol = statistics.mean(b["volume"] for b in post_pullback)
                vol_shrink = avg_pullback_vol <= lu_vol * SHRINK_VOL_RATIO
                lows_pb = sorted(b["low"] for b in post_pullback)[-3:]  # 最近3个回调低点
                if len(lows_pb) >= 2:
                    bottom_range = (max(lows_pb) - min(lows_pb)) / min(lows_pb) if min(lows_pb) > 0 else 1.0
                    bottom_confirmed = bottom_range <= PULLBACK_RANGE_PCT
                else:
                    bottom_confirmed = False
                if vol_shrink and bottom_confirmed:
                    fires.append("🔥 缩量回调确认底部")

            # 3-H：三线之上（MA5、MA60，跳过分时均线）
            if len(bars) >= 61:
                ma5 = statistics.mean(b["close"] for b in bars[-6:-1])
                ma60 = statistics.mean(b["close"] for b in bars[-61:-1])
                close_today = bars[-1]["close"]
                if close_today > ma5 and close_today > ma60:
                    fires.append("🔥 三线之上(MA5+MA60)")

            result.append({
                "code": symbol,
                "trade_date": trade_date,
                "method": "二",
                "close": bars[-1]["close"],
                "change_pct": _change_pct(bars, len(bars) - 1),
                "market_cap_yi": cap,
                "limit_up_date": limit_up_bar["date"],
                "limit_up_low": lu_low,
                "fund_flow_verified": fund_flow_verified,
                "fires": fires,
                "fire_count": len(fires),
            })

        # 按 fire_count 降序排列
        result.sort(key=lambda x: x["fire_count"], reverse=True)
        return result, method_b_stats

    def _load_or_fetch_method_b_fund_flows(
        self,
        symbols: list[str],
        trade_date: str,
        em: Any,
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
        fund_flow_index: dict[str, list[dict[str, Any]]] = {}
        stats = _empty_method_b_stats()
        if not symbols:
            return fund_flow_index, stats

        uncached_symbols: list[str] = []
        for symbol in symbols:
            cached_rows = self._load_cached_method_b_fund_flow(symbol, trade_date)
            if cached_rows is None:
                uncached_symbols.append(symbol)
                continue
            fund_flow_index[symbol] = cached_rows
            stats["fund_flow_cache_hits"] += 1

        if not uncached_symbols:
            return fund_flow_index, stats

        provider = self._build_method_b_fund_flow_provider(em)
        max_workers = min(METHOD_B_FUND_FLOW_MAX_WORKERS, len(uncached_symbols))
        log.info(
            "方法二资金流补齐：待拉取 %s 只，最大并发 %s，单次超时 %.1fs",
            len(uncached_symbols),
            max_workers,
            float(getattr(provider, "timeout", METHOD_B_FUND_FLOW_TIMEOUT_SECONDS)),
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_symbol = {
                executor.submit(provider.get_stock_fund_flow, symbol, LIMIT_UP_DAYS): symbol
                for symbol in uncached_symbols
            }
            failed_symbols: list[str] = []
            for future in concurrent.futures.as_completed(future_to_symbol):
                symbol = future_to_symbol[future]
                try:
                    rows = future.result()
                except Exception as exc:
                    stats["fund_flow_failures"] += 1
                    if len(failed_symbols) < 12:
                        failed_symbols.append(f"{symbol}({exc})")
                    continue

                fund_flow_index[symbol] = rows
                stats["fund_flow_network_fetches"] += 1
                self._write_cached_method_b_fund_flow(symbol, trade_date, rows)

        if stats["fund_flow_failures"] > 0:
            sample = "；".join(failed_symbols)
            log.warning(
                "方法二资金流补齐失败 %s 只，样本：%s",
                stats["fund_flow_failures"],
                sample or "无",
            )

        return fund_flow_index, stats

    def _build_method_b_fund_flow_provider(self, em: Any) -> Any:
        if hasattr(em, "with_overrides"):
            return em.with_overrides(
                timeout=METHOD_B_FUND_FLOW_TIMEOUT_SECONDS,
                max_retries=METHOD_B_FUND_FLOW_MAX_RETRIES,
                retry_delay=METHOD_B_FUND_FLOW_RETRY_DELAY_SECONDS,
            )
        return em

    def _load_cached_method_b_fund_flow(
        self,
        symbol: str,
        trade_date: str,
    ) -> list[dict[str, Any]] | None:
        cache_path = self._get_method_b_fund_flow_cache_path(symbol, trade_date)
        if not cache_path.exists():
            return None
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        rows = payload.get("rows")
        if not isinstance(rows, list):
            return None
        return rows

    def _write_cached_method_b_fund_flow(
        self,
        symbol: str,
        trade_date: str,
        rows: list[dict[str, Any]],
    ) -> None:
        cache_path = self._get_method_b_fund_flow_cache_path(symbol, trade_date)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps(
                {
                    "symbol": symbol,
                    "trade_date": trade_date,
                    "rows": rows,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )

    def _get_method_b_fund_flow_cache_path(self, symbol: str, trade_date: str) -> Path:
        return self.fund_flow_cache_root / trade_date / f"{symbol}.json"

    # ─────────────────────────────────────────────────────────────────────────
    # 数据加载
    # ─────────────────────────────────────────────────────────────────────────

    def _load_tdx_klines(self) -> dict[str, list[dict]]:
        """从 TDX 缓存读取所有股票的 K 线数据。"""
        snapshot = self._load_tdx_snapshot()
        if snapshot:
            return snapshot

        from wyckoff_quant.data.tdx_day_parser import symbol_from_filename

        if not self.tdx_kline_dir.exists():
            return {}
        result: dict[str, list[dict]] = {}
        for fp in self.tdx_kline_dir.glob("*.json"):
            try:
                payload = json.loads(fp.read_text(encoding="utf-8"))
                bars = payload.get("bars") or []
                if bars:
                    symbol = symbol_from_filename(fp.name) or fp.stem
                    result[symbol] = bars[-TDX_LOOKBACK_BARS:]
            except Exception:
                continue
        return result

    def _load_tdx_snapshot(self) -> dict[str, list[dict]]:
        if not self.tdx_snapshot_path.exists():
            return {}
        try:
            payload = json.loads(self.tdx_snapshot_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        symbols = payload.get("symbols") or {}
        if not isinstance(symbols, dict):
            return {}
        result: dict[str, list[dict]] = {}
        for symbol, bars in symbols.items():
            if isinstance(symbol, str) and isinstance(bars, list) and bars:
                result[symbol] = bars
        return result

    def _ensure_tdx_klines(self) -> dict[str, list[dict]]:
        """确保 TDX 缓存可用，必要时自动初始化一次。"""
        all_bars = self._load_tdx_klines()
        if all_bars or not self.auto_bootstrap_tdx:
            return all_bars

        log.info("TDX 日线缓存为空，尝试自动初始化...")
        self._bootstrap_tdx_cache()
        return self._load_tdx_klines()

    def _bootstrap_tdx_cache(self) -> None:
        """调用下载脚本自动初始化 TDX 缓存。"""
        if not self.tdx_bootstrap_script.exists():
            raise RuntimeError(
                "TDX 缓存为空，且未找到自动初始化脚本："
                f"{self.tdx_bootstrap_script}"
            )

        cmd = [sys.executable, str(self.tdx_bootstrap_script)]
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.repo_root,
                capture_output=True,
                text=True,
                timeout=TDX_BOOTSTRAP_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                "TDX 缓存自动初始化超时，请稍后重试或手动运行 "
                "scripts/download_tdx_daily.py"
            ) from exc

        if proc.returncode != 0:
            detail = _extract_process_error(proc.stdout, proc.stderr)
            raise RuntimeError(f"TDX 缓存自动初始化失败：{detail}")

        if not any(self.tdx_kline_dir.glob("*.json")):
            raise RuntimeError(
                "TDX 缓存自动初始化已完成，但缓存目录仍为空："
                f"{self.tdx_kline_dir}"
            )

    def _infer_trade_date(self, all_bars: dict[str, list[dict]]) -> str:
        """推断选股日期：取所有股票最新交易日的众数。"""
        from collections import Counter
        dates = [bars[-1]["date"] for bars in all_bars.values() if bars]
        if not dates:
            raise RuntimeError("无法推断交易日期：K 线数据为空")
        return Counter(dates).most_common(1)[0][0]

    def _refine_candidates(
        self,
        candidates: list[dict[str, Any]],
        all_bars: dict[str, list[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        if not candidates:
            return []

        ths_hits = self._collect_ths_hit_map(candidates)
        provisional: list[dict[str, Any]] = []
        for item in candidates:
            candidate = dict(item)
            code = str(candidate.get("code") or "")
            candidate.update(
                self._score_candidate_refinement(
                    candidate,
                    ths_hits.get(code, _empty_ths_evidence()),
                    None,
                )
            )
            provisional.append(candidate)

        provisional.sort(
            key=lambda item: (
                _action_sort_priority(str(item.get("action_hint") or "")),
                -_safe_float(item.get("refined_score")),
                -int(item.get("ths_total_hit_count") or 0),
                -(int(item.get("star_count") or 0) + int(item.get("fire_count") or 0)),
                str(item.get("code") or ""),
            )
        )

        local_contexts = self._collect_ths_local_context(
            [str(item.get("code") or "") for item in provisional[:THS_LOCAL_CONTEXT_LIMIT]]
        )

        refined: list[dict[str, Any]] = []
        for item in provisional:
            candidate = dict(item)
            code = str(candidate.get("code") or "")
            candidate.update(
                self._score_candidate_refinement(
                    candidate,
                    ths_hits.get(code, _empty_ths_evidence()),
                    local_contexts.get(code),
                )
            )
            refined.append(candidate)

        refined.sort(
            key=lambda item: (
                _action_sort_priority(str(item.get("action_hint") or "")),
                -_safe_float(item.get("refined_score")),
                -int(item.get("ths_total_hit_count") or 0),
                -(int(item.get("star_count") or 0) + int(item.get("fire_count") or 0)),
                str(item.get("code") or ""),
            )
        )
        return refined

    def _collect_ths_hit_map(
        self,
        candidates: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        from wyckoff_quant.data import TonghuashunScreenerProvider

        tracked_codes = {
            str(item.get("code") or "").strip()
            for item in candidates
            if str(item.get("code") or "").strip()
        }
        hit_map = {
            code: _empty_ths_evidence()
            for code in tracked_codes
        }
        if not tracked_codes:
            return hit_map

        provider = TonghuashunScreenerProvider(
            timeout=6.0,
            max_retries=1,
            retry_delay=0.0,
        )
        jobs: list[tuple[str, str | int]] = [
            *[("base", query) for query in THS_REFINED_BASE_QUERIES],
            *[("extra", query) for query in THS_REFINED_EXTRA_QUERIES],
            *[("shape", strategy_id) for strategy_id in THS_REFINED_SHAPE_IDS],
        ]

        def _fetch_job(kind: str, payload: str | int) -> dict[str, Any]:
            if kind == "shape":
                return provider.search_by_shape(int(payload), limit=THS_REFINED_QUERY_LIMIT)
            return provider.search_by_query(str(payload), limit=THS_REFINED_QUERY_LIMIT)

        max_workers = min(THS_REFINED_QUERY_MAX_WORKERS, len(jobs))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_job = {
                executor.submit(_fetch_job, kind, payload): (kind, payload)
                for kind, payload in jobs
            }
            for future in concurrent.futures.as_completed(future_to_job):
                kind, payload = future_to_job[future]
                try:
                    result = future.result()
                except Exception as exc:
                    log.info("THS 精排信号拉取失败：%s %s | %s", kind, payload, exc)
                    continue

                label = str(payload)
                if kind == "shape":
                    strategy = result.get("strategy") or {}
                    label = f"shape:{strategy.get('name') or payload}"

                for item in result.get("candidates", []) or []:
                    code = str(item.get("code") or "").strip()
                    if code not in hit_map:
                        continue
                    _merge_ths_hit(
                        hit_map[code],
                        kind=kind,
                        label=label,
                        rank=int(item.get("rank") or 0),
                    )
        return hit_map

    def _collect_ths_local_context(
        self,
        codes: list[str],
    ) -> dict[str, dict[str, Any]]:
        from wyckoff_quant.data import TonghuashunLocalProvider
        from wyckoff_quant.interfaces.ai_stock_context import get_ai_stock_context

        unique_codes = [code for code in dict.fromkeys(code.strip() for code in codes) if code]
        if not unique_codes:
            return {}

        provider = TonghuashunLocalProvider()
        try:
            provider.ensure_available()
        except Exception as exc:
            log.info("THS 本地缓存暂不可用，跳过本地标签精排：%s", exc)
            return {}

        context_map: dict[str, dict[str, Any]] = {}
        for code in unique_codes:
            try:
                context = get_ai_stock_context(
                    code,
                    provider=provider,
                    refresh_ui=False,
                    include_intraday_quote=False,
                    include_realtime_quote=False,
                    include_probe_result=False,
                )
            except Exception as exc:
                log.info("THS 本地上下文读取失败：%s | %s", code, exc)
                continue

            score, summary = _score_local_ths_context(context)
            context_map[code] = {
                "score": score,
                "summary": summary,
            }
        return context_map

    def _score_candidate_refinement(
        self,
        candidate: dict[str, Any],
        ths_evidence: dict[str, Any],
        local_context: dict[str, Any] | None,
    ) -> dict[str, Any]:
        score = 18.0
        positive_count = 0
        negative_count = 0
        positives: list[str] = []
        risks: list[str] = []

        def _apply(label: str, delta: float, *, risk: bool = False) -> None:
            nonlocal score, positive_count, negative_count
            score += delta
            if delta > 0:
                positive_count += 1
                if len(positives) < 5:
                    positives.append(label)
            elif delta < 0:
                negative_count += 1
                if risk:
                    if len(risks) < 4:
                        risks.append(label)

        trigger_method = str(candidate.get("trigger_method") or candidate.get("method") or "")
        if trigger_method == "一+二":
            _apply("双规则共振", 16)
        elif trigger_method == "二":
            _apply("涨停回调确认", 10)
        elif trigger_method == "一":
            _apply("放量上影筛出", 8)

        star_count = int(candidate.get("star_count") or 0)
        fire_count = int(candidate.get("fire_count") or 0)
        if star_count > 0:
            _apply(f"形态加分 {star_count} 项", min(12.0, star_count * 3.0))
        if fire_count > 0:
            _apply(f"确认信号 {fire_count} 项", min(14.0, fire_count * 4.0))

        change_pct = _safe_float(candidate.get("change_pct"), default=None)
        if change_pct is not None:
            if change_pct >= 8.5:
                _apply("当日涨幅偏大", -4.0, risk=True)
            elif 2.0 <= change_pct <= 7.0:
                _apply("收盘强度适中", 3.0)
            elif change_pct < 0:
                _apply("收盘偏弱", -4.0, risk=True)
        base_hits = list(ths_evidence.get("base_hits") or [])
        extra_hits = list(ths_evidence.get("extra_hits") or [])
        shape_hits = list(ths_evidence.get("shape_hits") or [])
        base_rank_bonus = float(ths_evidence.get("base_rank_bonus") or 0.0)
        extra_rank_bonus = float(ths_evidence.get("extra_rank_bonus") or 0.0)
        shape_rank_bonus = float(ths_evidence.get("shape_rank_bonus") or 0.0)
        total_hit_count = len(base_hits) + len(extra_hits) + len(shape_hits)

        if base_hits:
            _apply(f"THS主筛 {len(base_hits)} 项", len(base_hits) * 8.0 + base_rank_bonus)
        if extra_hits:
            _apply(f"THS强化 {len(extra_hits)} 项", len(extra_hits) * 5.0 + extra_rank_bonus)
        if shape_hits:
            _apply(f"形态命中 {len(shape_hits)} 项", len(shape_hits) * 7.0 + shape_rank_bonus)
        if total_hit_count == 0:
            _apply("THS强化命中少", -5.0, risk=True)

        local_context_summary = None
        local_score = 0.0
        if local_context:
            local_context_summary = dict(local_context.get("summary") or {})
            local_score = float(local_context.get("score") or 0.0)
            if local_score > 0:
                _apply("本地标签偏多", min(local_score, 12.0))
            elif local_score < 0:
                _apply("本地标签偏空", max(local_score, -10.0), risk=True)

            bullish_tags = list(local_context_summary.get("bullish_tags") or [])
            risk_tags = list(local_context_summary.get("risk_tags") or [])
            if bullish_tags:
                _apply(f"本地偏多标签 {bullish_tags[0]}", 4.0)
            if risk_tags:
                _apply(f"本地风险标签 {risk_tags[0]}", -6.0, risk=True)
            if local_context_summary.get("latest_notice_titles"):
                _apply("本地公告有跟踪", 2.0)
            elif local_context_summary.get("latest_news_titles"):
                _apply("本地新闻有跟踪", 1.0)

        distribution_risk = "watch" if any("风险标签" in item for item in risks) else "safe"
        refined_score = round(_clamp(score, 0.0, 99.0), 2)
        if (
            refined_score >= REFINED_BUY_THRESHOLD
            and negative_count <= 1
            and total_hit_count >= 2
        ):
            action_hint = "buy_at_open"
        elif refined_score >= REFINED_REVIEW_THRESHOLD and total_hit_count >= 1:
            action_hint = "review_at_1000"
        else:
            action_hint = "observe"

        primary_reasons = positives[:3]
        if not primary_reasons and risks:
            primary_reasons = risks[:2]
        selection_reason = "；".join(primary_reasons) if primary_reasons else "规则候选，等待更多确认"

        return {
            "refined_score": refined_score,
            "action_hint": action_hint,
            "action_label": _action_label(action_hint),
            "selection_reason": selection_reason,
            "refined_reasons": positives,
            "risk_flags": risks,
            "distribution_risk": distribution_risk,
            "ths_base_hits": base_hits,
            "ths_extra_hits": extra_hits,
            "ths_shape_hits": shape_hits,
            "ths_total_hit_count": total_hit_count,
            "local_context_score": round(local_score, 2),
            "local_context_summary": local_context_summary,
            "evidence_snapshot": {
                "refinement_source": "ths_internal",
                "ths_evidence": ths_evidence,
                "local_context_summary": local_context_summary,
            },
        }


# ─────────────────────────────────────────────────────────────────────────────
# 辅助函数
# ─────────────────────────────────────────────────────────────────────────────

def _change_pct(bars: list[dict], idx: int) -> float | None:
    """计算指定 idx 的涨跌幅（%），需要前一条 bar 存在。"""
    if idx <= 0 or idx >= len(bars):
        return None
    prev_close = bars[idx - 1]["close"]
    if not prev_close:
        return None
    return round((bars[idx]["close"] - prev_close) / prev_close * 100, 2)


def _empty_method_b_stats() -> dict[str, int]:
    return {
        "eligible_count": 0,
        "fund_flow_cache_hits": 0,
        "fund_flow_network_fetches": 0,
        "fund_flow_failures": 0,
    }


def _last_limit_up_idx(bars: list[dict], lookback: int) -> int | None:
    """在 bars 最后 lookback 条中找最近的涨停日索引（绝对索引）。"""
    start = max(1, len(bars) - lookback)
    for i in range(len(bars) - 1, start - 1, -1):
        chg = _change_pct(bars, i)
        if chg is not None and chg >= LIMIT_UP_PCT:
            return i
    return None


def _last_limit_up_date(bars: list[dict], lookback: int) -> str | None:
    idx = _last_limit_up_idx(bars, lookback)
    return bars[idx]["date"] if idx is not None else None


def _vol_at_prev_high(bars: list[dict], target_high: float) -> float | None:
    """找最近一次股价触及 target_high（0.98 倍以上）时的成交量。"""
    for b in reversed(bars):
        if b["high"] >= target_high * 0.98:
            return b["volume"]
    return None


def _cv_ok(values: list[float]) -> bool:
    """变异系数（标准差/|均值|）≤ FUND_FLOW_CV_MAX 时返回 True。"""
    if len(values) < 2:
        return True
    mean_abs = abs(statistics.mean(values))
    if mean_abs == 0:
        return True
    cv = statistics.stdev(values) / mean_abs
    return cv <= FUND_FLOW_CV_MAX


def _compute_market_breadth(market_list: list[dict]) -> dict[str, int]:
    up = down = flat = 0
    for item in market_list:
        chg = item.get("change_pct")
        if chg is None:
            continue
        if chg > 0:
            up += 1
        elif chg < 0:
            down += 1
        else:
            flat += 1
    return {"up": up, "down": down, "flat": flat, "total": up + down + flat}


def _safe_float(value: Any, default: float | None = 0.0) -> float | None:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _action_label(action_hint: str) -> str:
    mapping = {
        "buy_at_open": "开盘优先",
        "review_at_1000": "10点复看",
        "observe": "仅观察",
    }
    return mapping.get(action_hint, "未分层")


def _action_sort_priority(action_hint: str) -> int:
    mapping = {
        "buy_at_open": 0,
        "review_at_1000": 1,
        "observe": 2,
    }
    return mapping.get(action_hint, 3)


def _summarize_action_hints(candidates: list[dict[str, Any]]) -> dict[str, int]:
    summary = {
        "buy_at_open": 0,
        "review_at_1000": 0,
        "observe": 0,
        "unclassified": 0,
        "total": len(candidates),
    }
    for item in candidates:
        action_hint = str(item.get("action_hint") or "")
        if action_hint in summary:
            summary[action_hint] += 1
        else:
            summary["unclassified"] += 1
    return summary


def _empty_ths_evidence() -> dict[str, Any]:
    return {
        "base_hits": [],
        "extra_hits": [],
        "shape_hits": [],
        "base_rank_bonus": 0.0,
        "extra_rank_bonus": 0.0,
        "shape_rank_bonus": 0.0,
    }


def _merge_ths_hit(
    bucket: dict[str, Any],
    *,
    kind: str,
    label: str,
    rank: int,
) -> None:
    hit_key = {
        "base": "base_hits",
        "extra": "extra_hits",
        "shape": "shape_hits",
    }[kind]
    bonus_key = {
        "base": "base_rank_bonus",
        "extra": "extra_rank_bonus",
        "shape": "shape_rank_bonus",
    }[kind]
    hits = list(bucket.get(hit_key) or [])
    if label not in hits:
        hits.append(label)
        bucket[hit_key] = hits
        bucket[bonus_key] = float(bucket.get(bonus_key) or 0.0) + _ths_rank_bonus(rank)


def _ths_rank_bonus(rank: int) -> float:
    if rank <= 0:
        return 0.0
    if rank <= 10:
        return 4.0
    if rank <= 30:
        return 3.0
    if rank <= 60:
        return 2.0
    if rank <= 120:
        return 1.0
    return 0.0


def _score_local_ths_context(context: dict[str, Any] | None) -> tuple[float, dict[str, Any]]:
    if not context:
        return 0.0, {
            "score": 0.0,
            "bullish_tags": [],
            "watch_tags": [],
            "risk_tags": [],
            "latest_news_titles": [],
            "latest_notice_titles": [],
        }

    signals = dict(context.get("signals") or {})
    bullish = list(signals.get("bullish_tags") or [])
    watch = list(signals.get("watch_tags") or [])
    risk = list(signals.get("risk_tags") or [])
    news = list(context.get("latest_news") or [])
    notices = list(context.get("latest_notices") or [])

    score = (
        len(bullish) * 3.0
        + len(watch) * 1.0
        - len(risk) * 4.0
        + min(len(news), 3) * 1.0
        + min(len(notices), 2) * 1.0
    )
    summary = {
        "score": round(score, 2),
        "bullish_tags": [item.get("name") for item in bullish if item.get("name")],
        "watch_tags": [item.get("name") for item in watch if item.get("name")],
        "risk_tags": [item.get("name") for item in risk if item.get("name")],
        "latest_news_titles": [item.get("title") for item in news[:2] if item.get("title")],
        "latest_notice_titles": [
            item.get("title")
            for item in notices[:2]
            if item.get("title")
        ],
    }
    return score, summary


def _extract_process_error(stdout: str | None, stderr: str | None) -> str:
    for source in (stderr, stdout):
        if not source:
            continue
        lines = [line.strip() for line in source.splitlines() if line.strip()]
        if lines:
            return lines[-1]
    return "未知错误"


__all__ = ["DailyScreenerAgent"]
