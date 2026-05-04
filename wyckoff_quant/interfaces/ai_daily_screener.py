"""
每日选股 Agent 稳定接口。

提供：
  - run_daily_screener()  — 执行选股并返回结构化结果 + 格式化文本
  - format_result()       — 将结果 dict 格式化为飞书推送文本
  - send_screener_result() — 执行选股并推送到飞书群

触发方式：
  - CLI：python wyckoff_quant/scripts/daily_screener.py [--send] [--force]
  - OpenClaw：通过飞书 slash command / scheduled trigger 调用 CLI
"""
from __future__ import annotations

import copy
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DAILY_SCREENER_CACHE_DIRNAME = "daily_screener"
DAILY_SCREENER_CACHE_LATEST = "latest.json"
INCOMPLETE_WARNING_KEYWORDS = (
    "市场快照暂时获取失败",
    "缺少全市场市值快照",
    "交互快速模式",
)


# ─────────────────────────────────────────────────────────────────────────────
# 公开接口
# ─────────────────────────────────────────────────────────────────────────────

def run_daily_screener(
    runtime_root: str | Path | None = None,
    force_screen: bool = False,
    skip_market_snapshot: bool = False,
    method_b_enabled: bool = True,
) -> dict[str, Any]:
    """执行每日选股，返回结构化结果。

    Args:
        runtime_root:  wyckoff-quant runtime 目录，默认自动推断。
        force_screen:  为 True 时即使大盘不满足也继续选（结果会注明警告）。

    Returns:
        与 DailyScreenerAgent.run() 相同的结构化字典，额外附加：
          "formatted_text": 格式化好的飞书推送文本（str）
    """
    from wyckoff_quant.agents.daily_screener_agent import DailyScreenerAgent

    agent = DailyScreenerAgent(
        runtime_root=runtime_root,
        force_screen=force_screen,
        skip_market_snapshot=skip_market_snapshot,
        method_b_enabled=method_b_enabled,
    )
    result = agent.run()
    result["force_requested"] = force_screen
    result["skip_market_snapshot"] = skip_market_snapshot
    result["method_b_enabled"] = method_b_enabled
    result["result_mode"] = "quick" if (skip_market_snapshot or not method_b_enabled) else "full"
    result["formatted_text"] = format_result(result)
    return result


def load_cached_daily_screener(
    runtime_root: str | Path | None = None,
    trade_date: str | None = None,
    force_screen: bool | None = None,
) -> dict[str, Any] | None:
    """加载预计算的每日选股结果。

    force_screen:
        - None  -> 保留缓存内原始 force_screen 语义
        - True  -> 若 market_ok=False，则按强制选股模式渲染
        - False -> 若 market_ok=False，则按大盘门槛模式渲染
    """
    cache_dir = get_daily_screener_cache_dir(runtime_root)
    cache_path = cache_dir / (f"{trade_date}.json" if trade_date else DAILY_SCREENER_CACHE_LATEST)
    if not cache_path.exists():
        return None

    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("读取每日选股缓存失败 %s: %s", cache_path, exc)
        return None

    if not isinstance(payload, dict):
        return None

    result = copy.deepcopy(payload)
    if force_screen is not None:
        market_ok = bool(result.get("market_ok"))
        result["force_requested"] = force_screen
        result["force_screen"] = bool(force_screen and not market_ok)
    result["formatted_text"] = format_result(result)
    return result


def write_cached_daily_screener(
    result: dict[str, Any],
    runtime_root: str | Path | None = None,
) -> Path:
    """将每日选股结果按交易日落盘，并刷新 latest。"""
    trade_date = result.get("trade_date")
    if not trade_date:
        raise ValueError("缺少 trade_date，无法写入每日选股缓存")

    payload = copy.deepcopy(result)
    payload["cache_written_at"] = datetime.now().isoformat(timespec="seconds")
    payload["cache_kind"] = "full"

    cache_dir = get_daily_screener_cache_dir(runtime_root)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dated_path = cache_dir / f"{trade_date}.json"
    latest_path = cache_dir / DAILY_SCREENER_CACHE_LATEST
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    dated_path.write_text(text, encoding="utf-8")
    latest_path.write_text(text, encoding="utf-8")
    return dated_path


