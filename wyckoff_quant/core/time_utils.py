from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo


A_SHARE_TIMEZONE = ZoneInfo("Asia/Shanghai")
A_SHARE_TRADING_SESSIONS = (
    (time(9, 30), time(11, 30)),
    (time(13, 0), time(15, 0)),
)
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def to_a_share_local(moment: datetime | None = None) -> datetime:
    current = moment or datetime.now(A_SHARE_TIMEZONE)
    if current.tzinfo is None:
        return current.replace(tzinfo=A_SHARE_TIMEZONE)
    return current.astimezone(A_SHARE_TIMEZONE)


def now_iso() -> str:
    """Return current local time as ISO-8601 string with seconds precision."""
    return to_a_share_local().isoformat(timespec="seconds")


def is_a_share_trade_day(moment: datetime | None = None) -> bool:
    return to_a_share_local(moment).weekday() < 5


def is_a_share_trading_session(moment: datetime | None = None) -> bool:
    local = to_a_share_local(moment)
    if not is_a_share_trade_day(local):
        return False
    current = local.timetz().replace(tzinfo=None)
    return any(start <= current <= end for start, end in A_SHARE_TRADING_SESSIONS)


def a_share_market_guard_reason(moment: datetime | None = None) -> str | None:
    local = to_a_share_local(moment)
    if not is_a_share_trade_day(local):
        weekday_label = WEEKDAY_LABELS[local.weekday()]
        return f"{local.date().isoformat()} {weekday_label} 为 A 股非交易日"
    if not is_a_share_trading_session(local):
        current = local.strftime("%H:%M:%S")
        return f"当前 {current} 不在 A 股交易时段（09:30-11:30 / 13:00-15:00）"
    return None
