# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from designtrace_fc import api, model, sync


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FileServer(BaseHTTPRequestHandler):
    files: dict = {}      # file id -> bytes
    announce: dict = {}   # file id -> sha to announce (default: the real one)
    hits: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        fid = int(self.path.split("/files/")[1].split("/")[0])
        FileServer.hits.append(fid)
        if fid not in FileServer.files:
            body = json.dumps({"error": {"code": 404, "message": "File not found"}}).encode()
            self.send_response(404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        data = FileServer.files[fid]
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-SHA256", FileServer.announce.get(fid, sha(data)))
        self.end_headers()
        self.wfile.write(data)


def f(id, name, data, role=1):
    return {"id": id, "filename": name, "role": role, "format": "fcstd", "size": len(data), "sha256": sha(data), "visibility": 0}


def link(id, rev_id, comp_id, type="uses", qty=1):
    return {"id": id, "child_revision_id": rev_id, "child_component_id": comp_id, "type": type, "qty": qty}


def rev(id, letter, files=(), links=(), status=2, current=True):
    return {"id": id, "rev": letter, "ref": f"X-{letter}", "status": status, "date_release": None, "release_note": "",
            "is_current": current, "is_delivered": False, "files": list(files), "links": list(links)}


def comp(id, ref, type, revisions, design_ref="DSN-0001", external=False):
    return {"id": id, "ref": ref, "label": ref.lower(), "type": type, "drawing_type": None, "design_id": 1,
            "design_ref": design_ref, "external": external, "flag": None, "current_revision": None,
            "revisions": revisions, "children": []}


ASM = b"assembly v1"
PART = b"part v1"
EXT = b"external part v1"


def overview(part_data=PART):
    data = {"id": 1, "ref": "DSN-0001", "label": "Frame", "roots": [10], "tree": [
        comp(10, "ASM-0001", "assembly", [rev(100, "A", [f(1, "ASM-0001-frame.FCStd", ASM), f(5, "ASM-0001-frame.step", b"s", role=2)],
                                              [link(1, 110, 11), link(2, 130, 13)])]),
        comp(11, "PRT-0001", "part", [rev(110, "A", [f(2, "PRT-0001-bracket.FCStd", part_data)])]),
        comp(13, "PRT-0900", "part", [rev(130, "C", [f(3, "PRT-0900-bolt.FCStd", EXT)])], design_ref="DSN-0005", external=True),
    ]}
    return model.DesignOverview.parse(data)


class SyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FileServer)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FileServer.files = {1: ASM, 2: PART, 3: EXT}
        FileServer.announce = {}
        FileServer.hits = []
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.client = api.Client(self.url, "k", timeout=5)
        self.manifest = sync.Manifest.load(self.work, self.url)

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, ov=None, comp_id=10, rev_id=None):
        return sync.plan_pull(ov or overview(), comp_id, rev_id, self.work, self.manifest)

    def pull(self, plan=None, **kw):
        return sync.execute_pull(plan or self.plan(), self.client, self.manifest, **kw)

    # -- plan -----------------------------------------------------------------------------------

    def test_plan_follows_pinned_children_into_their_design_folder(self):
        plan = self.plan()
        got = sorted((i.action, i.path.relative_to(self.work).as_posix()) for i in plan.items)
        self.assertEqual(got, [
            ("download", "DSN-0001/ASM-0001-frame.FCStd"),
            ("download", "DSN-0001/PRT-0001-bracket.FCStd"),
            ("download", "DSN-0005/PRT-0900-bolt.FCStd"),
        ], "only source files; the external part sits in its own design folder")
        self.assertEqual([p.name for p in plan.root_paths()], ["ASM-0001-frame.FCStd"])

    def test_pull_downloads_verifies_and_records(self):
        result = self.pull()
        self.assertTrue(result.ok)
        self.assertEqual(len(result.downloaded), 3)
        self.assertEqual((self.work / "DSN-0001" / "PRT-0001-bracket.FCStd").read_bytes(), PART)
        self.assertEqual(sorted(p.name for p in (self.work / "DSN-0001").iterdir()), ["ASM-0001-frame.FCStd", "PRT-0001-bracket.FCStd"])
        saved = json.loads((self.work / ".designtrace" / "manifest.json").read_text())
        self.assertEqual(saved["server"], self.url)
        self.assertEqual(saved["files"]["DSN-0005/PRT-0900-bolt.FCStd"]["sha256"], sha(EXT))
        self.assertEqual(saved["files"]["DSN-0001/PRT-0001-bracket.FCStd"]["rev"], "A")

    def test_second_pull_is_all_current_and_downloads_nothing(self):
        self.pull()
        FileServer.hits = []
        plan = self.plan()
        self.assertEqual({i.action for i in plan.items}, {"current"})
        self.pull(plan)
        self.assertEqual(FileServer.hits, [])

    def test_server_update_replaces_an_unmodified_local_file(self):
        self.pull()
        new = b"part v2"
        FileServer.files[2] = new
        plan = self.plan(overview(new))
        item = next(i for i in plan.items if i.component.ref == "PRT-0001")
        self.assertEqual((item.action, item.reason), ("download", "updated on the server"))
        self.pull(plan)
        self.assertEqual((self.work / "DSN-0001" / "PRT-0001-bracket.FCStd").read_bytes(), new)

    def test_local_changes_are_a_conflict_kept_as_a_backup_when_replaced(self):
        self.pull()
        mine = self.work / "DSN-0001" / "PRT-0001-bracket.FCStd"
        mine.write_bytes(b"my edits")
        new = b"part v2"
        FileServer.files[2] = new
        plan = self.plan(overview(new))
        self.assertEqual([(i.component.ref, i.reason) for i in plan.conflicts], [("PRT-0001", "changed here since it was pulled")])
        skipped = self.pull(plan)
        self.assertEqual(mine.read_bytes(), b"my edits", "not replaced without being asked")
        self.assertEqual(len(skipped.skipped), 1)
        replaced = self.pull(plan, replace_conflicts=True)
        self.assertEqual(mine.read_bytes(), new)
        backup = replaced.replaced[0][1]
        self.assertEqual(backup.read_bytes(), b"my edits")
        self.assertIn(".local-", backup.name)

    def test_untracked_local_file_with_other_content_is_a_conflict(self):
        target = self.work / "DSN-0001"
        target.mkdir()
        (target / "PRT-0001-bracket.FCStd").write_bytes(b"something else")
        plan = self.plan()
        self.assertEqual([i.reason for i in plan.conflicts], ["a different file with this name is already here"])

    def test_identical_local_file_is_just_recorded(self):
        target = self.work / "DSN-0001"
        target.mkdir()
        (target / "PRT-0001-bracket.FCStd").write_bytes(PART)
        result = self.pull()
        self.assertEqual(len(result.current), 1)
        self.assertNotIn(2, FileServer.hits)
        self.assertIn("DSN-0001/PRT-0001-bracket.FCStd", self.manifest.entries)

    # -- failures -------------------------------------------------------------------------------

    def test_corrupted_download_leaves_nothing_behind(self):
        FileServer.announce[2] = "0" * 64
        result = self.pull()
        self.assertEqual(len(result.errors), 1)
        self.assertIn("corrupted", result.errors[0][1])
        self.assertFalse((self.work / "DSN-0001" / "PRT-0001-bracket.FCStd").exists())
        self.assertEqual(list((self.work / "DSN-0001").glob("*.part")), [])
        self.assertEqual(len(result.downloaded), 2, "the other files still came")

    def test_file_that_differs_from_the_servers_record_is_refused(self):
        FileServer.files[2] = b"not what the overview says"
        result = self.pull()
        self.assertIn("mismatch", result.errors[0][1])
        self.assertFalse((self.work / "DSN-0001" / "PRT-0001-bracket.FCStd").exists())

    def test_failed_replacement_puts_the_local_file_back(self):
        self.pull()
        mine = self.work / "DSN-0001" / "PRT-0001-bracket.FCStd"
        mine.write_bytes(b"my edits")
        new = b"part v2"
        FileServer.files.pop(2)  # the server now answers 404
        result = self.pull(self.plan(overview(new)), replace_conflicts=True)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(mine.read_bytes(), b"my edits")

    def test_unsafe_names_are_refused(self):
        for bad in ("../evil.FCStd", "a/b.FCStd", "..", ""):
            ov = overview()
            ov.components[10].revisions[0].files[0].filename = bad
            with self.assertRaises(sync.SyncError, msg=bad):
                self.plan(ov)

    def test_manifest_of_another_server_is_refused(self):
        self.pull()
        with self.assertRaises(sync.SyncError):
            sync.Manifest.load(self.work, "https://other.example.com")

    def test_server_error_json_is_reported(self):
        FileServer.files = {}
        with self.assertRaises(api.ApiError) as ctx:
            self.client.download_file(99, self.work / "x.FCStd")
        self.assertEqual((ctx.exception.code, ctx.exception.message), (404, "File not found"))
        self.assertFalse((self.work / "x.FCStd").exists())

    # -- odd shapes -----------------------------------------------------------------------------

    def test_no_source_file_no_revision_and_missing_child(self):
        ov = overview()
        ov.components[11].revisions[0].files = []
        ov.components[13].revisions = []
        del ov.components[13]
        plan = self.plan(ov)
        self.assertEqual(sorted(i.action for i in plan.items), ["download", "missing", "no_source"])
        empty = model.DesignOverview.parse({"id": 1, "ref": "D", "roots": [1], "tree": [comp(1, "PRT-1", "part", [])]})
        self.assertEqual(sync.plan_pull(empty, 1, None, self.work, self.manifest).items[0].action, "no_revision")

    def test_two_parents_pinning_different_revisions_of_a_part_clash(self):
        ov = overview()
        ov.components[11].revisions.append(model.RevisionInfo.parse(rev(111, "B", [f(7, "PRT-0001-bracket.FCStd", b"v2")], status=0, current=False)))
        ov.components[10].revisions[0].links.append(model.LinkInfo(9, 111, 11, "references", None))
        plan = self.plan(ov)
        clash = [i for i in plan.conflicts if not i.replaceable]
        self.assertEqual(len(clash), 1)
        self.assertIn("both pinned", clash[0].reason)
        FileServer.files[7] = b"v2"
        result = self.pull(plan, replace_conflicts=True)
        self.assertEqual(len(result.skipped), 1, "never replaced, even when asked")

    def test_pulling_a_given_older_revision(self):
        ov = overview()
        ov.components[11].revisions.append(model.RevisionInfo.parse(rev(111, "B", [f(7, "PRT-0001-bracket.FCStd", b"v2")], status=0, current=False)))
        plan = self.plan(ov, 11, 111)
        self.assertEqual(plan.root_revision, 111)
        self.assertEqual([i.revision.rev for i in plan.items], ["B"])
        self.assertEqual(ov.components[11].default_revision().rev, "B", "the open Draft is the default")


if __name__ == "__main__":
    unittest.main()
