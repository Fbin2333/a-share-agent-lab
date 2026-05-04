"""Read-only local HTTP server for public main-selection dashboard snapshots."""

from __future__ import annotations

import json
import base64
import hashlib
import hmac
import os
import time
from datetime import datetime
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, unquote, urlsplit

from wyckoff_quant.agents.main_selection_contracts import DEFAULT_RUNTIME_ROOT
from wyckoff_quant.agents.main_selection_dashboard_bundle import (
    DASHBOARD_WEB_BUNDLE_HTML_FILE,
    DASHBOARD_WEB_BUNDLE_MANIFEST_FILE,
    DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE,
    DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
    build_main_selection_dashboard_web_bundle_manifest,
)
from wyckoff_quant.agents.main_selection_dashboard_html import (
    build_main_selection_agent_detail_pages,
    render_main_selection_dashboard_html,
)
from wyckoff_quant.core.paper_trading_engine import DEFAULT_STATE_PATH


DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION = "main-selection-dashboard-local-server/v1"
DASHBOARD_AUTH_INTERFACE_VERSION = "main-selection-dashboard-auth/v1"
DASHBOARD_AUTH_COOKIE_NAME = "wyckoff_dashboard_session"
DASHBOARD_LOGIN_PATH = "/login"
DASHBOARD_LOGOUT_PATH = "/logout"
DASHBOARD_LOCAL_SERVER_ENDPOINTS = (
    "/",
    f"/{DASHBOARD_WEB_BUNDLE_HTML_FILE}",
    "/agents/<agent>.html",
    f"/{DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE}",
    f"/{DASHBOARD_WEB_BUNDLE_MANIFEST_FILE}",
    DASHBOARD_LOGIN_PATH,
    DASHBOARD_LOGOUT_PATH,
    "/health",
    "/health.json",
    "/status",
    "/status.json",
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def _json_text(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _normalize_request_path(raw_path: str) -> str | None:
    decoded = unquote(urlsplit(raw_path).path or "/")
    if "\x00" in decoded or "\\" in decoded:
        return None
    parts = [part for part in decoded.split("/") if part]
    if any(part in (".", "..") for part in parts):
        return None
    return "/" + "/".join(parts) if parts else "/"


def _allowed_methods_for_path(path: str, *, auth_enabled: bool) -> tuple[str, ...]:
    if not auth_enabled:
        return ("GET", "HEAD")
    if path == DASHBOARD_LOGIN_PATH:
        return ("GET", "HEAD", "POST")
    if path == DASHBOARD_LOGOUT_PATH:
        return ("POST",)
    return ("GET", "HEAD")


def _allow_header(methods: tuple[str, ...]) -> str:
    return ", ".join(methods)


@dataclass(frozen=True)
class DashboardAuthConfig:
    """Optional stateless login protection for the read-only dashboard."""

    enabled: bool = False
    username: str = ""
    password: str = ""
    credentials: tuple[tuple[str, str], ...] = ()
    session_secret: str = ""
    session_ttl_seconds: int = 60 * 60 * 12
    cookie_secure: bool = False

    @classmethod
    def disabled(cls) -> "DashboardAuthConfig":
        return cls(enabled=False)

    @classmethod
    def from_env(
        cls,
        *,
        enabled: bool,
        username: str | None = None,
        users_env: str = "WYCKOFF_DASHBOARD_USERS",
        password_env: str = "WYCKOFF_DASHBOARD_PASSWORD",
        session_secret_env: str = "WYCKOFF_DASHBOARD_SESSION_SECRET",
        cookie_secure: bool = False,
    ) -> "DashboardAuthConfig":
        if not enabled:
            return cls.disabled()
        resolved_credentials = _parse_auth_credentials(os.environ.get(users_env) or "")
        resolved_username = str(username or os.environ.get("WYCKOFF_DASHBOARD_USER") or "").strip()
        resolved_password = os.environ.get(password_env) or ""
        if not resolved_credentials and resolved_username and resolved_password:
            resolved_credentials = ((resolved_username, resolved_password),)
        resolved_secret = os.environ.get(session_secret_env) or ""
        if not resolved_credentials:
            raise ValueError("dashboard auth requires username/password env or users env")
        if not resolved_secret:
            secret_seed = "\n".join(f"{item[0]}:{item[1]}" for item in resolved_credentials)
            resolved_secret = hashlib.sha256(
                secret_seed.encode("utf-8")
            ).hexdigest()
        return cls(
            enabled=True,
            username=resolved_credentials[0][0],
            password=resolved_credentials[0][1],
            credentials=resolved_credentials,
            session_secret=resolved_secret,
            cookie_secure=bool(cookie_secure),
        )

    def is_configured(self) -> bool:
        return bool(self.enabled and self.credential_pairs() and self.session_secret)

    def credential_pairs(self) -> tuple[tuple[str, str], ...]:
        if self.credentials:
            return tuple(
                (str(username), str(password))
                for username, password in self.credentials
                if str(username) and str(password)
            )
        if self.username and self.password:
            return ((self.username, self.password),)
        return ()

    def has_username(self, username: str) -> bool:
        return any(
            hmac.compare_digest(str(username), configured_username)
            for configured_username, _ in self.credential_pairs()
        )

    def password_matches(self, username: str, password: str) -> bool:
        for configured_username, configured_password in self.credential_pairs():
            if hmac.compare_digest(str(username), configured_username) and hmac.compare_digest(
                str(password),
                configured_password,
            ):
                return True
        return False


def _parse_auth_credentials(raw_value: str) -> tuple[tuple[str, str], ...]:
    text = str(raw_value or "").strip()
    if not text:
        return ()
    pairs: list[tuple[str, str]] = []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, Mapping):
        for username, password in parsed.items():
            username_text = str(username).strip()
            password_text = str(password)
            if username_text and password_text:
                pairs.append((username_text, password_text))
    elif isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, Mapping):
                continue
            username_text = str(item.get("username") or "").strip()
            password_text = str(item.get("password") or "")
            if username_text and password_text:
                pairs.append((username_text, password_text))
    else:
        for segment in text.replace(";", ",").split(","):
            segment = segment.strip()
            if not segment:
                continue
            separator = ":" if ":" in segment else "="
            if separator not in segment:
                continue
            username_text, password_text = segment.split(separator, 1)
            username_text = username_text.strip()
            if username_text and password_text:
                pairs.append((username_text, password_text))
    deduped: dict[str, str] = {}
    for username_text, password_text in pairs:
        deduped[username_text] = password_text
    return tuple(deduped.items())


