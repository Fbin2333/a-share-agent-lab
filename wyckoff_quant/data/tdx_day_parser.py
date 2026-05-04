"""TDX .DAY 二进制日线文件解析器。"""
from __future__ import annotations
import struct
from pathlib import Path


RECORD_SIZE = 32


def parse_day_file(filepath: str | Path) -> list[dict]:
    """解析单个 .DAY 文件，返回按日期升序的 K 线列表。

    每条记录格式:
    {date: "YYYY-MM-DD", open, high, low, close (均为浮点价格),
     volume (手), amount (元)}
    """
    path = Path(filepath)
    data = path.read_bytes()
    records = []
    for offset in range(0, len(data) - RECORD_SIZE + 1, RECORD_SIZE):
        chunk = data[offset:offset + RECORD_SIZE]
        date_int, open_raw, high_raw, low_raw, close_raw = struct.unpack_from("<iiiii", chunk, 0)
        amount = struct.unpack_from("<f", chunk, 20)[0]
        volume = struct.unpack_from("<i", chunk, 24)[0]
        date_str = _int_to_date(date_int)
        if date_str is None:
            continue
        records.append({
            "date": date_str,
            "open": round(open_raw / 100.0, 2),
            "high": round(high_raw / 100.0, 2),
            "low": round(low_raw / 100.0, 2),
            "close": round(close_raw / 100.0, 2),
            "volume": int(volume),
            "amount": round(float(amount), 2),
        })
    return records


def _int_to_date(date_int: int) -> str | None:
    try:
        s = str(date_int)
        if len(s) != 8:
            return None
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    except Exception:
        return None


def symbol_from_filename(filename: str) -> str | None:
    """从文件名提取股票代码，如 'sh600000.DAY' → '600000'。"""
    normalized = str(filename).replace("\\", "/")
    stem = Path(normalized).stem.lower()
    for prefix in ("sh", "sz", "bj"):
        if stem.startswith(prefix):
            return stem[len(prefix):]
    return None


__all__ = ["parse_day_file", "symbol_from_filename", "RECORD_SIZE"]
