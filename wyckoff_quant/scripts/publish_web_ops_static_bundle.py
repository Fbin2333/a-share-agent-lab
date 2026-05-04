#!/usr/bin/env python3
"""Publish the read-only web ops console as a static cloud bundle."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_continuous_paper import (
    DEFAULT_CONTINUOUS_PAPER_STATE_PATH,
)
from wyckoff_quant.agents.main_selection_web_static_publish import (
    DEFAULT_ORDER_SIGNATURE_FILE,
    DEFAULT_STATIC_BUNDLE_DIR,
    DEFAULT_STATIC_REMOTE_ROOT,
    publish_main_selection_web_static_bundle,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="发布 Web ops console 静态 bundle。")
    parser.add_argument(
        "--runtime-root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主策 runtime 根目录。",
    )
    parser.add_argument(
        "--state-path",
        default=str(DEFAULT_CONTINUOUS_PAPER_STATE_PATH),
        help="连续模拟盘 state.json。",
    )
    parser.add_argument(
        "--bundle-dir",
        default=str(DEFAULT_STATIC_BUNDLE_DIR),
        help="本机静态 bundle 输出目录。",
    )
    parser.add_argument(
        "--signature-file",
        default=str(DEFAULT_ORDER_SIGNATURE_FILE),
        help="最近一次已发布订单签名文件。",
    )
    parser.add_argument(
        "--only-if-order-changed",
        action="store_true",
        help="只有连续模拟盘订单签名变化时才发布。",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略订单签名，强制发布一次。",
    )
    parser.add_argument(
        "--remote-host",
        default=os.environ.get("WYCKOFF_WEB_STATIC_REMOTE_HOST", ""),
        help="云服务器地址；为空时只生成本地 bundle。",
    )
    parser.add_argument(
        "--remote-user",
        default=os.environ.get("WYCKOFF_WEB_STATIC_REMOTE_USER", "root"),
        help="云服务器 SSH 用户。",
    )
    parser.add_argument(
        "--remote-root",
        default=os.environ.get("WYCKOFF_WEB_STATIC_REMOTE_ROOT", DEFAULT_STATIC_REMOTE_ROOT),
        help="云服务器静态发布根目录。",
    )
    parser.add_argument(
        "--ssh-key",
        default=os.environ.get(
            "WYCKOFF_WEB_STATIC_SSH_KEY",
            str(Path.home() / ".ssh" / "id_ed25519_github"),
        ),
        help="SSH 私钥路径。",
    )
    parser.add_argument(
        "--ssh-port",
        type=int,
        default=int(os.environ.get("WYCKOFF_WEB_STATIC_SSH_PORT", "22")),
        help="SSH 端口。",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = publish_main_selection_web_static_bundle(
            runtime_root=args.runtime_root,
            state_path=args.state_path,
            bundle_dir=args.bundle_dir,
            signature_file=args.signature_file,
            only_if_order_changed=bool(args.only_if_order_changed),
            force=bool(args.force),
            remote_host=args.remote_host,
            remote_user=args.remote_user,
            remote_root=args.remote_root,
            ssh_key=args.ssh_key,
            ssh_port=args.ssh_port,
        )
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "web ops static publish failed",
                    "detail": str(exc),
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
