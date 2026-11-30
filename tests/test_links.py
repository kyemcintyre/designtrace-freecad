# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import links, model, sync
from tests.test_sync import comp

R = links.Reference


def entry(path, cid, ref, rev_id, rev="A"):
    return sync.ManifestEntry(path, "DSN-0001", cid, ref, rev_id, rev, 1, "0" * 64, 1)


class LinksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.m = sync.Manifest(self.work, "https://d")
        for e in (entry("DSN-0001/PRT-0001-a.FCStd", 11, "PRT-0001", 110), entry("DSN-0001/ASM-0002-sub.FCStd", 12, "ASM-0002", 120, "B"),
                  entry("DSN-0001/ASM-0001-top.FCStd", 10, "ASM-0001", 100), entry("DSN-0001/DRW-0001-d.FCStd", 14, "DRW-0001", 140)):
            self.m.entries[e.path] = e
        self.p = lambda name: str(self.work / "DSN-0001" / name)

    def tearDown(self):
        self.tmp.cleanup()

    def parent(self, kind, cid=10, ref="ASM-0001"):
        return model.ComponentInfo.parse(comp(cid, ref, kind, []))

    def test_assembly_uses_with_summed_quantity(self):
        refs = [R(self.p("PRT-0001-a.FCStd")), R(self.p("PRT-0001-a.FCStd"), links.LINK, 3), R(self.p("ASM-0002-sub.FCStd"))]
        wanted, unresolved = links.resolve(self.parent("assembly"), refs, self.m)
        self.assertEqual(unresolved, [])
        self.assertEqual([(w.child_ref, w.child_revision_id, w.type, w.qty) for w in wanted],
                         [("ASM-0002", 120, "uses", 1.0), ("PRT-0001", 110, "uses", 4.0)])
        self.assertEqual(links.payload(wanted)[1], {"child_revision_id": 110, "type": "uses", "qty": 4.0})

    def test_drawing_depicts_and_view_wins_over_link(self):
        refs = [R(self.p("PRT-0001-a.FCStd"), links.LINK), R(self.p("PRT-0001-a.FCStd"), links.VIEW), R(self.p("ASM-0002-sub.FCStd"), links.OTHER)]
        wanted, _ = links.resolve(self.parent("drawing", 14, "DRW-0001"), refs, self.m)
        self.assertEqual([(w.child_ref, w.type, w.qty) for w in wanted], [("ASM-0002", "references", None), ("PRT-0001", "depicts", None)])
        self.assertNotIn("qty", links.payload(wanted)[0])

    def test_uses_is_not_allowed_into_a_drawing_or_from_a_part(self):
        refs = [R(self.p("DRW-0001-d.FCStd")), R(self.p("PRT-0001-a.FCStd"))]
        wanted, _ = links.resolve(self.parent("assembly"), refs, self.m)
        self.assertEqual({w.child_ref: w.type for w in wanted}, {"DRW-0001": "references", "PRT-0001": "uses"})
        wanted, _ = links.resolve(self.parent("part", 11, "PRT-0001"), [R(self.p("ASM-0002-sub.FCStd"))], self.m)
        self.assertEqual(wanted[0].type, "references")

    def test_unknown_files_and_self_references(self):
        refs = [R(str(self.work / "elsewhere.FCStd")), R("/tmp/x/PRT-9.FCStd"), R(self.p("ASM-0001-top.FCStd")), R(self.p("PRT-0001-a.FCStd"))]
        wanted, unresolved = links.resolve(self.parent("assembly"), refs, self.m, own_path=self.p("ASM-0001-top.FCStd"))
        self.assertEqual(len(wanted), 1)
        self.assertEqual(unresolved, [str(self.work / "elsewhere.FCStd"), "/tmp/x/PRT-9.FCStd"])

    def test_diff(self):
        wanted, _ = links.resolve(self.parent("assembly"), [R(self.p("PRT-0001-a.FCStd")), R(self.p("ASM-0002-sub.FCStd"))], self.m)
        L = model.LinkInfo
        same = links.diff(wanted, [L(1, 110, 11, "uses", 1.0), L(2, 120, 12, "uses", 1.0)])
        self.assertTrue(same.same)
        d = links.diff(wanted, [L(1, 105, 11, "uses", 1.0), L(3, 130, 13, "uses", 2.0)])
        self.assertEqual(([w.child_ref for w in d.add], [w.child_ref for w in d.change], [l.child_component_id for l in d.remove]),
                         (["ASM-0002"], ["PRT-0001"], [13]))
        self.assertEqual(d.lines({13: "PRT-0013"}), ["+ uses ASM-0002 B x1", "~ uses PRT-0001 A x1", "- uses PRT-0013"])
        self.assertFalse(links.diff(wanted, [L(1, 110, 11, "uses", 2.0), L(2, 120, 12, "uses", 1.0)]).same)

    def test_preview_shows_every_link_against_the_server(self):
        L = model.LinkInfo
        refs = [R(self.p("PRT-0001-a.FCStd")), R(self.p("ASM-0002-sub.FCStd")), R(self.p("ASM-0002-sub.FCStd")), R(self.p("Lib-Magnet.FCStd"))]
        server = [L(1, 105, 11, "uses", 1.0), L(3, 130, 13, "uses", 2.0)]
        rows = links.preview(self.parent("assembly"), refs, self.m, server, {13: "PRT-0013"})
        self.assertEqual([(r.state, r.name) for r in rows],
                         [("unknown", "Lib-Magnet.FCStd"), ("new", "ASM-0002"), ("changed", "PRT-0001"), ("removed", "PRT-0013")])
        by = {r.name: r for r in rows}
        self.assertEqual(by["ASM-0002"].detail, "uses ASM-0002 B x2")      # two App::Links of the same file add up
        self.assertEqual(by["PRT-0001"].note, "pins another revision")
        self.assertIn("pull it", by["Lib-Magnet.FCStd"].note)

    def test_preview_tells_a_library_file_from_one_not_added_yet(self):
        rows = links.preview(self.parent("assembly"), [R("/somewhere/else/Magnet.FCStd"), R(self.p("New.FCStd"))], self.m, [])
        notes = {r.name: r.note for r in rows}
        self.assertIn("outside your work folder", notes["Magnet.FCStd"])
        self.assertIn("add it, or pull it", notes["New.FCStd"])

    def test_preview_flags_a_child_changed_since_it_was_pulled(self):
        L = model.LinkInfo
        child = self.work / "DSN-0001" / "PRT-0001-a.FCStd"
        child.parent.mkdir(parents=True)
        child.write_bytes(b"edited here")           # the manifest holds a different hash
        rows = links.preview(self.parent("assembly"), [R(str(child))], self.m, [L(1, 110, 11, "uses", 1.0)])
        self.assertEqual(rows[0].state, "changed")  # the link matches the server, but a push would re-pin it
        self.assertIn("changed here since A", rows[0].note)
        self.m.entries["DSN-0001/PRT-0001-a.FCStd"].sha256 = sync.file_sha256(child)
        self.assertEqual(links.preview(self.parent("assembly"), [R(str(child))], self.m, [L(1, 110, 11, "uses", 1.0)])[0].state, "same")

    def test_preview_of_a_matching_document_is_all_same(self):
        L = model.LinkInfo
        refs = [R(self.p("PRT-0001-a.FCStd"))]
        rows = links.preview(self.parent("assembly"), refs, self.m, [L(1, 110, 11, "uses", 1.0)])
        self.assertEqual([(r.state, r.note) for r in rows], [("same", "")])

    def test_preview_says_what_changed_in_a_link(self):
        L = model.LinkInfo
        refs = [R(self.p("PRT-0001-a.FCStd"), links.LINK, 3)]
        rows = links.preview(self.parent("assembly"), refs, self.m, [L(1, 110, 11, "references", None)])
        self.assertEqual(rows[0].state, "changed")
        self.assertIn("was references", rows[0].note)
        self.assertIn("quantity was 0", rows[0].note)

    def test_preview_with_no_links_on_either_side_is_empty(self):
        self.assertEqual(links.preview(self.parent("assembly"), [], self.m, []), [])


