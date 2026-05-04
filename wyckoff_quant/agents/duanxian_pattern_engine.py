from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


DEFAULT_MOMENTUM_QUERIES = (
    "平台突破",
    "价升量涨",
    "股价创60日新高",
    "均线多头排列",
    "今日涨停",
)
DEFAULT_PULLBACK_QUERIES = (
    "近20日涨幅大于10%",
    "近5日跑赢大盘5%",
)
DEFAULT_SUPPORT_QUERIES = (
    "主力净流入大于5000",
    "成交额大于10亿",
)
DEFAULT_SHAPE_IDS = (4,)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _avg(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _dedup_strings(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return ordered


def _strip_suffix(value: str) -> str:
    text = str(value or "").strip().upper()
    if not text:
        return ""
    if "." in text:
        return text.split(".", 1)[0]
    if len(text) > 2 and text[:2] in {"SH", "SZ", "BJ"}:
        return text[2:]
    return text


def _symbol_with_market(value: Any) -> str:
    text = str(value or "").strip().upper()
    if not text:
        return ""
    if "." in text:
        return text
    code = _strip_suffix(text)
    if len(code) != 6 or not code.isdigit():
        return code
    if code.startswith(("6", "9")):
        return f"{code}.SH"
    if code.startswith(("4", "8")):
        return f"{code}.BJ"
    return f"{code}.SZ"


def _is_a_share_equity_code(value: Any) -> bool:
    code = _strip_suffix(str(value or ""))
    if len(code) != 6 or not code.isdigit():
        return False
    return code.startswith(
        (
            "000",
            "001",
            "002",
            "003",
            "300",
            "301",
            "600",
            "601",
            "603",
            "605",
            "688",
            "689",
            "430",
            "830",
            "831",
            "832",
            "833",
            "834",
            "835",
            "836",
            "837",
            "838",
            "839",
            "920",
        )
    )


def _pct(current: float, reference: float) -> float:
    if reference == 0:
        return 0.0
    return (current / reference - 1.0) * 100.0


def _bar_close_strength(bar: Mapping[str, Any]) -> float:
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    close = _safe_float(bar.get("close"))
    return (close - low) / max(high - low, 1e-6)


def _bar_lower_shadow_ratio(bar: Mapping[str, Any]) -> float:
    high = _safe_float(bar.get("high"))
    low = _safe_float(bar.get("low"))
    open_ = _safe_float(bar.get("open"))
    close = _safe_float(bar.get("close"))
    return (min(open_, close) - low) / max(high - low, 1e-6)


def _bar_upper_shadow_ratio(bar: Mapping[str, Any]) -> float:
    high = _safe_float(bar.get("high"))
    open_ = _safe_float(bar.get("open"))
    close = _safe_float(bar.get("close"))
    low = _safe_float(bar.get("low"))
    return (high - max(open_, close)) / max(high - low, 1e-6)


def _ma(bars: Sequence[Mapping[str, Any]], period: int, *, offset: int = 0) -> float:
    if len(bars) < period + offset:
        return 0.0
    if offset == 0:
        window = bars[-period:]
    else:
        window = bars[-period - offset : -offset]
    return _avg([_safe_float(item.get("close")) for item in window])


@dataclass
class PatternSeed:
    symbol: str
    code: str
    name: str
    source: str = "ths"
    momentum_hits: list[str] = field(default_factory=list)
    pullback_hits: list[str] = field(default_factory=list)
    support_hits: list[str] = field(default_factory=list)
    shape_hits: list[str] = field(default_factory=list)

    def all_hits(self) -> list[str]:
        return _dedup_strings(
            [
                *self.momentum_hits,
                *self.pullback_hits,
                *self.support_hits,
                *self.shape_hits,
            ]
        )


class DuanxianPatternEngine:
    """用现有 THS 条件池 + 本地 TDX 日线，近似《短线追涨与低吸技术》的模式骨架。"""

    def __init__(
        self,
        *,
        runtime_root: str | Path,
        screener_provider: Any,
        bar_loader: Callable[[str], Any] | None = None,
        momentum_queries: Sequence[str] = DEFAULT_MOMENTUM_QUERIES,
        pullback_queries: Sequence[str] = DEFAULT_PULLBACK_QUERIES,
        support_queries: Sequence[str] = DEFAULT_SUPPORT_QUERIES,
        shape_ids: Sequence[int] = DEFAULT_SHAPE_IDS,
        limit_per_query: int = 80,
        lookback_bars: int = 140,
    ) -> None:
        self.runtime_root = Path(runtime_root)
        self.screener_provider = screener_provider
        self.bar_loader = bar_loader
        self.momentum_queries = tuple(_dedup_strings(momentum_queries))
        self.pullback_queries = tuple(_dedup_strings(pullback_queries))
        self.support_queries = tuple(_dedup_strings(support_queries))
        self.shape_ids = tuple(dict.fromkeys(int(item) for item in shape_ids))
        self.limit_per_query = int(limit_per_query)
        self.lookback_bars = int(lookback_bars)
        self._snapshot_cache: dict[str, list[dict[str, Any]]] | None = None

    def scan(
        self,
        *,
        max_candidates: int = 18,
    ) -> list[dict[str, Any]]:
        ranked: list[dict[str, Any]] = []
        for seed in self._collect_seeds():
            bars = self._load_bars(seed.code)
            if len(bars) < 60:
                continue
            matched = self._best_pattern(seed, bars)
            if matched is None:
                continue
            ranked.append(
                {
                    "symbol": seed.symbol,
                    "code": seed.code,
                    "name": seed.name or seed.symbol,
                    "seed_source": seed.source,
                    "seed_hits": seed.all_hits(),
                    **matched,
                }
            )
        ranked.sort(
            key=lambda item: (
                -_safe_float(item.get("base_score")),
                -_safe_float(item.get("confidence")),
                item.get("symbol") or "",
            )
        )
        return ranked[:max_candidates]

    def _collect_seeds(self) -> list[PatternSeed]:
        seeds: dict[str, PatternSeed] = {}

        def _ordered_seeds() -> list[PatternSeed]:
            ordered = list(seeds.values())
            ordered.sort(
                key=lambda item: (
                    -(len(item.momentum_hits) * 4 + len(item.pullback_hits) * 3 + len(item.support_hits) * 2 + len(item.shape_hits) * 2),
                    item.symbol,
                )
            )
            return ordered

        def _ensure(item: Mapping[str, Any]) -> PatternSeed | None:
            symbol = _symbol_with_market(item.get("symbol") or item.get("code") or "")
            code = _strip_suffix(str(item.get("code") or symbol))
            if not symbol or not code:
                return None
            return seeds.setdefault(
                symbol,
                PatternSeed(
                    symbol=symbol,
                    code=code,
                    name=str(item.get("name") or symbol),
                ),
            )

        for query in self.momentum_queries:
            try:
                result = self.screener_provider.search_by_query(
                    query, limit=self.limit_per_query
                )
            except Exception:
                return _ordered_seeds() or self._load_daily_screener_fallback()
            for item in result.get("candidates", []) or []:
                seed = _ensure(item)
                if seed is not None:
                    seed.momentum_hits.append(query)

        for query in self.pullback_queries:
            try:
                result = self.screener_provider.search_by_query(
                    query, limit=self.limit_per_query
                )
            except Exception:
                return _ordered_seeds() or self._load_daily_screener_fallback()
            for item in result.get("candidates", []) or []:
                seed = _ensure(item)
                if seed is not None:
                    seed.pullback_hits.append(query)

        for query in self.support_queries:
            try:
                result = self.screener_provider.search_by_query(
                    query, limit=self.limit_per_query
                )
            except Exception:
                return _ordered_seeds() or self._load_daily_screener_fallback()
            for item in result.get("candidates", []) or []:
                seed = _ensure(item)
                if seed is not None:
                    seed.support_hits.append(query)

        for strategy_id in self.shape_ids:
            try:
                result = self.screener_provider.search_by_shape(
                    strategy_id, limit=self.limit_per_query
                )
            except Exception:
                return _ordered_seeds() or self._load_daily_screener_fallback()
            strategy = result.get("strategy") or {"strategy_id": strategy_id}
            label = str(strategy.get("name") or strategy_id)
            for item in result.get("candidates", []) or []:
                seed = _ensure(item)
                if seed is not None:
                    seed.shape_hits.append(label)

        ordered = _ordered_seeds()
        if ordered:
            return ordered
        return self._load_daily_screener_fallback()

    def _load_daily_screener_fallback(self) -> list[PatternSeed]:
        path = self.runtime_root / "reports" / "daily_screener" / "latest.json"
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(payload, dict):
            return []

        combined = payload.get("combined")
        if not isinstance(combined, list):
            combined = [
                *(payload.get("candidate_a") or []),
                *(payload.get("candidate_b") or []),
            ]

        seeds: dict[str, PatternSeed] = {}
        for item in combined:
            if not isinstance(item, Mapping):
                continue
            code = _strip_suffix(str(item.get("code") or item.get("symbol") or ""))
            if not _is_a_share_equity_code(code):
                continue
            symbol = _symbol_with_market(item.get("symbol") or code)
            if not symbol:
                continue
            seed = seeds.setdefault(
                symbol,
                PatternSeed(
                    symbol=symbol,
                    code=code,
                    name=str(item.get("name") or symbol),
                    source="daily_screener_cache",
                ),
            )
            trigger_method = str(item.get("trigger_method") or item.get("method") or "")
            if "一" in trigger_method:
                seed.momentum_hits.append("daily_screener_method_a")
            if "二" in trigger_method:
                seed.pullback_hits.append("daily_screener_method_b")
            if item.get("last_limit_up_date") or item.get("limit_up_date"):
                seed.shape_hits.append("limit_up_memory")
            if item.get("fund_flow_verified"):
                seed.support_hits.append("fund_flow_verified")

            for raw_label in item.get("stars", []) or []:
                label = str(raw_label).replace("⭐", "").strip()
                if not label:
                    continue
                if "放量" in label or "前高" in label or "涨停" in label:
                    seed.momentum_hits.append(label)
                else:
                    seed.support_hits.append(label)
            for raw_label in item.get("fires", []) or []:
                label = str(raw_label).replace("🔥", "").strip()
                if not label:
                    continue
                if "回调" in label or "底部" in label:
                    seed.pullback_hits.append(label)
                else:
                    seed.momentum_hits.append(label)

        ordered = list(seeds.values())
        ordered.sort(
            key=lambda item: (
                -(len(item.momentum_hits) * 4 + len(item.pullback_hits) * 3 + len(item.support_hits) * 2 + len(item.shape_hits) * 2),
                item.symbol,
            )
        )
        return ordered

    def _snapshot_index(self) -> dict[str, list[dict[str, Any]]]:
        if self._snapshot_cache is not None:
            return self._snapshot_cache
        snapshot_path = (
            self.runtime_root / "market_cache" / "tdx" / "screener_snapshot.json"
        )
        if not snapshot_path.exists():
            self._snapshot_cache = {}
            return self._snapshot_cache
        try:
            payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except Exception:
            self._snapshot_cache = {}
            return self._snapshot_cache
        symbols = payload.get("symbols") or {}
        if not isinstance(symbols, dict):
            self._snapshot_cache = {}
            return self._snapshot_cache
        self._snapshot_cache = {
            str(symbol): list(bars)[-self.lookback_bars :]
            for symbol, bars in symbols.items()
            if isinstance(symbol, str) and isinstance(bars, list) and bars
        }
        return self._snapshot_cache

    def _load_bars(self, code: str) -> list[dict[str, Any]]:
        if self.bar_loader is not None:
            payload = self.bar_loader(code)
            if isinstance(payload, Mapping):
                bars = payload.get("bars") or []
            elif isinstance(payload, list):
                bars = payload
            else:
                bars = []
            return [dict(item) for item in bars if isinstance(item, Mapping)][
                -self.lookback_bars :
            ]

        snapshot = self._snapshot_index().get(code)
        if snapshot:
            return [dict(item) for item in snapshot if isinstance(item, Mapping)]

        path = self.runtime_root / "market_cache" / "tdx" / "kline" / f"{code}.json"
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return []
        bars = payload.get("bars") if isinstance(payload, Mapping) else []
        if not isinstance(bars, list):
            return []
        return [dict(item) for item in bars if isinstance(item, Mapping)][
            -self.lookback_bars :
        ]

    def _best_pattern(
        self,
        seed: PatternSeed,
        bars: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        features = self._build_features(bars)
        candidates = [
            self._score_constant_volume_breakout(seed, features),
            self._score_limitup_breakout(seed, features),
            self._score_lower_shadow_attack(seed, features),
            self._score_ma_pullback(seed, features),
            self._score_gap_attraction(seed, features),
        ]
        valid = [item for item in candidates if item is not None]
        if not valid:
            return None
        valid.sort(
            key=lambda item: (
                -_safe_float(item.get("base_score")),
                -_safe_float(item.get("confidence")),
                item.get("pattern_id") or "",
            )
        )
        return valid[0]

    def _build_features(self, bars: list[dict[str, Any]]) -> dict[str, Any]:
        latest = bars[-1]
        previous = bars[-2]
        closes = [_safe_float(item.get("close")) for item in bars]
        highs = [_safe_float(item.get("high")) for item in bars]
        lows = [_safe_float(item.get("low")) for item in bars]
        volumes = [_safe_float(item.get("volume")) for item in bars]

        prev40_high = max(highs[-41:-1]) if len(highs) >= 41 else max(highs[:-1] or [0.0])
        recent10_high = max(highs[-11:-1]) if len(highs) >= 11 else max(highs[:-1] or [0.0])
        recent20_high = max(highs[-21:-1]) if len(highs) >= 21 else max(highs[:-1] or [0.0])
        recent10_low = min(lows[-10:]) if len(lows) >= 10 else min(lows)
        recent20_low = min(lows[-20:]) if len(lows) >= 20 else min(lows)
        ma5 = _ma(bars, 5)
        ma10 = _ma(bars, 10)
        ma20 = _ma(bars, 20)
        ma60 = _ma(bars, 60)
        ma20_prev5 = _ma(bars, 20, offset=5) or ma20
        vol20 = _avg(volumes[-21:-1]) if len(volumes) >= 21 else _avg(volumes[:-1])
        vol5 = _avg(volumes[-6:-1]) if len(volumes) >= 6 else _avg(volumes[:-1])
        latest_volume = _safe_float(latest.get("volume"))
        latest_close = _safe_float(latest.get("close"))
        latest_low = _safe_float(latest.get("low"))
        previous_close = _safe_float(previous.get("close"), latest_close)
        gap_info = self._find_gap_event(bars)
        recent5_reference = closes[-6] if len(closes) >= 6 else closes[0]
        recent20_reference = closes[-21] if len(closes) >= 21 else closes[0]
        return {
            "latest": latest,
            "previous": previous,
            "change_pct": _pct(latest_close, previous_close),
            "recent5_pct": _pct(latest_close, recent5_reference),
            "recent20_pct": _pct(latest_close, recent20_reference),
            "breakout_40_pct": _pct(latest_close, prev40_high),
            "pullback_10_high_pct": _pct(latest_close, recent10_high),
            "pullback_20_high_pct": _pct(latest_close, recent20_high),
            "close_strength": _bar_close_strength(latest),
            "lower_shadow_ratio": _bar_lower_shadow_ratio(latest),
            "upper_shadow_ratio": _bar_upper_shadow_ratio(latest),
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "ma60": ma60,
            "ma20_slope_pct": _pct(ma20, ma20_prev5) if ma20_prev5 else 0.0,
            "vol_ratio_20": latest_volume / max(vol20, 1e-6),
            "vol_taper_5_20": vol5 / max(vol20, 1e-6),
            "low_vs_ma10_pct": _pct(latest_low, ma10) if ma10 else 0.0,
            "low_vs_ma20_pct": _pct(latest_low, ma20) if ma20 else 0.0,
            "close_vs_ma5_pct": _pct(latest_close, ma5) if ma5 else 0.0,
            "close_vs_ma20_pct": _pct(latest_close, ma20) if ma20 else 0.0,
            "recent10_low": recent10_low,
            "recent20_low": recent20_low,
            "gap_info": gap_info,
        }

    def _find_gap_event(self, bars: list[dict[str, Any]]) -> dict[str, Any] | None:
        start = max(1, len(bars) - 8)
        best: dict[str, Any] | None = None
        for idx in range(start, len(bars)):
            prev_high = _safe_float(bars[idx - 1].get("high"))
            current_low = _safe_float(bars[idx].get("low"))
            gap_pct = _pct(current_low, prev_high)
            if gap_pct < 2.0:
                continue
            lows_after = [
                _safe_float(item.get("low")) for item in bars[idx:]
            ]
            highs_after = [
                _safe_float(item.get("high")) for item in bars[idx:]
            ]
            best = {
                "gap_idx": idx,
                "gap_pct": gap_pct,
                "anchor_high": prev_high,
                "gap_low": current_low,
                "min_low_after_gap": min(lows_after) if lows_after else current_low,
                "range_pct_after_gap": _pct(
                    max(highs_after) if highs_after else current_low,
                    min(lows_after) if lows_after else current_low,
                ),
                "days_since_gap": len(bars) - 1 - idx,
            }
        return best

    def _score_constant_volume_breakout(
        self,
        seed: PatternSeed,
        feat: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        if not (
            feat["ma5"] > feat["ma10"] > feat["ma20"] > 0
            and feat["ma20_slope_pct"] >= -0.2
        ):
            return None
        if feat["breakout_40_pct"] < -0.8 or feat["close_strength"] < 0.58:
            return None
        if not 0.75 <= feat["vol_ratio_20"] <= 2.05:
            return None
        if feat["upper_shadow_ratio"] > 0.30:
            return None

        volume_balance = max(0.0, 1.4 - abs(feat["vol_ratio_20"] - 1.15)) * 10.0
        score = (
            67.0
            + max(feat["breakout_40_pct"], 0.0) * 4.0
            + max(feat["recent20_pct"], 0.0) * 0.55
            + feat["close_strength"] * 9.0
            + volume_balance
            + len(seed.momentum_hits) * 1.8
            + len(seed.support_hits) * 1.2
        )
        return {
            "pattern_id": "constant_volume_breakout",
            "pattern_label": "常量过顶",
            "direction": "momentum",
            "track": "trend",
            "channel_labels": ["追涨通道", "常量过顶", "主升延续"],
            "triggers": ["SOS", "Markup"],
            "markup": True,
            "base_score": round(_clamp(score, 20.0, 99.0), 2),
            "confidence": round(
                _clamp(
                    0.48
                    + max(feat["breakout_40_pct"], 0.0) / 12.0
                    + feat["close_strength"] * 0.20
                    + len(seed.momentum_hits) * 0.03,
                    0.18,
                    0.96,
                ),
                4,
            ),
            "evidence": [
                "40日平台附近完成突破或逼近前高",
                f"量比维持常量区间 {feat['vol_ratio_20']:.2f}",
                f"收盘位置强 {feat['close_strength']:.2f}",
                f"均线顺序 {feat['ma5']:.2f}>{feat['ma10']:.2f}>{feat['ma20']:.2f}",
            ],
            "invalidations": [
                "跌回前高或平台内部",
                "量能快速坍塌",
                "上影明显放大但收盘无承接",
            ],
        }

    def _score_limitup_breakout(
        self,
        seed: PatternSeed,
        feat: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        if feat["change_pct"] < 8.5:
            return None
        if feat["breakout_40_pct"] < -0.5 or feat["close_strength"] < 0.72:
            return None
        if feat["upper_shadow_ratio"] > 0.18:
            return None

        score = (
            71.0
            + feat["change_pct"] * 1.1
            + max(feat["breakout_40_pct"], 0.0) * 3.2
            + feat["close_strength"] * 8.0
            + len(seed.momentum_hits) * 1.5
        )
        return {
            "pattern_id": "limitup_breakout",
            "pattern_label": "突破性涨停",
            "direction": "momentum",
            "track": "trend",
            "channel_labels": ["追涨通道", "突破涨停", "结构点火"],
            "triggers": ["SOS", "Markup"],
            "markup": True,
            "base_score": round(_clamp(score, 20.0, 99.0), 2),
            "confidence": round(
                _clamp(
                    0.56
                    + feat["change_pct"] / 25.0
                    + feat["close_strength"] * 0.18,
                    0.20,
                    0.97,
                ),
                4,
            ),
            "evidence": [
                "涨停或准涨停推动结构突破",
                f"收盘强度 {feat['close_strength']:.2f}",
                "突破前高/平台后仍保持封闭性",
            ],
            "invalidations": [
                "次日放巨量但承接不足",
                "快速跌回涨停突破位下方",
                "强板转长上影",
            ],
        }

    def _score_lower_shadow_attack(
        self,
        seed: PatternSeed,
        feat: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        if feat["lower_shadow_ratio"] < 0.30 or feat["close_strength"] < 0.50:
            return None
        if feat["recent5_pct"] > -2.0 and feat["low_vs_ma10_pct"] > -1.2:
            return None
        if feat["close_vs_ma20_pct"] < -8.0:
            return None

        score = (
            63.0
            + feat["lower_shadow_ratio"] * 18.0
            + max(-feat["recent5_pct"], 0.0) * 1.15
            + feat["close_strength"] * 8.0
            + len(seed.pullback_hits) * 1.8
            + len(seed.support_hits) * 1.3
        )
        triggers = ["Spring"]
        if feat["change_pct"] > 0.0 or feat["close_strength"] >= 0.7:
            triggers.append("LPS")
        return {
            "pattern_id": "lower_shadow_attack",
            "pattern_label": "袭击下影线",
            "direction": "pullback",
            "track": "accumulation",
            "channel_labels": ["低吸通道", "下影修复", "恐慌回补"],
            "triggers": triggers,
            "markup": False,
            "base_score": round(_clamp(score, 20.0, 99.0), 2),
            "confidence": round(
                _clamp(
                    0.42
                    + feat["lower_shadow_ratio"] * 0.25
                    + max(-feat["recent5_pct"], 0.0) / 40.0,
                    0.18,
                    0.94,
                ),
                4,
            ),
            "evidence": [
                f"下影占比高 {feat['lower_shadow_ratio']:.2f}",
                f"近5日有回撤 {feat['recent5_pct']:+.2f}%",
                "收盘脱离日内低点，说明恐慌后有承接",
            ],
            "invalidations": [
                "后续继续放量破低",
                "跌破关键均线后无修复",
                "下影只是下跌中继",
            ],
        }

    def _score_ma_pullback(
        self,
        seed: PatternSeed,
        feat: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        if not (feat["ma10"] > feat["ma20"] > 0 and feat["ma20_slope_pct"] >= -0.3):
            return None
        if not (-12.0 <= feat["pullback_10_high_pct"] <= -2.5):
            return None
        if min(abs(feat["low_vs_ma10_pct"]), abs(feat["low_vs_ma20_pct"])) > 3.5:
            return None
        if not 0.45 <= feat["vol_ratio_20"] <= 1.75:
            return None

        support_touch = min(abs(feat["low_vs_ma10_pct"]), abs(feat["low_vs_ma20_pct"]))
        score = (
            64.0
            + max(-feat["pullback_10_high_pct"], 0.0) * 1.35
            + max(3.5 - support_touch, 0.0) * 3.5
            + max(feat["close_strength"] - 0.45, 0.0) * 10.0
            + len(seed.pullback_hits) * 1.6
            + len(seed.support_hits) * 1.3
        )
        triggers = ["LPS"]
        if feat["lower_shadow_ratio"] >= 0.35:
            triggers.append("Spring")
        return {
            "pattern_id": "ma_pullback_buy",
            "pattern_label": "均线回档",
            "direction": "pullback",
            "track": "accumulation",
            "channel_labels": ["低吸通道", "均线回档", "主升回踩"],
            "triggers": triggers,
            "markup": False,
            "base_score": round(_clamp(score, 20.0, 99.0), 2),
            "confidence": round(
                _clamp(
                    0.40
                    + max(-feat["pullback_10_high_pct"], 0.0) / 30.0
                    + max(3.5 - support_touch, 0.0) / 20.0,
                    0.18,
                    0.93,
                ),
                4,
            ),
            "evidence": [
                f"距10日高点回档 {feat['pullback_10_high_pct']:+.2f}%",
                f"低点贴近均线支撑 {support_touch:.2f}%",
                "量能没有失控，符合回档而非崩坏",
            ],
            "invalidations": [
                "均线通道被跌穿",
                "回档放量过猛变成出货",
                "反弹无力、再次失守支撑",
            ],
        }

    def _score_gap_attraction(
        self,
        seed: PatternSeed,
        feat: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        gap_info = feat.get("gap_info")
        if not gap_info:
            return None
        if gap_info["min_low_after_gap"] < gap_info["anchor_high"] * 0.98:
            return None

        support_distance = _pct(
            _safe_float(feat["latest"].get("close")),
            gap_info["anchor_high"],
        )
        if support_distance < -1.5 or support_distance > 12.0:
            return None

        track = "trend" if support_distance >= 4.0 and feat["change_pct"] >= 0.0 else "accumulation"
        triggers = ["SOS"] if track == "trend" else ["LPS"]
        if track == "accumulation" and feat["lower_shadow_ratio"] >= 0.30:
            triggers.append("Spring")
        score = (
            66.0
            + gap_info["gap_pct"] * 1.2
            + max(0.0, 8.0 - abs(support_distance - 3.5)) * 2.2
            + max(0.0, 12.0 - gap_info["range_pct_after_gap"]) * 0.5
            + len(seed.momentum_hits) * 1.0
            + len(seed.pullback_hits) * 1.2
            + len(seed.support_hits) * 0.8
        )
        return {
            "pattern_id": "gap_attraction",
            "pattern_label": "缺口引力",
            "direction": "momentum" if track == "trend" else "pullback",
            "track": track,
            "channel_labels": ["缺口引力", "平台再分配", "短线双通道"],
            "triggers": triggers,
            "markup": track == "trend",
            "base_score": round(_clamp(score, 20.0, 99.0), 2),
            "confidence": round(
                _clamp(
                    0.41
                    + gap_info["gap_pct"] / 18.0
                    + max(0.0, 12.0 - gap_info["range_pct_after_gap"]) / 60.0,
                    0.18,
                    0.95,
                ),
                4,
            ),
            "evidence": [
                f"近{gap_info['days_since_gap']}日存在上跳缺口 {gap_info['gap_pct']:.2f}%",
                "缺口后没有被完全回补",
                f"当前仍在缺口上方 {support_distance:+.2f}%",
            ],
            "invalidations": [
                "跌回缺口下方",
                "平台整理时间过短却直接转弱",
                "补缺后无承接",
            ],
        }


__all__ = [
    "DEFAULT_MOMENTUM_QUERIES",
    "DEFAULT_PULLBACK_QUERIES",
    "DEFAULT_SUPPORT_QUERIES",
    "DEFAULT_SHAPE_IDS",
    "DuanxianPatternEngine",
]
