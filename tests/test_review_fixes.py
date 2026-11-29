# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Regression tests for the code review: key leaking on redirects, unsafe names, damaged manifests, odd server replies, old servers, renamed files."""

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from designtrace_fc import api, model, sync
from tests.test_sync import comp, f, rev


class RedirectTest(unittest.TestCase):
    """The API key must never follow a redirect."""

    @classmethod
    def setUpClass(cls):
        cls.seen = {}
        seen = cls.seen

        class Target(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                seen["key"] = self.headers.get("DOLAPIKEY")
                self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")

        cls.target = HTTPServer(("127.0.0.1", 0), Target)

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(307); self.send_header("Location", f"http://localhost:{cls.target.server_port}/x")
                self.send_header("Content-Length", "0"); self.end_headers()

        cls.redirect = HTTPServer(("127.0.0.1", 0), Redirect)
        for s in (cls.target, cls.redirect):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.target, cls.redirect):
            server.shutdown()
            server.server_close()

    def test_request_and_download_do_not_follow(self):
        self.seen.clear()
        c = api.Client(f"http://127.0.0.1:{self.redirect.server_port}", "SECRET")
        with self.assertRaises(api.ApiError) as ctx:
            c.get("status")
        self.assertEqual(ctx.exception.code, 307)
        self.assertIn("redirected", ctx.exception.message)
        self.assertIn("Settings", ctx.exception.message)
        with tempfile.TemporaryDirectory() as d, self.assertRaises(api.ApiError) as ctx:
            c.download_file(1, Path(d) / "x.FCStd")
        self.assertEqual(ctx.exception.code, 307)
        self.assertNotIn("key", self.seen, "the redirect target must not have been called")


class ReplyChecksTest(unittest.TestCase):
    def test_need(self):
        self.assertEqual(api.Client._need({"id": 1, "ref": "X"}, "id", "ref"), {"id": 1, "ref": "X"})
        for bad in (None, [], {"id": 1}, "text"):
            with self.assertRaises(api.ApiError) as ctx:
                api.Client._need(bad, "id", "ref")
            self.assertIn("different DesignTrace version", str(ctx.exception))


class CreateRetryTest(unittest.TestCase):
    def client(self, post):
        c = api.Client("http://localhost", "key")
        c.post = post
        return c

    def test_lost_connection_warns_against_a_blind_retry(self):
        def lost(path, body=None):
            raise api.ApiError(0, "Cannot reach the server.", uncertain=True)
        for call in (lambda c: c.create_design("X"), lambda c: c.create_component(1, "part"), lambda c: c.create_revision(1)):
            with self.assertRaises(api.ApiError) as ctx:
                call(self.client(lost))
            self.assertIn("may already have created", str(ctx.exception))
            self.assertIn("Cannot reach the server.", str(ctx.exception))

    def test_refused_connection_does_not_suggest_a_duplicate(self):
        def refused(path, body=None):
            raise api.ApiError(0, "Cannot reach the server: refused", uncertain=False)
        with self.assertRaises(api.ApiError) as ctx:
            self.client(refused).create_design("X")
        self.assertNotIn("may already", str(ctx.exception))

    def test_request_marks_what_may_have_been_sent(self):
        import socket
        # a port nothing listens on: refused, never sent
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        with self.assertRaises(api.ApiError) as ctx:
            api.Client(f"http://127.0.0.1:{port}", "key", timeout=2).post("designtrace/staff/designs", {"label": "X"})
        self.assertFalse(ctx.exception.uncertain)
        # a server that takes the request and never answers: it may have been done
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
        try:
            with self.assertRaises(api.ApiError) as ctx:
                api.Client(f"http://127.0.0.1:{port}", "key", timeout=0.5).post("designtrace/staff/designs", {"label": "X"})
            self.assertTrue(ctx.exception.uncertain)
        finally:
            srv.close()

    def test_server_errors_are_unchanged(self):
        def refused(path, body=None):
            raise api.ApiError(409, "A revision is already open")
        with self.assertRaises(api.ApiError) as ctx:
            self.client(refused).create_revision(1)
        self.assertEqual(ctx.exception.code, 409)
        self.assertNotIn("may already", str(ctx.exception))

    def test_good_reply(self):
        self.assertEqual(self.client(lambda path, body=None: {"id": 3, "ref": "DSN-0003"}).create_design("X")["ref"], "DSN-0003")


class SafeNameTest(unittest.TestCase):
    def test_refused(self):
        for bad in ("", ".", "..", "..x", "a/b", "a\\b", "D:evil.FCStd", "file.txt:stream", "CON", "nul.txt", "COM1", "lpt9.FCStd", "a.FCStd.",
                    " lead.FCStd", "trail.FCStd ", "bad|name", "q?.FCStd", "tab\tname", "nul\0byte"):
            with self.assertRaises(sync.SyncError, msg=repr(bad)):
                sync.safe_name(bad)

    def test_accepted(self):
        for good in ("PRT-0001-bracket left (v2).FCStd", "DSN-0001", "ASM-0002.step", "console.FCStd", "COM10.FCStd", "a.b.c"):
            self.assertEqual(sync.safe_name(good), good)