def is_complete_daily_screener_result(result: dict[str, Any]) -> bool:
    """判断结果是否适合当作“完整离线结果”缓存。"""
    if result.get("error"):
        return False

    if result.get("skip_market_snapshot"):
        return False

    if not result.get("method_b_enabled", True):
        return False

    breadth = result.get("market_breadth")
    if not isinstance(breadth, dict) or not breadth:
        return False

    warnings = result.get("warnings") or []
    if not isinstance(warnings, list):
        return False
    if any(any(keyword in warning for keyword in INCOMPLETE_WARNING_KEYWORDS) for warning in warnings):
        return False

    return True


def get_daily_screener_cache_dir(runtime_root: str | Path | None = None) -> Path:
    runtime_root = _resolve_runtime_root(runtime_root)
    return runtime_root / "reports" / DAILY_SCREENER_CACHE_DIRNAME


def format_result(result: dict[str, Any]) -> str:
    """将选股结果 dict 转换为格式化的推送文本。"""
    lines: list[str] = []

    # 头部
    trade_date = result.get("trade_date") or "未知日期"
    lines.append(f"📅 每日选股报告 · {trade_date}")
    lines.append("═" * 36)

    error = result.get("error")
    if error:
        lines.append(f"❌ 选股异常：{error}")
        return "\n".join(lines)

    warnings: list[str] = result.get("warnings") or []
    for warning in warnings:
        lines.append(f"⚠️ {warning}")

    # 大盘状态
    breadth = result.get("market_breadth") or {}
    up = breadth.get("up", 0)
    down = breadth.get("down", 0)
    flat = breadth.get("flat", 0)
    market_ok = result.get("market_ok", False)
    force_flag = result.get("force_screen", False)

    if not breadth:
        lines.append("⚠️ 大盘统计暂不可用，本次已直接执行选股。")
    elif market_ok:
        lines.append(f"✅ 大盘：上涨 {up} 家 | 下跌 {down} 家 | 平盘 {flat} 家")
    else:
        lines.append(f"🚫 大盘上涨仅 {up} 家（<3000），不满足选股条件")
        if not force_flag:
            lines.append("今日暂不操作。")
            return "\n".join(lines)
        else:
            lines.append("⚠️ 强制选股模式：以下结果仅供参考，大盘条件未满足！")

    combined: list[dict] = result.get("combined") or []
    if not combined:
        lines.append("\n今日无符合条件的候选股票。")
        return "\n".join(lines)

    action_summary = result.get("action_summary") or _summarize_action_hints(combined)
    buy_count = int(action_summary.get("buy_at_open") or 0)
    review_count = int(action_summary.get("review_at_1000") or 0)
    observe_count = int(action_summary.get("observe") or 0)
    if buy_count or review_count or observe_count:
        lines.append(
            "\n分层："
            f"开盘优先 {buy_count} 只 | "
            f"10点复看 {review_count} 只 | "
            f"仅观察 {observe_count} 只"
        )

    lines.append(f"\n共 {len(combined)} 只候选股票：\n")

    for item in combined:
        lines.append(_format_stock(item))

    lines.append("\n" + "─" * 36)
    lines.append("📍 买入时机：等待早盘9:30-9:40或尾盘14:40-15:00买入信号")
    lines.append("⚠️ 以上仅为候选池，不构成直接买入建议")

    return "\n".join(lines)


def send_screener_result(
    runtime_root: str | Path | None = None,
    force_screen: bool = False,
    dry_run: bool = False,
    skip_market_snapshot: bool = False,
    method_b_enabled: bool = True,
) -> dict[str, Any]:
    """执行选股并推送到飞书群，返回选股结果 dict。

    Args:
        runtime_root:  wyckoff-quant runtime 目录。
        force_screen:  是否强制选股。
        dry_run:       为 True 时只打印文本不发送。
    """
    result = run_daily_screener(
        runtime_root=runtime_root,
        force_screen=force_screen,
        skip_market_snapshot=skip_market_snapshot,
        method_b_enabled=method_b_enabled,
    )
    text = result["formatted_text"]

    if dry_run:
        print(text)
        return result

    try:
        _send_to_feishu(text, runtime_root=runtime_root)
        result["sent"] = True
    except Exception as exc:
        log.warning(f"飞书推送失败: {exc}")
        result["sent"] = False
        result["send_error"] = str(exc)

    return result


# ─────────────────────────────────────────────────────────────────────────────
# 内部工具
# ─────────────────────────────────────────────────────────────────────────────

