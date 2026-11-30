# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from designtrace_fc import config, threemf

NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}


class NamingTest(unittest.TestCase):
    def test_link_suffix_dropped_only_for_links(self):
        self.assertEqual(threemf.clean_label("Bracket_Link", True), "Bracket")
        self.assertEqual(threemf.clean_label("Bracket_Link", False), "Bracket_Link")
        self.assertEqual(threemf.clean_label("_Link", True), "_Link")
        self.assertEqual(threemf.clean_label("Bracket_Link001", True), "Bracket")
        self.assertEqual(threemf.clean_label("Pin_Link12", True), "Pin")
        self.assertEqual(threemf.part_names([threemf.clean_label(n, True) for n in ("Bracket_Link", "Bracket_Link001")]), ["Bracket", "Bracket_2"])

    def test_names_are_safe_and_unique(self):
        self.assertEqual(threemf.part_names(["A/B", "Leg", "Leg", "Leg", ""]), ["A_B", "Leg", "Leg_2", "Leg_3", "Part"])

    def test_case_and_trailing_dots(self):
        self.assertEqual(threemf.part_names(["Lid", "lid", "Lid"]), ["Lid", "lid_2", "Lid_3"])
        self.assertEqual(threemf.part_names(["a. ", "A"]), ["a", "A_2"])


class MeshTest(unittest.TestCase):
    def test_merges_vertices_and_drops_degenerates(self):
        pts = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 0.00001), (1, 1, 0)]
        tris = [(0, 1, 2), (3, 1, 4), (0, 3, 1)]
        verts, out = threemf.merge_mesh(pts, tris)
        self.assertEqual(len(verts), 4)
        self.assertEqual(out, [(0, 1, 2), (0, 1, 3)])


class WriteTest(unittest.TestCase):
    def test_file_has_named_objects(self):
        part = lambda n: (n, [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
        with tempfile.TemporaryDirectory() as d:
            path = threemf.write_3mf(Path(d) / "x.3mf", [part("Base"), part('Lid "A"')])
            with zipfile.ZipFile(path) as z:
                self.assertEqual(sorted(z.namelist()), ["3D/3dmodel.model", "[Content_Types].xml", "_rels/.rels"])
                root = ET.fromstring(z.read("3D/3dmodel.model"))
        objs = root.findall("m:resources/m:object", NS)
        self.assertEqual([o.get("name") for o in objs], ["Base", 'Lid "A"'])
        self.assertEqual(len(root.findall("m:build/m:item", NS)), 2)
        self.assertEqual(root.get("unit"), "millimeter")


class SettingTest(unittest.TestCase):
    def test_hardware_off_by_default(self):
        s = config.Settings(config.MemoryStore(), environ={})
        self.assertFalse(s.include_hardware)
        s.include_hardware = True
        self.assertTrue(s.include_hardware)

    def test_split_exports_off_by_default(self):
        s = config.Settings(config.MemoryStore(), environ={})
        self.assertFalse(s.split_exports)
        s.split_exports = True
        self.assertTrue(s.split_exports)


if __name__ == "__main__":
    unittest.main()
