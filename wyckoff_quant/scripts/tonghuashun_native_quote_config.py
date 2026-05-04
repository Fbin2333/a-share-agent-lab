"""
同花顺原生行情配置提取 CLI。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.data.tonghuashun_native_quote_config import (
    DEFAULT_PREFERENCES_PATH,
    read_tonghuashun_native_quote_config,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="读取同花顺 Mac 原生行情配置。")
    parser.add_argument(
        "--preferences-path",
        default=str(DEFAULT_PREFERENCES_PATH),
        help="偏好设置 plist 路径。",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="输出完整 JSON。",
    )
    return parser


def _print_prompt(result: dict) -> None:
    print("=" * 72)
    print("同花顺原生行情配置")
    print("=" * 72)
    print(f"AppVersion: {result.get('app_version') or 'N/A'}")
    print(f"Product: {result.get('product') or 'N/A'}")
    print(f"Level2: {result.get('user_level2') or '0'}")
    print(f"Supports realorder: {result.get('supports_realorder')}")
    print(f"Supports calcprice: {result.get('supports_calcprice')}")
    print(f"Trade stalls state: {result.get('quote_preferences', {}).get('trade_stalls_state')}")
    print()

    print("[Discovered services]")
    for item in result.get("discovered_services", []):
        print(f"- {item}")
    if not result.get("discovered_services"):
        print("- none")

    print("\n[HQ DNS clusters]")
    for cluster in result.get("hqdns_clusters", [])[:8]:
        caps = ",".join(cluster.get("capabilities", [])) or "-"
        print(
            f"- {cluster.get('primary_host')}:{cluster.get('port')} "
            f"| caps={caps} | label={cluster.get('label') or '-'}"
        )
    if not result.get("hqdns_clusters"):
        print("- none")

    print("\n[WG clusters]")
    for cluster in result.get("wg_clusters", [])[:8]:
        caps = ",".join(cluster.get("capabilities", [])) or "-"
        print(
            f"- {cluster.get('primary_host')}:{cluster.get('port')} "
            f"| caps={caps} | label={cluster.get('label') or '-'}"
        )
    if not result.get("wg_clusters"):
        print("- none")

    print("\n[Module hints]")
    for item in result.get("module_hints", [])[:12]:
        print(f"- {item['key']}")
    if not result.get("module_hints"):
        print("- none")


def main() -> int:
    args = _build_parser().parse_args()
    result = read_tonghuashun_native_quote_config(args.preferences_path)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_prompt(result)
        print("\n[JSON]")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
