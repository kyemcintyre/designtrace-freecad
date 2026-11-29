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


if __name__ == "__main__":
    unittest.main()
