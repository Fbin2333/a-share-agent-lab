from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from wyckoff_quant.core.douyin_recommendation_signal import (
    DouyinSignalStrategyConfig,
    backtest_douyin_signal_strategy,
    load_recent_douyin_recommendation_signals,
)


def _init_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE comments (
          cid TEXT PRIMARY KEY,
          text TEXT
        );
        CREATE TABLE stock_mentions (
          id INTEGER PRIMARY KEY,
          comment_cid TEXT,
          account_id TEXT,
          aweme_id TEXT,
          user_stable_id TEXT,
          user_nickname TEXT,
          symbol TEXT,
          code TEXT,
          exchange TEXT,
          stock_name TEXT,
          mention_text TEXT,
          comment_time INTEGER,
          comment_date TEXT,
          created_at TEXT
        );
        CREATE TABLE evaluations (
          mention_id INTEGER PRIMARY KEY,
          status TEXT,
          baseline_date TEXT,
          baseline_open REAL,
          window_start_date TEXT,
          window_end_date TEXT,
          max_close REAL,
          max_close_date TEXT,
          max_close_return_pct REAL,
          is_win INTEGER,
          window_json TEXT,
          evaluated_at TEXT
        );
        CREATE TABLE user_stats (
          account_id TEXT,
          user_stable_id TEXT,
          user_nickname TEXT,
          completed_mentions INTEGER,
          pending_mentions INTEGER,
          win_count INTEGER,
          win_rate REAL,
          avg_return_pct REAL,
          total_return_pct REAL,
          max_return_pct REAL,
          latest_comment_time INTEGER,
          tier TEXT,
          updated_at TEXT,
          PRIMARY KEY(account_id, user_stable_id)
        );
        """
    )
    conn.commit()
    conn.close()


def _insert_signal(
    path: Path,
    *,
    signal_id: int,
    user_id: str,
    symbol: str,
    code: str,
    comment_date: str,
    baseline_date: str,
    completed_mentions: int,
    win_rate: float,
    avg_return_pct: float,
    tier: str = "elite",
    status: str = "pending",
    max_return: float | None = None,
    window_end_date: str | None = None,
    is_win: int | None = None,
) -> None:
    conn = sqlite3.connect(path)
    cid = f"c{signal_id}"
    conn.execute("INSERT INTO comments (cid, text) VALUES (?, ?)", (cid, "raw comment should stay private"))
    conn.execute(
        """
        INSERT INTO stock_mentions (
          id, comment_cid, account_id, aweme_id, user_stable_id, user_nickname,
          symbol, code, exchange, stock_name, mention_text, comment_time, comment_date, created_at
        )
        VALUES (?, ?, 'along', 'aweme', ?, '高手', ?, ?, 'SZ', '测试股票', '测试股票', ?, ?, 'now')
        """,
        (signal_id, cid, user_id, symbol, code, 1776000000 + signal_id, comment_date),
    )
    conn.execute(
        """
        INSERT OR REPLACE INTO user_stats (
          account_id, user_stable_id, user_nickname, completed_mentions, pending_mentions,
          win_count, win_rate, avg_return_pct, total_return_pct, max_return_pct,
          latest_comment_time, tier, updated_at
        )
        VALUES ('along', ?, '高手', ?, 0, ?, ?, ?, ?, ?, ?, ?, 'now')
        """,
        (
            user_id,
            completed_mentions,
            int(round(completed_mentions * win_rate)),
            win_rate,
            avg_return_pct,
            completed_mentions * avg_return_pct,
            avg_return_pct,
            1776000000 + signal_id,
            tier,
        ),
    )
    conn.execute(
        """
        INSERT INTO evaluations (
          mention_id, status, baseline_date, baseline_open, window_start_date,
          window_end_date, max_close, max_close_date, max_close_return_pct,
          is_win, window_json, evaluated_at
        )
        VALUES (?, ?, ?, 10.0, ?, ?, 10.5, ?, ?, ?, '[]', 'now')
        """,
        (
            signal_id,
            status,
            baseline_date,
            baseline_date,
            window_end_date,
            window_end_date,
            max_return,
            is_win,
        ),
    )
    conn.commit()
    conn.close()


class DouyinRecommendationSignalTest(unittest.TestCase):
    def test_recent_loader_filters_dedupes_and_sanitizes_public_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "signals.db"
            _init_db(db_path)
            _insert_signal(
                db_path,
                signal_id=1,
                user_id="u1",
                symbol="000001.SZ",
                code="000001",
                comment_date="2026-04-30",
                baseline_date="2026-05-04",
                completed_mentions=3,
                win_rate=0.8,
                avg_return_pct=6.0,
            )
            _insert_signal(
                db_path,
                signal_id=2,
                user_id="u2",
                symbol="000002.SZ",
                code="000002",
                comment_date="2026-04-30",
                baseline_date="2026-05-04",
                completed_mentions=8,
                win_rate=1.0,
                avg_return_pct=9.0,
                tier="ignored",
            )
            signals = load_recent_douyin_recommendation_signals(
                trade_date="2026-05-04",
                db_path=db_path,
                config=DouyinSignalStrategyConfig(),
            )
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0].symbol, "000001.SZ")
            public = signals[0].to_public_dict()
            self.assertEqual(public["source"], "douyin_stock_signal_tracker")
            self.assertEqual(public["signal_ref"], "douyin:000001-SZ:20260430")
            self.assertNotIn("signal_id", public)
            self.assertNotIn("comment_text", public)
            self.assertNotIn("user_stable_id", public)

    def test_backtest_uses_only_prior_completed_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "signals.db"
            tdx_dir = Path(tmp) / "tdx"
            tdx_dir.mkdir()
            _init_db(db_path)
            _insert_signal(
                db_path,
                signal_id=1,
                user_id="u1",
                symbol="000001.SZ",
                code="000001",
                comment_date="2026-01-02",
                baseline_date="2026-01-05",
                completed_mentions=1,
                win_rate=1.0,
                avg_return_pct=6.0,
                status="completed",
                max_return=6.0,
                window_end_date="2026-01-08",
                is_win=1,
            )
            _insert_signal(
                db_path,
                signal_id=2,
                user_id="u1",
                symbol="000001.SZ",
                code="000001",
                comment_date="2026-01-09",
                baseline_date="2026-01-12",
                completed_mentions=1,
                win_rate=1.0,
                avg_return_pct=6.0,
                status="completed",
                max_return=5.0,
                window_end_date="2026-01-15",
                is_win=1,
            )
            (tdx_dir / "000001.json").write_text(
                """
                {"bars":[
                  {"date":"2026-01-05","open":10.0,"high":10.5,"low":9.8,"close":10.2},
                  {"date":"2026-01-06","open":10.2,"high":10.6,"low":10.0,"close":10.4},
                  {"date":"2026-01-07","open":10.4,"high":10.8,"low":10.2,"close":10.6},
                  {"date":"2026-01-08","open":10.6,"high":10.9,"low":10.3,"close":10.8},
                  {"date":"2026-01-09","open":10.8,"high":11.0,"low":10.4,"close":10.9},
                  {"date":"2026-01-12","open":11.0,"high":11.5,"low":10.9,"close":11.4},
                  {"date":"2026-01-13","open":11.4,"high":11.8,"low":11.2,"close":11.6},
                  {"date":"2026-01-14","open":11.6,"high":12.0,"low":11.4,"close":11.8}
                ]}
                """,
                encoding="utf-8",
            )
            result = backtest_douyin_signal_strategy(
                db_path=db_path,
                tdx_kline_dir=tdx_dir,
                start_date="2026-01-01",
                end_date="2026-01-31",
                config=DouyinSignalStrategyConfig(
                    min_completed_mentions=1,
                    min_win_rate=1.0,
                    min_avg_return_pct=1.0,
                    max_hold_days=2,
                    take_profit_pct=2.0,
                    stop_loss_pct=-7.0,
                ),
            )
            self.assertEqual(result["summary"]["trade_count"], 1)
            self.assertEqual(result["trades"][0]["baseline_date"], "2026-01-12")
            self.assertEqual(result["trades"][0]["signal_ref"], "douyin:000001-SZ:20260109")
            self.assertNotIn("signal_id", result["trades"][0])


if __name__ == "__main__":
    unittest.main()