class ManifestShapeTest(unittest.TestCase):
    ENTRY = {"path": "a", "design_ref": "d", "component_id": 1, "component_ref": "P", "revision_id": 1, "rev": "A", "file_id": 1, "sha256": "x", "size": 1}

    def load(self, content):
        d = tempfile.mkdtemp()
        (Path(d) / ".designtrace").mkdir()
        (Path(d) / ".designtrace" / "manifest.json").write_text(json.dumps(content) if not isinstance(content, str) else content)
        return sync.Manifest.load(d, "https://d")

    def test_damaged_shapes_are_sync_errors(self):
        for content in ([1, 2], {"files": [1]}, {"files": {"a": 5}}, {"files": {"a": {"path": "a"}}}, "{not json"):
            with self.assertRaises(sync.SyncError, msg=repr(content)):
                self.load(content)

    def test_wrong_value_types_are_sync_errors(self):
        for field, value in (("size", "big"), ("file_id", None), ("sha256", 5), ("path", ["a"])):
            with self.assertRaises(sync.SyncError, msg=field) as ctx:
                self.load({"server": "https://d", "files": {"a": dict(self.ENTRY, **{field: value})}})
            self.assertIn(field, str(ctx.exception))

    def test_fields_from_a_newer_version_are_ignored(self):
        m = self.load({"server": "https://d", "files": {"a": dict(self.ENTRY, brand_new=1)}})
        self.assertEqual(m.entries["a"].component_ref, "P")


class OldServerTest(unittest.TestCase):
    def data(self, drop=None):
        tree = [comp(10, "ASM-0001", "assembly", [rev(100, "A", [f(1, "ASM-0001-a.FCStd", b"a")])])]
        tree[0]["flag"] = None
        for r in tree[0]["revisions"]:
            r.setdefault("links", [])
        if drop == "flag":
            del tree[0]["flag"]
        if drop == "links":
            del tree[0]["revisions"][0]["links"]
        return {"id": 1, "ref": "DSN-0001", "label": "x", "roots": [10], "tree": tree}

    def test_detected_and_pull_refused(self):
        self.assertFalse(model.DesignOverview.parse(self.data()).too_old)
        for drop in ("flag", "links"):
            ov = model.DesignOverview.parse(self.data(drop))
            self.assertTrue(ov.too_old, drop)
            with self.assertRaises(sync.SyncError) as ctx:
                sync.plan_pull(ov, 10, None, tempfile.gettempdir(), sync.Manifest(tempfile.gettempdir(), "https://d"))
            self.assertIn("0.16", str(ctx.exception))

    def test_an_empty_design_is_not_too_old(self):
        self.assertFalse(model.DesignOverview.parse({"id": 1, "ref": "DSN-0001", "label": "x", "roots": [], "tree": []}).too_old)


class RenamedFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "PRT-0001-new-name.FCStd"
        self.path.write_bytes(b"model")

    def tearDown(self):
        self.tmp.cleanup()

    def component(self, files, status=0):
        return model.ComponentInfo.parse(comp(11, "PRT-0001", "part", [rev(500, "A", files, status=status, current=status == 2)]))

    def test_push_warns_about_an_older_source_file_and_still_pushes(self):
        plan = sync.plan_push(self.component([f(1, "PRT-0001-old-name.FCStd", b"old")]), self.path)
        self.assertTrue(plan.will_push)
        self.assertEqual(len(plan.warnings), 1)
        self.assertIn("PRT-0001-old-name.FCStd", plan.warnings[0])

    def test_no_warning_for_the_same_name_or_other_roles(self):
        self.assertEqual(sync.plan_push(self.component([f(1, self.path.name, b"old")]), self.path).warnings, [])
        step = f(2, "PRT-0001-x.step", b"s"); step["role"] = 2
        self.assertEqual(sync.plan_push(self.component([step]), self.path).warnings, [])

    def test_pull_warns_about_two_source_files(self):
        data = {"id": 1, "ref": "DSN-0001", "label": "x", "roots": [11], "tree": [comp(11, "PRT-0001", "part",
                [rev(500, "A", [f(1, "PRT-0001-a.FCStd", b"a"), f(2, "PRT-0001-b.FCStd", b"b")], status=0, current=False)])]}
        data["tree"][0]["flag"] = None
        data["tree"][0]["revisions"][0].setdefault("links", [])
        ov = model.DesignOverview.parse(data)
        plan = sync.plan_pull(ov, 11, None, self.tmp.name, sync.Manifest(self.tmp.name, "https://d"))
        self.assertEqual(len(plan.warnings), 1)
        self.assertIn("2 source files", plan.warnings[0])


if __name__ == "__main__":
    unittest.main()
