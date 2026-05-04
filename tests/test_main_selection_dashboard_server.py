from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from wyckoff_quant.agents.main_selection_dashboard_server import (
    DASHBOARD_AUTH_COOKIE_NAME,
    DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
    DashboardAuthConfig,
    build_main_selection_dashboard_server_response,
    create_main_selection_dashboard_http_server,
)
from wyckoff_quant.agents.main_selection_events import MainSelectionRuntimeEventRepository


def fake_list_agents(*, runtime_root: str | Path, include_shadow: bool = True) -> dict[str, object]:
    del runtime_root, include_shadow
    return {
        "agents": [
            {
                "agent_id": "agent_a",
                "display_name": "A main strategy",
                "mechanism": "agent_a",
                "is_shadow": False,
            }
        ]
    }


class MainSelectionDashboardServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tempdir.name)
        self.runtime_root = self.tmp_path / "selection_agents"
        self.state_path = self.tmp_path / "paper_trading" / "state.json"
        self.event_repo = MainSelectionRuntimeEventRepository(self.runtime_root)
        self.event_repo.append_event(
            trade_date="2026-04-30",
            event_type="public_summary_saved",
            generated_at="2026-04-30T10:10:00+08:00",
            payload={
                "agent_id": "agent_a",
                "agent_name": "A main strategy",
                "phase": "review",
                "status": "ok",
                "summary": "public summary",
            },
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _server_response(self, method: str, path: str) -> dict[str, object]:
        return build_main_selection_dashboard_server_response(
            method=method,
            path=path,
            command={
                "trade_date": "2026-04-30",
                "limit": 20,
                "activity_cache_mode": "build",
                "position_scope": "main",
                "state_path": str(self.state_path),
            },
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
        )

    def _rehearsal_snapshot(self) -> dict[str, object]:
        return {
            "interface_version": "main-selection-continuous-execution-rehearsal/v1",
            "mode": "dry_run_rehearsal",
            "phase": "continuous_execution",
            "trade_date": "2026-04-30",
            "generated_at": "2026-04-30T10:16:00+08:00",
            "overall_status": "would_block",
            "candidate_counts": {"total": 1, "actionable": 1},
            "action_counts": {"buy_now": 1},
            "status_counts": {"executable": 0, "queued": 0, "blocked": 1, "skipped": 0},
            "reason_counts": {"budget_below_minimum": 1},
            "item_summaries": [
                {
                    "agent_id": "agent_a",
                    "symbol": "600000.SH",
                    "entry_plan": "buy_now",
                    "status": "blocked",
                    "reason_code": "budget_below_minimum",
                    "reason": "estimated buy budget is below the minimum threshold",
                    "private_thesis": "hidden",
                    "metadata": {"raw_snapshot": {"hidden": True}},
                }
            ],
        }

    def test_can_create_ephemeral_http_server_when_local_bind_available(self) -> None:
        try:
            server = create_main_selection_dashboard_http_server(
                host="127.0.0.1",
                port=0,
                command={"trade_date": "2026-04-30"},
                runtime_root=self.runtime_root,
                state_path=self.state_path,
                list_agents_fn=fake_list_agents,
            )
        except PermissionError as exc:
            self.skipTest(f"local socket bind is unavailable in this sandbox: {exc}")
        try:
            self.assertGreater(int(server.server_address[1]), 0)
        finally:
            server.server_close()

    def test_http_server_rejects_options_with_public_json_when_local_bind_available(self) -> None:
        try:
            server = create_main_selection_dashboard_http_server(
                host="127.0.0.1",
                port=0,
                command={"trade_date": "2026-04-30"},
                runtime_root=self.runtime_root,
                state_path=self.state_path,
                list_agents_fn=fake_list_agents,
            )
        except PermissionError as exc:
            self.skipTest(f"local socket bind is unavailable in this sandbox: {exc}")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address[:2]
            conn = http.client.HTTPConnection(host, port, timeout=3)
            try:
                conn.request("OPTIONS", "/dashboard.json")
                response = conn.getresponse()
                body = response.read().decode("utf-8")
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=3)
            server.server_close()

        self.assertEqual(response.status, 405)
        self.assertEqual(response.getheader("Allow"), "GET, HEAD")
        self.assertEqual(json.loads(body)["error"], "method_not_allowed")
        self.assertFalse((self.runtime_root / "read_models").exists())

    def test_serves_public_bundle_endpoints_without_writing_state(self) -> None:
        before_streams = self.event_repo.load_all_streams("2026-04-30")
        self.assertFalse(self.state_path.exists())
        self.assertFalse(self.state_path.parent.exists())

        response = self._server_response("GET", "/")
        self.assertEqual(response["status"], 200)
        self.assertIn("text/html", response["headers"]["Content-Type"])
        self.assertEqual(response["headers"]["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["headers"]["Referrer-Policy"], "no-referrer")
        self.assertEqual(response["headers"]["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", response["headers"]["Content-Security-Policy"])
        self.assertIn("activity-health", response["body"].decode("utf-8"))

        response = self._server_response("GET", "/dashboard.json")
        self.assertEqual(response["status"], 200)
        self.assertIn("application/json", response["headers"]["Content-Type"])
        dashboard = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(dashboard["trade_date"], "2026-04-30")
        self.assertEqual(dashboard["health"]["activity_count"], 1)

        response = self._server_response("GET", "/manifest.json")
        self.assertEqual(response["status"], 200)
        manifest = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(manifest["trade_date"], "2026-04-30")
        self.assertEqual(
            {item["path"] for item in manifest["files"]},
            {"dashboard.json", "index.html", "agents/agent-agent-a.html"},
        )

        response = self._server_response("GET", "/agents/agent-agent-a.html")
        self.assertEqual(response["status"], 200)
        self.assertIn("text/html", response["headers"]["Content-Type"])
        self.assertIn("全部操作", response["body"].decode("utf-8"))
        self.assertIn("全部持仓", response["body"].decode("utf-8"))

        response = self._server_response("GET", "/health")
        self.assertEqual(response["status"], 200)
        health = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(
            health["interface_version"],
            DASHBOARD_LOCAL_SERVER_INTERFACE_VERSION,
        )
        self.assertTrue(health["read_only"])
        self.assertFalse(health["execution_enabled"])

        response = self._server_response("HEAD", "/dashboard.json")
        self.assertEqual(response["status"], 200)
        self.assertEqual(response["body"], b"")

        serialized = json.dumps({"dashboard": dashboard, "manifest": manifest, "health": health})
        self.assertNotIn(str(self.tmp_path), serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn("event_id", serialized)
        self.assertNotIn("phase_payload", serialized)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("raw_snapshot", serialized)
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertFalse(self.state_path.exists())
        self.assertFalse(self.state_path.parent.exists())
        self.assertFalse((self.runtime_root / "read_models").exists())

    def test_server_projects_explicit_rehearsal_snapshot_without_private_leaks(self) -> None:
        before_streams = self.event_repo.load_all_streams("2026-04-30")

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/dashboard.json",
            command={
                "trade_date": "2026-04-30",
                "limit": 20,
                "activity_cache_mode": "build",
                "position_scope": "main",
                "state_path": str(self.state_path),
                "rehearsal_snapshot": self._rehearsal_snapshot(),
            },
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(response["status"], 200)
        dashboard = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(dashboard["rehearsal"]["candidate_count"], 1)
        self.assertEqual(dashboard["rehearsal"]["status_counts"]["blocked"], 1)
        self.assertEqual(
            dashboard["rehearsal"]["recent_reasons"][0]["reason_code"],
            "budget_below_minimum",
        )

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/index.html",
            command={
                "trade_date": "2026-04-30",
                "limit": 20,
                "activity_cache_mode": "build",
                "position_scope": "main",
                "state_path": str(self.state_path),
                "rehearsal_snapshot": self._rehearsal_snapshot(),
            },
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
        )
        html_text = response["body"].decode("utf-8")
        self.assertNotIn("latest-operations", html_text)

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/agents/agent-agent-a.html",
            command={
                "trade_date": "2026-04-30",
                "limit": 20,
                "activity_cache_mode": "build",
                "position_scope": "main",
                "state_path": str(self.state_path),
                "rehearsal_snapshot": self._rehearsal_snapshot(),
            },
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
        )
        agent_html_text = response["body"].decode("utf-8")
        self.assertIn("主策详情", agent_html_text)
        self.assertIn("全部操作", agent_html_text)
        self.assertNotIn("rehearsal-summary", html_text)
        self.assertNotIn('data-row="rehearsal"', html_text)
        self.assertEqual(dashboard["rehearsal"]["candidate_count"], 1)

        serialized = json.dumps({"dashboard": dashboard, "html": html_text}, ensure_ascii=False)
        self.assertNotIn("private_thesis", serialized)
        self.assertNotIn("metadata", serialized)
        self.assertNotIn("item_summaries", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertNotIn(str(self.tmp_path), serialized)
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertFalse((self.runtime_root / "read_models").exists())

    def test_server_rejects_cache_save_mode_without_writing_read_model(self) -> None:
        before_streams = self.event_repo.load_all_streams("2026-04-30")

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/dashboard.json",
            command={
                "trade_date": "2026-04-30",
                "limit": 20,
                "activity_cache_mode": "build_and_save",
                "position_scope": "main",
                "state_path": str(self.state_path),
            },
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
        )

        self.assertEqual(response["status"], 200)
        dashboard = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(dashboard["health"]["activity_count"], 1)
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertFalse((self.runtime_root / "read_models").exists())
        self.assertFalse(self.state_path.exists())
        self.assertFalse(self.state_path.parent.exists())

    def test_rejects_unsafe_routes_and_methods_without_private_echo(self) -> None:
        before_streams = self.event_repo.load_all_streams("2026-04-30")

        response = self._server_response("POST", "/dashboard.json")
        self.assertEqual(response["status"], 405)
        self.assertEqual(response["headers"]["Allow"], "GET, HEAD")
        method_error = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(method_error["error"], "method_not_allowed")

        response = self._server_response("OPTIONS", "/dashboard.json")
        self.assertEqual(response["status"], 405)
        self.assertEqual(response["headers"]["Allow"], "GET, HEAD")
        options_error = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(options_error["error"], "method_not_allowed")

        response = self._server_response("TRACE", "/dashboard.json")
        self.assertEqual(response["status"], 405)
        self.assertEqual(response["headers"]["Allow"], "GET, HEAD")
        trace_error = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(trace_error["error"], "method_not_allowed")

        response = self._server_response(
            "GET",
            "/../selection_agents/agents/private.json",
        )
        self.assertEqual(response["status"], 400)
        traversal_error = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(traversal_error["error"], "invalid_path")

        response = self._server_response("GET", "/private.json")
        self.assertEqual(response["status"], 404)
        not_found_error = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(not_found_error["error"], "not_found")

        serialized = json.dumps(
            {
                "method": method_error,
                "options": options_error,
                "trace": trace_error,
                "traversal": traversal_error,
                "not_found": not_found_error,
            },
            ensure_ascii=False,
        )
        self.assertNotIn(str(self.tmp_path), serialized)
        self.assertNotIn("selection_agents/agents", serialized)
        self.assertNotIn("runtime_root", serialized)
        self.assertNotIn("state_path", serialized)
        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertFalse(self.state_path.exists())

    def test_auth_login_gate_precedes_dashboard_without_writing_state(self) -> None:
        auth = DashboardAuthConfig(
            enabled=True,
            username="owner",
            password="correct-password",
            session_secret="test-secret",
        )
        before_streams = self.event_repo.load_all_streams("2026-04-30")

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            auth_config=auth,
        )
        self.assertEqual(response["status"], 200)
        login_html = response["body"].decode("utf-8")
        self.assertIn("Wyckoff Quant 主策控制台", login_html)
        self.assertIn("登录", login_html)
        self.assertIn("仅限自己人访问", login_html)
        self.assertNotIn("public summary", login_html)

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/dashboard.json",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            auth_config=auth,
        )
        self.assertEqual(response["status"], 401)
        self.assertEqual(
            json.loads(response["body"].decode("utf-8"))["error"],
            "authentication_required",
        )

        response = build_main_selection_dashboard_server_response(
            method="POST",
            path="/dashboard.json",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            request_body=b"ignored=true",
            auth_config=auth,
        )
        self.assertEqual(response["status"], 405)
        self.assertEqual(response["headers"]["Allow"], "GET, HEAD")
        method_error = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(method_error["allowed_methods"], ["GET", "HEAD"])

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/health.json",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            auth_config=auth,
        )
        self.assertEqual(response["status"], 200)
        health = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(health["allowed_methods"], ["GET", "HEAD"])
        self.assertEqual(health["auth_post_endpoints"], ["/login", "/logout"])

        response = build_main_selection_dashboard_server_response(
            method="POST",
            path="/login",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            request_body=b"username=owner&password=correct-password",
            auth_config=auth,
        )
        self.assertEqual(response["status"], 303)
        cookie = response["headers"]["Set-Cookie"]
        self.assertIn(DASHBOARD_AUTH_COOKIE_NAME, cookie)
        self.assertEqual(response["headers"]["Location"], "/")

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/dashboard.json",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            request_headers={"Cookie": cookie.split(";", 1)[0]},
            auth_config=auth,
        )
        self.assertEqual(response["status"], 200)
        dashboard = json.loads(response["body"].decode("utf-8"))
        self.assertEqual(dashboard["health"]["activity_count"], 1)

        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertFalse(self.state_path.exists())

    def test_auth_accepts_multiple_configured_users_without_writing_state(self) -> None:
        auth = DashboardAuthConfig(
            enabled=True,
            credentials=(("first-user", "first-password"), ("second-user", "second-password")),
            session_secret="test-secret",
        )
        before_streams = self.event_repo.load_all_streams("2026-04-30")

        response = build_main_selection_dashboard_server_response(
            method="POST",
            path="/login",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            request_body=b"username=second-user&password=second-password",
            auth_config=auth,
        )
        self.assertEqual(response["status"], 303)
        cookie = response["headers"]["Set-Cookie"]

        response = build_main_selection_dashboard_server_response(
            method="GET",
            path="/dashboard.json",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            request_headers={"Cookie": cookie.split(";", 1)[0]},
            auth_config=auth,
        )
        self.assertEqual(response["status"], 200)

        response = build_main_selection_dashboard_server_response(
            method="POST",
            path="/login",
            command={"trade_date": "2026-04-30", "activity_cache_mode": "build"},
            runtime_root=self.runtime_root,
            state_path=self.state_path,
            list_agents_fn=fake_list_agents,
            request_body=b"username=first-user&password=wrong",
            auth_config=auth,
        )
        self.assertEqual(response["status"], 401)

        self.assertEqual(self.event_repo.load_all_streams("2026-04-30"), before_streams)
        self.assertFalse(self.state_path.exists())

    def test_auth_config_can_load_multiple_users_from_private_env(self) -> None:
        previous = os.environ.get("WYCKOFF_DASHBOARD_USERS")
        try:
            os.environ["WYCKOFF_DASHBOARD_USERS"] = json.dumps(
                {"first-user": "first-password", "second-user": "second-password"}
            )
            auth = DashboardAuthConfig.from_env(enabled=True)
        finally:
            if previous is None:
                os.environ.pop("WYCKOFF_DASHBOARD_USERS", None)
            else:
                os.environ["WYCKOFF_DASHBOARD_USERS"] = previous

        self.assertTrue(auth.is_configured())
        self.assertTrue(auth.password_matches("first-user", "first-password"))
        self.assertTrue(auth.password_matches("second-user", "second-password"))
        self.assertFalse(auth.password_matches("second-user", "wrong"))


if __name__ == "__main__":
    unittest.main()
