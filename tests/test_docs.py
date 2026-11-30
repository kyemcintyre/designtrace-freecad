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


if __name__ == "__main__":
    unittest.main()
