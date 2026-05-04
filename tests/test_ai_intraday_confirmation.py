import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.interfaces.ai_intraday_confirmation import (
    collect_intraday_confirmation,
    load_cached_intraday_confirmation,
)


def _point(time_label: str, price: float, volume: float) -> dict[str, float | str]:
    return {
        "as_of": f"2026-04-23T{time_label}:00+08:00",
        "price": price,
        "minute_volume": volume,
    }


class FakeSnapshotProvider:
    def __init__(self) -> None:
        self.phase = "09:35"
        self.snapshot_0935 = {
            "AAA.SZ": {"symbol": "AAA.SZ", "price": 104.0, "previous_close": 100.0, "open_price": 103.0},
            "BBB.SZ": {"symbol": "BBB.SZ", "price": 101.8, "previous_close": 100.0, "open_price": 101.0},
            "CCC.SZ": {"symbol": "CCC.SZ", "price": 100.6, "previous_close": 100.0, "open_price": 100.4},
            "DDD.SZ": {"symbol": "DDD.SZ", "price": 100.5, "previous_close": 100.0, "open_price": 100.3},
            "EEE.SZ": {"symbol": "EEE.SZ", "price": 99.9, "previous_close": 100.0, "open_price": 100.1},
        }
        self.snapshot_1000 = {
            "AAA.SZ": {"symbol": "AAA.SZ", "price": 103.4, "previous_close": 100.0, "open_price": 103.0},
            "BBB.SZ": {"symbol": "BBB.SZ", "price": 101.1, "previous_close": 100.0, "open_price": 101.0},
            "CCC.SZ": {"symbol": "CCC.SZ", "price": 100.2, "previous_close": 100.0, "open_price": 100.4},
            "DDD.SZ": {"symbol": "DDD.SZ", "price": 100.3, "previous_close": 100.0, "open_price": 100.2},
            "EEE.SZ": {"symbol": "EEE.SZ", "price": 99.7, "previous_close": 100.0, "open_price": 100.1},
        }

    def get_snapshot(self, symbols, include_order_book: bool = False):  # noqa: ARG002
        source = self.snapshot_0935 if self.phase == "09:35" else self.snapshot_1000
        return {
            "requested_symbols": list(symbols),
            "captured_at": f"2026-04-23T{self.phase}:00+08:00",
            "items": [dict(source[symbol]) for symbol in symbols if symbol in source],
        }

    def capture_intraday_bundle(self, symbol: str, *, include_order_queue: bool = True):  # noqa: ARG002
        source = self.snapshot_0935 if self.phase == "09:35" else self.snapshot_1000
        item = dict(source[symbol])
        trend_points = [
            _point("09:30", item["open_price"], 100.0),
            _point("09:35" if self.phase == "09:35" else "10:00", item["price"], 200.0),
        ]
        return {
            "symbol": symbol,
            "snapshot": {"items": [item]},
            "trend": {"points": trend_points},
            "buy_queue": {
                "levels": [
                    {"level": 1, "price": item["price"] - 0.1, "queued_volume": 900.0},
                    {"level": 2, "price": item["price"] - 0.2, "queued_volume": 400.0},
                ]
            },
            "sell_queue": {
                "levels": [
                    {"level": 1, "price": item["price"], "queued_volume": 300.0},
                    {"level": 2, "price": item["price"] + 0.1, "queued_volume": 200.0},
                ]
            },
            "price_queue": {"price": item["price"]},
        }


class FakeSectorProvider:
    def __init__(self) -> None:
        self.phase = "09:35"

    def get_sector_snapshot(self, sector_type: str = "both") -> list[dict]:
        assert sector_type == "both"
        if self.phase == "09:35":
            return [
                {
                    "code": "BK1001",
                    "name": "AI算力",
                    "sector_type": "concept",
                    "change_pct": 6.0,
                    "main_net_inflow": 12.0,
                    "rise_count": 30,
                    "fall_count": 6,
                    "limit_up_count": 5,
                    "member_count": 36,
                },
                {
                    "code": "BK1002",
                    "name": "机器人",
                    "sector_type": "concept",
                    "change_pct": 4.2,
                    "main_net_inflow": 5.2,
                    "rise_count": 22,
                    "fall_count": 10,
                    "limit_up_count": 2,
                    "member_count": 32,
                },
            ]
        return [
            {
                "code": "BK1001",
                "name": "AI算力",
                "sector_type": "concept",
                "change_pct": 5.1,
                "main_net_inflow": 9.3,
                "rise_count": 26,
                "fall_count": 9,
                "limit_up_count": 4,
                "member_count": 35,
            },
            {
                "code": "BK1002",
                "name": "机器人",
                "sector_type": "concept",
                "change_pct": 4.4,
                "main_net_inflow": 5.8,
                "rise_count": 23,
                "fall_count": 10,
                "limit_up_count": 2,
                "member_count": 33,
            },
        ]


