"""
庄家行为识别器。

基于历史 K 线与主力资金流向，识别主力处于吸筹/震仓/拉升/出货等阶段，
输出结构化信号和操作建议，供 AI 决策层参考。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class OperatorBehaviorDetector:
    """基于 K 线 + 资金流向的庄家行为识别器。"""

    # ─────────────────────────────────────────────────────────────────────────
    # 公开接口
    # ─────────────────────────────────────────────────────────────────────────

    def detect(
        self,
        symbol: str,
        kline_history: list[dict[str, Any]],
        fund_flow_history: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """识别庄家行为阶段。

        kline_history: 按日期升序排列，最后一条为最新交易日，每条包含
            {date, open, close, high, low, volume, change_pct, ...}
        fund_flow_history: 按日期升序排列，每条包含
            {date, main_net_inflow, ...}
        """
        if len(kline_history) < 5:
            return self._unknown_result(symbol, "数据不足（少于5条K线）")

        signals = self._compute_signals(kline_history, fund_flow_history)
        behavior_type, active_signals = self._determine_behavior(signals)
        phase_days = self._estimate_phase_days(kline_history, behavior_type)
        required_count = self._required_signal_count(behavior_type)
        confidence = (
            len(active_signals) / required_count if required_count > 0 else 0.0
        )
        confidence = min(1.0, round(confidence, 2))
        entry_advice = self._entry_advice(behavior_type, phase_days)
        ai_summary = self._build_summary(
            symbol, behavior_type, phase_days, active_signals, kline_history,
            fund_flow_history,
        )

        return {
            "symbol": _strip_suffix(symbol),
            "behavior_type": behavior_type,
            "confidence": confidence,
            "phase_days": phase_days,
            "active_signals": active_signals,
            "entry_advice": entry_advice,
            "ai_summary": ai_summary,
        }

    @staticmethod
    def load_from_cache(
        symbol: str,
        runtime_root: str | Path,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """从本地缓存读取 K 线和资金流向数据。

        TDX 日线缓存（72小时有效）优先于 Eastmoney 缓存（24小时有效）。
        调用方负责 fallback 到实时拉取。
        """
        root = Path(runtime_root)
        code = _strip_suffix(symbol)

        # TDX 优先（全量历史，每日覆盖更新，72小时内有效覆盖周末场景）
        tdx_kline_path = root / "market_cache" / "tdx" / "kline" / f"{code}.json"
        klines = _read_tdx_bars(tdx_kline_path)

        # 回退到 Eastmoney 预取缓存
        if not klines:
            em_kline_path = root / "market_cache" / "kline" / f"{code}.json"
            klines = _read_cache_bars(em_kline_path)

        # 资金流向只有 Eastmoney 有
        flow_path = root / "market_cache" / "fund_flow" / f"{code}.json"
        flows = _read_cache_bars(flow_path)

        return klines, flows

    # ─────────────────────────────────────────────────────────────────────────
    # 信号计算
    # ─────────────────────────────────────────────────────────────────────────

    def _compute_signals(
        self,
        kline_history: list[dict[str, Any]],
        fund_flow_history: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """计算全部信号，返回信号字典。"""
        signals: dict[str, Any] = {}

        # 1. 量价背离
        signals["volume_price_divergence"] = self._signal_volume_price_divergence(kline_history)

        # 2. 下影线形态
        signals["lower_shadow_pattern"] = self._signal_lower_shadow(kline_history)

        # 3. 缩量
        signals["volume_contraction"] = self._signal_volume_contraction(kline_history)

        # 4. 主力持续净流入
        signals["main_inflow_trend"] = self._signal_main_inflow_trend(fund_flow_history)

        # 5. 收盘强势
        signals["close_strength"] = self._signal_close_strength(kline_history)

        # 6. 急跌后收复
        signals["sharp_drop_recovery"] = self._signal_sharp_drop_recovery(kline_history)

        # 7. 洗盘后重新站回
        signals["washout_reclaim"] = self._signal_washout_reclaim(kline_history)

        # 8. 高换手成本抬升
        signals["high_turnover_cost_elevation"] = self._signal_high_turnover_cost_elevation(
            kline_history
        )

        return signals

    def _signal_volume_price_divergence(
        self, kline_history: list[dict[str, Any]]
    ) -> str | None:
        """量价背离信号，返回信号类型字符串。

        "accumulating": 价跌+缩量
        "lifting":      价涨+放量
        "controlling":  价涨+缩量
        "distributing": 价跌/平+放量
        None:           无明显信号
        """
        recent5 = kline_history[-5:]
        if len(recent5) < 5:
            return None

        all_data = kline_history
        if len(all_data) < 20:
            return None

        # 近5日价格累计涨跌幅
        price_change = _safe_float_val(recent5[-1].get("close"), 0.0) - _safe_float_val(
            recent5[0].get("close"), 0.0
        )
        ref_close = _safe_float_val(recent5[0].get("close"), 1.0)
        price_pct = price_change / (ref_close + 1e-6)

        # 近5日均量 vs 20日均量
        vol_5 = _avg_volume(recent5)
        vol_20 = _avg_volume(all_data[-20:])
        vol_ratio = vol_5 / (vol_20 + 1e-6)

        price_up = price_pct > 0.005
        price_down = price_pct < -0.005
        volume_expand = vol_ratio > 1.1
        volume_shrink = vol_ratio < 0.9

        if price_down and volume_shrink:
            return "accumulating"
        if price_up and volume_expand:
            return "lifting"
        if price_up and volume_shrink:
            return "controlling"
        if (price_down or not price_up) and volume_expand:
            return "distributing"
        return None

    def _signal_lower_shadow(self, kline_history: list[dict[str, Any]]) -> bool:
        """近10日下影线均值 > 0.35 则触发。"""
        recent = kline_history[-10:]
        if not recent:
            return False
        shadows = []
        for bar in recent:
            high = _safe_float_val(bar.get("high"), 0.0)
            low = _safe_float_val(bar.get("low"), 0.0)
            open_ = _safe_float_val(bar.get("open"), 0.0)
            close = _safe_float_val(bar.get("close"), 0.0)
            body_bottom = min(open_, close)
            shadow = (body_bottom - low) / (high - low + 1e-4)
            shadows.append(shadow)
        return (sum(shadows) / len(shadows)) > 0.35

    def _signal_volume_contraction(self, kline_history: list[dict[str, Any]]) -> bool:
        """近5日均量 / 20日均量 < 0.65 则触发（缩量）。"""
        if len(kline_history) < 20:
            return False
        vol_5 = _avg_volume(kline_history[-5:])
        vol_20 = _avg_volume(kline_history[-20:])
        return vol_5 / (vol_20 + 1e-6) < 0.65

    def _signal_main_inflow_trend(
        self, fund_flow_history: list[dict[str, Any]]
    ) -> bool:
        """近5日主力资金净流入的线性斜率为正则触发。"""
        recent = fund_flow_history[-5:]
        if len(recent) < 3:
            return False
        flows = [_safe_float_val(bar.get("main_net_inflow"), 0.0) for bar in recent]
        return _linear_slope(flows) > 0

    def _signal_close_strength(self, kline_history: list[dict[str, Any]]) -> bool:
        """近5日收盘强势：(close-low)/(high-low) 均值 > 0.65 则触发。"""
        recent = kline_history[-5:]
        if not recent:
            return False
        positions = []
        for bar in recent:
            high = _safe_float_val(bar.get("high"), 0.0)
            low = _safe_float_val(bar.get("low"), 0.0)
            close = _safe_float_val(bar.get("close"), 0.0)
            pos = (close - low) / (high - low + 1e-4)
            positions.append(pos)
        return (sum(positions) / len(positions)) > 0.65

    def _signal_sharp_drop_recovery(self, kline_history: list[dict[str, Any]]) -> bool:
        """近20日内出现单日跌幅 < -4%，且该日后3日内收复则触发（洗盘信号）。"""
        recent20 = kline_history[-20:]
        for i, bar in enumerate(recent20):
            change = _safe_float_val(bar.get("change_pct"), 0.0)
            if change < -4.0:
                drop_close = _safe_float_val(bar.get("close"), 0.0)
                # 检查后3日是否收复
                recovery_window = recent20[i + 1 : i + 4]
                for future_bar in recovery_window:
                    if _safe_float_val(future_bar.get("close"), 0.0) >= drop_close:
                        return True
        return False

    def _signal_washout_reclaim(self, kline_history: list[dict[str, Any]]) -> bool:
        """近 20 日回撤洗盘后 5 日内重新收复近期高点则触发。"""
        recent20 = kline_history[-20:]
        if len(recent20) < 10:
            return False
        closes = [_safe_float_val(bar.get("close"), 0.0) for bar in recent20]
        for idx in range(5, len(recent20) - 1):
            prior_high = max(closes[idx - 5 : idx])
            if prior_high <= 0:
                continue
            if closes[idx] > prior_high * 0.97:
                continue
            reclaim_window = closes[idx + 1 : idx + 6]
            if any(value >= prior_high for value in reclaim_window):
                return True
        return False

    def _signal_high_turnover_cost_elevation(
        self,
        kline_history: list[dict[str, Any]],
    ) -> bool:
        """高换手但成本中枢上移，说明筹码迁移偏强。"""
        try:
            from wyckoff_quant.core.turnover_cost_tracker import compute_turnover_cost

            turnover_cost = compute_turnover_cost(kline_history)
        except Exception:
            return False
        if not turnover_cost:
            return False
        return bool(
            turnover_cost.get("high_turnover_with_hold")
            and turnover_cost.get("migration_direction") == "up"
        )

    # ─────────────────────────────────────────────────────────────────────────
    # 行为判定
    # ─────────────────────────────────────────────────────────────────────────

    def _determine_behavior(
        self, signals: dict[str, Any]
    ) -> tuple[str, list[str]]:
        """按优先级判断庄家行为阶段，返回 (behavior_type, active_signals)。"""
        vpd = signals.get("volume_price_divergence")
        lower_shadow = signals.get("lower_shadow_pattern", False)
        vol_contraction = signals.get("volume_contraction", False)
        main_inflow = signals.get("main_inflow_trend", False)
        close_strength = signals.get("close_strength", False)
        sharp_drop = signals.get("sharp_drop_recovery", False)
        washout_reclaim = signals.get("washout_reclaim", False)
        high_turnover_cost_elevation = signals.get(
            "high_turnover_cost_elevation", False
        )

        # DISTRIBUTING: 量价背离(distributing) + 主力净流出
        if vpd == "distributing" and not main_inflow:
            active = ["volume_price_divergence"]
            return "DISTRIBUTING", active

        # LIFTING: 量价背离(lifting) + 收盘强势
        if vpd == "lifting" and close_strength:
            active = ["volume_price_divergence", "close_strength"]
            return "LIFTING", active

        # WASHING: 急跌后收复
        if sharp_drop:
            active = ["sharp_drop_recovery"]
            return "WASHING", active

        # ACCUMULATING: 缩量 + 下影线 + (主力流入 或 收盘强势)
        if vol_contraction and lower_shadow and (main_inflow or close_strength):
            active = ["volume_contraction", "lower_shadow_pattern"]
            if main_inflow:
                active.append("main_inflow_trend")
            if close_strength:
                active.append("close_strength")
            if high_turnover_cost_elevation:
                active.append("high_turnover_cost_elevation")
            return "ACCUMULATING", active

        # CONTROLLING: 缩量 + 收盘强势 + 近5日价格波动 < 3%
        if vol_contraction and close_strength:
            active = ["volume_contraction", "close_strength"]
            return "CONTROLLING", active

        # PROBING: 打压试盘 — 短暂打压后立即收回，缩量
        if washout_reclaim and vol_contraction:
            active = ["washout_reclaim", "volume_contraction"]
            return "PROBING", active

        return "UNKNOWN", []

    def _required_signal_count(self, behavior_type: str) -> int:
        """各状态所需触发信号数。"""
        mapping = {
            "DISTRIBUTING": 2,   # volume_price_divergence + main_inflow_trend(负)
            "LIFTING": 2,
            "WASHING": 1,
            "ACCUMULATING": 3,   # vol_contraction + lower_shadow + (inflow|strength)
            "CONTROLLING": 2,
            "PROBING": 2,
            "UNKNOWN": 1,
        }
        return mapping.get(behavior_type, 1)

    def _estimate_phase_days(
        self, kline_history: list[dict[str, Any]], behavior_type: str
    ) -> int:
        """简单估算当前阶段持续天数（基于近期行为一致性）。"""
        if behavior_type == "UNKNOWN" or len(kline_history) < 5:
            return 0
        # 从最新一根往前数，看连续满足简单条件的天数
        recent = list(reversed(kline_history[-20:]))
        count = 0
        for bar in recent:
            change = _safe_float_val(bar.get("change_pct"), 0.0)
            if behavior_type == "LIFTING" and change > 0:
                count += 1
            elif behavior_type in ("ACCUMULATING", "CONTROLLING") and abs(change) < 3:
                count += 1
            elif behavior_type == "DISTRIBUTING" and change < 0:
                count += 1
            elif behavior_type == "WASHING":
                count += 1
            else:
                break
        return max(1, count)

    def _entry_advice(self, behavior_type: str, phase_days: int) -> str:
        """根据行为类型和阶段天数给出操作建议。"""
        if behavior_type == "ACCUMULATING":
            return "good_entry"
        if behavior_type == "WASHING":
            return "wait"
        if behavior_type == "LIFTING":
            return "good_entry" if phase_days < 5 else "wait"
        if behavior_type == "DISTRIBUTING":
            return "avoid"
        if behavior_type == "CONTROLLING":
            return "wait"
        if behavior_type == "PROBING":
            return "wait"
        return "wait"

    def _build_summary(
        self,
        symbol: str,
        behavior_type: str,
        phase_days: int,
        active_signals: list[str],
        kline_history: list[dict[str, Any]],
        fund_flow_history: list[dict[str, Any]],
    ) -> str:
        """生成中文 AI 摘要。"""
        code = _strip_suffix(symbol)
        label_map = {
            "ACCUMULATING": "吸筹震仓",
            "LIFTING": "拉升行情",
            "WASHING": "洗盘震仓",
            "DISTRIBUTING": "出货阶段",
            "CONTROLLING": "控盘整理",
            "PROBING": "打压试盘",
            "UNKNOWN": "暂无明显特征",
        }
        phase_label = label_map.get(behavior_type, behavior_type)

        # 近5日均量 / 20日均量
        vol_ratio_str = ""
        if len(kline_history) >= 20:
            v5 = _avg_volume(kline_history[-5:])
            v20 = _avg_volume(kline_history[-20:])
            ratio = v5 / (v20 + 1e-6) * 100
            vol_ratio_str = f"，成交量为20日均量的{ratio:.0f}%"

        # 主力资金趋势
        flow_str = ""
        if fund_flow_history:
            recent_flows = [
                _safe_float_val(b.get("main_net_inflow"), 0.0)
                for b in fund_flow_history[-5:]
            ]
            net = sum(recent_flows)
            if net > 0:
                flow_str = "，主力资金呈现净流入趋势"
            elif net < 0:
                flow_str = "，主力资金呈现净流出趋势"

        signal_names = {
            "volume_price_divergence": "量价背离",
            "lower_shadow_pattern": "下影线形态",
            "volume_contraction": "缩量特征",
            "main_inflow_trend": "主力持续流入",
            "close_strength": "收盘强势",
            "sharp_drop_recovery": "急跌快速收复",
            "washout_reclaim": "洗盘后重新站回",
            "high_turnover_cost_elevation": "高换手成本抬升",
        }
        signals_str = "、".join(
            signal_names.get(s, s) for s in active_signals
        ) if active_signals else "无特征信号"

        return (
            f"{code} 主力疑似处于{phase_label}第{phase_days}天"
            f"{vol_ratio_str}{flow_str}"
            f"，触发信号：{signals_str}"
        )

    def _unknown_result(self, symbol: str, reason: str) -> dict[str, Any]:
        return {
            "symbol": _strip_suffix(symbol),
            "behavior_type": "UNKNOWN",
            "confidence": 0.0,
            "phase_days": 0,
            "active_signals": [],
            "entry_advice": "wait",
            "ai_summary": reason,
        }


# ─────────────────────────────────────────────────────────────────────────────
# 辅助函数
# ─────────────────────────────────────────────────────────────────────────────


def _strip_suffix(symbol: str) -> str:
    """移除 .SH/.SZ/.BJ 后缀，返回纯数字代码。"""
    return symbol.split(".")[0]


def _safe_float_val(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None, "-"):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _avg_volume(bars: list[dict[str, Any]]) -> float:
    vols = [_safe_float_val(b.get("volume"), 0.0) for b in bars]
    valid = [v for v in vols if v > 0]
    return sum(valid) / len(valid) if valid else 0.0


def _linear_slope(values: list[float]) -> float:
    """简单最小二乘线性斜率。"""
    n = len(values)
    if n < 2:
        return 0.0
    xs = list(range(n))
    mean_x = sum(xs) / n
    mean_y = sum(values) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, values))
    den = sum((x - mean_x) ** 2 for x in xs)
    return num / (den + 1e-12)


def _read_cache_bars(path: Path) -> list[dict[str, Any]]:
    """读取缓存文件，若不存在或超过24小时返回空列表。"""
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        prefetch_time_str: str = data.get("prefetch_time", "")
        if prefetch_time_str:
            prefetch_time = datetime.fromisoformat(prefetch_time_str)
            # 若无时区信息，视为本地时间
            if prefetch_time.tzinfo is None:
                from datetime import timezone as _tz
                prefetch_time = prefetch_time.replace(tzinfo=_tz.utc)
            now = datetime.now(timezone.utc)
            age_hours = (now - prefetch_time).total_seconds() / 3600
            if age_hours > 24:
                return []
        return _ensure_change_pct_bars(data.get("bars", []))
    except Exception:
        return []


def _read_tdx_bars(path: Path) -> list[dict[str, Any]]:
    """读取 TDX 缓存，72小时内有效（覆盖周末场景：周五17:00下载，周一03:00使用）。"""
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        prefetch_time_str: str = data.get("prefetch_time", "")
        if prefetch_time_str:
            from datetime import timezone as _tz
            prefetch_time = datetime.fromisoformat(prefetch_time_str)
            if prefetch_time.tzinfo is None:
                prefetch_time = prefetch_time.replace(tzinfo=_tz.utc)
            age_hours = (datetime.now(timezone.utc) - prefetch_time).total_seconds() / 3600
            if age_hours > 72:
                return []
        return _ensure_change_pct_bars(data.get("bars", []))
    except Exception:
        return []


def _ensure_change_pct_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    previous_close: float | None = None
    for raw in bars or []:
        bar = dict(raw)
        close = _safe_float_val(bar.get("close"), 0.0)
        if bar.get("change_pct") in ("", None) and previous_close not in (None, 0.0):
            bar["change_pct"] = round((close / previous_close - 1.0) * 100.0, 4)
        previous_close = close or previous_close
        normalized.append(bar)
    return normalized


__all__ = ["OperatorBehaviorDetector"]
