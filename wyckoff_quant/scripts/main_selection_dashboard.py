#!/usr/bin/env python3
"""
Main-selection read-only dashboard CLI.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from wyckoff_quant.agents.main_selection_agents import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH
from wyckoff_quant.interfaces.ai_main_positions import (
    SCOPE_ALL,
    SCOPE_MAIN,
    SCOPE_REGISTERED,
)
from wyckoff_quant.interfaces.ai_main_selection_dashboard import (
    DASHBOARD_ACTIVITY_CACHE_BUILD,
    DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
    DASHBOARD_ACTIVITY_CACHE_CACHED,
    DASHBOARD_ACTION_EXPORT_BUNDLE,
    run_ai_main_selection_dashboard_command,
)
from wyckoff_quant.agents.main_selection_dashboard_html import (
    render_main_selection_dashboard_html,
)
from wyckoff_quant.agents.main_selection_dashboard_server import (
    DASHBOARD_LOCAL_SERVER_ENDPOINTS,
    DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
    DashboardAuthConfig,
    create_main_selection_dashboard_http_server,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="输出主策只读 dashboard snapshot。")
    payload_group = parser.add_mutually_exclusive_group()
    payload_group.add_argument(
        "--payload",
        help='JSON 字符串，例如 \'{"action":"build_dashboard_snapshot"}\'',
    )
    payload_group.add_argument("--file", help="读取 JSON 文件作为命令输入。")
    parser.add_argument("--trade-date", help="指定交易日，格式 YYYY-MM-DD。")
    parser.add_argument(
        "--runtime-root",
        "--state-root",
        dest="runtime_root",
        default=str(DEFAULT_RUNTIME_ROOT),
        help="主选股运行状态目录。",
    )
    parser.add_argument(
        "--state-path",
        default=str(DEFAULT_STATE_PATH),
        help="模拟盘状态文件路径。",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="最多返回最近多少条活动。",
    )
    parser.add_argument(
        "--activity-cache-mode",
        choices=(
            DASHBOARD_ACTIVITY_CACHE_BUILD,
            DASHBOARD_ACTIVITY_CACHE_CACHED,
            DASHBOARD_ACTIVITY_CACHE_BUILD_AND_SAVE,
        ),
        default=DASHBOARD_ACTIVITY_CACHE_BUILD,
        help="build=从事件流重建，cached=读取已保存活动，build_and_save=重建并保存活动 read model。",
    )
    parser.add_argument(
        "--build-if-missing",
        action="store_true",
        help="cached 模式找不到 latest 活动流时临时从事件流构建，但不保存。",
    )
    parser.add_argument(
        "--position-scope",
        choices=(SCOPE_MAIN, SCOPE_REGISTERED, SCOPE_ALL),
        default=SCOPE_MAIN,
        help="main=主策，registered=主策+活跃 shadow，all=全部模拟盘账户。",
    )
    parser.add_argument(
        "--readiness-snapshot-file",
        help="读取已生成的公开 continuous readiness snapshot 并投影到 dashboard。",
    )
    parser.add_argument(
        "--rehearsal-snapshot-file",
        help="读取已生成的公开 continuous rehearsal snapshot 并投影到 dashboard。",
    )
    parser.add_argument(
        "--format",
        choices=("json", "prompt"),
        default="json",
        help="输出 JSON 或适合 AI / OpenClaw 的文本摘要。",
    )
    parser.add_argument("--json-out", help="把 JSON 结果写到指定文件。")
    parser.add_argument("--html-out", help="把 dashboard snapshot 渲染成可打开的静态 HTML。")
    parser.add_argument(
        "--bundle-out",
        help="导出可静态打开/托管的 dashboard web bundle 目录。",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="启动只读本地 dashboard HTTP server，不写 bundle 文件。",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="本地 dashboard server 监听地址。",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="本地 dashboard server 监听端口；传 0 可由系统分配临时端口。",
    )
    parser.add_argument(
        "--auth",
        action="store_true",
        help="为 server 启用登录页；账号/密码从环境变量读取。",
    )
    parser.add_argument(
        "--auth-user",
        default=os.environ.get("WYCKOFF_DASHBOARD_USER", ""),
        help="登录账号；默认读取 WYCKOFF_DASHBOARD_USER。",
    )
    parser.add_argument(
        "--auth-users-env",
        default="WYCKOFF_DASHBOARD_USERS",
        help="保存多登录账号的环境变量名；支持 JSON 对象或 user:password,user2:password2。",
    )
    parser.add_argument(
        "--auth-password-env",
        default="WYCKOFF_DASHBOARD_PASSWORD",
        help="保存登录密码的环境变量名。",
    )
    parser.add_argument(
        "--auth-session-secret-env",
        default="WYCKOFF_DASHBOARD_SESSION_SECRET",
        help="保存会话签名密钥的环境变量名；未设置时由账号密码派生。",
    )
    parser.add_argument(
        "--auth-cookie-secure",
        action="store_true",
        help="给登录 cookie 加 Secure 标记；仅在 HTTPS 反代后使用。",
    )
    return parser


def _load_command(args: argparse.Namespace) -> dict[str, object]:
    if args.file:
        return json.loads(Path(args.file).read_text(encoding="utf-8"))
    if args.payload:
        return json.loads(args.payload)
    if not sys.stdin.isatty():
        raw = sys.stdin.read().strip()
        if raw:
            return json.loads(raw)
    return {
        "action": (
            DASHBOARD_ACTION_EXPORT_BUNDLE
            if args.bundle_out and not args.serve
            else "build_dashboard_snapshot"
        ),
        "trade_date": args.trade_date,
        "limit": args.limit,
        "activity_cache_mode": args.activity_cache_mode,
        "position_scope": args.position_scope,
        "build_if_missing": args.build_if_missing,
        "readiness_snapshot_file": args.readiness_snapshot_file,
        "rehearsal_snapshot_file": args.rehearsal_snapshot_file,
        "bundle_output_dir": args.bundle_out,
    }


def _write_json_out(path_text: str, payload: dict[str, object]) -> None:
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_html_out(path_text: str, payload: dict[str, object]) -> None:
    snapshot = payload.get("dashboard_snapshot") or payload.get("snapshot") or {}
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_main_selection_dashboard_html(snapshot), encoding="utf-8")


def _public_error_message(exc: Exception) -> str:
    if str(exc) == "dashboard input file is missing or unreadable":
        return "输入文件不存在或不可读取。"
    if isinstance(exc, FileNotFoundError):
        return "输入文件不存在或不可读取。"
    if isinstance(exc, PermissionError):
        return "输入文件无读取权限。"
    if isinstance(exc, OSError):
        return "dashboard bundle 输出目录不可写。"
    return str(exc)


def _serve(args: argparse.Namespace, command: dict[str, object]) -> int:
    auth_config = DashboardAuthConfig.from_env(
        enabled=bool(args.auth),
        username=args.auth_user,
        users_env=args.auth_users_env,
        password_env=args.auth_password_env,
        session_secret_env=args.auth_session_secret_env,
        cookie_secure=bool(args.auth_cookie_secure),
    )
    try:
        server = create_main_selection_dashboard_http_server(
            host=args.host,
            port=args.port,
            command=command,
            runtime_root=args.runtime_root,
            state_path=args.state_path,
            auth_config=auth_config,
        )
    except OSError as exc:
        raise RuntimeError("dashboard server 无法启动，请检查 host/port 是否可用。") from exc
    bound_host, bound_port = server.server_address[:2]
    display_host = "127.0.0.1" if str(bound_host) in {"0.0.0.0", "::"} else bound_host
    startup_payload = {
        "ok": True,
        "interface_version": DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
        "url": f"http://{display_host}:{bound_port}/",
        "read_only": True,
        "execution_enabled": False,
        "auth_enabled": bool(auth_config.enabled),
        "endpoints": list(DASHBOARD_LOCAL_SERVER_ENDPOINTS),
    }
    print(json.dumps(startup_payload, ensure_ascii=False, indent=2), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


def main() -> int:
    args = build_parser().parse_args()
    try:
        command = _load_command(args)
        if args.serve:
            return _serve(args, command)
        if args.bundle_out:
            command = dict(command)
            command["bundle_output_dir"] = args.bundle_out
            command["action"] = DASHBOARD_ACTION_EXPORT_BUNDLE
        result = run_ai_main_selection_dashboard_command(
            command,
            runtime_root=args.runtime_root,
            state_path=args.state_path,
        )
    except Exception as exc:
        error = {"ok": False, "error": _public_error_message(exc)}
        print(json.dumps(error, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1

    if args.json_out:
        _write_json_out(args.json_out, result)
    if args.html_out:
        _write_html_out(args.html_out, result)

    if args.format == "prompt":
        print(result.get("prompt_context") or "")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
