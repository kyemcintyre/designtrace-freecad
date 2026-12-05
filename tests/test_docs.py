# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""docs.py with a fake FreeCAD GUI: a save made from Python must clear the modified flag, as FreeCAD itself only does for its Save command."""

import sys
import types
import unittest
from pathlib import Path

from designtrace_fc import docs


class FakeGuiDoc:
    def __init__(self, modified):
        self.Modified = modified


class FakeDoc:
    def __init__(self, name="PRT_0001_x", filename="/w/PRT-0001-x.FCStd"):
        self.Name, self.FileName, self.saves = name, filename, 0

    def save(self):  # like FreeCAD's, this leaves the GUI's modified flag alone
        self.saves += 1

    def saveAs(self, path):
        self.FileName = path
        self.saves += 1


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.gui = {}
        fake = types.ModuleType("FreeCADGui")
        fake.getDocument = lambda name: self.gui[name]
        self._saved = sys.modules.get("FreeCADGui")
        sys.modules["FreeCADGui"] = fake

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("FreeCADGui", None)
        else:
            sys.modules["FreeCADGui"] = self._saved

    def test_save_clears_the_flag_so_the_next_save_is_skipped(self):
        doc = FakeDoc()
        self.gui[doc.Name] = FakeGuiDoc(modified=True)
        docs.save(doc)
        self.assertEqual(doc.saves, 1)
        self.assertFalse(self.gui[doc.Name].Modified)
        docs.save(doc)
        self.assertEqual(doc.saves, 1, "unchanged: no second save (it would change the file's bytes)")

    def test_unmodified_is_not_saved_but_force_is(self):
        doc = FakeDoc()
        self.gui[doc.Name] = FakeGuiDoc(modified=False)
        docs.save(doc)
        self.assertEqual(doc.saves, 0)
        docs.save(doc, force=True)
        self.assertEqual(doc.saves, 1)
        self.assertFalse(self.gui[doc.Name].Modified)

    def test_save_as_clears_the_flag(self):
        doc = FakeDoc(filename="")
        self.gui[doc.Name] = FakeGuiDoc(modified=True)
        docs.save_as(doc, Path("/tmp/designtrace-test-save-as/x.FCStd"))
        self.assertFalse(self.gui[doc.Name].Modified)

    def test_headless_save_still_works(self):
        sys.modules.pop("FreeCADGui", None)
        sys.modules["FreeCADGui"] = None  # import raises: no GUI
        doc = FakeDoc()
        self.assertEqual(docs.save(doc), doc.FileName)
        self.assertEqual(doc.saves, 1)

    def test_never_saved_document_is_refused(self):
        with self.assertRaises(ValueError):
            docs.save(FakeDoc(filename=""))


class ReferenceMapTest(unittest.TestCase):
    def test_walks_open_documents_and_skips_closed_ones(self):
        from unittest import mock

        a, b = FakeDoc("A", "/w/ASM-0001-a.FCStd"), FakeDoc("B", "/w/ASM-0002-b.FCStd")
        by_doc = {"A": [types.SimpleNamespace(path=b.FileName), types.SimpleNamespace(path="/w/closed.FCStd")],
                  "B": [types.SimpleNamespace(path=a.FileName)]}  # a cycle must not loop forever
        opened = {b.FileName: b, a.FileName: a}
        with mock.patch.object(docs, "references", lambda d: by_doc[d.Name]), \
                mock.patch.object(docs, "loaded_document", lambda p: opened.get(str(p))):
            found = docs.reference_map(a)
        self.assertEqual(set(found), {docs.path_key(a.FileName), docs.path_key(b.FileName)})
        self.assertNotIn(docs.path_key("/w/closed.FCStd"), found)


