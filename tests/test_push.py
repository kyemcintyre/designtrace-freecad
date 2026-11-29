# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import base64
import hashlib
import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from designtrace_fc import api, model, sync
from tests.test_sync import comp, f, rev


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class WriteServer(BaseHTTPRequestHandler):
    calls: list = []
    rename_to = None
    wrong_sha = False
    fail_upload = False

    def log_message(self, *a):
        pass

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        path = self.path.split("/designtrace/")[1]
        WriteServer.calls.append((path, body))
        if path == "staff/designs":
            return self.reply(200, {"id": 3, "ref": "DSN-0003", "label": body["label"], "status": 1})
        m = re.fullmatch(r"staff/designs/(\d+)/components", path)
        if m:
            return self.reply(200, {"id": 11, "ref": "PRT-0001", "type": body["type"], "label": body["label"]})
        m = re.fullmatch(r"staff/components/(\d+)/revisions", path)
        if m:
            return self.reply(200, {"id": 500, "ref": "PRT-0001-A", "rev": "A", "status": 0})
        m = re.fullmatch(r"staff/revisions/(\d+)/files", path)
        if m:
            if WriteServer.fail_upload:
                return self.reply(409, {"error": {"code": 409, "message": "Files can only be added to a Draft revision"}})
            data = base64.b64decode(body["filecontent"])
            return self.reply(200, {"file_id": 77, "filename": WriteServer.rename_to or body["filename"], "role": 1, "format": "fcstd",
                                    "filesize": len(data), "sha256": ("0" * 64) if WriteServer.wrong_sha else sha(data)})
        self.reply(404, {"error": {"code": 404, "message": "Not found"}})


def component(revisions):
    return model.ComponentInfo.parse(comp(11, "PRT-0001", "part", revisions, design_ref="DSN-0003"))


class PushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), WriteServer)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        WriteServer.calls, WriteServer.rename_to, WriteServer.wrong_sha, WriteServer.fail_upload = [], None, False, False
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.client = api.Client(self.url, "k", timeout=5)
        self.manifest = sync.Manifest.load(self.work, self.url)
        (self.work / "DSN-0003").mkdir()
        self.path = self.work / "DSN-0003" / "PRT-0001-bracket.FCStd"
        self.path.write_bytes(b"model v1")

    def tearDown(self):
        self.tmp.cleanup()

    # -- plan ---------------------------------------------------------------------------------

    def test_first_push_needs_a_new_revision(self):
        plan = sync.plan_push(component([]), self.path)
        self.assertEqual((plan.new_revision, plan.will_push, plan.target), (True, True, None))

    def test_open_draft_takes_the_file(self):
        plan = sync.plan_push(component([rev(500, "A", [], status=0, current=False)]), self.path)
        self.assertEqual((plan.new_revision, plan.target.id, plan.will_push), (False, 500, True))

    def test_draft_that_has_the_file_is_unchanged(self):
        plan = sync.plan_push(component([rev(500, "A", [f(1, self.path.name, b"model v1")], status=0, current=False)]), self.path)
        self.assertFalse(plan.will_push)
        self.assertIn("already has", plan.unchanged)

    def test_in_review_blocks(self):
        plan = sync.plan_push(component([rev(500, "A", [], status=1, current=False)]), self.path)
        self.assertFalse(plan.will_push)
        self.assertIn("In review", plan.blocked)

    def test_released_identical_is_unchanged_and_changed_needs_a_new_revision(self):
        released = [rev(500, "A", [f(1, self.path.name, b"model v1")], status=2, current=True)]
        self.assertIn("identical to", sync.plan_push(component(released), self.path).unchanged)
        self.path.write_bytes(b"model v2")
        plan = sync.plan_push(component(released), self.path)
        self.assertEqual((plan.new_revision, plan.will_push), (True, True))

    def test_declined_latest_does_not_count_as_open(self):
        plan = sync.plan_push(component([rev(500, "A", [], status=8, current=False)]), self.path)
        self.assertTrue(plan.new_revision)

    def test_missing_file(self):
        with self.assertRaises(sync.SyncError):
            sync.plan_push(component([]), self.work / "nope.FCStd")

    # -- execute ------------------------------------------------------------------------------

    def test_push_creates_the_revision_uploads_and_records(self):
        plan = sync.plan_push(component([]), self.path)
        result = sync.execute_push(plan, self.client, self.manifest, description="First model")
        self.assertEqual((result.revision_ref, result.created_revision, result.file_id), ("PRT-0001-A", True, 77))
        names = [c[0] for c in WriteServer.calls]
        self.assertEqual(names, ["staff/components/11/revisions", "staff/revisions/500/files"])
        self.assertEqual(WriteServer.calls[0][1]["description"], "First model")
        upload = WriteServer.calls[1][1]
        self.assertEqual((upload["filename"], upload["role"], base64.b64decode(upload["filecontent"])), (self.path.name, "source", b"model v1"))
        entry = json.loads((self.work / ".designtrace" / "manifest.json").read_text())["files"]["DSN-0003/PRT-0001-bracket.FCStd"]
        self.assertEqual((entry["revision_id"], entry["rev"], entry["sha256"]), (500, "A", sha(b"model v1")))

    def test_push_to_an_open_draft_creates_no_revision(self):
        plan = sync.plan_push(component([rev(500, "A", [], status=0, current=False)]), self.path)
        result = sync.execute_push(plan, self.client, self.manifest)
        self.assertFalse(result.created_revision)
        self.assertEqual([c[0] for c in WriteServer.calls], ["staff/revisions/500/files"])

    def test_wrong_sha_or_rename_from_the_server_is_an_error(self):
        WriteServer.wrong_sha = True
        with self.assertRaises(sync.SyncError) as ctx:
            sync.execute_push(sync.plan_push(component([]), self.path), self.client, self.manifest)
        self.assertIn("mismatch", str(ctx.exception))
        self.assertEqual(self.manifest.entries, {})
        WriteServer.wrong_sha, WriteServer.rename_to = False, "PRT-0001-bracket.FCStd.noexe"
        with self.assertRaises(sync.SyncError) as ctx:
            sync.execute_push(sync.plan_push(component([]), self.path), self.client, self.manifest)
        self.assertIn("renamed", str(ctx.exception))

    def test_server_refusal_is_an_api_error(self):
        WriteServer.fail_upload = True
        plan = sync.plan_push(component([rev(500, "A", [], status=0, current=False)]), self.path)
        with self.assertRaises(api.ApiError) as ctx:
            sync.execute_push(plan, self.client, self.manifest)
        self.assertEqual(ctx.exception.code, 409)

    def test_refuses_to_run_a_plan_that_will_not_push(self):
        plan = sync.plan_push(component([rev(500, "A", [], status=1, current=False)]), self.path)
        with self.assertRaises(sync.SyncError):
            sync.execute_push(plan, self.client, self.manifest)
        self.assertEqual(WriteServer.calls, [])

    def test_file_outside_the_work_folder_is_pushed_but_not_tracked(self):
        outside = tempfile.NamedTemporaryFile(suffix=".FCStd", prefix="PRT-0001-", delete=False)
        outside.write(b"elsewhere"); outside.close()
        try:
            result = sync.execute_push(sync.plan_push(component([]), outside.name), self.client, self.manifest)
            self.assertEqual(result.file_id, 77)
            self.assertEqual(self.manifest.entries, {})
        finally:
            Path(outside.name).unlink()

    # -- create calls -------------------------------------------------------------------------

    def test_create_calls(self):
        self.assertEqual(self.client.create_design("Lamp", "desc")["ref"], "DSN-0003")
        self.assertEqual(self.client.create_component(3, "drawing", "Lamp drw", "proof")["ref"], "PRT-0001")
        self.assertEqual(WriteServer.calls[0][1], {"label": "Lamp", "description": "desc", "ownership": "workshop"})
        self.assertEqual(WriteServer.calls[1][1], {"type": "drawing", "label": "Lamp drw", "drawing_type": "proof"})


if __name__ == "__main__":
    unittest.main()
