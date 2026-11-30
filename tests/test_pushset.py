# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import hashlib
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import api, exports, links, model, pushset, sync
from tests.test_sync import comp, f, link, rev

R = links.Reference
sha = lambda b: hashlib.sha256(b).hexdigest()


class FakeClient:
    """Stands in for api.Client: keeps what was sent, answers like the staff endpoints."""

    def __init__(self, overviews):
        self.ov, self.calls, self.next_rev = overviews, [], 600

    def staff_design_overview(self, design_id):
        return self.ov[design_id]

    def staff_designs(self, q="", page=0, limit=50, **kw):
        items = [{"id": i, "ref": o["ref"], "label": o["label"], "status": "active", "customer": "", "parts": 0, "assemblies": 0,
                  "drawings": 0, "needs": {}, "needs_action": False} for i, o in self.ov.items() if q in o["ref"]]
        return {"total": len(items), "page": 0, "limit": limit, "items": items}

    def create_revision(self, component_id, eco_id=None, description="", **details):
        self.next_rev += 1
        self.calls.append(("create_revision", component_id, description) + ((eco_id, details) if (eco_id or details) else ()))
        return {"id": self.next_rev, "ref": f"C{component_id}-N", "rev": "N"}

    def upload_revision_file(self, revision_id, path, role=""):
        data = Path(path).read_bytes()
        self.calls.append(("upload", revision_id, Path(path).name))
        return {"file_id": revision_id, "filename": Path(path).name, "sha256": sha(data), "filesize": len(data)}

    def set_file_visibility(self, file_id, visibility):
        self.calls.append(("visibility", file_id, visibility))

    def sync_children(self, revision_id, children):
        self.calls.append(("sync", revision_id, children))
        return {}


def ov(id, ref, comps):
    return {"id": id, "ref": ref, "label": ref, "roots": [], "tree": comps}


class PushSetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        (self.work / "DSN-0001").mkdir()
        self.m = sync.Manifest(self.work, "https://d")
        self.files = {}

    def tearDown(self):
        self.tmp.cleanup()

    def local(self, name, data, cid, ref, rev_id, pushed=None):
        """A local file; the manifest says `pushed` (default: same bytes) was last pushed."""
        p = self.work / "DSN-0001" / name
        p.write_bytes(data)
        rel = f"DSN-0001/{name}"
        self.m.entries[rel] = sync.ManifestEntry(rel, "DSN-0001", cid, ref, rev_id, "A", 1, sha(data if pushed is None else pushed), len(data))
        return p

    def build(self, asm_status=0, part_status=2, part_changed=True, asm_links=()):
        part_data = b"part v2" if part_changed else b"part v1"
        self.part = self.local("PRT-0001-a.FCStd", part_data, 11, "PRT-0001", 110, pushed=b"part v1")
        self.asm = self.local("ASM-0001-top.FCStd", b"asm v2", 10, "ASM-0001", 100, pushed=b"asm v1")
        asm_rev = rev(100, "A", [f(1, "ASM-0001-top.FCStd", b"asm v1")], list(asm_links), status=asm_status, current=asm_status == 2)
        part_rev = rev(110, "A", [f(2, "PRT-0001-a.FCStd", b"part v1")], status=part_status, current=part_status == 2)
        self.client = FakeClient({1: ov(1, "DSN-0001", [comp(10, "ASM-0001", "assembly", [asm_rev]), comp(11, "PRT-0001", "part", [part_rev])])})
        for c in self.client.ov[1]["tree"]:
            c["current_revision"] = next((r["id"] for r in c["revisions"] if r["is_current"]), None)
        self.ovs = pushset.Overviews(self.client)
        self.root = self.ovs.component("DSN-0001", 10)
        self.refs = lambda path: [R(str(self.part))] if path == self.asm else []

    def plan(self):
        return pushset.plan_set(self.asm, self.root, self.m, self.ovs, lambda p: self.refs(Path(p)))

    def test_changed_child_goes_first_then_links_are_pinned_to_its_new_revision(self):
        self.build()
        pset = self.plan()
        self.assertEqual([i.component.ref for i in pset.items], ["PRT-0001", "ASM-0001"])
        self.assertEqual(pset.items[1].children, [11])
        self.assertTrue(pset.ready)
        results = pushset.execute_set(pset, self.client, self.m, "notes")
        self.assertEqual([c[0] for c in self.client.calls], ["create_revision", "upload", "upload", "sync"])
        kind, rev_id, children = self.client.calls[-1]
        self.assertEqual(rev_id, 100)  # the assembly's own open Draft
        self.assertEqual(children, [{"child_revision_id": 601, "type": "uses", "qty": 1.0}])
        self.assertEqual([(r.component_ref, r.created_revision, r.pushed_file, r.links_synced) for r in results],
                         [("PRT-0001", True, True, None), ("ASM-0001", False, True, 1)])

    def test_plan_many_lists_each_component_once_children_first(self):
        self.build()
        pset = pushset.plan_many([(self.asm, self.root), (self.part, self.ovs.component("DSN-0001", 11))], self.m, self.ovs,
                                 lambda p: self.refs(Path(p)))
        self.assertEqual([i.component.ref for i in pset.items], ["PRT-0001", "ASM-0001"])
        solo = pushset.plan_many([(self.part, self.ovs.component("DSN-0001", 11))], self.m, self.ovs, lambda p: [])
        self.assertEqual([i.component.ref for i in solo.items], ["PRT-0001"])

    def test_a_blocked_root_is_left_out_with_a_note(self):
        self.build(asm_status=1)   # the assembly's revision is in review: it cannot be changed
        asm, part = self.ovs.component("DSN-0001", 10), self.ovs.component("DSN-0001", 11)
        ok, notes = pushset.split_blocked([(self.asm, asm), (self.part, part)])
        self.assertEqual([c.ref for _p, c in ok], ["PRT-0001"])
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("ASM-0001 was left out"))

    def test_details_and_eco_go_on_the_revisions_the_push_creates(self):
        self.build()
        pushset.execute_set(self.plan(), self.client, self.m, "notes", 4, details={"material": "PETG"})
        made = [c for c in self.client.calls if c[0] == "create_revision"]
        self.assertEqual(made, [("create_revision", 11, "notes", 4, {"material": "PETG"})])

    def test_unchanged_child_is_not_pushed_and_is_pinned_where_it_was(self):
        self.build(part_changed=False)
        pset = self.plan()
        self.assertEqual([i.component.ref for i in pset.items], ["ASM-0001"])
        pushset.execute_set(pset, self.client, self.m)
        self.assertEqual(self.client.calls[-1][2], [{"child_revision_id": 110, "type": "uses", "qty": 1.0}])

    def test_links_only_when_the_file_is_already_on_the_draft(self):
        self.build(part_changed=False)
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)  # same bytes as the Draft has
        pset = self.plan()
        item = pset.items[0]
        self.assertTrue(item.links_only and pset.ready)
        pushset.execute_set(pset, self.client, self.m)
        self.assertEqual([c[0] for c in self.client.calls], ["sync"])

    def test_links_of_a_changed_assembly_that_is_not_open_are_warned_about(self):
        self.build(part_changed=False)
        self.refs = lambda path: None  # get_refs: the file is not open in FreeCAD
        pset = self.plan()
        self.assertEqual(len(pset.warnings), 1)
        self.assertIn("ASM-0001", pset.warnings[0])
        self.assertIn("not open in FreeCAD", pset.warnings[0])
        self.assertIn("left as they are", pset.warnings[0])  # the open Draft keeps the links it has
        self.assertTrue(pset.ready)
        self.build(asm_status=2, part_changed=False)  # released: the push makes a new revision, which starts without links
        self.refs = lambda path: None
        self.assertIn("will have none", self.plan().warnings[0])

    def test_no_warning_when_the_links_were_read_or_nothing_is_pushed(self):
        self.build(part_changed=False)
        self.assertEqual(self.plan().warnings, [])
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)  # file unchanged: nothing to push
        self.refs = lambda path: None
        self.assertEqual(self.plan().warnings, [])

    def test_nothing_to_do_when_file_and_links_match(self):
        self.build(part_changed=False, asm_links=[link(1, 110, 11)])
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)
        pset = self.plan()
        self.assertFalse(pset.ready)

    def test_repin_makes_a_new_revision_when_only_the_links_moved(self):
        # released assembly pinned to PRT-0001 rev 105, the part has since been pulled as rev 110; the assembly file is unchanged
        self.build(asm_status=2, part_changed=False, asm_links=[link(1, 105, 11)])
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)
        pset = self.plan()
        item = pset.items[0]
        self.assertTrue(item.repin and item.plan.new_revision and pset.ready)
        self.assertEqual([w.child_ref for w in item.diff.change], ["PRT-0001"])
        pushset.execute_set(pset, self.client, self.m)
        self.assertEqual([c[0] for c in self.client.calls], ["create_revision", "upload", "sync"])
        self.assertEqual(self.client.calls[-1][2], [{"child_revision_id": 110, "type": "uses", "qty": 1.0}])

    def test_released_assembly_with_matching_pins_is_left_alone(self):
        self.build(asm_status=2, part_changed=False, asm_links=[link(1, 110, 11)])
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)
        pset = self.plan()
        self.assertFalse(pset.ready)
        self.assertFalse(pset.items[0].repin)

    def test_exports_follow_the_source_of_pushed_items_and_failures_do_not_abort(self):
        self.build()
        made = []

        def exporter(source, fmt, outdir):
            if fmt == "stl":
                raise exports.ExportError("no mesh")
            out = exports.export_path(source, fmt, outdir)
            out.write_bytes(f"{fmt} of {source.name}".encode())
            made.append(out.name)
            return out

        results = pushset.execute_set(self.plan(), self.client, self.m, formats=["step", "stl", "pdf"], exporter=exporter)
        asm, part = results[1], results[0]
        self.assertEqual((part.exported, asm.exported), (["PRT-0001-a.step"], ["ASM-0001-top.step"]))
        self.assertEqual(asm.export_errors, ["STL: no mesh"])
        uploads = [c for c in self.client.calls if c[0] == "upload"]
        self.assertEqual([u[2] for u in uploads], ["PRT-0001-a.FCStd", "PRT-0001-a.step", "ASM-0001-top.FCStd", "ASM-0001-top.step"])

    def test_an_export_may_be_several_files_of_one_component(self):
        self.build()

        def exporter(source, fmt, outdir):
            files = []
            for part in ("base", "lid"):
                out = exports.export_path(source, fmt, outdir, part)
                out.write_bytes(f"{fmt} {part}".encode())
                files.append(out)
            return files

        results = pushset.execute_set(self.plan(), self.client, self.m, formats=["stl"], exporter=exporter)
        self.assertEqual(results[0].exported, ["PRT-0001-a-base.stl", "PRT-0001-a-lid.stl"])
        uploads = [c[2] for c in self.client.calls if c[0] == "upload"]
        self.assertEqual(uploads.count("PRT-0001-a.FCStd"), 1)   # still one source file

    def test_a_links_only_draft_takes_the_files_too_but_nothing_without_formats(self):
        self.build(part_changed=False)
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)
        pset = self.plan()
        self.assertTrue(pset.items[0].links_only)
        self.assertEqual(pset.items[0].export_target.id, 100)
        results = pushset.execute_set(pset, self.client, self.m, formats=["step"], exporter=self.fake_exporter)
        self.assertEqual(results[0].exported, ["ASM-0001-top.step"])
        self.assertIn(("upload", 100, "ASM-0001-top.step"), self.client.calls)
        self.build()
        pushset.execute_set(self.plan(), self.client, self.m, exporter=lambda *a: self.fail("exported"))

    def in_sync(self, asm_status):
        self.build(asm_status=asm_status, part_changed=False)
        self.local("ASM-0001-top.FCStd", b"asm v1", 10, "ASM-0001", 100)
        self.refs = lambda path: []
        return self.plan()

    def fake_exporter(self, source, fmt, outdir):
        out = exports.export_path(source, fmt, outdir)
        out.write_bytes(f"{fmt} of {source.name}".encode())
        return out

    def test_presentation_files_can_be_added_to_a_draft_that_is_in_sync(self):
        pset = self.in_sync(asm_status=0)
        self.assertFalse(pset.ready)
        self.assertEqual([i.component.ref for i in pushset.exportable(pset)], ["ASM-0001"])
        results = pushset.export_unchanged(pset, self.client, ["step", "pdf"], self.fake_exporter)   # pdf does not apply to an assembly
        self.assertEqual([(r.component_ref, r.revision_ref, r.exported, r.pushed_file) for r in results],
                         [("ASM-0001", "X-A", ["ASM-0001-top.step"], False)])
        self.assertEqual(self.client.calls, [("upload", 100, "ASM-0001-top.step")])   # no new revision, the source is not sent again

    def test_visibility_is_set_on_each_uploaded_file(self):
        pset = self.in_sync(asm_status=0)
        pushset.export_unchanged(pset, self.client, ["step"], self.fake_exporter, visibility="on_completion")
        self.assertEqual(self.client.calls, [("upload", 100, "ASM-0001-top.step"), ("visibility", 100, "on_completion")])

    def test_a_visibility_failure_keeps_the_file_listed_and_reports_it(self):
        pset = self.in_sync(asm_status=0)

        def deny(file_id, visibility):
            raise api.ApiError(403, "no right")

        self.client.set_file_visibility = deny
        results = pushset.export_unchanged(pset, self.client, ["step"], self.fake_exporter, visibility="now")
        self.assertEqual(results[0].exported, ["ASM-0001-top.step"])
        self.assertIn("visibility was not set", results[0].export_errors[0])

    def test_a_reply_without_file_id_is_reported_not_crashed(self):
        pset = self.in_sync(asm_status=0)
        orig = self.client.upload_revision_file
        self.client.upload_revision_file = lambda *a, **k: {k2: v for k2, v in orig(*a, **k).items() if k2 != "file_id"}
        results = pushset.export_unchanged(pset, self.client, ["step"], self.fake_exporter, visibility="now")
        self.assertIn("visibility was not set", results[0].export_errors[0])

    def test_no_visibility_call_without_a_choice(self):
        pset = self.in_sync(asm_status=0)
        pushset.export_unchanged(pset, self.client, ["step"], self.fake_exporter)
        self.assertNotIn("visibility", [c[0] for c in self.client.calls])

    def test_a_released_revision_in_sync_has_nowhere_to_add_files(self):
        pset = self.in_sync(asm_status=2)
        self.assertFalse(pset.ready)
        self.assertEqual(pushset.exportable(pset), [])
        self.assertEqual(pushset.export_unchanged(pset, self.client, ["step"], self.fake_exporter), [])
        self.assertEqual(self.client.calls, [])

    def test_failed_export_is_reported_when_adding_files(self):
        pset = self.in_sync(asm_status=0)

        def failing(source, fmt, outdir):
            raise exports.ExportError("no solids")

        results = pushset.export_unchanged(pset, self.client, ["step"], failing)
        self.assertEqual(results[0].export_errors, ["STEP: no solids"])

    def test_removed_reference_removes_the_link(self):
        self.build(part_changed=False, asm_links=[link(1, 110, 11), link(2, 130, 13)])
        pset = self.plan()
        self.assertEqual([l.child_component_id for l in pset.items[0].diff.remove], [13])
        pushset.execute_set(pset, self.client, self.m)
        self.assertEqual([c["child_revision_id"] for c in self.client.calls[-1][2]], [110])

    def test_problems_block_everything(self):
        self.build()
        self.refs = lambda path: [R(str(self.part)), R(str(self.work / "stray.FCStd"))] if path == self.asm else []
        pset = self.plan()
        self.assertFalse(pset.ready)
        self.assertIn("stray.FCStd", pset.problems[0])
        with self.assertRaises(sync.SyncError):
            pushset.execute_set(pset, self.client, self.m)
        self.assertEqual(self.client.calls, [])

    def test_a_child_in_review_blocks(self):
        self.build(part_status=1)
        pset = self.plan()
        self.assertTrue(any("In review" in p for p in pset.problems))

    def test_parts_do_not_sync_links(self):
        self.build()
        calls = []
        pset = pushset.plan_set(self.part, self.ovs.component("DSN-0001", 11), self.m, self.ovs, lambda p: calls.append(p) or [])
        self.assertEqual(calls, [])
        self.assertIsNone(pset.items[0].refs)

    def test_cycle_is_reported(self):
        self.build()
        self.refs = lambda path: [R(str(self.part))] if path == self.asm else [R(str(self.asm))]
        # make the part an assembly-like parent so its refs are read
        self.root = self.ovs.component("DSN-0001", 10)
        self.client.ov[1]["tree"][1]["type"] = "assembly"
        self.ovs = pushset.Overviews(self.client)
        pset = pushset.plan_set(self.asm, self.ovs.component("DSN-0001", 10), self.m, self.ovs, lambda p: self.refs(Path(p)))
        self.assertTrue(any("link to each other" in p for p in pset.problems))


if __name__ == "__main__":
    unittest.main()
