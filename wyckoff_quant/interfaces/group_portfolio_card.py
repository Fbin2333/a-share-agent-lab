"""
群内持仓总览图。

设计目标：
- 只从模拟盘黑箱读取状态，不读取群历史
- 生成一张中文 PNG 总览卡片，供群里做阶段后整理
- 输出写到公共 reports 目录，不写回任何 agent 私有目录
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH, PaperTradingEngine
from wyckoff_quant.core.paper_trading_reporting import (
    DEFAULT_FIXED_PRINCIPAL,
    build_book_reporting,
    build_strategy_reporting,
    safe_float,
)
from wyckoff_quant.interfaces.openclaw_group_notifier import AGENT_DISPLAY, PHASE_LABELS


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime" / "selection_agents"
DEFAULT_REPORTS_ROOT = REPO_ROOT / "runtime" / "reports" / "group_portfolio_cards"
DEFAULT_PERFORMANCE_ROOT = REPO_ROOT / "runtime" / "performance"
SVG_FONT_STACK = "'Hiragino Sans GB','PingFang SC','STHeiti','Helvetica Neue',sans-serif"
SVG_MONO_STACK = "'SF Mono','Menlo','Monaco',monospace"
SWIFT_RENDERER = REPO_ROOT / "wyckoff_quant" / "scripts" / "render_group_portfolio_card.swift"
PLACEHOLDER_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4////fwAJ+wP+oOtS5QAAAABJRU5ErkJggg=="
)


def _money(value: Any) -> str:
    return f"{safe_float(value):,.2f}"


def _pct(value: Any) -> str:
    return f"{safe_float(value):+.2f}%"


def _money_with_sign(value: Any) -> str:
    return f"{safe_float(value):+,.2f}"


def _trim(text: Any, limit: int = 22) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _value_color(value: float) -> str:
    if value > 0:
        return "#b42318"
    if value < 0:
        return "#175cd3"
    return "#344054"


class GroupPortfolioCardReporter:
    def __init__(
        self,
        *,
        engine: PaperTradingEngine | None = None,
        state_path: str | Path = DEFAULT_STATE_PATH,
        performance_root: str | Path = DEFAULT_PERFORMANCE_ROOT,
        reports_root: str | Path = DEFAULT_REPORTS_ROOT,
        fixed_principal: float = DEFAULT_FIXED_PRINCIPAL,
    ) -> None:
        self.engine = engine or PaperTradingEngine(state_path=state_path)
        self.performance_root = Path(performance_root)
        self.reports_root = Path(reports_root)
        self.fixed_principal = float(fixed_principal)

    def generate(self, *, trade_date: str, phase: str) -> dict[str, Any]:
        generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        snapshot = self._build_snapshot(trade_date=trade_date, phase=phase, generated_at=generated_at)

        phase_dir = self.reports_root / trade_date
        phase_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = phase_dir / f"{phase}.json"
        image_path = phase_dir / f"{phase}.png"

        manifest_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._render_png(snapshot, image_path)

        snapshot["manifest_path"] = str(manifest_path)
        snapshot["image_path"] = str(image_path)
        return snapshot

    def _build_snapshot(
        self,
        *,
        trade_date: str,
        phase: str,
        generated_at: str,
    ) -> dict[str, Any]:
        status = self.engine.handle_command({"action": "status"})
        leaderboard = list(status.get("leaderboard") or [])
        strategies: list[dict[str, Any]] = []
        for item in leaderboard:
            agent_id = str(item.get("strategy_id") or "")
            if not agent_id:
                continue
            detail = self.engine.handle_command({"action": "status", "strategy_id": agent_id})
            strategy = dict(detail.get("strategy") or {})
            reporting = build_strategy_reporting(
                strategy,
                trade_date=trade_date,
                performance_root=self.performance_root,
                fixed_principal=self.fixed_principal,
            )
            display = dict(AGENT_DISPLAY.get(agent_id) or {})
            reporting.update(
                {
                    "agent_id": agent_id,
                    "codename": display.get("codename") or strategy.get("display_name") or agent_id,
                    "strategy_name": display.get("strategy_name") or strategy.get("display_name") or agent_id,
                }
            )
            strategies.append(reporting)

        book = build_book_reporting(strategies, fixed_principal=self.fixed_principal)
        phase_label = PHASE_LABELS.get(phase, phase or "未知阶段")
        summary_text = (
            f"持仓总览 | {trade_date} | {phase_label} | "
            f"总资产 {_money(book['equity'])} | "
            f"总盈亏 {_money_with_sign(book['total_pnl'])} | "
            f"相对本金 {_pct(book['principal_return_pct'])}"
        )
        return {
            "kind": "group_portfolio_card",
            "trade_date": trade_date,
            "phase": phase,
            "phase_label": phase_label,
            "generated_at": generated_at,
            "fixed_principal": self.fixed_principal,
            "summary_text": summary_text,
            "book": book,
            "strategies": strategies,
        }

    def _render_png(self, snapshot: dict[str, Any], image_path: Path) -> None:
        image_path.parent.mkdir(parents=True, exist_ok=True)
        swift_error: str | None = None
        if SWIFT_RENDERER.exists():
            try:
                with tempfile.TemporaryDirectory() as tmpdir:
                    manifest_path = Path(tmpdir) / "snapshot.json"
                    manifest_path.write_text(
                        json.dumps(snapshot, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    result = subprocess.run(
                        [
                            "/usr/bin/swift",
                            str(SWIFT_RENDERER),
                            str(manifest_path),
                            str(image_path),
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=4,
                    )
                    if result.returncode == 0 and image_path.exists():
                        return
                    swift_error = result.stderr.strip() or result.stdout.strip() or "swift renderer failed"
            except subprocess.TimeoutExpired:
                swift_error = "swift renderer timeout"

        svg_text = self._build_svg(snapshot)
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_root = Path(tmpdir)
            svg_path = temp_root / "portfolio.svg"
            svg_path.write_text(svg_text, encoding="utf-8")
            command = [
                "/usr/bin/qlmanage",
                "-t",
                "-s",
                "1800",
                "-o",
                str(temp_root),
                str(svg_path),
            ]
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode != 0:
                detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
                if swift_error:
                    detail = f"swift={swift_error}; qlmanage={detail}"
                raise RuntimeError("渲染总览图失败: " + detail)
            rendered = temp_root / "portfolio.svg.png"
            if not rendered.exists():
                raise FileNotFoundError(f"未找到渲染输出: {rendered}")
            shutil.move(str(rendered), image_path)

    def _build_svg(self, snapshot: dict[str, Any]) -> str:
        strategies = list(snapshot.get("strategies") or [])
        width = 1320
        margin = 32
        gap = 18
        title_height = 118
        overview_height = 160
        card_width = width - margin * 2

        strategy_heights = []
        for strategy in strategies:
            positions = list(strategy.get("positions") or [])
            strategy_heights.append(182 + max(len(positions), 1) * 34)
        total_height = title_height + overview_height + margin * 2 + gap
        total_height += sum(strategy_heights) + gap * max(len(strategy_heights) - 1, 0)
        total_height += margin

        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{total_height}" viewBox="0 0 {width} {total_height}">',
            "<defs>",
            '<linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">',
            '<stop offset="0%" stop-color="#f8fafc"/>',
            '<stop offset="100%" stop-color="#eef2ff"/>',
            "</linearGradient>",
            '<filter id="shadow" x="-20%" y="-20%" width="140%" height="140%">',
            '<feDropShadow dx="0" dy="10" stdDeviation="18" flood-color="#101828" flood-opacity="0.10"/>',
            "</filter>",
            "</defs>",
            f'<rect width="{width}" height="{total_height}" fill="url(#bg)"/>',
        ]

        y = margin
        parts.extend(
            [
                f'<text x="{margin}" y="{y + 38}" font-family="{SVG_FONT_STACK}" font-size="34" font-weight="700" fill="#101828">主策略持仓总览</text>',
                f'<text x="{margin}" y="{y + 72}" font-family="{SVG_FONT_STACK}" font-size="18" fill="#475467">交易日 {escape(str(snapshot["trade_date"]))} · {escape(str(snapshot["phase_label"]))} · 生成于 {escape(str(snapshot["generated_at"]))}</text>',
                f'<text x="{margin}" y="{y + 100}" font-family="{SVG_FONT_STACK}" font-size="16" fill="#667085">说明：此图只供群内整理展示，不回灌任何 agent 黑箱输入。</text>',
            ]
        )
        y += title_height

        book = dict(snapshot.get("book") or {})
        parts.extend(
            [
                f'<g filter="url(#shadow)"><rect x="{margin}" y="{y}" rx="24" ry="24" width="{card_width}" height="{overview_height}" fill="#ffffff"/></g>',
                f'<text x="{margin + 28}" y="{y + 42}" font-family="{SVG_FONT_STACK}" font-size="24" font-weight="700" fill="#101828">阶段总览</text>',
                f'<text x="{margin + 28}" y="{y + 78}" font-family="{SVG_FONT_STACK}" font-size="18" fill="#344054">策略数 {int(book.get("strategy_count") or 0)} | 总本金 {_money(book.get("principal_total"))}</text>',
            ]
        )
        overview_items = [
            ("总资产", _money(book.get("equity")), "#101828"),
            ("总盈亏", _money_with_sign(book.get("total_pnl")), _value_color(safe_float(book.get("total_pnl")))),
            ("相对本金", _pct(book.get("principal_return_pct")), _value_color(safe_float(book.get("principal_return_pct")))),
            ("当日盈亏", _money_with_sign(book.get("daily_pnl")), _value_color(safe_float(book.get("daily_pnl")))),
        ]
        for index, (label, value, color) in enumerate(overview_items):
            x = margin + 28 + index * 300
            parts.append(
                f'<text x="{x}" y="{y + 116}" font-family="{SVG_FONT_STACK}" font-size="16" fill="#667085">{label}</text>'
            )
            parts.append(
                f'<text x="{x}" y="{y + 146}" font-family="{SVG_MONO_STACK}" font-size="26" font-weight="700" fill="{color}">{escape(value)}</text>'
            )
        y += overview_height + gap

        for strategy, card_height in zip(strategies, strategy_heights):
            parts.extend(self._build_strategy_card(strategy, x=margin, y=y, width=card_width, height=card_height))
            y += card_height + gap

        parts.append("</svg>")
        return "\n".join(parts)

    def _build_strategy_card(
        self,
        strategy: dict[str, Any],
        *,
        x: int,
        y: int,
        width: int,
        height: int,
    ) -> list[str]:
        parts = [
            f'<g filter="url(#shadow)"><rect x="{x}" y="{y}" rx="22" ry="22" width="{width}" height="{height}" fill="#ffffff"/></g>',
            f'<text x="{x + 24}" y="{y + 38}" font-family="{SVG_FONT_STACK}" font-size="26" font-weight="700" fill="#101828">{escape(str(strategy["codename"]))}</text>',
            f'<text x="{x + 24}" y="{y + 66}" font-family="{SVG_FONT_STACK}" font-size="16" fill="#475467">{escape(str(strategy["strategy_name"]))} · {escape(str(strategy["agent_id"]))}</text>',
        ]

        top_metrics = [
            ("持仓市值", _money(strategy.get("market_value")), "#101828"),
            ("可用资金", _money(strategy.get("cash")), "#101828"),
            ("总盈亏", _money_with_sign(strategy.get("total_pnl")), _value_color(safe_float(strategy.get("total_pnl")))),
            ("盈利率", _pct(strategy.get("principal_return_pct")), _value_color(safe_float(strategy.get("principal_return_pct")))),
            ("当日盈亏", _money_with_sign(strategy.get("daily_pnl")), _value_color(safe_float(strategy.get("daily_pnl")))),
        ]
        for index, (label, value, color) in enumerate(top_metrics):
            metric_x = x + 24 + index * 240
            parts.append(
                f'<text x="{metric_x}" y="{y + 102}" font-family="{SVG_FONT_STACK}" font-size="15" fill="#667085">{label}</text>'
            )
            parts.append(
                f'<text x="{metric_x}" y="{y + 130}" font-family="{SVG_MONO_STACK}" font-size="21" font-weight="700" fill="{color}">{escape(value)}</text>'
            )
        note = str(strategy.get("daily_pnl_note") or "")
        if note:
            parts.append(
                f'<text x="{x + 24}" y="{y + 156}" font-family="{SVG_FONT_STACK}" font-size="14" fill="#667085">{escape(note)}</text>'
            )

        header_y = y + 188
        parts.extend(
            [
                f'<line x1="{x + 24}" y1="{header_y - 14}" x2="{x + width - 24}" y2="{header_y - 14}" stroke="#eaecf0" stroke-width="1"/>',
                f'<text x="{x + 24}" y="{header_y}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">代码 / 名称</text>',
                f'<text x="{x + 300}" y="{header_y}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">持仓 / 可卖</text>',
                f'<text x="{x + 560}" y="{header_y}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">成本 / 现价</text>',
                f'<text x="{x + 850}" y="{header_y}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">浮盈亏 / 比例</text>',
            ]
        )

        positions = list(strategy.get("positions") or [])
        if not positions:
            parts.append(
                f'<text x="{x + 24}" y="{header_y + 32}" font-family="{SVG_FONT_STACK}" font-size="16" fill="#98a2b3">当前空仓</text>'
            )
            return parts

        for index, item in enumerate(positions, start=1):
            row_y = header_y + index * 32
            unrealized = safe_float(item.get("unrealized_pnl"))
            blocked = int(item.get("t1_blocked_quantity") or 0)
            qty_text = f"{int(item.get('quantity') or 0)} / {int(item.get('sellable_quantity') or 0)}"
            if blocked > 0:
                qty_text += f" | 冻结 {blocked}"
            parts.extend(
                [
                    f'<text x="{x + 24}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{escape(_trim(item.get("symbol"), 16))}</text>',
                    f'<text x="{x + 150}" y="{row_y}" font-family="{SVG_FONT_STACK}" font-size="15" fill="#344054">{escape(_trim(item.get("name"), 14) or "-")}</text>',
                    f'<text x="{x + 300}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{escape(qty_text)}</text>',
                    f'<text x="{x + 560}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{escape(_money(item.get("avg_cost")))} / {escape(_money(item.get("latest_price")))}</text>',
                    f'<text x="{x + 850}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="{_value_color(unrealized)}">{escape(_money_with_sign(unrealized))} / {escape(_pct(item.get("unrealized_return_pct")))}</text>',
                ]
            )
        return parts


class AgentPortfolioCardReporter:
    def __init__(
        self,
        *,
        engine: PaperTradingEngine | None = None,
        state_path: str | Path = DEFAULT_STATE_PATH,
        performance_root: str | Path = DEFAULT_PERFORMANCE_ROOT,
        reports_root: str | Path = REPO_ROOT / "runtime" / "reports" / "agent_portfolio_cards",
        fixed_principal: float = DEFAULT_FIXED_PRINCIPAL,
        league: Any | None = None,
    ) -> None:
        self.engine = engine or PaperTradingEngine(state_path=state_path)
        self.performance_root = Path(performance_root)
        self.reports_root = Path(reports_root)
        self.fixed_principal = float(fixed_principal)
        self.league = league

    def generate(
        self,
        *,
        trade_date: str,
        phase: str,
        agent_id: str,
        actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        snapshot = self._build_snapshot(
            trade_date=trade_date,
            phase=phase,
            agent_id=agent_id,
            generated_at=generated_at,
            actions=actions,
        )
        phase_dir = self.reports_root / trade_date / phase
        phase_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = phase_dir / f"{agent_id}.json"
        image_path = phase_dir / f"{agent_id}.png"
        manifest_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._render_png(snapshot, image_path)
        snapshot["manifest_path"] = str(manifest_path)
        snapshot["image_path"] = str(image_path)
        return snapshot

    def _build_snapshot(
        self,
        *,
        trade_date: str,
        phase: str,
        agent_id: str,
        generated_at: str,
        actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        detail = self.engine.handle_command({"action": "status", "strategy_id": agent_id})
        strategy = dict(detail.get("strategy") or {})
        reporting = build_strategy_reporting(
            strategy,
            trade_date=trade_date,
            performance_root=self.performance_root,
            fixed_principal=self.fixed_principal,
        )
        display = dict(AGENT_DISPLAY.get(agent_id) or {})
        reporting.update(
            {
                "agent_id": agent_id,
                "codename": display.get("codename") or strategy.get("display_name") or agent_id,
                "strategy_name": display.get("strategy_name") or strategy.get("display_name") or agent_id,
            }
        )
        exploration = self._build_exploration_snapshot(agent_id=agent_id, strategy_reporting=reporting)
        action_rows = [self._normalize_action(item) for item in actions]
        summary_text = (
            f"{reporting['codename']} | 总资产 {_money(reporting.get('equity'))} | "
            f"总盈亏 {_money_with_sign(reporting.get('total_pnl'))}"
        )
        return {
            "kind": "agent_portfolio_card",
            "trade_date": trade_date,
            "phase": phase,
            "phase_label": PHASE_LABELS.get(phase, phase or "未知阶段"),
            "generated_at": generated_at,
            "agent_id": agent_id,
            "summary_text": summary_text,
            "strategy": reporting,
            "exploration": exploration,
            "actions": action_rows,
        }

    def _build_exploration_snapshot(
        self,
        *,
        agent_id: str,
        strategy_reporting: dict[str, Any],
    ) -> dict[str, Any]:
        if self.league is None:
            return {
                "available": False,
                "base_capital": 50_000.0,
                "total_pnl": 0.0,
                "positions": [],
            }
        try:
            ledger = dict(self.league.get_exploration_ledger(agent_id) or {})
            positions = list(self.league._load_positions(agent_id) or [])  # noqa: SLF001
        except Exception:
            return {
                "available": False,
                "base_capital": 50_000.0,
                "total_pnl": 0.0,
                "positions": [],
            }

        price_map = {
            str(item.get("symbol") or ""): safe_float(item.get("latest_price"), safe_float(item.get("avg_cost")))
            for item in strategy_reporting.get("positions") or []
        }
        rows: list[dict[str, Any]] = []
        unrealized_total = 0.0
        for item in positions:
            symbol = str(item.get("symbol") or "")
            buy_price = safe_float(item.get("buy_price"))
            current_price = price_map.get(symbol, buy_price)
            shares = int(item.get("shares") or 0)
            unrealized = round((current_price - buy_price) * shares, 2)
            unrealized_total += unrealized
            rows.append(
                {
                    "symbol": symbol,
                    "shares": shares,
                    "buy_price": round(buy_price, 4),
                    "current_price": round(current_price, 4),
                    "unrealized_pnl": unrealized,
                }
            )
        realized = safe_float(ledger.get("realized_pnl"))
        return {
            "available": True,
            "base_capital": safe_float(ledger.get("exploration_base"), 50_000.0),
            "realized_pnl": round(realized, 2),
            "unrealized_pnl": round(unrealized_total, 2),
            "total_pnl": round(realized + unrealized_total, 2),
            "last_claim_method_id": str(ledger.get("last_claim_method_id") or ""),
            "positions": rows,
        }

    def _normalize_action(self, action: dict[str, Any]) -> dict[str, Any]:
        order = dict(action.get("order") or {})
        symbol = str(order.get("symbol") or action.get("symbol") or "")
        return {
            "op": str(action.get("op") or ""),
            "symbol": symbol,
            "code": str(order.get("code") or symbol.replace(".SH", "").replace(".SZ", "")),
            "name": str(order.get("name") or ""),
            "quantity": int(order.get("quantity") or 0),
            "fill_price": safe_float(order.get("fill_price")),
        }

    def _render_png(self, snapshot: dict[str, Any], image_path: Path) -> None:
        image_path.parent.mkdir(parents=True, exist_ok=True)
        svg_text = self._build_svg(snapshot)
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_root = Path(tmpdir)
            svg_path = temp_root / "agent_portfolio.svg"
            svg_path.write_text(svg_text, encoding="utf-8")
            command = [
                "/usr/bin/qlmanage",
                "-t",
                "-s",
                "1600",
                "-o",
                str(temp_root),
                str(svg_path),
            ]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            if result.returncode != 0:
                image_path.write_bytes(PLACEHOLDER_PNG)
                return
            rendered = temp_root / "agent_portfolio.svg.png"
            if not rendered.exists():
                image_path.write_bytes(PLACEHOLDER_PNG)
                return
            shutil.move(str(rendered), image_path)

    def _build_svg(self, snapshot: dict[str, Any]) -> str:
        width = 1120
        margin = 28
        header_h = 110
        section_gap = 18
        actions = list(snapshot.get("actions") or [])
        strategy = dict(snapshot.get("strategy") or {})
        exploration = dict(snapshot.get("exploration") or {})
        main_positions = list(strategy.get("positions") or [])
        exp_positions = list(exploration.get("positions") or [])
        action_rows = max(len(actions), 1)
        main_rows = max(len(main_positions), 1)
        exp_rows = max(len(exp_positions), 1)
        action_h = 70 + action_rows * 28
        main_h = 180 + main_rows * 28
        exp_h = 140 + exp_rows * 28
        total_h = margin * 2 + header_h + action_h + main_h + exp_h + section_gap * 3
        canvas_h = max(total_h, width)

        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{canvas_h}" viewBox="0 0 {width} {canvas_h}">',
            "<defs>",
            '<linearGradient id="agentbg" x1="0%" y1="0%" x2="100%" y2="100%">',
            '<stop offset="0%" stop-color="#f8fafc"/>',
            '<stop offset="100%" stop-color="#eef2ff"/>',
            "</linearGradient>",
            '<filter id="shadow" x="-20%" y="-20%" width="140%" height="140%">',
            '<feDropShadow dx="0" dy="8" stdDeviation="14" flood-color="#101828" flood-opacity="0.10"/>',
            "</filter>",
            "</defs>",
            f'<rect width="{width}" height="{canvas_h}" fill="url(#agentbg)"/>',
        ]

        y = margin
        parts.extend(
            [
                f'<text x="{margin}" y="{y + 34}" font-family="{SVG_FONT_STACK}" font-size="30" font-weight="700" fill="#101828">{escape(str(strategy.get("codename") or snapshot.get("agent_id") or ""))}</text>',
                f'<text x="{margin}" y="{y + 62}" font-family="{SVG_FONT_STACK}" font-size="16" fill="#475467">生成于 {escape(str(snapshot.get("generated_at") or ""))}</text>',
            ]
        )
        metric_y = y + 92
        metrics = [
            ("可用资金", _money(strategy.get("cash")), "#101828"),
            ("持仓市值", _money(strategy.get("market_value")), "#101828"),
            ("总资产", _money(strategy.get("equity")), "#101828"),
            ("总盈亏", _money_with_sign(strategy.get("total_pnl")), _value_color(safe_float(strategy.get("total_pnl")))),
            ("收益率", _pct(strategy.get("principal_return_pct")), _value_color(safe_float(strategy.get("principal_return_pct")))),
        ]
        for index, (label, value, color) in enumerate(metrics):
            metric_x = margin + index * 210
            parts.append(f'<text x="{metric_x}" y="{metric_y}" font-family="{SVG_FONT_STACK}" font-size="14" fill="#667085">{label}</text>')
            parts.append(f'<text x="{metric_x}" y="{metric_y + 26}" font-family="{SVG_MONO_STACK}" font-size="22" font-weight="700" fill="{color}">{escape(value)}</text>')
        y += header_h + section_gap

        parts.extend(self._build_box(x=margin, y=y, width=width - margin * 2, height=action_h, title="本次动作"))
        if actions:
            for index, item in enumerate(actions, start=1):
                row_y = y + 64 + (index - 1) * 28
                side = "买入" if item.get("op") == "buy" else "卖出"
                text = f"{side} {item.get('code')}"
                if item.get("name"):
                    text += f" {item.get('name')}"
                if int(item.get("quantity") or 0) > 0:
                    text += f" {int(item.get('quantity') or 0)}股"
                if item.get("fill_price"):
                    text += f"，成交 {safe_float(item.get('fill_price')):.4f}"
                parts.append(f'<text x="{margin + 24}" y="{row_y}" font-family="{SVG_FONT_STACK}" font-size="18" fill="#101828">{escape(text)}</text>')
        else:
            parts.append(f'<text x="{margin + 24}" y="{y + 64}" font-family="{SVG_FONT_STACK}" font-size="18" fill="#98a2b3">本轮无成交</text>')
        y += action_h + section_gap

        parts.extend(self._build_box(x=margin, y=y, width=width - margin * 2, height=main_h, title="主池持仓"))
        parts.extend(
            [
                f'<text x="{margin + 24}" y="{y + 60}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">代码 / 名称</text>',
                f'<text x="{margin + 330}" y="{y + 60}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">持仓 / 可卖</text>',
                f'<text x="{margin + 520}" y="{y + 60}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">成本 / 现价</text>',
                f'<text x="{margin + 760}" y="{y + 60}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">浮盈亏</text>',
            ]
        )
        if main_positions:
            for index, item in enumerate(main_positions, start=1):
                row_y = y + 90 + (index - 1) * 28
                parts.append(f'<text x="{margin + 24}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{escape(str(item.get("symbol") or ""))}</text>')
                parts.append(f'<text x="{margin + 150}" y="{row_y}" font-family="{SVG_FONT_STACK}" font-size="15" fill="#344054">{escape(_trim(item.get("name"), 14) or "-")}</text>')
                parts.append(f'<text x="{margin + 330}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{int(item.get("quantity") or 0)} / {int(item.get("sellable_quantity") or 0)}</text>')
                parts.append(f'<text x="{margin + 520}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{_money(item.get("avg_cost"))} / {_money(item.get("latest_price"))}</text>')
                parts.append(f'<text x="{margin + 760}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="{_value_color(safe_float(item.get("unrealized_pnl")))}">{_money_with_sign(item.get("unrealized_pnl"))}</text>')
        else:
            parts.append(f'<text x="{margin + 24}" y="{y + 90}" font-family="{SVG_FONT_STACK}" font-size="18" fill="#98a2b3">当前空仓</text>')
        y += main_h + section_gap

        parts.extend(self._build_box(x=margin, y=y, width=width - margin * 2, height=exp_h, title="创新资金"))
        parts.append(
            f'<text x="{margin + 24}" y="{y + 54}" font-family="{SVG_FONT_STACK}" font-size="16" fill="#344054">'
            f'基准 50,000 | 当前累计收益 {escape(_money_with_sign(exploration.get("total_pnl")))}'
            f'</text>'
        )
        method_id = str(exploration.get("last_claim_method_id") or "").strip()
        if method_id:
            parts.append(f'<text x="{margin + 24}" y="{y + 80}" font-family="{SVG_FONT_STACK}" font-size="15" fill="#667085">最近方法: {escape(method_id)}</text>')
        if exp_positions:
            parts.extend(
                [
                    f'<text x="{margin + 24}" y="{y + 112}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">代码</text>',
                    f'<text x="{margin + 220}" y="{y + 112}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">股数</text>',
                    f'<text x="{margin + 360}" y="{y + 112}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">实验买入价</text>',
                    f'<text x="{margin + 560}" y="{y + 112}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">当前价</text>',
                    f'<text x="{margin + 760}" y="{y + 112}" font-family="{SVG_FONT_STACK}" font-size="14" font-weight="700" fill="#475467">浮盈亏</text>',
                ]
            )
            for index, item in enumerate(exp_positions, start=1):
                row_y = y + 140 + (index - 1) * 28
                parts.append(f'<text x="{margin + 24}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{escape(str(item.get("symbol") or ""))}</text>')
                parts.append(f'<text x="{margin + 220}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{int(item.get("shares") or 0)}</text>')
                parts.append(f'<text x="{margin + 360}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{_money(item.get("buy_price"))}</text>')
                parts.append(f'<text x="{margin + 560}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="#101828">{_money(item.get("current_price"))}</text>')
                parts.append(f'<text x="{margin + 760}" y="{row_y}" font-family="{SVG_MONO_STACK}" font-size="15" fill="{_value_color(safe_float(item.get("unrealized_pnl")))}">{_money_with_sign(item.get("unrealized_pnl"))}</text>')
        else:
            parts.append(f'<text x="{margin + 24}" y="{y + 118}" font-family="{SVG_FONT_STACK}" font-size="18" fill="#98a2b3">暂无创新仓位</text>')

        parts.append("</svg>")
        return "\n".join(parts)

    def _build_box(self, *, x: int, y: int, width: int, height: int, title: str) -> list[str]:
        return [
            f'<g filter="url(#shadow)"><rect x="{x}" y="{y}" rx="20" ry="20" width="{width}" height="{height}" fill="#ffffff"/></g>',
            f'<text x="{x + 24}" y="{y + 34}" font-family="{SVG_FONT_STACK}" font-size="22" font-weight="700" fill="#101828">{escape(title)}</text>',
        ]


__all__ = ["AgentPortfolioCardReporter", "GroupPortfolioCardReporter"]
