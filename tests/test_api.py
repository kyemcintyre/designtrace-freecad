# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from designtrace_fc import api


class Handler(BaseHTTPRequestHandler):
    routes: dict = {}
    seen: list = []

    def log_message(self, *args):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        Handler.seen.append((self.command, self.path, self.headers.get("DOLAPIKEY"), body))
        path = self.path.split("?")[0]
        status, payload = Handler.routes.get((self.command, path), (404, {"error": {"code": 404, "message": "Not found"}}))
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = do_PUT = do_DELETE = _handle


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Handler.routes = {}
        Handler.seen = []

    def client(self, key="secret"):
        return api.Client(self.base, key, timeout=5)

    def test_create_revision_sends_details_only_when_given(self):
        Handler.routes[("POST", "/api/index.php/designtrace/staff/components/5/revisions")] = (200, {"id": 9, "ref": "PRT-0001-B"})
        self.client().create_revision(5, 3, "why", material="PETG", process=" ", machine="Prusa")
        body = json.loads(Handler.seen[-1][3])
        self.assertEqual(body, {"description": "why", "eco_id": 3, "material": "PETG", "machine": "Prusa"})

    def test_set_file_visibility(self):
        Handler.routes[("POST", "/api/index.php/designtrace/staff/files/7/visibility")] = (200, {"ok": True})
        self.client().set_file_visibility(7, "on_completion")
        self.assertEqual(json.loads(Handler.seen[-1][3]), {"visibility": "on_completion"})
        with self.assertRaises(ValueError):
            self.client().set_file_visibility(7, "public")

    def test_open_ecos_come_from_triage(self):
        Handler.routes[("GET", "/api/index.php/designtrace/staff/triage")] = (200, {"ecos": [{"id": 2, "ref": "ECO-0002", "summary": "s"}, {"ref": "x"}]})
        self.assertEqual([e["ref"] for e in self.client().staff_open_ecos()], ["ECO-0002"])

    def test_a_failed_name_lookup_is_retried(self):
        import socket
        import urllib.error
        from unittest import mock

        Handler.routes[("GET", "/api/index.php/designtrace/staff/triage")] = (200, {"ecos": []})
        real = api._OPENER.open
        calls = {"n": 0}

        def flaky(req, timeout=None):
            calls["n"] += 1
            if calls["n"] < 3:
                raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
            return real(req, timeout=timeout)

        sleeps = []
        with mock.patch.object(api._OPENER, "open", flaky), mock.patch.object(api, "_sleep", sleeps.append):
            self.assertEqual(self.client().staff_open_ecos(), [])
        self.assertEqual((calls["n"], sleeps), (3, [0.5, 1.5]))

    def test_a_lookup_that_keeps_failing_is_reported_after_the_retries(self):
        import socket
        import urllib.error
        from unittest import mock

        def broken(req, timeout=None):
            raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))

        with mock.patch.object(api._OPENER, "open", broken), mock.patch.object(api, "_sleep", lambda s: None):
            with self.assertRaises(api.ApiError) as ctx:
                self.client().get("designtrace/staff/triage")
        self.assertIn("Cannot reach the server", str(ctx.exception))
        self.assertFalse(ctx.exception.uncertain)

    def test_a_download_retries_a_failed_name_lookup_too(self):
        import socket
        import tempfile
        import urllib.error
        from pathlib import Path
        from unittest import mock

        Handler.routes[("GET", "/api/index.php/designtrace/staff/files/3/content")] = (200, b"data")
        real = api._OPENER.open
        calls = {"n": 0}

        def flaky(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
            return real(req, timeout=timeout)

        with mock.patch.object(api._OPENER, "open", flaky), mock.patch.object(api, "_sleep", lambda s: None), \
                tempfile.TemporaryDirectory() as d:
            self.client().download_file(3, Path(d, "f.bin"))
            self.assertEqual(Path(d, "f.bin").read_bytes(), b"data")
        self.assertEqual(calls["n"], 2)

    def test_a_timeout_is_not_retried(self):
        import urllib.error
        from unittest import mock

        calls = []

        def slow(req, timeout=None):
            calls.append(1)
            raise urllib.error.URLError(TimeoutError("timed out"))

        with mock.patch.object(api._OPENER, "open", slow), mock.patch.object(api, "_sleep", lambda s: None):
            with self.assertRaises(api.ApiError):
                self.client().post("designtrace/staff/files/1/visibility", {"visibility": "now"})
        self.assertEqual(len(calls), 1)   # the request may have been sent: a POST must not be repeated

    # -- normalise_url ----------------------------------------------------------------------

    def test_normalise_url(self):
        self.assertEqual(api.normalise_url("dolibarr.example.com"), "https://dolibarr.example.com")
        self.assertEqual(api.normalise_url(" https://d.example.com/ "), "https://d.example.com")
        self.assertEqual(api.normalise_url("https://d.example.com/api/index.php"), "https://d.example.com")
        self.assertEqual(api.normalise_url("https://d.example.com/erp/api/index.php/"), "https://d.example.com/erp")
        self.assertEqual(api.normalise_url("http://localhost:8080"), "http://localhost:8080")

    def test_normalise_url_refuses_bad_input(self):
        for bad in ("", "  ", "ftp://x.example.com", "http://dolibarr.example.com"):
            with self.assertRaises(ValueError, msg=bad):
                api.normalise_url(bad)

    def test_client_needs_a_key(self):
        with self.assertRaises(ValueError):
            api.Client(self.base, "  ")

    # -- requests ---------------------------------------------------------------------------

    def test_sends_the_key_and_decodes_json(self):
        Handler.routes[("GET", "/api/index.php/designtrace/staff/triage")] = (200, {"counts": {}})
        self.assertEqual(self.client("abc123").get("designtrace/staff/triage"), {"counts": {}})
        self.assertEqual(Handler.seen[0][2], "abc123")

    def test_post_sends_json_body_and_query_skips_none(self):
        Handler.routes[("POST", "/api/index.php/designtrace/staff/designs")] = (200, {"id": 7, "ref": "DSN-0007"})
        self.assertEqual(self.client().post("designtrace/staff/designs", {"label": "x"})["ref"], "DSN-0007")
        self.assertEqual(json.loads(Handler.seen[0][3]), {"label": "x"})
        Handler.routes[("GET", "/api/index.php/designtrace/staff/designs")] = (200, {"items": []})
        self.client().get("designtrace/staff/designs", {"q": "lamp", "socid": None})
        self.assertTrue(Handler.seen[1][1].endswith("?q=lamp"))

    def test_error_message_comes_from_the_server(self):
        Handler.routes[("POST", "/api/index.php/designtrace/staff/revisions/5/submit")] = (409, {"error": {"code": 409, "message": "Not a Draft"}})
        with self.assertRaises(api.ApiError) as ctx:
            self.client().post("designtrace/staff/revisions/5/submit")
        self.assertEqual((ctx.exception.code, ctx.exception.message), (409, "Not a Draft"))

    def test_not_json_is_reported(self):
        Handler.routes[("GET", "/api/index.php/status")] = (200, b"<html>login</html>")
        with self.assertRaises(api.ApiError) as ctx:
            self.client().get("status")
        self.assertIn("not JSON", ctx.exception.message)

    def test_unreachable_server(self):
        dead = api.Client("http://127.0.0.1:9", "k", timeout=2)
        with self.assertRaises(api.ApiError) as ctx:
            dead.get("status")
        self.assertEqual(ctx.exception.code, 0)

    def test_staff_designs_and_overview_calls(self):
        Handler.routes[("GET", "/api/index.php/designtrace/staff/designs")] = (200, {"total": 0, "page": 1, "limit": 20, "items": []})
        Handler.routes[("GET", "/api/index.php/designtrace/staff/designs/7/overview")] = (200, {"id": 7, "tree": [], "roots": []})
        self.client().staff_designs("lamp", page=1, limit=20, status="active", needs=None)
        path = Handler.seen[0][1]
        for part in ("q=lamp", "page=1", "limit=20", "status=active"):
            self.assertIn(part, path)
        self.assertNotIn("needs", path)
        self.client().staff_designs()
        self.assertNotIn("q=", Handler.seen[1][1])
        self.assertEqual(self.client().staff_design_overview(7)["id"], 7)

    # -- connection test --------------------------------------------------------------------

    def routes_ok(self):
        Handler.routes[("GET", "/api/index.php/status")] = (200, {"success": {"code": 200, "dolibarr_version": "24.0.2"}})
        Handler.routes[("GET", "/api/index.php/users/info")] = (200, {"login": "kye"})
        Handler.routes[("GET", "/api/index.php/designtrace/staff/triage")] = (200, {"counts": {}})

    def test_connection_ok(self):
        self.routes_ok()
        report = self.client().check_connection()
        self.assertTrue(report.ok)
        self.assertEqual((report.login, report.dolibarr_version), ("kye", "24.0.2"))
        self.assertEqual(len(report.steps), 3)

    def test_connection_stops_at_a_bad_key(self):
        self.routes_ok()
        Handler.routes[("GET", "/api/index.php/users/info")] = (401, {"error": {"code": 401, "message": "Unauthorized"}})
        report = self.client().check_connection()
        self.assertFalse(report.ok)
        self.assertEqual([s[1] for s in report.steps], [True, False])
        self.assertIn("check the key", report.steps[-1][2])

    def test_connection_reports_missing_rights_and_module(self):
        self.routes_ok()
        Handler.routes[("GET", "/api/index.php/designtrace/staff/triage")] = (403, {"error": {"code": 403, "message": 'Needs the DesignTrace right "design read"'}})
        report = self.client().check_connection()
        self.assertFalse(report.ok)
        self.assertIn("design rights", report.steps[-1][2])
        Handler.routes.pop(("GET", "/api/index.php/designtrace/staff/triage"))
        report = self.client().check_connection()
        self.assertIn("not enabled", report.steps[-1][2])


if __name__ == "__main__":
    unittest.main()
