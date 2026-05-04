#!/usr/bin/env python3
"""Standalone authenticated static server for the cloud web ops entry.

This file intentionally has no project imports so it can run on a small cloud
host with only the Python standard library.
"""

import base64
import hashlib
import hmac
import html
import json
import mimetypes
import os
import posixpath
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn


COOKIE_NAME = "wyckoff_static_session"
DEFAULT_STATIC_ROOT = "/var/www/wyckoff-quant-console/current"
DEFAULT_SESSION_SECONDS = 7 * 24 * 60 * 60


def parse_credentials():
    raw = os.environ.get("WYCKOFF_DASHBOARD_USERS", "").strip()
    if raw:
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            return {str(k): str(v) for k, v in payload.items() if str(k)}
        credentials = {}
        for item in raw.split(","):
            if ":" not in item:
                continue
            username, password = item.split(":", 1)
            username = username.strip()
            if username:
                credentials[username] = password
        if credentials:
            return credentials
    username = os.environ.get("WYCKOFF_DASHBOARD_USER", "").strip()
    password = os.environ.get("WYCKOFF_DASHBOARD_PASSWORD", "")
    if username and password:
        return {username: password}
    raise RuntimeError("WYCKOFF_DASHBOARD_USERS or WYCKOFF_DASHBOARD_USER/PASSWORD is required")