class TupleLinkTest(unittest.TestCase):
    """FreeCAD hands back (object, sub-names) for links to sub-elements; that crashed Push ('tuple' has no attribute 'TypeId')."""

    def obj(self, type_id, doc, **props):
        return types.SimpleNamespace(TypeId=type_id, Document=doc, **props)

    def test_references_accept_tuples_in_link_properties(self):
        here = types.SimpleNamespace(Name="A", FileName="/w/a.FCStd")
        there = types.SimpleNamespace(Name="B", FileName="/w/b.FCStd")
        other = self.obj("Part::Box", there)
        view = self.obj("TechDraw::DrawViewPart", here, Source=[], XSource=[(other, ["Face1"])])
        link = self.obj("App::Link", here, LinkedObject=(other, "Face1"), ElementCount=0)
        here.Objects = [view, link]
        found = docs.references(here)
        self.assertEqual(sorted((r.path, r.kind) for r in found), sorted([("/w/b.FCStd", "view"), ("/w/b.FCStd", "link")]))

    def docs_ab(self):
        return types.SimpleNamespace(Name="A", FileName="/w/a.FCStd"), types.SimpleNamespace(Name="B", FileName="/w/b.FCStd")

    def test_link_array_made_in_an_assembly_counts_its_copies(self):
        # As Part_LinkArray* builds it: the array points at the part's link in this file, which it hides.
        here, there = self.docs_ab()
        bolt = self.obj("PartDesign::Body", there)
        source = self.obj("App::Link", here, LinkedObject=bolt, ElementCount=0, Visibility=False)
        array = self.obj("Part::LinkArrayLinear", here, LinkedObject=source, ElementCount=6, Visibility=True)
        here.Objects = [source, array]
        self.assertEqual([(r.path, r.kind, r.qty) for r in docs.references(here)], [("/w/b.FCStd", "link", 6)])

    def test_suppressed_copies_and_shown_elements_are_not_counted(self):
        here, there = self.docs_ab()
        bolt = self.obj("PartDesign::Body", there)
        source = self.obj("App::Link", here, LinkedObject=bolt, ElementCount=0, Visibility=False)
        elements = [self.obj("App::LinkElement", here, LinkedObject=source, Suppressed=i in (1, 3)) for i in range(6)]
        array = self.obj("Part::LinkArrayPolar", here, LinkedObject=source, ElementCount=6, ElementList=elements)
        here.Objects = [source, array, *elements]
        self.assertEqual([(r.path, r.qty) for r in docs.references(here)], [("/w/b.FCStd", 4)])

    def test_a_visible_link_used_by_another_link_still_counts(self):
        here, there = self.docs_ab()
        bolt = self.obj("PartDesign::Body", there)
        source = self.obj("App::Link", here, LinkedObject=bolt, ElementCount=0, Visibility=True)
        array = self.obj("Part::LinkArrayLinear", here, LinkedObject=source, ElementCount=3)
        here.Objects = [source, array]
        self.assertEqual(sorted(r.qty for r in docs.references(here)), [1, 3])

    def test_a_link_into_another_file_is_not_followed_further(self):
        here, there = self.docs_ab()
        third = types.SimpleNamespace(Name="C", FileName="/w/c.FCStd")
        far = self.obj("Part::Box", third)
        link_in_b = self.obj("App::Link", there, LinkedObject=far)
        here.Objects = [self.obj("App::Link", here, LinkedObject=link_in_b, ElementCount=0)]
        self.assertEqual([r.path for r in docs.references(here)], ["/w/b.FCStd"])

    def test_a_link_loop_ends(self):
        here, _ = self.docs_ab()
        a = self.obj("App::Link", here, ElementCount=0)
        b = self.obj("App::Link", here, LinkedObject=a, ElementCount=0)
        a.LinkedObject = b
        here.Objects = [a, b]
        self.assertEqual(docs.references(here), [])

    def test_is_link(self):
        self.assertTrue(docs.is_link(self.obj("App::Link", None)))
        self.assertTrue(docs.is_link(self.obj("Part::LinkArrayCircular", None)))
        self.assertFalse(docs.is_link(self.obj("Part::Feature", None)))
        derived = self.obj("Custom::MyLink", None, isDerivedFrom=lambda t: t == "App::Link")
        self.assertTrue(docs.is_link(derived))

    def test_group_with_tuples_and_junk_is_walked(self):
        here = types.SimpleNamespace(Name="A", FileName="/w/a.FCStd")
        child = self.obj("Part::Box", here, Label="Box", Name="Box")
        got = docs._as_objects([child, (child, ["Face1"]), "junk", None])
        self.assertEqual(got, [child, child])


class PdfPagesTest(unittest.TestCase):
    def obj(self, name, type_id="TechDraw::DrawPage", group=None):
        o = types.SimpleNamespace(Name=name, Label=name.lower(), TypeId=type_id)
        if group is not None:
            o.Group = group
        return o

    def test_pages_in_tree_order_with_groups_and_strays(self):
        p1, p2, p3, stray = self.obj("P1"), self.obj("P2"), self.obj("P3"), self.obj("Stray")
        folder = self.obj("Folder", "App::DocumentObjectGroup", [p2, self.obj("Box", "Part::Box")])
        doc = types.SimpleNamespace(RootObjects=[p1, folder, p3], Objects=[p3, p2, p1, stray])
        self.assertEqual([n for n, _l in docs.pdf_pages(doc)], ["P1", "P2", "P3", "Stray"])
        self.assertEqual(docs.pdf_pages(doc)[0], ("P1", "p1"))


