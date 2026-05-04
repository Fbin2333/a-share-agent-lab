"""
板块情绪生命周期追踪器。

基于东方财富板块快照（单日数据）计算热度得分，
划分板块所处阶段（DORMANT/AWAKENING/LAUNCHING/FERMENTING/CLIMAX），
并给出入场窗口评级。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SectorSentimentCycleDetector:
    """板块情绪生命周期分析器（基于单日快照的相对指标版）。"""

    # ─────────────────────────────────────────────────────────────────────────
    # 公开接口
    # ─────────────────────────────────────────────────────────────────────────

    def analyze_from_snapshot(
        self,
        sector_snapshots: list[dict[str, Any]],
        sector_code: str,
    ) -> dict[str, Any]:
        """分析指定板块的情绪阶段。

        sector_snapshots: get_sector_snapshot() 返回的列表
        sector_code: 板块代码，如 "BK0733"
        """
        target = next(
            (s for s in sector_snapshots if s.get("code") == sector_code), None
        )
        if target is None:
            return self._unknown_result(sector_code)
        return self._analyze_one(target)

    def analyze_batch(
        self,
        sector_snapshots: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """批量分析所有板块，按 entry_window 优先级排序。

        优先级顺序: best > good > late > avoid > unknown
        """
        results = [self._analyze_one(s) for s in sector_snapshots]
        priority = {"best": 0, "good": 1, "late": 2, "avoid": 3, "unknown": 4}
        results.sort(key=lambda r: (priority.get(r["entry_window"], 4), -r["heat_score"]))
        return results

    @staticmethod
    def load_from_cache(
        runtime_root: str | Path,
        sector_type: str = "both",
    ) -> list[dict[str, Any]]:
        """从本地缓存读取板块快照。

        若文件不存在或已超过 24 小时，返回 []。
        """
        root = Path(runtime_root)
        result: list[dict[str, Any]] = []

        types_to_load: list[str] = []
        if sector_type in ("industry", "both"):
            types_to_load.append("industry")
        if sector_type in ("concept", "both"):
            types_to_load.append("concept")

        for stype in types_to_load:
            path = root / "market_cache" / "sectors" / f"{stype}.json"
            bars = _read_cache_bars(path)
            result.extend(bars)

        return result

    # ─────────────────────────────────────────────────────────────────────────
    # 内部逻辑
    # ─────────────────────────────────────────────────────────────────────────

    def _analyze_one(self, sector: dict[str, Any]) -> dict[str, Any]:
        """对单个板块快照计算热度并输出分析结果。"""
        code = str(sector.get("code", ""))
        name = str(sector.get("name", ""))
        sector_type = str(sector.get("sector_type", ""))

        limit_up_count = sector.get("limit_up_count") or 0
        change_pct = _safe_float(sector.get("change_pct"), 0.0)
        main_net_inflow = _safe_float(sector.get("main_net_inflow"), 0.0)
        rise_count = int(sector.get("rise_count") or 0)
        fall_count = int(sector.get("fall_count") or 0)

        heat_score = self._compute_heat_score(
            limit_up_count=limit_up_count,
            change_pct=change_pct,
            main_net_inflow=main_net_inflow,
            rise_count=rise_count,
            fall_count=fall_count,
        )

        stage = self._heat_to_stage(heat_score)
        entry_window = self._stage_to_entry_window(stage)
        ai_summary = self._build_summary(
            name=name,
            sector_type=sector_type,
            stage=stage,
            heat_score=heat_score,
            limit_up_count=limit_up_count,
            change_pct=change_pct,
            main_net_inflow=main_net_inflow,
        )

        return {
            "sector_code": code,
            "sector_name": name,
            "sector_type": sector_type,
            "current_stage": stage,
            "heat_score": heat_score,
            "limit_up_count": limit_up_count,
            "entry_window": entry_window,
            "ai_summary": ai_summary,
        }

    def _compute_heat_score(
        self,
        *,
        limit_up_count: int,
        change_pct: float,
        main_net_inflow: float,
        rise_count: int,
        fall_count: int,
    ) -> int:
        """按规则打分，0-100 分，越高越"热"。"""
        score = 0

        if limit_up_count >= 1:
            score += 20
        if limit_up_count >= 3:
            score += 15
        if limit_up_count >= 6:
            score += 15

        if change_pct > 2:
            score += 10
        if change_pct > 5:
            score += 15

        if main_net_inflow > 0:
            score += 10

        ratio = rise_count / (rise_count + fall_count + 0.1)
        if ratio > 0.6:
            score += 10
        if ratio > 0.8:
            score += 5

        return min(100, score)

    def _heat_to_stage(self, heat_score: int) -> str:
        """根据热度得分划分情绪阶段。"""
        if heat_score <= 15:
            return "DORMANT"
        if heat_score <= 30:
            return "AWAKENING"
        if heat_score <= 50:
            return "LAUNCHING"
        if heat_score <= 70:
            return "FERMENTING"
        return "CLIMAX"

    def _stage_to_entry_window(self, stage: str) -> str:
        """阶段 → 入场窗口评级。"""
        mapping = {
            "DORMANT": "best",
            "AWAKENING": "best",
            "LAUNCHING": "good",
            "FERMENTING": "late",
            "CLIMAX": "avoid",
        }
        return mapping.get(stage, "unknown")

    def _build_summary(
        self,
        *,
        name: str,
        sector_type: str,
        stage: str,
        heat_score: int,
        limit_up_count: int,
        change_pct: float,
        main_net_inflow: float,
    ) -> str:
        """生成中文 AI 摘要。"""
        type_label = "概念" if sector_type == "concept" else "行业"
        stage_labels = {
            "DORMANT": "蛰伏期，暂无明显异动",
            "AWAKENING": "觉醒期，开始有资金关注",
            "LAUNCHING": "启动期，可关注龙头个股",
            "FERMENTING": "发酵期，热度较高需谨慎追高",
            "CLIMAX": "高潮期，风险较大建议回避",
        }
        stage_desc = stage_labels.get(stage, stage)

        limit_str = f"，涨停{limit_up_count}家" if limit_up_count else ""
        flow_str = (
            "，主力净流入" if main_net_inflow > 0
            else "，主力净流出" if main_net_inflow < 0
            else ""
        )
        change_str = f"，今日涨跌{change_pct:+.2f}%"

        return (
            f"{name}{type_label}板块今日热度得分{heat_score}"
            f"{change_str}{limit_str}{flow_str}"
            f"，处于{stage_desc}"
        )

    def _unknown_result(self, sector_code: str) -> dict[str, Any]:
        return {
            "sector_code": sector_code,
            "sector_name": "",
            "sector_type": "",
            "current_stage": "UNKNOWN",
            "heat_score": 0,
            "limit_up_count": 0,
            "entry_window": "unknown",
            "ai_summary": f"未找到板块代码 {sector_code} 的快照数据",
        }


# ─────────────────────────────────────────────────────────────────────────────
# 辅助函数
# ─────────────────────────────────────────────────────────────────────────────


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None, "-"):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _read_cache_bars(path: Path) -> list[dict[str, Any]]:
    """读取板块缓存文件，若不存在或超过24小时返回空列表。"""
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        prefetch_time_str: str = data.get("prefetch_time", "")
        if prefetch_time_str:
            prefetch_time = datetime.fromisoformat(prefetch_time_str)
            if prefetch_time.tzinfo is None:
                prefetch_time = prefetch_time.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            age_hours = (now - prefetch_time).total_seconds() / 3600
            if age_hours > 24:
                return []
        return data.get("bars", [])
    except Exception:
        return []


__all__ = ["SectorSentimentCycleDetector"]
