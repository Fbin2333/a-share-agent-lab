#!/usr/bin/env python3
"""
每日自动下载 TDX 通达信全市场日线数据包。

下载地址: https://data.tdx.com.cn/vipdoc/hsjday.zip
包含全部沪深日线 .DAY 文件（历史全量），每天覆盖写入缓存。

运行时机: 每天 17:00 后（由 launchd 触发）
缓存目录: runtime/market_cache/tdx/kline/{symbol}.json
标记文件: runtime/market_cache/tdx/.last_update
"""
from __future__ import annotations

import json
import logging
import sys
import tempfile
import urllib.request
import zipfile
from datetime import date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

TDX_URL = "https://data.tdx.com.cn/vipdoc/hsjday.zip"
DEFAULT_CACHE_ROOT = REPO_ROOT / "runtime" / "market_cache" / "tdx"
LOG_DIR = REPO_ROOT / "runtime" / "logs"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tdx_downloader")
DOWNLOAD_CHUNK_SIZE = 4 * 1024 * 1024
DOWNLOAD_PROGRESS_STEP_MB = 50.0
DOWNLOAD_TIMEOUT_SECONDS = 60.0
TDX_LOOKBACK_BARS = 180
TDX_SCREENER_SNAPSHOT_NAME = "screener_snapshot.json"


def main() -> None:
    today = date.today().isoformat()
    cache_root = DEFAULT_CACHE_ROOT
    kline_dir = cache_root / "kline"
    last_update_file = cache_root / ".last_update"
    snapshot_path = cache_root / TDX_SCREENER_SNAPSHOT_NAME

    # 幂等检查
    if last_update_file.exists() and last_update_file.read_text().strip() == today:
        if not snapshot_path.exists():
            log.info("今天已下载过 TDX 数据，但缺少选股快照，开始从现有缓存补建。")
            _build_snapshot_from_existing_cache(kline_dir, snapshot_path)
            log.info("TDX 选股快照补建完成")
            return
        log.info("今天已下载过 TDX 数据，跳过。")
        return

    kline_dir.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"tdx_download_{today}.log"

    with tempfile.TemporaryDirectory(prefix="tdx_") as tmpdir:
        zip_path = Path(tmpdir) / "hsjday.zip"
        extract_dir = Path(tmpdir) / "extract"

        # 下载
        log.info(f"开始下载 {TDX_URL}")
        try:
            _download_zip(TDX_URL, zip_path)
        except Exception as exc:
            log.error(f"下载失败: {exc}")
            log_file.write_text(f"FAILED download: {exc}\n")
            sys.exit(1)
        log.info(f"下载完成，大小 {zip_path.stat().st_size / 1024 / 1024:.1f} MB")

        # 解压
        extract_dir.mkdir()
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)
        log.info("解压完成")

        # 解析并写入缓存
        from wyckoff_quant.data.tdx_day_parser import parse_day_file, symbol_from_filename
        day_files = list(extract_dir.rglob("*.DAY")) + list(extract_dir.rglob("*.day"))
        log.info(f"找到 {len(day_files)} 个 .DAY 文件")

        written = 0
        errors = 0
        now_iso = datetime.now().isoformat(timespec="seconds")
        screener_snapshot: dict[str, list[dict]] = {}
        for day_file in day_files:
            symbol = symbol_from_filename(day_file.name)
            if not symbol:
                continue
            try:
                bars = parse_day_file(day_file)
                if not bars:
                    continue
                out_path = kline_dir / f"{symbol}.json"
                payload = {"bars": bars, "prefetch_time": now_iso, "source": "tdx"}
                out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                screener_snapshot[symbol] = _trim_for_screener(bars)
                written += 1
            except Exception as exc:
                log.warning(f"解析失败 {day_file.name}: {exc}")
                errors += 1

        snapshot_payload = {
            "generated_at": now_iso,
            "lookback_bars": TDX_LOOKBACK_BARS,
            "symbols": screener_snapshot,
        }
        snapshot_path.write_text(
            json.dumps(snapshot_payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )

        # zip 和解压目录在 TemporaryDirectory 退出时自动删除
        log.info(f"写入完成：{written} 只，失败 {errors} 只")

    last_update_file.write_text(today)
    log_file.write_text(
        f"OK: written={written} errors={errors} time={now_iso}\n"
    )
    log.info("TDX 日线数据更新完成")


def _download_zip(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
        total_bytes = int(response.headers.get("Content-Length") or 0)
        downloaded = 0
        next_report = int(DOWNLOAD_PROGRESS_STEP_MB * 1024 * 1024)

        with dest.open("wb") as fh:
            while True:
                chunk = response.read(DOWNLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if downloaded >= next_report:
                    _log_download_progress(downloaded, total_bytes)
                    next_report += int(DOWNLOAD_PROGRESS_STEP_MB * 1024 * 1024)

        if downloaded and downloaded < next_report:
            _log_download_progress(downloaded, total_bytes)


def _log_download_progress(downloaded: int, total_bytes: int) -> None:
    downloaded_mb = downloaded / 1024 / 1024
    if total_bytes > 0:
        total_mb = total_bytes / 1024 / 1024
        pct = downloaded / total_bytes * 100
        log.info(
            "下载进度 %.1f / %.1f MB (%.1f%%)",
            downloaded_mb,
            total_mb,
            pct,
        )
        return
    log.info("下载进度 %.1f MB", downloaded_mb)


def _trim_for_screener(bars: list[dict]) -> list[dict]:
    trimmed = bars[-TDX_LOOKBACK_BARS:]
    return [
        {
            "date": bar["date"],
            "open": bar["open"],
            "high": bar["high"],
            "low": bar["low"],
            "close": bar["close"],
            "volume": bar["volume"],
        }
        for bar in trimmed
    ]


def _build_snapshot_from_existing_cache(kline_dir: Path, snapshot_path: Path) -> None:
    from wyckoff_quant.data.tdx_day_parser import symbol_from_filename

    symbols: dict[str, list[dict]] = {}
    for fp in kline_dir.glob("*.json"):
        try:
            payload = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        bars = payload.get("bars") or []
        if not bars:
            continue
        symbol = symbol_from_filename(fp.name) or fp.stem
        symbols[symbol] = _trim_for_screener(bars)

    snapshot_payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "lookback_bars": TDX_LOOKBACK_BARS,
        "symbols": symbols,
    }
    snapshot_path.write_text(
        json.dumps(snapshot_payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
