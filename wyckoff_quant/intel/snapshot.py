from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Mapping

from .providers import (
    BaseIntelProvider,
    PizzaIndexProvider,
    PolymarketProvider,
    TreasuryYieldProvider,
)


class IntelSnapshot:
    def __init__(
        self,
        providers: Mapping[str, BaseIntelProvider] | None = None,
    ) -> None:
        self.providers = dict(
            providers
            or {
                "pizza_index": PizzaIndexProvider(),
                "polymarket": PolymarketProvider(),
                "treasury_yield": TreasuryYieldProvider(),
            }
        )
        self.snapshot: dict[str, Any] | None = None

    def generate(self) -> dict[str, Any]:
        results: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=3) as executor:
            future_map = {
                executor.submit(provider.fetch_safe): name
                for name, provider in self.providers.items()
            }
            for future in as_completed(future_map):
                name = future_map[future]
                try:
                    results[name] = future.result()
                except (OSError, TypeError, ValueError) as exc:
                    results[name] = {
                        "error": str(exc),
                        "source": name,
                    }

        snapshot: dict[str, Any] = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        for name in self.providers:
            snapshot[name] = results.get(
                name,
                {
                    "error": "missing provider result",
                    "source": name,
                },
            )
        self.snapshot = snapshot
        return snapshot

    def render_for_ai(self, snapshot: Mapping[str, Any] | None = None) -> str:
        payload = dict(snapshot or self.snapshot or self.generate())
        generated_at = self._display_time(str(payload.get("generated_at") or ""))
        lines = [f"=== 宏观情报快照 {generated_at} ==="]

        pizza = payload.get("pizza_index", {})
        if isinstance(pizza, Mapping) and not pizza.get("error"):
            value = pizza.get("value")
            interpretation = str(pizza.get("interpretation") or "unknown")
            note = str(
                pizza.get("source_note")
                or "五角大楼附近披萨店热度指数"
            )
            lines.append(
                f"披萨指数: {value} ({interpretation} - {self._pizza_commentary(interpretation)}) | 来源 {note}"
            )
        else:
            lines.append("披萨指数: 数据暂不可用")

        treasury = payload.get("treasury_yield", {})
        if isinstance(treasury, Mapping) and not treasury.get("error"):
            value = treasury.get("value")
            interpretation = treasury.get("interpretation") or "暂无解读"
            lines.append(f"美债10年期: {value}% -> {interpretation}")
        else:
            lines.append("美债10年期: 数据暂不可用")

        polymarket = payload.get("polymarket", {})
        if isinstance(polymarket, Mapping) and not polymarket.get("error"):
            markets = polymarket.get("markets") or []
            if isinstance(markets, list) and markets:
                summary = " | ".join(self._format_market(item) for item in markets[:5])
                lines.append(f"Polymarket热门: {summary}")
            else:
                lines.append("Polymarket热门: 暂无相关市场")
        else:
            lines.append("Polymarket热门: 数据暂不可用")

        return "\n".join(lines)

    def _display_time(self, value: str) -> str:
        if not value:
            return "未知时间"
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return value
        return parsed.strftime("%Y-%m-%d %H:%M")

    def _pizza_commentary(self, interpretation: str) -> str:
        if interpretation == "elevated":
            return "五角大楼加班信号"
        if interpretation == "low":
            return "异常加班信号偏弱"
        return "正常区间"

    def _format_market(self, item: Any) -> str:
        if not isinstance(item, Mapping):
            return "未知市场"
        question = str(item.get("question") or "未知问题")
        probability = item.get("yes_probability")
        if isinstance(probability, (int, float)):
            return f"\"{question}\" {probability * 100:.0f}%"
        return f"\"{question}\""
