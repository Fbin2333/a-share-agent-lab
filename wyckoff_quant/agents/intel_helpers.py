from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from wyckoff_quant.intel.shared_news_briefing import SharedNewsBriefing


CONTEXT_SIGNAL_SUMMARY_DEFAULT = {
    "score": 0.0,
    "bullish_count": 0,
    "watch_count": 0,
    "risk_count": 0,
    "bullish_tags": [],
    "watch_tags": [],
    "risk_tags": [],
    "news_count": 0,
    "notice_count": 0,
}
MACRO_SNAPSHOT_SOURCES = ("pizza_index", "polymarket", "treasury_yield")
NEWS_SNAPSHOT_SOURCE = "shared_news_briefing"


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in ("", None):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def market_condition_label(snapshot: Mapping[str, Any] | None) -> str:
    if not snapshot:
        return "震荡"
    treasury = snapshot.get("treasury_yield") if isinstance(snapshot, Mapping) else None
    etf_signal = str(snapshot.get("signal") or "") if isinstance(snapshot, Mapping) else ""
    signal = str((treasury or {}).get("signal") or "").strip()
    if signal == "bullish_tech" or etf_signal == "national_team_inflow":
        return "牛市"
    if signal == "bearish_tech" or etf_signal == "national_team_outflow":
        return "熊市"
    pizza = snapshot.get("pizza_index") if isinstance(snapshot, Mapping) else None
    interpretation = str((pizza or {}).get("interpretation") or "").strip()
    if interpretation == "elevated":
        return "熊市"
    return "震荡"


def clip_intel_bias(phase: str, value: float, limits: Mapping[str, float]) -> float:
    limit = limits.get(phase, 0.0)
    return round(clamp(value, -limit, limit), 2)


def keyword_balance(text: str) -> int:
    lowered = str(text or "").strip().lower()
    if not lowered:
        return 0
    positive_keywords = (
        "积极", "偏多", "进攻", "可买", "加仓", "做多", "增持", "主升", "跟随", "bullish", "aggressive",
    )
    negative_keywords = (
        "谨慎", "防守", "减仓", "风险", "回避", "取消", "放弃", "等待", "观望", "承压", "bearish", "defensive",
    )
    score = sum(1 for item in positive_keywords if item in lowered)
    score -= sum(1 for item in negative_keywords if item in lowered)
    return score


def named_tag_list(items: Iterable[Mapping[str, Any]]) -> list[str]:
    return [
        label
        for item in items
        if (label := str(item.get("name") or item.get("title") or "").strip())
    ]


def extract_context_signal_summary(context: Mapping[str, Any] | None) -> dict[str, Any]:
    if not context:
        return dict(CONTEXT_SIGNAL_SUMMARY_DEFAULT)

    signals = context.get("signals", {}) if isinstance(context, Mapping) else {}
    bullish = list(signals.get("bullish_tags", []) or [])
    watch = list(signals.get("watch_tags", []) or [])
    risk = list(signals.get("risk_tags", []) or [])
    news = list((context.get("latest_news", []) if isinstance(context, Mapping) else []) or [])
    notices = list((context.get("latest_notices", []) if isinstance(context, Mapping) else []) or [])
    score = (
        len(bullish) * 3.0
        + len(watch) * 1.0
        - len(risk) * 4.0
        + min(len(news), 3) * 1.0
        + min(len(notices), 2) * 1.0
    )
    return {
        "score": round(score, 2),
        "bullish_count": len(bullish),
        "watch_count": len(watch),
        "risk_count": len(risk),
        "bullish_tags": named_tag_list(bullish),
        "watch_tags": named_tag_list(watch),
        "risk_tags": named_tag_list(risk),
        "news_count": len(news),
        "notice_count": len(notices),
    }