class ComparedWithTest(unittest.TestCase):
    def component(self, *statuses):
        from tests.test_sync import comp, rev

        revs = [rev(100 + i, "ABC"[i], [], [], status=st, current=(st == 2 and i == max(j for j, x in enumerate(statuses) if x == 2)))
                for i, st in enumerate(statuses)]
        c = comp(1, "ASM-0001", "assembly", revs)
        c["current_revision"] = next((r["id"] for r in reversed(revs) if r["is_current"]), None)
        return model.ComponentInfo.parse(c)

    def test_a_draft_is_what_a_push_updates(self):
        rev, text = links.compared_with(self.component(2, 0))
        self.assertEqual((rev.rev, text), ("B", "its draft X-B"))

    def test_without_a_draft_it_is_the_latest_release(self):
        rev, text = links.compared_with(self.component(2))
        self.assertEqual(rev.rev, "A")
        self.assertIn("a push would make a new draft", text)

    def test_a_revision_in_review_blocks_the_push_and_says_so(self):
        rev, text = links.compared_with(self.component(2, 1))
        self.assertEqual(rev.rev, "A")
        self.assertIn("is In review", text)
        self.assertIn("blocked", text)
        self.assertNotIn("new draft", text)

    def test_first_revision_in_review_has_nothing_to_compare_with(self):
        rev, text = links.compared_with(self.component(1))
        self.assertIsNone(rev)
        self.assertIn("blocked", text)

    def test_no_revision_at_all(self):
        rev, text = links.compared_with(self.component())
        self.assertEqual((rev, text), (None, "nothing yet (it has no revision)"))


if __name__ == "__main__":
    unittest.main()
