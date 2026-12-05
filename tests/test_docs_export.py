# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""docs.gather_shapes / is_foreign_link / export with stand-in FreeCAD objects (the real shapes are tested in FreeCAD)."""

import tempfile
import types
import unittest
from unittest import mock

from designtrace_fc import config, docs, exports


class Obj:
    def __init__(self, label, type_id="Part::Feature", name=None, children=(), visible=True, solid=True, linked=None, filename="/p/a.FCStd"):
        self.Label, self.TypeId, self.Name = label, type_id, name or label
        self.Group, self.Visibility, self.solid = list(children), visible, solid
        self.Document = types.SimpleNamespace(FileName=filename)
        self.LinkedObject = linked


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

    def test_link_array_of_library_hardware_is_hardware(self):
        # The array points at the bolt's link in this file (hidden), which points into the library folder.
        lib = Obj("Bolt", filename="/lib/bolt.FCStd")
        source = Obj("Bolt_Link", "App::Link", name="L1", linked=lib, visible=False)
        array = Obj("Bolt_Link001", "Part::LinkArrayPolar", name="A1", linked=source)
        asm = Obj("Assembly", "Assembly::AssemblyObject", children=[source, array, Obj("Base", name="B1")])
        shapes, hardware, _ = self.gather([asm], visible_only=True)
        self.assertEqual(([n for n, _ in shapes], hardware), (["Base"], ["Bolt_Link001"]))
        shapes, hardware, _ = self.gather([asm], include_hardware=True, visible_only=True)
        self.assertEqual(([n for n, _ in shapes], hardware), (["Bolt", "Base"], []))

    def test_link_array_with_its_default_label_is_named_after_its_part(self):
        # FreeCAD labels a new array after its type ('PolarLinkArray'); the array of the bolt's link should export as 'Bolt'.
        bolt = Obj("Bolt", filename="/p/bolt.FCStd")
        source = Obj("Bolt_Link", "App::Link", name="Bolt_Link", linked=bolt, visible=False)
        polar = Obj("PolarLinkArray", "Part::LinkArrayPolar", name="PolarLinkArray", linked=source)
        linear = Obj("LinearLinkArray001", "Part::LinkArrayLinear", name="LinearLinkArray001", linked=source)
        renamed = Obj("Bolt circle", "Part::LinkArrayPolar", name="PolarLinkArray001", linked=source)
        body = Obj("Rib", name="Body")
        of_body = Obj("LinearLinkArray", "Part::LinkArrayLinear", name="LinearLinkArray", linked=body)
        asm = Obj("Assembly", "Assembly::AssemblyObject", children=[source, polar, linear, renamed, body, of_body])
        names = [n for n, _ in self.gather([asm], visible_only=True)[0]]
        self.assertEqual(names, ["Bolt", "Bolt_2", "Bolt circle", "Rib", "Rib_2"])

    def test_a_plain_link_with_its_default_label_is_named_after_its_part(self):
        pin = Obj("Pin", filename="/p/pin.FCStd")
        self.assertEqual(docs.export_label(Obj("Link001", "App::Link", name="Link001", linked=pin)), "Pin")
        self.assertEqual(docs.export_label(Obj("Pin_Link002", "App::Link", name="Link002", linked=pin)), "Pin")
        self.assertEqual(docs.export_label(Obj("Link", "App::Link", name="Link")), "Link")   # links to nothing
        self.assertEqual(docs.export_label(Obj("Base", name="Base")), "Base")

    def test_link_array_of_a_project_part_is_not_hardware(self):
        part = Obj("Pin", filename="/p/pin.FCStd")
        source = Obj("Pin_Link", "App::Link", name="L1", linked=part, visible=False)
        array = Obj("Pin_Link001", "Part::LinkArrayLinear", name="A1", linked=source)
        self.assertFalse(docs.is_foreign_link(array))

    def test_assembly_bookkeeping_groups_are_skipped(self):
        groups = [Obj(t.split("::")[1], t, solid=True) for t in
                  ("Assembly::JointGroup", "Assembly::ViewGroup", "Assembly::BomGroup", "Assembly::SimulationGroup", "Assembly::SnapshotGroup")]
        asm = Obj("Assembly", "Assembly::AssemblyObject", children=groups + [Obj("Base", name="B1")])
        self.assertEqual([n for n, _ in self.gather([asm])[0]], ["Base"])

    def test_link_to_the_same_document_or_nothing_is_not_hardware(self):
        link = Obj("L", "App::Link")
        self.assertFalse(docs.is_foreign_link(link))
        link.LinkedObject = types.SimpleNamespace(Document=link.Document)
        self.assertFalse(docs.is_foreign_link(link))
        self.assertFalse(docs.is_foreign_link(Obj("Plain")))