def _auth_signature(config: DashboardAuthConfig, username: str, expires_at: int) -> str:
    payload = f"{username}:{expires_at}".encode("utf-8")
    return hmac.new(
        config.session_secret.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()


def _encode_session_token(config: DashboardAuthConfig, username: str) -> str:
    expires_at = int(time.time()) + int(config.session_ttl_seconds)
    signature = _auth_signature(config, username, expires_at)
    raw = f"{username}:{expires_at}:{signature}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_session_token(token: str) -> tuple[str, int, str] | None:
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
    except Exception:
        return None
    parts = raw.split(":", 2)
    if len(parts) != 3:
        return None
    try:
        expires_at = int(parts[1])
    except ValueError:
        return None
    return parts[0], expires_at, parts[2]


def _extract_cookie(headers: Mapping[str, str] | None, name: str) -> str:
    cookie_header = ""
    for key, value in dict(headers or {}).items():
        if str(key).lower() == "cookie":
            cookie_header = str(value)
            break
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        cookie_name, cookie_value = part.split("=", 1)
        if cookie_name.strip() == name:
            return cookie_value.strip()
    return ""


def _is_authenticated(
    *,
    config: DashboardAuthConfig,
    headers: Mapping[str, str] | None,
) -> bool:
    if not config.enabled:
        return True
    if not config.is_configured():
        return False
    decoded = _decode_session_token(_extract_cookie(headers, DASHBOARD_AUTH_COOKIE_NAME))
    if decoded is None:
        return False
    username, expires_at, signature = decoded
    if not config.has_username(username) or expires_at < int(time.time()):
        return False
    expected = _auth_signature(config, username, expires_at)
    return hmac.compare_digest(expected, signature)


def _session_cookie(config: DashboardAuthConfig, username: str) -> str:
    token = _encode_session_token(config, username)
    parts = [
        f"{DASHBOARD_AUTH_COOKIE_NAME}={token}",
        "Path=/",
        f"Max-Age={int(config.session_ttl_seconds)}",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if config.cookie_secure:
        parts.append("Secure")
    return "; ".join(parts)


def _clear_session_cookie() -> str:
    return (
        f"{DASHBOARD_AUTH_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
    )


def _login_html(*, failed: bool = False) -> str:
    error = (
        '<p class="login-error" role="alert">登录失败，请检查账号和密码。</p>'
        if failed
        else ""
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="dashboard-auth-version" content="{DASHBOARD_AUTH_INTERFACE_VERSION}">
  <title>Wyckoff Quant 登录</title>
  <style>
    :root {{ color-scheme: light; --bg: #f6f4ef; --panel: #fff; --line: #d9d7d1; --text: #171717; --muted: #6d6a63; --accent: #2f6f65; --bad: #a33a35; }}
    * {{ box-sizing: border-box; }}
    body {{ min-height: 100vh; margin: 0; display: grid; place-items: center; background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
    main {{ width: min(420px, calc(100vw - 28px)); background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 22px; box-shadow: 0 18px 42px rgba(31, 34, 36, .08); }}
    h1 {{ margin: 0 0 6px; font-size: 22px; letter-spacing: 0; }}
    p {{ margin: 0 0 16px; color: var(--muted); }}
    label {{ display: grid; gap: 6px; margin: 0 0 12px; color: var(--muted); font-size: 13px; }}
    input {{ width: 100%; min-height: 40px; border: 1px solid var(--line); border-radius: 6px; padding: 8px 10px; font-size: 15px; color: var(--text); }}
    button {{ width: 100%; min-height: 42px; border: 0; border-radius: 6px; background: var(--accent); color: #fff; font-weight: 700; font-size: 15px; }}
    .login-error {{ color: var(--bad); }}
    .safe {{ margin-top: 14px; font-size: 12px; }}
  </style>
</head>
<body>
  <main data-section="login">
    <h1>Wyckoff Quant 主策控制台</h1>
    <p>仅限自己人访问。登录后进入只读运营台，不执行交易。</p>
    {error}
    <form method="post" action="{DASHBOARD_LOGIN_PATH}" autocomplete="off">
      <label>账号<input name="username" autocomplete="username" required></label>
      <label>密码<input name="password" type="password" autocomplete="current-password" required></label>
      <button type="submit">登录</button>
    </form>
    <p class="safe">安全边界：只读，不接实盘，不写账本。</p>
  </main>
</body>
</html>
"""


class _DashboardConsoleProvider:
    def __init__(
        self,
        *,
        command: Mapping[str, Any] | None = None,
        runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
        state_path: str | Path = DEFAULT_STATE_PATH,
        quote_provider: Any | None = None,
        list_agents_fn: Any | None = None,
        auth_config: DashboardAuthConfig | None = None,
    ) -> None:
        self.command = dict(command or {})
        self.runtime_root = runtime_root
        self.state_path = state_path
        self.quote_provider = quote_provider
        self.list_agents_fn = list_agents_fn
        self.auth_config = auth_config or DashboardAuthConfig.disabled()

    def _dashboard_result(self) -> dict[str, Any]:
        from wyckoff_quant.interfaces.ai_main_selection_dashboard import (
            DASHBOARD_ACTIVITY_CACHE_BUILD,
            DASHBOARD_ACTION_BUILD,
            run_ai_main_selection_dashboard_command,
        )

        command = dict(self.command)
        command["action"] = DASHBOARD_ACTION_BUILD
        if (
            str(command.get("activity_cache_mode") or "")
            .strip()
            .lower()
            .replace("-", "_")
            in {"build_and_save", "build_save", "build_and_cache", "save"}
        ):
            command["activity_cache_mode"] = DASHBOARD_ACTIVITY_CACHE_BUILD
        return run_ai_main_selection_dashboard_command(
            command,
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            quote_provider=self.quote_provider,
            list_agents_fn=self.list_agents_fn,
        )

    def snapshot(self) -> dict[str, Any]:
        result = self._dashboard_result()
        snapshot = result.get("dashboard_snapshot")
        return dict(snapshot) if isinstance(snapshot, Mapping) else {}

    def html(self) -> str:
        return render_main_selection_dashboard_html(self.snapshot())

    def agent_pages(self) -> dict[str, str]:
        return build_main_selection_agent_detail_pages(self.snapshot())

    def manifest(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        dashboard_json = _json_text(snapshot)
        html_text = render_main_selection_dashboard_html(snapshot)
        agent_pages = build_main_selection_agent_detail_pages(snapshot)
        return build_main_selection_dashboard_web_bundle_manifest(
            snapshot,
            dashboard_json=dashboard_json,
            html_text=html_text,
            agent_pages=agent_pages,
        )

    def health(self) -> dict[str, Any]:
        return {
            "interface_version": DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
            "status": "ok",
            "read_only": True,
            "execution_enabled": False,
            "auth_enabled": bool(self.auth_config.enabled),
            "auth_interface_version": DASHBOARD_AUTH_INTERFACE_VERSION,
            "bundle_contract": DASHBOARD_WEB_BUNDLE_INTERFACE_VERSION,
            "allowed_methods": ["GET", "HEAD"],
            "auth_post_endpoints": (
                [DASHBOARD_LOGIN_PATH, DASHBOARD_LOGOUT_PATH]
                if self.auth_config.enabled
                else []
            ),
            "endpoints": list(DASHBOARD_LOCAL_SERVER_ENDPOINTS),
            "generated_at": _now_iso(),
        }


def _response(
    status: int,
    body: bytes,
    content_type: str,
    *,
    include_body: bool,
    extra_headers: Mapping[str, str] | None = None,
    allow_form_post: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
    }
    if content_type.startswith("text/html"):
        form_action = "'self'" if allow_form_post else "'none'"
        headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            f"base-uri 'none'; form-action {form_action}; frame-ancestors 'none'"
        )
    headers.update({str(key): str(value) for key, value in dict(extra_headers or {}).items()})
    return status, headers, body if include_body else b""


def _json_response(
    status: int,
    payload: Mapping[str, Any],
    *,
    include_body: bool,
    extra_headers: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    return _response(
        status,
        _json_bytes(payload),
        "application/json; charset=utf-8",
        include_body=include_body,
        extra_headers=extra_headers,
    )


def _login_response(
    *,
    status: int = 200,
    failed: bool = False,
    include_body: bool = True,
    extra_headers: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    return _response(
        status,
        _login_html(failed=failed).encode("utf-8"),
        "text/html; charset=utf-8",
        include_body=include_body,
        extra_headers=extra_headers,
        allow_form_post=True,
    )


def _server_response_for_console(
    *,
    method: str,
    raw_path: str,
    console: _DashboardConsoleProvider,
    include_body: bool = True,
    request_headers: Mapping[str, str] | None = None,
    request_body: bytes = b"",
    auth_config: DashboardAuthConfig | None = None,
) -> tuple[int, dict[str, str], bytes]:
    normalized_method = str(method or "").upper()
    config = auth_config or DashboardAuthConfig.disabled()
    path = _normalize_request_path(raw_path)
    if path is None:
        return _json_response(
            400,
            {"ok": False, "error": "invalid_path"},
            include_body=include_body and normalized_method != "HEAD",
        )
    allowed_methods = _allowed_methods_for_path(path, auth_enabled=config.enabled)
    if normalized_method not in allowed_methods:
        return _json_response(
            405,
            {
                "ok": False,
                "error": "method_not_allowed",
                "allowed_methods": list(allowed_methods),
            },
            include_body=include_body and normalized_method != "HEAD",
            extra_headers={"Allow": _allow_header(allowed_methods)},
        )
    include_payload = include_body and normalized_method != "HEAD"

    if config.enabled:
        if path == DASHBOARD_LOGIN_PATH and normalized_method in {"GET", "HEAD"}:
            return _login_response(include_body=include_payload)
        if path == DASHBOARD_LOGIN_PATH and normalized_method == "POST":
            form = parse_qs(request_body.decode("utf-8", errors="replace"), keep_blank_values=True)
            username = (form.get("username") or [""])[0]
            password = (form.get("password") or [""])[0]
            if config.is_configured() and config.password_matches(str(username), str(password)):
                return _response(
                    303,
                    b"",
                    "text/plain; charset=utf-8",
                    include_body=False,
                    extra_headers={
                        "Location": "/",
                        "Set-Cookie": _session_cookie(config, str(username)),
                    },
                )
            return _login_response(status=401, failed=True, include_body=include_payload)
        if path == DASHBOARD_LOGOUT_PATH and normalized_method == "POST":
            return _response(
                303,
                b"",
                "text/plain; charset=utf-8",
                include_body=False,
                extra_headers={
                    "Location": DASHBOARD_LOGIN_PATH,
                    "Set-Cookie": _clear_session_cookie(),
                },
            )
        if path not in {"/health", "/health.json", "/status", "/status.json"} and not _is_authenticated(
            config=config,
            headers=request_headers,
        ):
            if path in ("/", f"/{DASHBOARD_WEB_BUNDLE_HTML_FILE}") or path.startswith("/agents/"):
                return _login_response(include_body=include_payload)
            return _json_response(
                401,
                {"ok": False, "error": "authentication_required"},
                include_body=include_payload,
            )
    try:
        if path in ("/", f"/{DASHBOARD_WEB_BUNDLE_HTML_FILE}"):
            return _response(
                200,
                console.html().encode("utf-8"),
                "text/html; charset=utf-8",
                include_body=include_payload,
            )
        agent_pages = console.agent_pages()
        agent_page = agent_pages.get(path.lstrip("/"))
        if agent_page is not None:
            return _response(
                200,
                agent_page.encode("utf-8"),
                "text/html; charset=utf-8",
                include_body=include_payload,
            )
        if path == f"/{DASHBOARD_WEB_BUNDLE_SNAPSHOT_FILE}":
            return _json_response(200, console.snapshot(), include_body=include_payload)
        if path == f"/{DASHBOARD_WEB_BUNDLE_MANIFEST_FILE}":
            return _json_response(200, console.manifest(), include_body=include_payload)
        if path in ("/health", "/health.json", "/status", "/status.json"):
            return _json_response(200, console.health(), include_body=include_payload)
    except Exception:
        return _json_response(
            500,
            {"ok": False, "error": "dashboard_server_error"},
            include_body=include_payload,
        )

    return _json_response(
        404,
        {"ok": False, "error": "not_found"},
        include_body=include_payload,
    )


class _MainSelectionDashboardRequestHandler(BaseHTTPRequestHandler):
    server_version = "WyckoffMainSelectionDashboard/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        del format, args

    @property
    def console(self) -> _DashboardConsoleProvider:
        return self.server.dashboard_console  # type: ignore[attr-defined]

    @property
    def auth_config(self) -> DashboardAuthConfig:
        return self.server.dashboard_auth_config  # type: ignore[attr-defined]

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler name
        self._handle_read(include_body=True)

    def do_HEAD(self) -> None:  # noqa: N802 - stdlib handler name
        self._handle_read(include_body=False)

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler name
        self._handle_post()

    def do_PUT(self) -> None:  # noqa: N802 - stdlib handler name
        self._reject_method()

    def do_PATCH(self) -> None:  # noqa: N802 - stdlib handler name
        self._reject_method()

    def do_DELETE(self) -> None:  # noqa: N802 - stdlib handler name
        self._reject_method()

    def do_OPTIONS(self) -> None:  # noqa: N802 - stdlib handler name
        self._reject_method()

    def do_TRACE(self) -> None:  # noqa: N802 - stdlib handler name
        self._reject_method()

    def do_CONNECT(self) -> None:  # noqa: N802 - stdlib handler name
        self._reject_method()

    def send_error(  # noqa: D102 - keep stdlib override compact
        self,
        code: int,
        message: str | None = None,
        explain: str | None = None,
    ) -> None:
        del message, explain
        if int(code) == 501:
            self._write_prebuilt_response(
                _json_response(
                    405,
                    {
                        "ok": False,
                        "error": "method_not_allowed",
                        "allowed_methods": ["GET", "HEAD"],
                    },
                    include_body=True,
                    extra_headers={"Allow": "GET, HEAD"},
                )
            )
            return
        self._write_prebuilt_response(
            _json_response(
                int(code),
                {"ok": False, "error": "request_error"},
                include_body=True,
            )
        )

    def _reject_method(self) -> None:
        self._write_prebuilt_response(
            _server_response_for_console(
                method=self.command,
                raw_path=self.path,
                console=self.console,
                request_headers=dict(self.headers.items()),
                auth_config=self.auth_config,
            )
        )

    def _handle_read(self, *, include_body: bool) -> None:
        self._write_prebuilt_response(
            _server_response_for_console(
                method=self.command,
                raw_path=self.path,
                console=self.console,
                include_body=include_body,
                request_headers=dict(self.headers.items()),
                auth_config=self.auth_config,
            )
        )

    def _handle_post(self) -> None:
        content_length = min(int(self.headers.get("Content-Length") or 0), 8192)
        body = self.rfile.read(content_length) if content_length > 0 else b""
        self._write_prebuilt_response(
            _server_response_for_console(
                method=self.command,
                raw_path=self.path,
                console=self.console,
                include_body=True,
                request_headers=dict(self.headers.items()),
                request_body=body,
                auth_config=self.auth_config,
            )
        )

    def _write_prebuilt_response(
        self,
        response: tuple[int, dict[str, str], bytes],
    ) -> None:
        status, headers, body = response
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)


def create_main_selection_dashboard_http_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    command: Mapping[str, Any] | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    state_path: str | Path = DEFAULT_STATE_PATH,
    quote_provider: Any | None = None,
    list_agents_fn: Any | None = None,
    auth_config: DashboardAuthConfig | None = None,
) -> ThreadingHTTPServer:
    """Create a read-only local server for public dashboard endpoints."""

    server = ThreadingHTTPServer((host, int(port)), _MainSelectionDashboardRequestHandler)
    resolved_auth_config = auth_config or DashboardAuthConfig.disabled()
    server.dashboard_auth_config = resolved_auth_config  # type: ignore[attr-defined]
    server.dashboard_console = _DashboardConsoleProvider(  # type: ignore[attr-defined]
        command=command,
        runtime_root=runtime_root,
        state_path=state_path,
        quote_provider=quote_provider,
        list_agents_fn=list_agents_fn,
        auth_config=resolved_auth_config,
    )
    return server


def build_main_selection_dashboard_server_response(
    *,
    method: str,
    path: str,
    command: Mapping[str, Any] | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    state_path: str | Path = DEFAULT_STATE_PATH,
    quote_provider: Any | None = None,
    list_agents_fn: Any | None = None,
    include_body: bool = True,
    request_headers: Mapping[str, str] | None = None,
    request_body: bytes = b"",
    auth_config: DashboardAuthConfig | None = None,
) -> dict[str, Any]:
    """Build the exact HTTP response payload for a dashboard server request."""

    console = _DashboardConsoleProvider(
        command=command,
        runtime_root=runtime_root,
        state_path=state_path,
        quote_provider=quote_provider,
        list_agents_fn=list_agents_fn,
        auth_config=auth_config,
    )
    status, headers, body = _server_response_for_console(
        method=method,
        raw_path=path,
        console=console,
        include_body=include_body,
        request_headers=request_headers,
        request_body=request_body,
        auth_config=auth_config,
    )
    return {
        "status": status,
        "headers": headers,
        "body": body,
    }


def serve_main_selection_dashboard_console(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    command: Mapping[str, Any] | None = None,
    runtime_root: str | Path = DEFAULT_RUNTIME_ROOT,
    state_path: str | Path = DEFAULT_STATE_PATH,
    quote_provider: Any | None = None,
    list_agents_fn: Any | None = None,
    auth_config: DashboardAuthConfig | None = None,
) -> None:
    """Run the read-only local dashboard server until interrupted."""

    server = create_main_selection_dashboard_http_server(
        host=host,
        port=port,
        command=command,
        runtime_root=runtime_root,
        state_path=state_path,
        quote_provider=quote_provider,
        list_agents_fn=list_agents_fn,
        auth_config=auth_config,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()


__all__ = [
    "DASHBOARD_AUTH_COOKIE_NAME",
    "DASHBOARD_AUTH_INTERFACE_VERSION",
    "DASHBOARD_LOGIN_PATH",
    "DASHBOARD_LOGOUT_PATH",
    "DASHBOARD_LOCAL_SERVER_ENDPOINTS",
    "DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION",
    "DashboardAuthConfig",
    "build_main_selection_dashboard_server_response",
    "create_main_selection_dashboard_http_server",
    "serve_main_selection_dashboard_console",
]
