"""
本地模拟盘核心引擎。

特点：
- 每个策略独立账户，默认 10 万初始资金
- 只暴露统一命令接口给 AI，下单时实时抓价
- 本地 JSON 持久化，便于伪实盘连续跟踪
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

from wyckoff_quant.data.a_share_quote_provider import (
    QuoteProvider,
    build_default_quote_provider,
    normalize_a_share_symbol,
)
from wyckoff_quant.core.time_utils import a_share_market_guard_reason


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_PATH = REPO_ROOT / "runtime" / "paper_trading" / "state.json"
DEFAULT_INITIAL_CASH = 100_000.0
LEGACY_DEFAULT_MAX_POSITIONS = 5
DEFAULT_CONSTRAINTS = {
    "lot_size": 100,
    "max_positions": None,
    "max_single_position_pct": 0.35,
}
DEFAULT_PRICING = {
    "slippage_bps": 5.0,
    "buy_commission_rate": 0.0003,
    "sell_commission_rate": 0.0003,
    "stamp_tax_rate": 0.001,
    "min_commission": 5.0,
}


def _now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _money(value: Any) -> float:
    return round(float(value or 0.0), 2)


def _ratio(value: Any) -> float:
    return round(float(value or 0.0), 4)


def _non_empty_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _compact_mapping(value: dict[str, Any]) -> dict[str, Any]:
    return {key: item for key, item in value.items() if item is not None}


class PaperTradingEngine:
    _registry_lock = threading.Lock()
    _process_locks: dict[str, threading.Lock] = {}

    def __init__(
        self,
        *,
        state_path: str | Path = DEFAULT_STATE_PATH,
        quote_provider: QuoteProvider | None = None,
        now_provider: Callable[[], datetime] | None = None,
        enforce_fresh_quotes: bool = True,
        max_quote_age_minutes: float = 20.0,
    ) -> None:
        self.state_path = Path(state_path)
        self.quote_provider = quote_provider or build_default_quote_provider()
        self.now_provider = now_provider or (lambda: datetime.now().astimezone())
        self.enforce_fresh_quotes = enforce_fresh_quotes
        self.max_quote_age_minutes = float(max_quote_age_minutes)

    def handle_command(self, command: Mapping[str, Any]) -> dict[str, Any]:
        action = str(command.get("action") or "").strip().lower()
        if not action:
            raise ValueError("command.action 不能为空")

        if action in {"configure_strategy", "upsert_strategy", "buy", "sell"}:
            with self._state_lock(exclusive=True):
                state = self._load_state()
                if action in {"configure_strategy", "upsert_strategy"}:
                    payload = self._configure_strategy(state, command)
                elif action == "buy":
                    payload = self._execute_trade(state, command, side="buy")
                else:
                    payload = self._execute_trade(state, command, side="sell")
                self._save_state(state)
        elif action in {"status", "history"}:
            with self._state_lock(exclusive=False):
                state = self._load_state()
            if action == "status":
                payload = self._status(state, command)
            else:
                payload = self._history(state, command)
        else:
            raise ValueError(f"不支持的 action: {action}")

        return {
            "interface_version": "paper-trading-engine/v1",
            "action": action,
            "executed_at": self._now_iso(),
            "store_path": str(self.state_path),
            **payload,
        }

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            now = self._now_iso()
            return {
                "store_version": "paper-trading-store/v1",
                "created_at": now,
                "updated_at": now,
                "strategies": {},
            }
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save_state(self, state: dict[str, Any]) -> None:
        state["updated_at"] = self._now_iso()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp_fd, temp_path = tempfile.mkstemp(
            dir=str(self.state_path.parent),
            prefix=f".{self.state_path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(state, ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.state_path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    @classmethod
    def _get_process_lock(cls, state_path: Path) -> threading.Lock:
        key = str(state_path.resolve())
        with cls._registry_lock:
            lock = cls._process_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                cls._process_locks[key] = lock
            return lock

    @contextmanager
    def _state_lock(self, *, exclusive: bool):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        process_lock = self._get_process_lock(self.state_path)
        lock_path = self.state_path.with_name(f"{self.state_path.name}.lock")
        with process_lock:
            with lock_path.open("a+", encoding="utf-8") as handle:
                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(handle.fileno(), mode)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _configure_strategy(
        self,
        state: dict[str, Any],
        command: Mapping[str, Any],
    ) -> dict[str, Any]:
        strategy_id = str(command.get("strategy_id") or "").strip()
        if not strategy_id:
            raise ValueError("configure_strategy 需要 strategy_id")

        strategies = state["strategies"]
        existing = strategies.get(strategy_id)
        now = self._now_iso()

        if existing is None:
            initial_cash = float(command.get("initial_cash") or DEFAULT_INITIAL_CASH)
            strategy = {
                "strategy_id": strategy_id,
                "display_name": command.get("display_name") or strategy_id,
                "mechanism": command.get("mechanism") or "manual",
                "initial_cash": _money(initial_cash),
                "cash": _money(initial_cash),
                "realized_pnl": 0.0,
                "fees_paid": 0.0,
                "positions": {},
                "orders": [],
                "metadata": _non_empty_mapping(command.get("metadata")),
                "constraints": self._normalize_constraints(
                    {
                        **DEFAULT_CONSTRAINTS,
                        **self._extract_constraints(command),
                    }
                ),
                "pricing": {
                    **DEFAULT_PRICING,
                    **self._extract_pricing(command),
                },
                "created_at": now,
                "updated_at": now,
            }
            strategies[strategy_id] = strategy
        else:
            strategy = existing
            strategy["display_name"] = command.get("display_name") or strategy["display_name"]
            strategy["mechanism"] = command.get("mechanism") or strategy["mechanism"]
            strategy["metadata"] = {
                **strategy.get("metadata", {}),
                **_non_empty_mapping(command.get("metadata")),
            }
            raw_constraints = {
                **DEFAULT_CONSTRAINTS,
                **strategy.get("constraints", {}),
                **self._extract_constraints(command),
            }
            # 历史默认值是 5；本次规则改为默认不限仓，未显式配置时自动迁移。
            raw_max_positions = raw_constraints.get("max_positions")
            try:
                normalized_legacy_max = int(raw_max_positions) if raw_max_positions not in (None, "") else 0
            except (TypeError, ValueError):
                normalized_legacy_max = 0
            if (
                "max_positions" not in command
                and normalized_legacy_max == LEGACY_DEFAULT_MAX_POSITIONS
            ):
                raw_constraints["max_positions"] = None
            strategy["constraints"] = self._normalize_constraints(raw_constraints)
            strategy["pricing"] = {
                **DEFAULT_PRICING,
                **strategy.get("pricing", {}),
                **self._extract_pricing(command),
            }
            strategy["updated_at"] = now

        return {
            "strategy": self._build_strategy_snapshot(strategy),
        }

    def _execute_trade(
        self,
        state: dict[str, Any],
        command: Mapping[str, Any],
        *,
        side: str,
    ) -> dict[str, Any]:
        self._validate_market_session(side=side)
        strategy_id = str(command.get("strategy_id") or "").strip()
        strategy = self._require_strategy(state, strategy_id)
        symbol = self._get_symbol(command)
        code, exchange, normalized_symbol = normalize_a_share_symbol(symbol)

        quote_symbols = {normalized_symbol, *strategy["positions"].keys()}
        quote_map, quote_warnings = self._get_quotes(
            quote_symbols,
            allow_partial=True,
        )
        quote = quote_map.get(normalized_symbol)
        if quote is None:
            warning = next(
                (
                    item["error"]
                    for item in quote_warnings
                    if item["symbol"] == normalized_symbol
                ),
                "未获取到实时行情",
            )
            raise RuntimeError(f"无法获取 {normalized_symbol} 实时行情: {warning}")
        self._validate_trade_quote(quote)

        pricing = {
            **DEFAULT_PRICING,
            **strategy.get("pricing", {}),
        }
        constraints = {
            **DEFAULT_CONSTRAINTS,
            **strategy.get("constraints", {}),
        }

        fill_price = self._fill_price(
            float(quote["price"]),
            side=side,
            slippage_bps=float(pricing["slippage_bps"]),
        )

        if side == "buy":
            quantity = self._resolve_buy_quantity(
                command,
                fill_price=fill_price,
                strategy=strategy,
                pricing=pricing,
                lot_size=int(constraints["lot_size"]),
            )
        else:
            quantity = self._resolve_sell_quantity(
                command,
                strategy=strategy,
                symbol=normalized_symbol,
                lot_size=int(constraints["lot_size"]),
            )

        gross_amount = fill_price * quantity
        fees = self._calculate_fees(
            gross_amount,
            side=side,
            pricing=pricing,
        )

        if side == "buy":
            total_cost = gross_amount + fees["total"]
            if total_cost > float(strategy["cash"]) + 1e-6:
                raise ValueError(
                    f"现金不足，需 {total_cost:.2f}，当前仅有 {float(strategy['cash']):.2f}"
                )
            self._check_buy_constraints(
                strategy,
                symbol=normalized_symbol,
                quantity=quantity,
                fill_price=fill_price,
                total_fees=fees["total"],
                constraints=constraints,
                quote_map=quote_map,
            )
            order = self._apply_buy(
                strategy,
                quote=quote,
                symbol=normalized_symbol,
                code=code,
                exchange=exchange,
                quantity=quantity,
                fill_price=fill_price,
                gross_amount=gross_amount,
                fees=fees,
                note=command.get("note"),
            )
        else:
            order = self._apply_sell(
                strategy,
                quote=quote,
                symbol=normalized_symbol,
                quantity=quantity,
                fill_price=fill_price,
                gross_amount=gross_amount,
                fees=fees,
                note=command.get("note"),
            )

        strategy["updated_at"] = self._now_iso()
        refreshed_quotes, refreshed_quote_warnings = (
            self._get_quotes(
                strategy["positions"].keys(),
                allow_partial=True,
            )
            if strategy["positions"]
            else ({}, [])
        )
        return {
            "order": order,
            "strategy": self._build_strategy_snapshot(
                strategy,
                quote_map=refreshed_quotes,
                quote_warnings=refreshed_quote_warnings,
            ),
        }

    def _status(
        self,
        state: dict[str, Any],
        command: Mapping[str, Any],
    ) -> dict[str, Any]:
        strategy_id = str(command.get("strategy_id") or "").strip()
        if strategy_id:
            strategy = self._require_strategy(state, strategy_id)
            quote_map, quote_warnings = (
                self._get_quotes(
                    strategy["positions"].keys(),
                    allow_partial=True,
                )
                if strategy["positions"]
                else ({}, [])
            )
            return {
                "strategy": self._build_strategy_snapshot(
                    strategy,
                    quote_map=quote_map,
                    quote_warnings=quote_warnings,
                ),
            }

        quote_map, quote_warnings = self._get_quotes(
            self._collect_all_symbols(state),
            allow_partial=True,
        )
        leaderboard = [
            self._build_strategy_summary(
                strategy,
                quote_map=quote_map,
                quote_warnings=quote_warnings,
            )
            for strategy in state["strategies"].values()
        ]
        leaderboard.sort(
            key=lambda item: (
                -item["total_pnl"],
                -item["equity"],
                item["strategy_id"],
            )
        )
        return {
            "summary": self._build_book_summary(leaderboard),
            "leaderboard": leaderboard,
            "quote_warnings": quote_warnings,
        }

    def _history(
        self,
        state: dict[str, Any],
        command: Mapping[str, Any],
    ) -> dict[str, Any]:
        strategy = self._require_strategy(
            state,
            str(command.get("strategy_id") or "").strip(),
        )
        limit = int(command.get("limit") or 20)
        quote_map, quote_warnings = (
            self._get_quotes(
                strategy["positions"].keys(),
                allow_partial=True,
            )
            if strategy["positions"]
            else ({}, [])
        )
        orders = list(reversed(strategy.get("orders", [])))[:limit]
        return {
            "strategy": self._build_strategy_snapshot(
                strategy,
                quote_map=quote_map,
                quote_warnings=quote_warnings,
            ),
            "orders": orders,
        }

    def _require_strategy(self, state: dict[str, Any], strategy_id: str) -> dict[str, Any]:
        if not strategy_id:
            raise ValueError("需要 strategy_id")
        strategy = state["strategies"].get(strategy_id)
        if strategy is None:
            raise ValueError(f"未找到策略账户: {strategy_id}")
        return strategy

    def _get_symbol(self, command: Mapping[str, Any]) -> str:
        symbol = command.get("symbol") or command.get("code")
        if not symbol:
            raise ValueError("交易命令需要 symbol 或 code")
        return str(symbol)

    def _extract_constraints(self, command: Mapping[str, Any]) -> dict[str, Any]:
        constraints = _non_empty_mapping(command.get("constraints"))
        direct = _compact_mapping(
            {
                "lot_size": command.get("lot_size"),
                "max_positions": command.get("max_positions"),
                "max_single_position_pct": command.get("max_single_position_pct"),
            }
        )
        return {
            **constraints,
            **direct,
        }

    def _extract_pricing(self, command: Mapping[str, Any]) -> dict[str, Any]:
        pricing = _non_empty_mapping(command.get("pricing"))
        direct = _compact_mapping(
            {
                "slippage_bps": command.get("slippage_bps"),
                "buy_commission_rate": command.get("buy_commission_rate"),
                "sell_commission_rate": command.get("sell_commission_rate"),
                "stamp_tax_rate": command.get("stamp_tax_rate"),
                "min_commission": command.get("min_commission"),
            }
        )
        return {
            **pricing,
            **direct,
        }

    def _normalize_constraints(self, constraints: Mapping[str, Any]) -> dict[str, Any]:
        payload = {
            **DEFAULT_CONSTRAINTS,
            **dict(constraints or {}),
        }
        raw_max_positions = payload.get("max_positions")
        if raw_max_positions in (None, ""):
            payload["max_positions"] = None
        else:
            max_positions = int(raw_max_positions)
            payload["max_positions"] = max_positions if max_positions > 0 else None
        payload["lot_size"] = int(payload.get("lot_size") or DEFAULT_CONSTRAINTS["lot_size"])
        payload["max_single_position_pct"] = float(
            payload.get("max_single_position_pct")
            or DEFAULT_CONSTRAINTS["max_single_position_pct"]
        )
        return payload

    def _collect_all_symbols(self, state: dict[str, Any]) -> list[str]:
        symbols: set[str] = set()
        for strategy in state["strategies"].values():
            symbols.update(strategy.get("positions", {}).keys())
        return sorted(symbols)

    def _get_quotes(
        self,
        symbols: Any,
        *,
        allow_partial: bool = False,
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
        normalized = list(
            dict.fromkeys(normalize_a_share_symbol(symbol)[2] for symbol in symbols)
        )
        if not normalized:
            return {}, []
        if not allow_partial:
            return self.quote_provider.get_quotes(normalized), []

        try:
            return self.quote_provider.get_quotes(normalized), []
        except Exception:
            quotes: dict[str, dict[str, Any]] = {}
            warnings: list[dict[str, str]] = []
            for symbol in normalized:
                try:
                    quotes.update(self.quote_provider.get_quotes([symbol]))
                except Exception as exc:
                    warnings.append(
                        {
                            "symbol": symbol,
                            "error": str(exc),
                        }
                    )
            return quotes, warnings

    def _fill_price(self, market_price: float, *, side: str, slippage_bps: float) -> float:
        multiplier = 1 + slippage_bps / 10_000
        if side == "sell":
            multiplier = 1 - slippage_bps / 10_000
        return round(market_price * multiplier, 4)

    def _calculate_fees(
        self,
        gross_amount: float,
        *,
        side: str,
        pricing: Mapping[str, Any],
    ) -> dict[str, float]:
        commission_rate = float(
            pricing["buy_commission_rate"]
            if side == "buy"
            else pricing["sell_commission_rate"]
        )
        min_commission = float(pricing["min_commission"])
        if commission_rate > 0:
            commission = max(gross_amount * commission_rate, min_commission)
        else:
            commission = 0.0
        stamp_tax = (
            gross_amount * float(pricing["stamp_tax_rate"])
            if side == "sell"
            else 0.0
        )
        total = commission + stamp_tax
        return {
            "commission": _money(commission),
            "stamp_tax": _money(stamp_tax),
            "total": _money(total),
        }

    def _resolve_buy_quantity(
        self,
        command: Mapping[str, Any],
        *,
        fill_price: float,
        strategy: Mapping[str, Any],
        pricing: Mapping[str, Any],
        lot_size: int,
    ) -> int:
        quantity = command.get("quantity")
        budget = command.get("budget")
        if quantity is not None and budget is not None:
            raise ValueError("buy 只能提供 quantity 或 budget 其中一种")
        if quantity is None and budget is None:
            raise ValueError("buy 需要 quantity 或 budget")

        if quantity is not None:
            resolved = int(quantity)
            if resolved <= 0:
                raise ValueError("quantity 必须大于 0")
            if resolved % lot_size != 0:
                raise ValueError(f"A 股买入需为 {lot_size} 股整数倍")
            return resolved

        spend_cap = min(float(strategy["cash"]), float(budget))
        max_lots = int(spend_cap // (fill_price * lot_size))
        while max_lots > 0:
            resolved = max_lots * lot_size
            gross_amount = fill_price * resolved
            fees = self._calculate_fees(gross_amount, side="buy", pricing=pricing)
            if gross_amount + fees["total"] <= spend_cap + 1e-6:
                return resolved
            max_lots -= 1
        raise ValueError("预算不足，无法买入 1 手")

    def _resolve_sell_quantity(
        self,
        command: Mapping[str, Any],
        *,
        strategy: Mapping[str, Any],
        symbol: str,
        lot_size: int,
    ) -> int:
        position = strategy.get("positions", {}).get(symbol)
        if not position:
            raise ValueError(f"当前无持仓，无法卖出: {symbol}")

        position_quantity = int(position["quantity"])
        blocked_quantity = self._position_t1_blocked_quantity(position)
        sellable_quantity = max(position_quantity - blocked_quantity, 0)
        if sellable_quantity <= 0:
            raise ValueError("T+1 限制：当日买入仓位需下一交易日才能卖出")
        quantity = command.get("quantity")
        percentage = command.get("percentage")
        if quantity is not None and percentage is not None:
            raise ValueError("sell 只能提供 quantity 或 percentage 其中一种")

        if quantity is None and percentage is None:
            resolved = sellable_quantity
        elif quantity is not None:
            resolved = int(quantity)
        else:
            pct = float(percentage)
            if pct <= 0 or pct > 100:
                raise ValueError("percentage 需要在 0 到 100 之间")
            if pct == 100:
                resolved = sellable_quantity
            else:
                resolved = int((sellable_quantity * pct / 100) // lot_size) * lot_size

        if resolved <= 0:
            raise ValueError("卖出数量必须大于 0")
        if resolved > position_quantity:
            raise ValueError(f"卖出数量超过持仓，当前仅有 {position_quantity} 股")
        if resolved > sellable_quantity:
            raise ValueError(
                f"T+1 限制：当前可卖 {sellable_quantity} 股，不能卖出 {resolved} 股"
            )
        if resolved != sellable_quantity and resolved % lot_size != 0:
            raise ValueError(
                f"A 股部分卖出需为 {lot_size} 股整数倍，全部清仓可以卖出剩余零股"
            )
        return resolved

    def _check_buy_constraints(
        self,
        strategy: Mapping[str, Any],
        *,
        symbol: str,
        quantity: int,
        fill_price: float,
        total_fees: float,
        constraints: Mapping[str, Any],
        quote_map: Mapping[str, dict[str, Any]],
    ) -> None:
        positions = strategy.get("positions", {})
        max_positions = constraints.get("max_positions")
        if (
            max_positions is not None
            and symbol not in positions
            and len(positions) >= int(max_positions)
        ):
            raise ValueError(
                f"超过持仓上限，当前最多允许持有 {int(max_positions)} 只股票"
            )

        max_pct = float(constraints["max_single_position_pct"])
        current_market_value = 0.0
        equity = float(strategy["cash"])
        for held_symbol, position in positions.items():
            latest_price = float(
                quote_map.get(held_symbol, {}).get("price")
                or position.get("last_price")
                or position["avg_cost"]
            )
            market_value = latest_price * int(position["quantity"])
            equity += market_value
            if held_symbol == symbol:
                current_market_value = market_value
        post_trade_equity = max(equity - total_fees, 1.0)
        post_trade_value = current_market_value + fill_price * quantity
        if post_trade_value / post_trade_equity > max_pct + 1e-6:
            raise ValueError(
                f"单票仓位将超过限制 {max_pct * 100:.1f}% ，请降低买入金额或调整策略配置"
            )

    def _apply_buy(
        self,
        strategy: dict[str, Any],
        *,
        quote: Mapping[str, Any],
        symbol: str,
        code: str,
        exchange: str,
        quantity: int,
        fill_price: float,
        gross_amount: float,
        fees: Mapping[str, Any],
        note: Any,
    ) -> dict[str, Any]:
        total_cost = gross_amount + float(fees["total"])
        cash_before = float(strategy["cash"])
        cash_after = cash_before - total_cost

        positions = strategy["positions"]
        position_before = positions.get(symbol, {}).copy() if symbol in positions else None
        existing = positions.get(symbol)
        current_trade_date = self._current_trade_date()
        if existing is None:
            positions[symbol] = {
                "symbol": symbol,
                "code": code,
                "exchange": exchange,
                "name": quote.get("name"),
                "quantity": quantity,
                "cost_basis": _money(total_cost),
                "avg_cost": round(total_cost / quantity, 4),
                "opened_at": self._now_iso(),
                "updated_at": self._now_iso(),
                "t1_blocked_quantity": quantity,
                "t1_blocked_trade_date": current_trade_date,
                **self._quote_marker(quote),
            }
        else:
            existing_blocked = self._position_t1_blocked_quantity(existing)
            new_quantity = int(existing["quantity"]) + quantity
            new_cost_basis = float(existing["cost_basis"]) + total_cost
            existing["quantity"] = new_quantity
            existing["cost_basis"] = _money(new_cost_basis)
            existing["avg_cost"] = round(new_cost_basis / new_quantity, 4)
            existing["name"] = quote.get("name") or existing.get("name")
            existing["updated_at"] = self._now_iso()
            existing["t1_blocked_quantity"] = existing_blocked + quantity
            existing["t1_blocked_trade_date"] = current_trade_date
            existing.update(self._quote_marker(quote))

        strategy["cash"] = _money(cash_after)
        strategy["fees_paid"] = _money(float(strategy["fees_paid"]) + float(fees["total"]))

        order = self._build_order_record(
            strategy=strategy,
            side="buy",
            quote=quote,
            symbol=symbol,
            quantity=quantity,
            fill_price=fill_price,
            gross_amount=gross_amount,
            fees=fees,
            cash_before=cash_before,
            cash_after=cash_after,
            note=note,
            position_before=position_before,
            position_after=positions[symbol],
            realized_pnl=0.0,
            net_cash_flow=-total_cost,
        )
        strategy["orders"].append(order)
        return order

    def _apply_sell(
        self,
        strategy: dict[str, Any],
        *,
        quote: Mapping[str, Any],
        symbol: str,
        quantity: int,
        fill_price: float,
        gross_amount: float,
        fees: Mapping[str, Any],
        note: Any,
    ) -> dict[str, Any]:
        positions = strategy["positions"]
        existing = positions[symbol]
        position_before = existing.copy()

        previous_quantity = int(existing["quantity"])
        previous_cost_basis = float(existing["cost_basis"])
        avg_cost = float(existing["avg_cost"])
        blocked_quantity = self._position_t1_blocked_quantity(existing)
        released_cost = avg_cost * quantity
        net_proceeds = gross_amount - float(fees["total"])
        realized_pnl = net_proceeds - released_cost

        remaining_quantity = previous_quantity - quantity
        remaining_cost_basis = previous_cost_basis - released_cost
        if remaining_quantity <= 0:
            del positions[symbol]
            position_after = None
        else:
            existing["quantity"] = remaining_quantity
            existing["cost_basis"] = _money(max(remaining_cost_basis, 0.0))
            existing["avg_cost"] = round(existing["cost_basis"] / remaining_quantity, 4)
            existing["updated_at"] = self._now_iso()
            self._set_position_t1(existing, min(blocked_quantity, remaining_quantity))
            existing.update(self._quote_marker(quote))
            position_after = existing

        cash_before = float(strategy["cash"])
        cash_after = cash_before + net_proceeds
        strategy["cash"] = _money(cash_after)
        strategy["realized_pnl"] = _money(float(strategy["realized_pnl"]) + realized_pnl)
        strategy["fees_paid"] = _money(float(strategy["fees_paid"]) + float(fees["total"]))

        order = self._build_order_record(
            strategy=strategy,
            side="sell",
            quote=quote,
            symbol=symbol,
            quantity=quantity,
            fill_price=fill_price,
            gross_amount=gross_amount,
            fees=fees,
            cash_before=cash_before,
            cash_after=cash_after,
            note=note,
            position_before=position_before,
            position_after=position_after,
            realized_pnl=realized_pnl,
            net_cash_flow=net_proceeds,
        )
        strategy["orders"].append(order)
        return order

    def _build_order_record(
        self,
        *,
        strategy: Mapping[str, Any],
        side: str,
        quote: Mapping[str, Any],
        symbol: str,
        quantity: int,
        fill_price: float,
        gross_amount: float,
        fees: Mapping[str, Any],
        cash_before: float,
        cash_after: float,
        note: Any,
        position_before: Mapping[str, Any] | None,
        position_after: Mapping[str, Any] | None,
        realized_pnl: float,
        net_cash_flow: float,
    ) -> dict[str, Any]:
        now = self._now_iso()
        return {
            "order_id": f"ptrade_{self.now_provider().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}",
            "filled_at": now,
            "strategy_id": strategy["strategy_id"],
            "strategy_display_name": strategy["display_name"],
            "mechanism": strategy["mechanism"],
            "side": side,
            "symbol": symbol,
            "code": quote.get("code"),
            "exchange": quote.get("exchange"),
            "name": quote.get("name"),
            "market_price": _money(quote["price"]),
            "fill_price": round(fill_price, 4),
            "quantity": int(quantity),
            "gross_amount": _money(gross_amount),
            "fees": {
                "commission": _money(fees["commission"]),
                "stamp_tax": _money(fees["stamp_tax"]),
                "total": _money(fees["total"]),
            },
            "net_cash_flow": _money(net_cash_flow),
            "cash_before": _money(cash_before),
            "cash_after": _money(cash_after),
            "realized_pnl": _money(realized_pnl),
            "note": str(note) if note else None,
            "quote_time": quote.get("as_of"),
            "position_before_quantity": (
                int(position_before["quantity"]) if position_before else 0
            ),
            "position_after_quantity": (
                int(position_after["quantity"]) if position_after else 0
            ),
        }

    def _now_iso(self) -> str:
        return self.now_provider().isoformat(timespec="seconds")

    def _validate_market_session(self, *, side: str) -> None:
        reason = a_share_market_guard_reason(self.now_provider())
        if reason is None:
            return
        action_label = "买入" if side == "buy" else "卖出"
        raise RuntimeError(f"A 股{action_label}拒绝执行：{reason}")

    def _validate_trade_quote(self, quote: Mapping[str, Any]) -> None:
        if not self.enforce_fresh_quotes:
            return
        as_of = quote.get("as_of")
        if not as_of:
            raise RuntimeError("行情缺少时间戳，已拒绝下单")
        try:
            quote_time = datetime.fromisoformat(str(as_of))
        except ValueError as exc:
            raise RuntimeError(f"行情时间格式异常: {as_of}") from exc
        current = self.now_provider()
        if quote_time.date() != current.date():
            raise RuntimeError(
                f"行情时间过旧，当前 {current.date().isoformat()}，行情时间 {quote_time.date().isoformat()}"
            )
        max_age = timedelta(minutes=self.max_quote_age_minutes)
        if current - quote_time > max_age:
            raise RuntimeError(
                f"行情时间过旧，最新行情时间 {quote_time.isoformat(timespec='seconds')}"
            )

    def _build_strategy_snapshot(
        self,
        strategy: Mapping[str, Any],
        *,
        quote_map: Mapping[str, dict[str, Any]] | None = None,
        quote_warnings: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        quote_map = quote_map or {}
        quote_warnings = quote_warnings or []
        warning_map = {
            item["symbol"]: item["error"]
            for item in quote_warnings
            if item.get("symbol")
        }
        positions_output: list[dict[str, Any]] = []
        market_value = 0.0
        unrealized_pnl = 0.0

        for symbol, position in sorted(strategy.get("positions", {}).items()):
            quantity = int(position["quantity"])
            blocked_quantity = self._position_t1_blocked_quantity(position)
            sellable_quantity = max(quantity - blocked_quantity, 0)
            live_quote = quote_map.get(symbol)
            latest_price = float(
                (live_quote or {}).get("price")
                or position.get("last_price")
                or position["avg_cost"]
            )
            position_market_value = latest_price * quantity
            cost_basis = float(position["cost_basis"])
            position_unrealized = position_market_value - cost_basis
            market_value += position_market_value
            unrealized_pnl += position_unrealized

            positions_output.append(
                {
                    "symbol": symbol,
                    "code": position["code"],
                    "exchange": position["exchange"],
                    "name": position.get("name"),
                    "quantity": quantity,
                    "sellable_quantity": sellable_quantity,
                    "t1_blocked_quantity": blocked_quantity,
                    "avg_cost": round(float(position["avg_cost"]), 4),
                    "cost_basis": _money(cost_basis),
                    "latest_price": _money(latest_price),
                    "market_value": _money(position_market_value),
                    "unrealized_pnl": _money(position_unrealized),
                    "unrealized_return_pct": _ratio(
                        (position_unrealized / cost_basis * 100) if cost_basis else 0.0
                    ),
                    "quote_time": (
                        (live_quote or {}).get("as_of") or position.get("last_quote_time")
                    ),
                    "quote_source": (
                        (live_quote or {}).get("source")
                        or position.get("last_quote_source")
                        or "position_cost_fallback"
                    ),
                    "quote_status": "live" if live_quote else "fallback",
                    "quote_warning": warning_map.get(symbol),
                }
            )

        cash = float(strategy["cash"])
        equity = cash + market_value
        realized_pnl = float(strategy["realized_pnl"])
        total_pnl = realized_pnl + unrealized_pnl

        return {
            "strategy_id": strategy["strategy_id"],
            "display_name": strategy["display_name"],
            "mechanism": strategy["mechanism"],
            "metadata": strategy.get("metadata", {}),
            "created_at": strategy.get("created_at"),
            "updated_at": strategy.get("updated_at"),
            "constraints": strategy.get("constraints", {}),
            "pricing": strategy.get("pricing", {}),
            "positions": positions_output,
            "quote_warnings": quote_warnings,
            "totals": {
                "initial_cash": _money(strategy["initial_cash"]),
                "cash": _money(cash),
                "market_value": _money(market_value),
                "equity": _money(equity),
                "realized_pnl": _money(realized_pnl),
                "unrealized_pnl": _money(unrealized_pnl),
                "total_pnl": _money(total_pnl),
                "total_return_pct": _ratio(
                    (total_pnl / float(strategy["initial_cash"]) * 100)
                    if float(strategy["initial_cash"])
                    else 0.0
                ),
                "fees_paid": _money(strategy["fees_paid"]),
                "positions_count": len(positions_output),
            },
            "last_order": strategy.get("orders", [])[-1] if strategy.get("orders") else None,
        }

    def _build_strategy_summary(
        self,
        strategy: Mapping[str, Any],
        *,
        quote_map: Mapping[str, dict[str, Any]],
        quote_warnings: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        snapshot = self._build_strategy_snapshot(
            strategy,
            quote_map=quote_map,
            quote_warnings=quote_warnings,
        )
        totals = snapshot["totals"]
        return {
            "strategy_id": snapshot["strategy_id"],
            "display_name": snapshot["display_name"],
            "mechanism": snapshot["mechanism"],
            "initial_cash": totals["initial_cash"],
            "cash": totals["cash"],
            "market_value": totals["market_value"],
            "equity": totals["equity"],
            "realized_pnl": totals["realized_pnl"],
            "unrealized_pnl": totals["unrealized_pnl"],
            "total_pnl": totals["total_pnl"],
            "total_return_pct": totals["total_return_pct"],
            "positions_count": totals["positions_count"],
            "last_order_at": (
                snapshot["last_order"]["filled_at"] if snapshot["last_order"] else None
            ),
        }

    def _quote_marker(self, quote: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "last_price": round(float(quote["price"]), 4),
            "last_quote_time": quote.get("as_of"),
            "last_quote_source": quote.get("source"),
        }

    def _current_trade_date(self) -> str:
        return self.now_provider().date().isoformat()

    def _position_t1_blocked_quantity(self, position: Mapping[str, Any]) -> int:
        blocked_quantity = int(position.get("t1_blocked_quantity") or 0)
        blocked_trade_date = str(position.get("t1_blocked_trade_date") or "")
        quantity = int(position.get("quantity") or 0)
        if blocked_quantity <= 0:
            opened_at = str(position.get("opened_at") or "")
            try:
                if opened_at and datetime.fromisoformat(opened_at).date().isoformat() == self._current_trade_date():
                    return quantity
            except ValueError:
                return 0
            return 0
        if blocked_trade_date != self._current_trade_date():
            return 0
        return min(blocked_quantity, quantity)

    def _set_position_t1(self, position: dict[str, Any], blocked_quantity: int) -> None:
        if blocked_quantity > 0:
            position["t1_blocked_quantity"] = blocked_quantity
            position["t1_blocked_trade_date"] = self._current_trade_date()
        else:
            position.pop("t1_blocked_quantity", None)
            position.pop("t1_blocked_trade_date", None)

    def _build_book_summary(self, leaderboard: list[dict[str, Any]]) -> dict[str, Any]:
        summary = {
            "strategy_count": len(leaderboard),
            "initial_cash": 0.0,
            "cash": 0.0,
            "market_value": 0.0,
            "equity": 0.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "total_pnl": 0.0,
        }
        for item in leaderboard:
            for key in (
                "initial_cash",
                "cash",
                "market_value",
                "equity",
                "realized_pnl",
                "unrealized_pnl",
                "total_pnl",
            ):
                summary[key] += float(item[key])

        return {
            "strategy_count": summary["strategy_count"],
            "initial_cash": _money(summary["initial_cash"]),
            "cash": _money(summary["cash"]),
            "market_value": _money(summary["market_value"]),
            "equity": _money(summary["equity"]),
            "realized_pnl": _money(summary["realized_pnl"]),
            "unrealized_pnl": _money(summary["unrealized_pnl"]),
            "total_pnl": _money(summary["total_pnl"]),
            "total_return_pct": _ratio(
                (summary["total_pnl"] / summary["initial_cash"] * 100)
                if summary["initial_cash"]
                else 0.0
            ),
        }


__all__ = [
    "DEFAULT_INITIAL_CASH",
    "DEFAULT_STATE_PATH",
    "PaperTradingEngine",
]