class TopLevelTest(unittest.TestCase):
    def test_bodies_that_something_refers_to_are_still_top_level(self):
        # the real case: a part whose two bodies are used by a binder / an assembly link has no RootObjects at all
        front, back = Obj("Front", "PartDesign::Body", name="Body"), Obj("Back", "PartDesign::Body", name="Body001")
        pad = Obj("Pad", "PartDesign::Pad", name="Pad")
        front.Group = [pad]
        plane = Obj("XY-plane", "App::Plane")   # origin planes are visible in the tree but belong to the Origin
        origin = Obj("Origin", "App::Origin")
        origin.OriginFeatures = [plane]
        doc = types.SimpleNamespace(RootObjects=[], Objects=[front, pad, origin, plane, back, Obj("Page", "TechDraw::DrawPage"),
                                                              Obj("Hidden", "Part::Feature", visible=False)])
        self.assertEqual([o.Label for o in docs.top_level_objects(doc)], ["Front", "Back"])
        self.assertEqual([o.Label for o in docs.top_level_objects(doc, visible_only=False)], ["Front", "Back", "Hidden"])

    def test_the_export_uses_them(self):
        front, back = Obj("Front", "PartDesign::Body", name="Body"), Obj("Back", "PartDesign::Body", name="Body001")
        doc = types.SimpleNamespace(RootObjects=[], Objects=[front, back])
        with mock.patch.object(docs, "loaded_document", lambda p: doc), \
                mock.patch.object(docs, "gather_shapes", lambda objs, inc=False, visible_only=False: ([(o.Label, "s") for o in objs], [], [])), \
                mock.patch.object(docs, "_make_file", lambda sh, f, t: (lambda: None)), \
                mock.patch.object(config, "Settings", lambda: types.SimpleNamespace(include_hardware=False, split_exports=False)), \
                tempfile.TemporaryDirectory() as d:
            docs.prepare_export("/w/PRT-0007-x.FCStd", "3mf", d)
            self.assertEqual(docs.solid_parts(doc), ["Front", "Back"])


