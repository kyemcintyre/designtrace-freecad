# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""docs.gather_shapes / is_foreign_link / export with stand-in FreeCAD objects (the real shapes are tested in FreeCAD)."""

import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from designtrace_fc import config, docs, exports


class Obj:
    def __init__(self, label, type_id="Part::Feature", name=None, children=(), visible=True, solid=True, linked=None, filename="/p/a.FCStd"):
        self.Label, self.TypeId, self.Name = label, type_id, name or label
        self.Group, self.Visibility, self.solid = list(children), visible, solid
        self.Document = types.SimpleNamespace(FileName=filename)
        self.LinkedObject = linked


def fake_shape_of(root, sub=""):
    return None


class GatherTest(unittest.TestCase):
    def gather(self, objs, **kw):
        # the shape is simply the object's label, or None for one without a solid
        def shape_of(root, sub=""):
            target = root
            for part in [p for p in sub.split(".") if p]:
                target = next(c for c in target.Group if c.Name == part)
            return target.Label if target.solid else None

        with mock.patch.object(docs, "_shape_of", shape_of):
            return docs.gather_shapes(objs, **kw)

    def test_assembly_is_opened_and_names_are_cleaned_and_unique(self):
        asm = Obj("Assembly", "App::Part", children=[
            Obj("Base", name="B1"), Obj("Pin_Link", "App::Link", name="L1"), Obj("Pin_Link", "App::Link", name="L2"),
            Obj("Origin", "App::Origin"), Obj("Joints", "Assembly::JointGroup")])
        shapes, hardware, noshape = self.gather([asm])
        self.assertEqual([n for n, _ in shapes], ["Base", "Pin", "Pin_2"])
        self.assertEqual((hardware, noshape), ([], []))

    def test_hidden_children_only_skipped_when_asked(self):
        asm = Obj("Assembly", "App::Part", children=[Obj("Base"), Obj("Construction", visible=False)])
        self.assertEqual([n for n, _ in self.gather([asm])[0]], ["Base", "Construction"])
        self.assertEqual([n for n, _ in self.gather([asm], visible_only=True)[0]], ["Base"])

    def test_top_level_object_without_a_solid_is_reported(self):
        shapes, _, noshape = self.gather([Obj("Sketch", solid=False)])
        self.assertEqual((shapes, noshape), ([], ["Sketch"]))

    def test_names_differing_by_case_do_not_collide(self):
        asm = Obj("A", "App::Part", children=[Obj("Lid", name="x1"), Obj("lid", name="x2")])
        names = [n for n, _ in self.gather([asm])[0]]
        self.assertEqual(len({n.casefold() for n in names}), 2)

    def test_hardware_is_a_link_to_another_folder(self):
        lib = Obj("Magnet", filename="/lib/m.FCStd")
        same = Obj("Bracket", filename="/p/b.FCStd")
        asm = Obj("Assembly", "App::Part", children=[
            Obj("Mag_Link", "App::Link", name="L1", linked=lib), Obj("Brk_Link", "App::Link", name="L2", linked=same)])
        shapes, hardware, _ = self.gather([asm])
        self.assertEqual(([n for n, _ in shapes], hardware), (["Brk"], ["Mag_Link"]))
        shapes, hardware, _ = self.gather([asm], include_hardware=True)
        self.assertEqual(([n for n, _ in shapes], hardware), (["Mag", "Brk"], []))

    def test_link_to_the_same_document_or_nothing_is_not_hardware(self):
        link = Obj("L", "App::Link")
        self.assertFalse(docs.is_foreign_link(link))
        link.LinkedObject = types.SimpleNamespace(Document=link.Document)
        self.assertFalse(docs.is_foreign_link(link))
        self.assertFalse(docs.is_foreign_link(Obj("Plain")))


class ExportTest(unittest.TestCase):
    def run_export(self, fmt, objs, hardware=(), include=False, split=None, setting=False):
        doc = types.SimpleNamespace(RootObjects=objs, Objects=objs)
        written = []
        with mock.patch.object(docs, "loaded_document", lambda p: doc), \
                mock.patch.object(docs, "gather_shapes", lambda o, inc=False, visible_only=False: ([("A", "sa"), ("B", "sb")], list(hardware), [])), \
                mock.patch.object(docs, "_write_shapes", lambda shapes, f, target: written.append((f, [n for n, _ in shapes], target.name))), \
                mock.patch.object(config, "Settings", lambda: types.SimpleNamespace(include_hardware=include, split_exports=setting)), \
                tempfile.TemporaryDirectory() as d:
            out = docs.export("/w/PRT-0001-x.FCStd", fmt, d, split)
        return ([p.name for p in out] if isinstance(out, list) else out.name), written

    def test_every_solid_format_is_written_from_the_named_parts(self):
        for fmt in ("3mf", "step", "stl"):
            name, written = self.run_export(fmt, [Obj("A")])
            self.assertEqual((name, written), (f"PRT-0001-x.{fmt}", [(fmt, ["A", "B"], f"PRT-0001-x.{fmt}")]))

    def test_split_writes_one_file_per_part(self):
        for fmt in ("3mf", "step", "stl"):
            names, written = self.run_export(fmt, [Obj("A")], split=True)
            self.assertEqual(names, [f"PRT-0001-x-A.{fmt}", f"PRT-0001-x-B.{fmt}"])
            self.assertEqual(written, [(fmt, ["A"], names[0]), (fmt, ["B"], names[1])])

    def test_split_follows_the_remembered_setting_when_not_given(self):
        names, _ = self.run_export("stl", [Obj("A")], setting=True)
        self.assertEqual(len(names), 2)
        name, _ = self.run_export("stl", [Obj("A")], setting=False)
        self.assertEqual(name, "PRT-0001-x.stl")

    def test_no_solid_shapes_is_an_error(self):
        doc = types.SimpleNamespace(RootObjects=[Obj("A")], Objects=[])
        with mock.patch.object(docs, "loaded_document", lambda p: doc), \
                mock.patch.object(docs, "gather_shapes", lambda *a, **k: ([], [], ["A"])), \
                mock.patch.object(config, "Settings", lambda: types.SimpleNamespace(include_hardware=False)), \
                tempfile.TemporaryDirectory() as d, self.assertRaises(exports.ExportError):
            docs.export("/w/PRT-0001-x.FCStd", "stl", d)

    def test_nothing_visible_is_an_error(self):
        with self.assertRaises(exports.ExportError):
            self.run_export("step", [])


if __name__ == "__main__":
    unittest.main()
