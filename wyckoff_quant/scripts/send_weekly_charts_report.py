#!/usr/bin/env python3
"""
每周生成 charts 报告并打包发送到飞书群。
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.scripts.generate_charts_report import (
    DEFAULT_DAILY_REPORT_PATH,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_SELECTION_RUNTIME_ROOT,
    DEFAULT_STATE_PATH,
    generate_reports,
    parse_trade_date,
)
from wyckoff_quant.interfaces.openclaw_group_notifier import OpenClawGroupNotifier


DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
DEFAULT_WEEKLY_DIR = DEFAULT_OUTPUT_DIR / "weekly"
DEFAULT_WEEKLY_STAMP = DEFAULT_WEEKLY_DIR / ".last_sent_week"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="生成周度 charts 报告 zip，并发送到 OpenClaw/飞书群。",
    )
    parser.add_argument(
        "--daily-report",
        default=str(DEFAULT_DAILY_REPORT_PATH),
        help="每日选股 JSON 路径。",
    )
    parser.add_argument(
        "--state-path",
        default=str(DEFAULT_STATE_PATH),
        help="模拟盘 state.json 路径。",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="HTML 报告输出目录。",
    )
    parser.add_argument(
        "--selection-runtime-root",
        default=str(DEFAULT_SELECTION_RUNTIME_ROOT),
        help="主选股 runtime 根目录，用于读取 agent 元数据。",
    )
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="项目 runtime 根目录，用于读取 openclaw_group_target.json。",
    )
    parser.add_argument(
        "--weekly-dir",
        default=str(DEFAULT_WEEKLY_DIR),
        help="每周 zip 输出目录。",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略周去重，强制再次生成并发送。",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只生成 HTML 和 zip，不实际发群。",
    )
    return parser


def _trade_date_from_paths(paths: list[Path]) -> str:
    for path in paths:
        stem = path.stem
        if "_" not in stem:
            continue
        candidate = stem.rsplit("_", 1)[-1]
        parsed = parse_trade_date(candidate)
        if parsed is not None:
            return parsed.isoformat()
    return date.today().isoformat()


def _week_key(trade_date: str) -> str:
    parsed = parse_trade_date(trade_date) or date.today()
    year, week, _ = parsed.isocalendar()
    return f"{year}-W{week:02d}"


def _build_bundle(
    *,
    html_paths: list[Path],
    weekly_dir: Path,
    trade_date: str,
    week_key: str,
) -> Path:
    weekly_dir.mkdir(parents=True, exist_ok=True)
    bundle_path = weekly_dir / f"charts_weekly_{week_key}_{trade_date}.zip"
    manifest = {
        "kind": "charts_weekly_bundle",
        "trade_date": trade_date,
        "week_key": week_key,
        "files": [path.name for path in html_paths],
    }
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for html_path in html_paths:
            zf.write(html_path, arcname=html_path.name)
        zf.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2),
        )
    return bundle_path


def _read_last_sent_week(stamp_path: Path) -> str:
    if not stamp_path.exists():
        return ""
    return stamp_path.read_text(encoding="utf-8").strip()


def _write_last_sent_week(stamp_path: Path, week_key: str) -> None:
    stamp_path.parent.mkdir(parents=True, exist_ok=True)
    stamp_path.write_text(week_key, encoding="utf-8")


def send_weekly_report(
    *,
    daily_report_path: Path,
    state_path: Path,
    output_dir: Path,
    selection_runtime_root: Path,
    runtime_root: Path,
    weekly_dir: Path,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    html_paths = generate_reports(
        daily_report_path=daily_report_path,
        state_path=state_path,
        output_dir=output_dir,
        selection_runtime_root=selection_runtime_root,
    )
    trade_date = _trade_date_from_paths(html_paths)
    week_key = _week_key(trade_date)
    stamp_path = weekly_dir / ".last_sent_week"
    last_sent_week = _read_last_sent_week(stamp_path)
    bundle_path = _build_bundle(
        html_paths=html_paths,
        weekly_dir=weekly_dir,
        trade_date=trade_date,
        week_key=week_key,
    )

    result: dict[str, Any] = {
        "trade_date": trade_date,
        "week_key": week_key,
        "html_paths": [str(path) for path in html_paths],
        "bundle_path": str(bundle_path),
        "status": "generated",
        "sent": False,
        "skipped": False,
        "dry_run": dry_run,
    }

    if not force and last_sent_week == week_key:
        result["status"] = "skipped"
        result["skipped"] = True
        result["skip_reason"] = f"weekly bundle already sent for {week_key}"
        return result

    if dry_run:
        result["status"] = "dry_run"
        return result

    notifier = OpenClawGroupNotifier.from_runtime_root(runtime_root / "selection_agents")
    if notifier is None:
        raise RuntimeError("未找到可用的 openclaw 群通知配置，无法发送每周报告")

    record = notifier.notify_file(
        agent_id="charts_report",
        trade_date=trade_date,
        phase="weekly_report",
        file_path=bundle_path,
        title=f"{week_key} 图表周报",
        payload={
            "week_key": week_key,
            "trade_date": trade_date,
            "html_files": [path.name for path in html_paths],
        },
    )
    result["dispatch"] = record
    if record.get("status") != "ok":
        result["status"] = "error"
        raise RuntimeError(record.get("error") or "weekly report file send failed")

    _write_last_sent_week(stamp_path, week_key)
    result["status"] = "sent"
    result["sent"] = True
    return result


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = send_weekly_report(
            daily_report_path=Path(args.daily_report),
            state_path=Path(args.state_path),
            output_dir=Path(args.output_dir),
            selection_runtime_root=Path(args.selection_runtime_root),
            runtime_root=Path(args.runtime_root),
            weekly_dir=Path(args.weekly_dir),
            force=args.force,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        print(f"weekly charts report failed: {exc}", file=sys.stderr)
        return 1

    for html_path in result.get("html_paths") or []:
        print(html_path)
    print(result.get("bundle_path"))
    if result.get("skipped"):
        print(result.get("skip_reason"))
    elif result.get("dry_run"):
        print("dry run: bundle generated, not sent")
    elif result.get("sent"):
        print("weekly charts report sent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