class ExportTest(unittest.TestCase):
    def run_export(self, fmt, objs, hardware=(), include=False, shapes=(("A", "sa"), ("B", "sb")), split=None, setting=False, bodies=None):
        doc = types.SimpleNamespace(RootObjects=objs, Objects=objs)
        written = []

        def make_file(sh, f, target):
            written.append((f, [n for n, _ in sh], target.name))
            return lambda: written.append("finished")

        with mock.patch.object(docs, "loaded_document", lambda p: doc), \
                mock.patch.object(docs, "gather_shapes", lambda o, inc=False, visible_only=False: (list(shapes), list(hardware), [])), \
                mock.patch.object(docs, "_make_file", make_file), \
                mock.patch.object(config, "Settings", lambda: types.SimpleNamespace(include_hardware=include, split_exports=setting)), \
                tempfile.TemporaryDirectory() as d:
            out = docs.export("/w/PRT-0001-x.FCStd", fmt, d, split, bodies=bodies)
        return ([p.name for p in out] if isinstance(out, list) else out.name), written

    def test_every_solid_format_is_written_from_the_named_parts(self):
        for fmt in ("3mf", "step", "stl"):
            name, written = self.run_export(fmt, [Obj("A")])
            self.assertEqual((name, written), (f"PRT-0001-x.{fmt}", [(fmt, ["A", "B"], f"PRT-0001-x.{fmt}"), "finished"]))

    def test_split_writes_one_file_per_part(self):
        for fmt in ("3mf", "step", "stl"):
            names, written = self.run_export(fmt, [Obj("A")], split=True)
            self.assertEqual(names, [f"PRT-0001-x-A.{fmt}", f"PRT-0001-x-B.{fmt}"])
            self.assertEqual([w for w in written if w != "finished"], [(fmt, ["A"], names[0]), (fmt, ["B"], names[1])])

    def test_split_follows_the_remembered_setting_when_not_given(self):
        names, _ = self.run_export("stl", [Obj("A")], setting=True)
        self.assertEqual(len(names), 2)
        name, _ = self.run_export("stl", [Obj("A")], setting=False)
        self.assertEqual(name, "PRT-0001-x.stl")

    def test_a_3mf_holds_only_the_chosen_bodies(self):
        _, written = self.run_export("3mf", [Obj("A")], shapes=(("A", "sa"), ("B", "sb"), ("C", "sc")), bodies=["C", "A"])
        self.assertEqual(written[0], ("3mf", ["C", "A"], "PRT-0001-x.3mf"))   # in the order chosen in the dialog

    def test_step_and_stl_hold_only_the_chosen_bodies_too(self):
        for fmt in ("step", "stl"):
            _, written = self.run_export(fmt, [Obj("A")], bodies=["B"])
            self.assertEqual(written[0], (fmt, ["B"], f"PRT-0001-x.{fmt}"))

    def test_split_3mf_makes_a_file_per_chosen_body(self):
        names, _ = self.run_export("3mf", [Obj("A")], shapes=(("A", "sa"), ("B", "sb"), ("C", "sc")), split=True, bodies=["B", "C"])
        self.assertEqual(names, ["PRT-0001-x-B.3mf", "PRT-0001-x-C.3mf"])

    def test_a_3mf_with_no_body_chosen_says_so(self):
        with self.assertRaises(exports.ExportError) as cm:
            self.run_export("3mf", [Obj("A")], bodies=[])
        self.assertIn("no body is selected for the 3MF", str(cm.exception))

    def test_solid_parts_lists_the_names_an_export_would_use(self):
        objs = [Obj("A"), Obj("Hidden", visible=False), Obj("Page", "TechDraw::DrawPage")]
        doc = types.SimpleNamespace(RootObjects=objs, Objects=objs)
        seen = []

        def fake_gather(objs, inc=False, visible_only=False):
            seen.append(([o.Label for o in objs], visible_only))
            return [("A", "sa"), ("B", "sb")], [], []

        with mock.patch.object(docs, "gather_shapes", fake_gather), \
                mock.patch.object(config, "Settings", lambda: types.SimpleNamespace(include_hardware=False)):
            self.assertEqual(docs.solid_parts(doc), ["A", "B"])
        self.assertEqual(seen, [(["A"], True)])   # hidden objects and drawings are not offered

    def test_a_single_part_is_never_split(self):
        name, _ = self.run_export("stl", [Obj("A")], shapes=(("A", "sa"),), split=True)
        self.assertEqual(name, "PRT-0001-x.stl")

    def test_prepare_leaves_the_finishing_for_later(self):
        doc = types.SimpleNamespace(RootObjects=[Obj("A")], Objects=[Obj("A")])
        calls = []
        with mock.patch.object(docs, "loaded_document", lambda p: doc), \
                mock.patch.object(docs, "gather_shapes", lambda *a, **k: ([("A", "sa")], [], [])), \
                mock.patch.object(docs, "_make_file", lambda sh, f, t: (lambda: calls.append("finish"))), \
                mock.patch.object(config, "Settings", lambda: types.SimpleNamespace(include_hardware=False, split_exports=False)), \
                tempfile.TemporaryDirectory() as d:
            jobs = docs.prepare_export("/w/PRT-0001-x.FCStd", "3mf", d)
            self.assertEqual((len(jobs), calls), (1, []))
            jobs[0][1]()
        self.assertEqual(calls, ["finish"])

    def error_for(self, fmt, objs, hardware=()):
        with self.assertRaises(exports.ExportError) as cm:
            self.run_export(fmt, objs, hardware=hardware, shapes=())
        return str(cm.exception)

    def test_nothing_to_export_says_why(self):
        self.assertIn("no solid shapes", self.error_for("step", [Obj("A")]))
        self.assertIn("Include hardware", self.error_for("step", [Obj("A")], hardware=["Magnet"]))
        mesh = Obj("Scan", "Mesh::Feature")
        mesh.Mesh = object()
        self.assertIn("only has mesh objects", self.error_for("3mf", [mesh]))

    def test_mesh_only_document_still_exports_as_stl(self):
        mesh = Obj("Scan", "Mesh::Feature")
        mesh.Mesh = object()
        fake = types.ModuleType("Mesh")
        fake.export = mock.Mock()
        with mock.patch.dict("sys.modules", {"Mesh": fake}):
            name, _ = self.run_export("stl", [mesh], shapes=())
        self.assertEqual(name, "PRT-0001-x.stl")
        self.assertEqual(fake.export.call_args[0][0], [mesh])


if __name__ == "__main__":
    unittest.main()