def _market_regime_context() -> dict:
    return {
        "trade_date": "2026-04-23",
        "market_permission": {
            "attack_permission": True,
            "attack_level": "normal",
            "attack_level_label": "正常",
            "risk_flags": [],
        },
        "snapshot_refs": {
            "yesterday_high_pool_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
            "yesterday_leader_symbols": ["AAA.SZ"],
        },
    }


def _mainline_router_context() -> dict:
    return {
        "trade_date": "2026-04-23",
        "mainline": {
            "sector_name": "AI算力",
            "sector_code": "BK1001",
            "core_symbols": ["AAA.SZ", "BBB.SZ", "CCC.SZ"],
        },
        "secondary_mainline": {
            "sector_name": "机器人",
            "sector_code": "BK1002",
            "core_symbols": ["DDD.SZ", "EEE.SZ"],
        },
        "mainline_decision": {
            "lead_gap": 14.2,
        },
        "sector_board": [
            {"sector_code": "BK1001", "sector_name": "AI算力", "breadth_ratio": 0.74},
            {"sector_code": "BK1002", "sector_name": "机器人", "breadth_ratio": 0.61},
        ],
    }


class AiIntradayConfirmationTests(unittest.TestCase):
    def test_collect_intraday_confirmation_writes_cache_and_uses_checkpoint_history(self) -> None:
        snapshot_provider = FakeSnapshotProvider()
        sector_provider = FakeSectorProvider()

        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"

            result_0935 = collect_intraday_confirmation(
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                checkpoint="09:35",
                market_regime_context=_market_regime_context(),
                mainline_router_context=_mainline_router_context(),
                snapshot_provider=snapshot_provider,
                sector_provider=sector_provider,
                persist=True,
            )
            self.assertEqual(result_0935["checkpoint"], "09:35")
            self.assertIn("第四层结论:", result_0935["prompt_context"])

            snapshot_provider.phase = "10:00"
            sector_provider.phase = "10:00"
            result_1000 = collect_intraday_confirmation(
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                checkpoint="10:00",
                market_regime_context=_market_regime_context(),
                mainline_router_context=_mainline_router_context(),
                snapshot_provider=snapshot_provider,
                sector_provider=sector_provider,
                persist=True,
            )

            latest_path = runtime_root / "intraday_confirmation_snapshots" / "latest.json"
            dated_path = runtime_root / "intraday_confirmation_snapshots" / "2026-04-23.json"
            self.assertTrue(latest_path.exists())
            self.assertTrue(dated_path.exists())
            self.assertEqual(result_1000["interface_version"], "intraday-confirmation/v1")
            self.assertIn("09:35", result_1000["snapshots"])
            self.assertIn("10:00", result_1000["snapshots"])
            self.assertIsNotNone(result_1000["input_card"]["mainline_lead_gap_0935"])
            self.assertIsNotNone(result_1000["input_card"]["mainline_lead_gap_1000"])

    def test_load_cached_intraday_confirmation_returns_prompt_context(self) -> None:
        snapshot_provider = FakeSnapshotProvider()
        sector_provider = FakeSectorProvider()

        with tempfile.TemporaryDirectory() as tmpdir:
            runtime_root = Path(tmpdir) / "runtime"
            collect_intraday_confirmation(
                runtime_root=runtime_root,
                trade_date="2026-04-23",
                checkpoint="09:35",
                market_regime_context=_market_regime_context(),
                mainline_router_context=_mainline_router_context(),
                snapshot_provider=snapshot_provider,
                sector_provider=sector_provider,
                persist=True,
            )
            cached = load_cached_intraday_confirmation(runtime_root=runtime_root)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached["trade_date"], "2026-04-23")
        self.assertIn("评分卡:", cached["prompt_context"])


if __name__ == "__main__":
    unittest.main()