def _format_stock(item: dict[str, Any]) -> str:
    lines: list[str] = []
    code = item.get("code", "")
    method = item.get("trigger_method") or item.get("method", "?")
    action_label = item.get("action_label")
    refined_score = item.get("refined_score")
    selection_reason = item.get("selection_reason")
    risk_flags = item.get("risk_flags") or []
    lines.append("══════════════════════════════════════")
    header = f"📌 股票：{code}  |  触发方法：选股方法{method}"
    if action_label:
        header += f"  |  建议：{action_label}"
    lines.append(header)
    lines.append("──────────────────────────────────────")

    close = item.get("close")
    chg = item.get("change_pct")
    cap = item.get("market_cap_yi")
    vol_ratio = item.get("vol_ratio_60d")
    upper_shadow = item.get("upper_shadow_pct")
    lu_date = item.get("limit_up_date") or item.get("last_limit_up_date")
    lu_low = item.get("limit_up_low")
    rank_a = item.get("rank_a")

    parts: list[str] = []
    if close is not None:
        parts.append(f"当前价：{close}元")
    if chg is not None:
        parts.append(f"今日涨幅：{chg:+.2f}%")
    if cap is not None:
        parts.append(f"市值：{cap:.1f}亿")
    if vol_ratio is not None:
        parts.append(f"量比(60日)：{vol_ratio:.2f}")
    if upper_shadow is not None:
        rank_str = f"（排名第{rank_a}）" if rank_a else ""
        parts.append(f"上影线：{upper_shadow:.2f}%{rank_str}")
    if lu_date:
        parts.append(f"近期涨停日：{lu_date}")
    if lu_low is not None:
        parts.append(f"涨停日最低价：{lu_low}元")

    lines.append("📊 " + " | ".join(parts))
    if refined_score is not None or selection_reason:
        refine_parts: list[str] = []
        if refined_score is not None:
            refine_parts.append(f"精排分：{float(refined_score):.1f}")
        if selection_reason:
            refine_parts.append(f"理由：{selection_reason}")
        lines.append("🎯 " + " | ".join(refine_parts))
    if risk_flags:
        lines.append("⚠️ 风险：" + "；".join(str(item) for item in risk_flags[:3]))

    # 加分项
    stars: list[str] = item.get("stars") or []
    fires: list[str] = item.get("fires") or []
    all_tags = stars + fires
    if all_tags:
        lines.append("✅ 加分项：" + "  ".join(all_tags))

    star_count = item.get("star_count", len(stars))
    fire_count = item.get("fire_count", len(fires))
    score_str = (
        f"⭐×{star_count} + 🔥×{fire_count} = {star_count + fire_count} 分"
        if (star_count or fire_count)
        else "—"
    )
    lines.append(f"💡 综合评分：{score_str}")

    return "\n".join(lines)


def _send_to_feishu(text: str, runtime_root: str | Path | None = None) -> None:
    """通过 OpenClaw 推送文本到飞书群。"""
    if runtime_root is None:
        runtime_root = Path(__file__).resolve().parents[2] / "runtime"
    runtime_root = Path(runtime_root)

    # 复用现有群目标配置
    target_cfg = runtime_root / "openclaw_group_target.json"
    if not target_cfg.exists():
        raise RuntimeError(
            f"未找到群目标配置：{target_cfg}\n"
            "请先创建该文件，参考 openclaw_group_notifier.py 中的格式说明。"
        )

    cfg = json.loads(target_cfg.read_text(encoding="utf-8"))
    group_id = cfg.get("group_id") or cfg.get("chat_id")
    if not group_id:
        raise RuntimeError("openclaw_group_target.json 中缺少 group_id / chat_id 字段")

    # 调用 OpenClaw CLI 推送
    import subprocess
    result = subprocess.run(
        ["openclaw", "message", "send", "--chat-id", group_id, "--text", text],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"OpenClaw 推送失败（returncode={result.returncode}）：{result.stderr.strip()}"
        )


def _resolve_runtime_root(runtime_root: str | Path | None = None) -> Path:
    if runtime_root is None:
        runtime_root = Path(__file__).resolve().parents[2] / "runtime"
    return Path(runtime_root)


def _summarize_action_hints(candidates: list[dict[str, Any]]) -> dict[str, int]:
    summary = {
        "buy_at_open": 0,
        "review_at_1000": 0,
        "observe": 0,
        "unclassified": 0,
    }
    for item in candidates:
        action_hint = str(item.get("action_hint") or "")
        if action_hint in summary:
            summary[action_hint] += 1
        else:
            summary["unclassified"] += 1
    return summary


__all__ = [
    "run_daily_screener",
    "load_cached_daily_screener",
    "write_cached_daily_screener",
    "is_complete_daily_screener_result",
    "get_daily_screener_cache_dir",
    "format_result",
    "send_screener_result",
]