class PreparePdfTest(unittest.TestCase):
    """PDF export with a fake TechDrawGui: each page is drawn to its own file, then joined in finish()."""

    def setUp(self):
        import os
        import tempfile
        from unittest import mock

        from tests.test_pdfmerge import make_pdf

        self.make_pdf = make_pdf
        self.out = tempfile.TemporaryDirectory()
        self.pages = [types.SimpleNamespace(Name=n, Label=n.lower(), TypeId="TechDraw::DrawPage") for n in ("P1", "P2", "P3")]
        self.doc = types.SimpleNamespace(RootObjects=list(self.pages), Objects=list(self.pages))
        self.drawn, self.temp_dirs, self.fail_on = [], [], None
        outer = self

        def export_page(page, path):
            if page.Name == outer.fail_on:
                raise RuntimeError("TechDraw failed")
            outer.drawn.append(page.Name)
            Path(path).write_bytes(outer.make_pdf([page.Label.upper()]))

        real_mkdtemp = __import__("tempfile").mkdtemp

        def mkdtemp(*a, **k):
            d = real_mkdtemp(*a, **k)
            outer.temp_dirs.append(d)
            return d

        self.os = os
        patches = [mock.patch.dict(sys.modules, {"TechDrawGui": types.SimpleNamespace(exportPageAsPdf=export_page)}),
                   mock.patch.object(docs, "loaded_document", lambda p: self.doc),
                   mock.patch("tempfile.mkdtemp", mkdtemp)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.out.cleanup)

    def export(self, pages=None):
        jobs = docs.prepare_export("/w/DRW-0001-x.FCStd", "pdf", self.out.name, None, pages)
        for _t, finish in jobs:
            finish()
        return jobs[0][0]

    def test_all_pages_in_tree_order_by_default(self):
        out = self.export()
        data = out.read_bytes()
        self.assertEqual(self.drawn, ["P1", "P2", "P3"])
        self.assertIn(b"/Count 3", data)
        self.assertLess(data.index(b"(P1 "), data.index(b"(P2 "))
        self.assertLess(data.index(b"(P2 "), data.index(b"(P3 "))

    def test_chosen_pages_in_the_chosen_order(self):
        data = self.export(["P3", "P1"]).read_bytes()
        self.assertEqual(self.drawn, ["P3", "P1"])
        self.assertIn(b"/Count 2", data)
        self.assertLess(data.index(b"(P3 "), data.index(b"(P1 "))
        self.assertNotIn(b"(P2 ", data)

    def test_one_page_is_written_directly(self):
        out = self.export(["P2"])
        self.assertEqual(self.drawn, ["P2"])
        self.assertEqual(out.read_bytes(), self.make_pdf(["P2"]))
        self.assertEqual(self.temp_dirs, [])

    def test_temporary_pages_are_removed_after_joining(self):
        self.export()
        self.assertEqual(len(self.temp_dirs), 1)
        self.assertFalse(self.os.path.exists(self.temp_dirs[0]))

    def test_unknown_names_are_dropped_and_nothing_left_is_an_error(self):
        from designtrace_fc.exports import ExportError

        self.export(["Gone", "P2", "Gone2"])
        self.assertEqual(self.drawn, ["P2"])
        with self.assertRaises(ExportError):
            self.export(["Gone"])
        with self.assertRaises(ExportError):
            self.export([])

    def test_a_page_that_fails_to_draw_cleans_up_and_raises(self):
        self.fail_on = "P2"
        with self.assertRaises(RuntimeError):
            self.export()
        self.assertFalse(any(self.os.path.exists(d) for d in self.temp_dirs))

    def test_a_joiner_failure_is_an_export_error_and_cleans_up(self):
        from unittest import mock

        from designtrace_fc import pdfmerge
        from designtrace_fc.exports import ExportError

        with mock.patch.object(pdfmerge, "merge", side_effect=pdfmerge.MergeError("cannot join")):
            with self.assertRaises(ExportError):
                self.export()
        self.assertFalse(any(self.os.path.exists(d) for d in self.temp_dirs))

    def test_no_techdraw_page_is_an_error(self):
        from designtrace_fc.exports import ExportError

        self.doc.Objects, self.doc.RootObjects = [], []
        with self.assertRaises(ExportError):
            self.export()


if __name__ == "__main__":
    unittest.main()


class InsertLinkTest(unittest.TestCase):
    def test_pick_root_skips_the_origin_and_drawings(self):
        o = lambda t, n="x": types.SimpleNamespace(TypeId=t, Label=n)
        self.assertIsNone(docs.pick_root([]))
        self.assertIsNone(docs.pick_root([o("App::Origin"), o("TechDraw::DrawPage")]))
        body = o("PartDesign::Body", "Body")
        self.assertIs(docs.pick_root([o("App::Origin"), body, o("Part::Box")]), body)
