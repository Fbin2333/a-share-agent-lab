from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SSE_ETF_DB_PATH = (
    REPO_ROOT
    / "runtime"
    / "intel_cache"
    / "sse-etf-tracker"
    / "data"
    / "etf_shares.db"
)
LIVE_SSE_ETF_DB_PATH = Path.home() / "sse-etf-tracker/data/etf_shares.db"


def get_sse_etf_snapshot(
    *,
    trade_date: str | None = None,
    db_path: str | Path = DEFAULT_SSE_ETF_DB_PATH,
) -> dict[str, Any]:
    path = _resolve_db_path(db_path)
    if not path.exists():
        return {
            "source": "sse_etf_tracker",
            "error": f"ETF 份额数据库不存在: {path}",
        }

    conn = sqlite3.connect(str(path))
    try:
        stat_date = _resolve_stat_date(conn, trade_date=trade_date)
        if not stat_date:
            return {
                "source": "sse_etf_tracker",
                "error": "ETF 份额数据库中没有可用数据",
            }
        previous_stat_date = _resolve_previous_stat_date(conn, stat_date)
        current_rows = _load_rows_for_date(conn, stat_date)
        previous_rows = (
            _load_rows_for_date(conn, previous_stat_date) if previous_stat_date else []
        )
    finally:
        conn.close()

    previous_by_code = {
        str(row["sec_code"]): row for row in previous_rows
    }
    by_code: list[dict[str, Any]] = []
    total_volume = 0.0
    total_delta = 0.0
    fetched_at = ""
    for row in current_rows:
        code = str(row["sec_code"])
        previous = previous_by_code.get(code)
        current_vol = float(row["tot_vol"] or 0.0)
        previous_vol = float(previous["tot_vol"] or 0.0) if previous else None
        delta = (
            round(current_vol - previous_vol, 2)
            if previous_vol is not None
            else None
        )
        total_volume += current_vol
        if delta is not None:
            total_delta += delta
        fetched_at = max(fetched_at, str(row["fetched_at"] or ""))
        by_code.append(
            {
                "sec_code": code,
                "sec_name": row["sec_name"],
                "tot_vol": round(current_vol, 2),
                "previous_tot_vol": round(previous_vol, 2)
                if previous_vol is not None
                else None,
                "delta": delta,
            }
        )

    return {
        "source": "sse_etf_tracker",
        "db_path": str(path),
        "requested_trade_date": trade_date,
        "stat_date": stat_date,
        "previous_stat_date": previous_stat_date,
        "fetched_at": fetched_at or None,
        "is_stale": _is_stale_snapshot(trade_date, stat_date),
        "signal": _signal_from_delta(total_delta),
        "total_volume": round(total_volume, 2),
        "total_delta": round(total_delta, 2),
        "by_code": sorted(by_code, key=lambda item: item["sec_code"]),
    }


def get_latest_sse_etf_snapshot(
    *,
    as_of_date: str | None = None,
    db_path: str | Path = DEFAULT_SSE_ETF_DB_PATH,
) -> dict[str, Any]:
    return get_sse_etf_snapshot(trade_date=as_of_date, db_path=db_path)


def render_sse_etf_snapshot(snapshot: dict[str, Any] | None) -> str:
    if not snapshot:
        return "ETF 份额情报暂不可用。"
    if snapshot.get("error"):
        return f"ETF 份额情报暂不可用: {snapshot['error']}"

    signal = str(snapshot.get("signal") or "neutral")
    signal_text = {
        "national_team_inflow": "国家队偏增持",
        "national_team_outflow": "国家队偏减持",
        "neutral": "国家队信号中性",
    }.get(signal, signal)
    line = (
        f"ETF 份额 {snapshot.get('stat_date')} | {signal_text} | "
        f"合计 {float(snapshot.get('total_volume') or 0.0):.2f} 万份 | "
        f"日变动 {float(snapshot.get('total_delta') or 0.0):+.2f} 万份"
    )
    if snapshot.get("is_stale") and snapshot.get("requested_trade_date"):
        line += (
            f" | 注意: {snapshot.get('requested_trade_date')} 的最新可用份额仍停留在 "
            f"{snapshot.get('stat_date')}"
        )
    return line


def _resolve_db_path(db_path: str | Path) -> Path:
    requested = Path(db_path)
    if requested == DEFAULT_SSE_ETF_DB_PATH and LIVE_SSE_ETF_DB_PATH.exists():
        if not requested.exists() or LIVE_SSE_ETF_DB_PATH.stat().st_mtime > requested.stat().st_mtime:
            return LIVE_SSE_ETF_DB_PATH
    return requested


def _resolve_stat_date(conn: sqlite3.Connection, trade_date: str | None) -> str | None:
    if trade_date:
        row = conn.execute(
            """
            SELECT stat_date
            FROM etf_shares
            WHERE stat_date <= ?
            ORDER BY stat_date DESC
            LIMIT 1
            """,
            (trade_date,),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT stat_date
            FROM etf_shares
            ORDER BY stat_date DESC
            LIMIT 1
            """
        ).fetchone()
    return str(row[0]) if row else None


def _resolve_previous_stat_date(
    conn: sqlite3.Connection,
    stat_date: str,
) -> str | None:
    row = conn.execute(
        """
        SELECT stat_date
        FROM etf_shares
        WHERE stat_date < ?
        ORDER BY stat_date DESC
        LIMIT 1
        """,
        (stat_date,),
    ).fetchone()
    return str(row[0]) if row else None


def _load_rows_for_date(conn: sqlite3.Connection, stat_date: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT stat_date, sec_code, sec_name, tot_vol, fetched_at
        FROM etf_shares
        WHERE stat_date = ?
        ORDER BY sec_code
        """,
        (stat_date,),
    ).fetchall()
    return [
        {
            "stat_date": row[0],
            "sec_code": row[1],
            "sec_name": row[2],
            "tot_vol": row[3],
            "fetched_at": row[4],
        }
        for row in rows
    ]


def _signal_from_delta(total_delta: float) -> str:
    if total_delta > 0:
        return "national_team_inflow"
    if total_delta < 0:
        return "national_team_outflow"
    return "neutral"


def _is_stale_snapshot(requested_trade_date: str | None, stat_date: str | None) -> bool:
    if not requested_trade_date or not stat_date:
        return False
    try:
        requested = date.fromisoformat(str(requested_trade_date))
        actual = date.fromisoformat(str(stat_date))
    except ValueError:
        return False
    return actual < requested