def read_context_signal_summary(
    code: str,
    getter: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    try:
        try:
            context = getter(
                code,
                refresh_ui=False,
                include_probe_result=False,
                include_realtime_quote=False,
                include_intraday_quote=False,
            )
        except TypeError:
            context = getter(code, refresh_ui=False, include_probe_result=False)
    except Exception as exc:
        return {**CONTEXT_SIGNAL_SUMMARY_DEFAULT, "error": str(exc)}
    return extract_context_signal_summary(context)


def lazy_get_macro_snapshot(max_age_minutes: int) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    unavailable = {
        "state": "unavailable",
        "source": "macro_intel",
        "used": [],
        "sources": {},
    }
    try:
        from wyckoff_quant.interfaces.ai_intel_context import get_intel_snapshot

        snapshot = get_intel_snapshot(max_age_minutes=max_age_minutes)
    except Exception as exc:
        return None, {**unavailable, "error": str(exc)}

    used: list[str] = []
    sources: dict[str, Any] = {}
    for name in MACRO_SNAPSHOT_SOURCES:
        item = snapshot.get(name) if isinstance(snapshot, Mapping) else None
        ok = isinstance(item, Mapping) and not item.get("error")
        if ok:
            used.append(name)
        sources[name] = {
            "status": "ok" if ok else "error",
            "error": None if ok else str((item or {}).get("error") or "unavailable"),
        }
    state = "ok" if len(used) == len(MACRO_SNAPSHOT_SOURCES) else ("partial" if used else "unavailable")
    return dict(snapshot or {}), {
        "state": state,
        "source": "macro_intel",
        "used": used,
        "generated_at": snapshot.get("generated_at") if isinstance(snapshot, Mapping) else None,
        "sources": sources,
    }


def lazy_get_etf_snapshot(
    *,
    trade_date: str | None,
    getter: Callable[..., dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    try:
        loader = getter
        if loader is None:
            from wyckoff_quant.intel.sse_etf_snapshot import get_sse_etf_snapshot

            loader = get_sse_etf_snapshot
        snapshot = loader(trade_date=trade_date)
    except Exception as exc:
        return None, {
            "state": "unavailable",
            "source": "sse_etf_tracker",
            "error": str(exc),
            "used": [],
        }

    if not isinstance(snapshot, Mapping) or snapshot.get("error"):
        return dict(snapshot or {}), {
            "state": "unavailable",
            "source": "sse_etf_tracker",
            "error": str((snapshot or {}).get("error") or "unavailable"),
            "used": [],
        }
    return dict(snapshot), {
        "state": "ok",
        "source": "sse_etf_tracker",
        "used": ["sse_etf_tracker"],
        "stat_date": snapshot.get("stat_date"),
        "signal": snapshot.get("signal"),
    }


def lazy_get_news_briefing() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    try:
        payload = SharedNewsBriefing().fetch_with_budget()
    except Exception as exc:
        return None, {
            "state": "unavailable",
            "source": NEWS_SNAPSHOT_SOURCE,
            "error": str(exc),
            "used": [],
        }
    return payload, {
        "state": str(payload.get("status") or "unavailable"),
        "source": NEWS_SNAPSHOT_SOURCE,
        "used": list(payload.get("used") or []),
        "generated_at": payload.get("generated_at"),
        "error": payload.get("error"),
    }


def news_observations(payload: Mapping[str, Any] | None) -> tuple[float, list[dict[str, Any]]]:
    if not payload:
        return 0.0, []
    observations = SharedNewsBriefing().to_observations(dict(payload))
    score = min(len(observations) * 0.15, 1.2)
    return round(score, 2), observations


def lazy_get_board(
    agent_id: str,
    *,
    runtime_root: Path,
    factory: Callable[[str, Path], Any] | None = None,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    try:
        if factory is not None:
            board = factory(agent_id, runtime_root)
        else:
            from wyckoff_quant.intel.bulletin_board import AgentBulletinBoard

            board = AgentBulletinBoard(agent_id, runtime_root=runtime_root)
        payload = dict(board.get_board())
        text = str(board.render_for_ai())
        return payload, text, {"state": "ok", "source": "intel_board"}
    except Exception as exc:
        return {"agent_id": agent_id, "notes": {}}, "留言板暂不可用。", {
            "state": "unavailable",
            "source": "intel_board",
            "error": str(exc),
        }


def board_write_note(
    agent_id: str,
    *,
    runtime_root: Path,
    key: str,
    content: str,
    factory: Callable[[str, Path], Any] | None = None,
) -> None:
    try:
        if factory is not None:
            board = factory(agent_id, runtime_root)
        else:
            from wyckoff_quant.intel.bulletin_board import AgentBulletinBoard

            board = AgentBulletinBoard(agent_id, runtime_root=runtime_root)
        board.write_note(key, content)
    except Exception:
        return


def board_observations(notes: Mapping[str, Any], board_text: str) -> tuple[float, list[dict[str, Any]]]:
    board_bias = float(keyword_balance(board_text or ""))
    observations = [
        {
            "source": f"board:{key}",
            "freshness": str(value.get("updated_at") or value.get("created_at") or ""),
            "summary": str(value.get("content") or "")[:240],
            "bias": float(keyword_balance(str(value.get("content") or ""))),
        }
        for key, value in sorted(notes.items())
    ]
    return board_bias, observations


def intel_used_sources(
    macro_status: Mapping[str, Any],
    etf_status: Mapping[str, Any],
    board_status: Mapping[str, Any],
    news_status: Mapping[str, Any] | None = None,
    *,
    has_board_notes: bool,
) -> list[str]:
    return list(
        dict.fromkeys(
            list(macro_status.get("used", []) or [])
            + list(etf_status.get("used", []) or [])
            + list((news_status or {}).get("used", []) or [])
            + ([board_status.get("source")] if has_board_notes else [])
        )
    )


def intel_posture_from_bias(
    phase: str,
    raw_bias: float,
    *,
    reflection_phase: str,
    bias_limits: Mapping[str, float],
    posture_multipliers: Mapping[str, Mapping[str, float]],
) -> dict[str, Any]:
    bias_points = clip_intel_bias(phase, raw_bias, bias_limits)
    if phase == reflection_phase:
        posture = "balanced"
    elif bias_points >= 1.5:
        posture = "aggressive"
    elif bias_points <= -1.5:
        posture = "defensive"
    else:
        posture = "balanced"
    return {
        "bias_points": bias_points,
        "posture": posture,
        **posture_multipliers[posture],
    }


def build_intel_metadata_payload(
    *,
    mechanism: str,
    intel_context: Mapping[str, Any],
    profile: Mapping[str, Any],
    decisions: Sequence[Mapping[str, Any]],
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "mechanism": mechanism,
        "intel_posture": profile.get("posture"),
        "intel_bias_points": profile.get("bias_points"),
        "intel_status": dict(intel_context.get("status") or {}),
        "intel_used": list(intel_context.get("intel_used") or []),
        "intel_observations": list(intel_context.get("observations") or []),
        "intel_decisions": [dict(item) for item in decisions],
        "intel_board": dict(intel_context.get("board_payload") or {}),
        "macro_snapshot_raw": dict(intel_context.get("macro_snapshot") or {}),
        "etf_snapshot_raw": dict(intel_context.get("etf_snapshot") or {}),
        **dict(extra or {}),
    }


def macro_score(snapshot: Mapping[str, Any] | None) -> tuple[float, list[dict[str, Any]]]:
    if not snapshot:
        return 0.0, []
    score = 0.0
    observations: list[dict[str, Any]] = []

    pizza = snapshot.get("pizza_index")
    if isinstance(pizza, Mapping) and not pizza.get("error"):
        interpretation = str(pizza.get("interpretation") or "normal")
        delta = -1.0 if interpretation == "elevated" else (0.5 if interpretation == "low" else 0.0)
        score += delta
        observations.append(
            {
                "source": "pizza_index",
                "freshness": str(snapshot.get("generated_at") or pizza.get("fetched_at") or ""),
                "summary": f"披萨指数 {pizza.get('value')} ({interpretation})",
                "bias": round(delta, 2),
            }
        )

    treasury = snapshot.get("treasury_yield")
    if isinstance(treasury, Mapping) and not treasury.get("error"):
        signal = str(treasury.get("signal") or "neutral")
        delta = 1.0 if signal == "bullish_tech" else (-1.0 if signal == "bearish_tech" else 0.0)
        score += delta
        observations.append(
            {
                "source": "treasury_yield",
                "freshness": str(treasury.get("fetched_at") or ""),
                "summary": str(treasury.get("interpretation") or signal),
                "bias": round(delta, 2),
            }
        )

    polymarket = snapshot.get("polymarket")
    if isinstance(polymarket, Mapping) and not polymarket.get("error"):
        markets = list(polymarket.get("markets") or [])
        market_bias = 0.0
        risky_keywords = ("recession", "tariff", "inflation")
        positive_keywords = ("rate", "cut", "pause")
        for item in markets[:5]:
            question = str(item.get("question") or "").lower()
            probability = safe_float(item.get("yes_probability"))
            if probability <= 0:
                continue
            if any(token in question for token in risky_keywords):
                market_bias -= probability
            elif any(token in question for token in positive_keywords):
                market_bias += probability * 0.6
        score += clamp(market_bias, -1.5, 1.5)
        observations.append(
            {
                "source": "polymarket",
                "freshness": str(polymarket.get("fetched_at") or ""),
                "summary": f"Polymarket 市场 {len(markets)} 条",
                "bias": round(clamp(market_bias, -1.5, 1.5), 2),
            }
        )
    return round(score, 2), observations


def etf_observation(snapshot: Mapping[str, Any] | None) -> tuple[float, dict[str, Any] | None]:
    if not snapshot or snapshot.get("error"):
        return 0.0, None
    signal = str(snapshot.get("signal") or "neutral")
    if signal == "national_team_inflow":
        bias = 2.0
    elif signal == "national_team_outflow":
        bias = -2.0
    else:
        bias = 0.0
    return round(bias, 2), {
        "source": "sse_etf_tracker",
        "freshness": str(snapshot.get("fetched_at") or snapshot.get("stat_date") or ""),
        "summary": (
            f"{snapshot.get('stat_date')} ETF 合计 {float(snapshot.get('total_volume') or 0.0):.2f} 万份，"
            f"日变动 {float(snapshot.get('total_delta') or 0.0):+.2f} 万份"
        ),
        "bias": round(bias, 2),
    }