def session_secret(credentials):
    configured = os.environ.get("WYCKOFF_DASHBOARD_SESSION_SECRET", "").strip()
    if configured:
        return configured.encode("utf-8")
    seed = json.dumps(credentials, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(seed.encode("utf-8")).digest()


def b64_encode(text):
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def b64_decode(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii")).decode("utf-8")


def sign(secret, username, expires):
    body = "%s|%s" % (username, expires)
    return hmac.new(secret, body.encode("utf-8"), hashlib.sha256).hexdigest()


def make_cookie(secret, username, ttl_seconds):
    expires = str(int(time.time()) + int(ttl_seconds))
    signature = sign(secret, username, expires)
    return b64_encode("%s|%s|%s" % (username, expires, signature))


def parse_cookie_header(header):
    cookies = {}
    for part in str(header or "").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        cookies[name.strip()] = value.strip()
    return cookies


class StaticAuthHandler(BaseHTTPRequestHandler):
    server_version = "WyckoffStaticOps/1.0"

    def _send_security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )

    def _write_bytes(self, status, content_type, body, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, location, extra_headers=None):
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self._send_security_headers()
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _authenticated_user(self):
        cookie = parse_cookie_header(self.headers.get("Cookie")).get(COOKIE_NAME)
        if not cookie:
            return ""
        try:
            username, expires, signature = b64_decode(cookie).split("|", 2)
        except Exception:
            return ""
        if username not in self.server.credentials:
            return ""
        if int(expires) < int(time.time()):
            return ""
        expected = sign(self.server.session_secret, username, expires)
        if not hmac.compare_digest(signature, expected):
            return ""
        return username

    def _login_page(self, message=""):
        message_html = (
            "<p class='error'>%s</p>" % html.escape(message)
            if message
            else ""
        )
        return (
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Wyckoff Quant Console</title>"
            "<style>"
            "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f3f6fa;color:#111827;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}"
            ".panel{width:min(420px,calc(100vw - 32px));background:#fff;border:1px solid #dbe3ee;border-radius:10px;box-shadow:0 18px 50px rgba(15,23,42,.08);padding:28px}"
            "h1{font-size:22px;margin:0 0 8px}p{margin:0 0 22px;color:#64748b}label{display:block;font-size:13px;font-weight:700;color:#334155;margin:14px 0 6px}"
            "input{width:100%;box-sizing:border-box;border:1px solid #cbd5e1;border-radius:7px;padding:11px 12px;font-size:15px;outline:none}"
            "input:focus{border-color:#2563eb;box-shadow:0 0 0 3px rgba(37,99,235,.12)}button{margin-top:20px;width:100%;border:0;border-radius:7px;background:#111827;color:white;padding:12px 14px;font-size:15px;font-weight:700;cursor:pointer}"
            ".badge{display:inline-flex;border:1px solid #fed7aa;color:#c2410c;background:#fff7ed;border-radius:999px;font-size:12px;font-weight:700;padding:5px 10px;margin-bottom:16px}"
            ".error{background:#fef2f2;color:#dc2626;border:1px solid #fecaca;border-radius:7px;padding:10px;margin:0 0 12px}"
            "</style></head><body><main class='panel'>"
            "<div class='badge'>Read-only / no execution</div>"
            "<h1>Wyckoff Quant Console</h1>"
            "<p>登录后查看最新主策操作、持仓和K线说明。</p>"
            + message_html
            + "<form method='post' action='/login'>"
            "<label for='username'>账号</label><input id='username' name='username' autocomplete='username' autofocus>"
            "<label for='password'>密码</label><input id='password' name='password' type='password' autocomplete='current-password'>"
            "<button type='submit'>登录</button></form></main></body></html>"
        ).encode("utf-8")

    def _handle_login_get(self):
        self._write_bytes(HTTPStatus.OK, "text/html; charset=utf-8", self._login_page())

    def _handle_login_post(self):
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        raw = self.rfile.read(min(length, 4096)).decode("utf-8", "replace")
        form = urllib.parse.parse_qs(raw)
        username = (form.get("username") or [""])[0].strip()
        password = (form.get("password") or [""])[0]
        expected = self.server.credentials.get(username)
        if expected is None or not hmac.compare_digest(password, expected):
            self._write_bytes(
                HTTPStatus.UNAUTHORIZED,
                "text/html; charset=utf-8",
                self._login_page("账号或密码不正确。"),
            )
            return
        cookie_value = make_cookie(
            self.server.session_secret,
            username,
            self.server.session_seconds,
        )
        self._redirect(
            "/",
            {
                "Set-Cookie": "%s=%s; Path=/; HttpOnly; SameSite=Lax" % (COOKIE_NAME, cookie_value),
            },
        )

    def _handle_logout(self):
        self._redirect(
            "/login",
            {
                "Set-Cookie": "%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax" % COOKIE_NAME,
            },
        )

    def _static_file_path(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path or "/")
        path = posixpath.normpath(path)
        if path in {"", "/"}:
            path = "/index.html"
        if path.endswith("/"):
            path = path + "index.html"
        root = os.path.realpath(self.server.static_root)
        target = os.path.realpath(os.path.join(root, path.lstrip("/")))
        if target != root and not target.startswith(root + os.sep):
            return ""
        return target

    def _serve_static(self):
        target = self._static_file_path()
        if not target or not os.path.isfile(target):
            body = b'{"ok": false, "error": "not_found"}\n'
            self._write_bytes(HTTPStatus.NOT_FOUND, "application/json; charset=utf-8", body)
            return
        content_type = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if target.endswith(".html"):
            content_type = "text/html; charset=utf-8"
        elif target.endswith(".json"):
            content_type = "application/json; charset=utf-8"
        with open(target, "rb") as handle:
            body = handle.read()
        self._write_bytes(HTTPStatus.OK, content_type, body)

    def _health(self):
        body = json.dumps(
            {
                "ok": True,
                "mode": "static_bundle",
                "read_only": True,
                "execution_enabled": False,
                "static_root_ready": os.path.isfile(os.path.join(os.path.realpath(self.server.static_root), "index.html")),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self._write_bytes(HTTPStatus.OK, "application/json; charset=utf-8", body)

    def do_GET(self):
        parsed_path = urllib.parse.urlsplit(self.path).path
        if parsed_path == "/health":
            self._health()
            return
        if parsed_path == "/login":
            self._handle_login_get()
            return
        if parsed_path == "/logout":
            self._handle_logout()
            return
        if not self._authenticated_user():
            self._redirect("/login")
            return
        self._serve_static()

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        parsed_path = urllib.parse.urlsplit(self.path).path
        if parsed_path == "/login":
            self._handle_login_post()
            return
        if parsed_path == "/logout":
            self._handle_logout()
            return
        body = b'{"ok": false, "error": "method_not_allowed"}\n'
        self._write_bytes(HTTPStatus.METHOD_NOT_ALLOWED, "application/json; charset=utf-8", body)

    def log_message(self, fmt, *args):
        return


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


def main():
    credentials = parse_credentials()
    host = os.environ.get("WYCKOFF_STATIC_HOST", "127.0.0.1")
    port = int(os.environ.get("WYCKOFF_STATIC_PORT", "18766"))
    static_root = os.environ.get("WYCKOFF_STATIC_ROOT", DEFAULT_STATIC_ROOT)
    session_seconds = int(os.environ.get("WYCKOFF_STATIC_SESSION_SECONDS", str(DEFAULT_SESSION_SECONDS)))
    server = ThreadingHTTPServer((host, port), StaticAuthHandler)
    server.credentials = credentials
    server.session_secret = session_secret(credentials)
    server.static_root = static_root
    server.session_seconds = session_seconds
    server.serve_forever()


if __name__ == "__main__":
    main()
