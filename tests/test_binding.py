# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import unittest

from designtrace_fc import binding

B = binding.Binding("https://d.example.com", 3, "DSN-0003", 11, "PRT-0001", "part")


class BindingTest(unittest.TestCase):
    def test_roundtrip_keeps_other_meta(self):
        meta = binding.write({"Author": "Kye", "Comment": "x"}, B)
        self.assertEqual(meta["Author"], "Kye")
        self.assertTrue(all(isinstance(v, str) for v in meta.values()), "FreeCAD's Meta holds strings")
        self.assertEqual(binding.read(meta), B)

    def test_unbound_or_damaged_meta_reads_as_none(self):
        self.assertIsNone(binding.read({}))
        meta = binding.write({}, B)
        meta["DesignTrace.ComponentId"] = "abc"
        self.assertIsNone(binding.read(meta))
        del meta["DesignTrace.DesignId"]
        self.assertIsNone(binding.read(meta))

    def test_clear_removes_only_ours(self):
        meta = binding.clear(binding.write({"Author": "Kye"}, B))
        self.assertEqual(meta, {"Author": "Kye"})

    def test_guess_type(self):
        self.assertEqual(binding.guess_component_type(["Part::Feature", "PartDesign::Body"]), "part")
        self.assertEqual(binding.guess_component_type(["App::Part", "Assembly::AssemblyObject"]), "assembly")
        self.assertEqual(binding.guess_component_type(["App::Link", "TechDraw::DrawPage", "TechDraw::DrawViewPart"]), "drawing")
        self.assertEqual(binding.guess_component_type(["Assembly::AssemblyObject", "TechDraw::DrawPage"]), "drawing")
        self.assertEqual(binding.guess_component_type([]), "part")

    def test_file_name(self):
        self.assertEqual(binding.file_name_for("PRT-0001", "Bracket, left (v2)"), "PRT-0001-Bracket-left-v2.FCStd")
        self.assertEqual(binding.file_name_for("ASM-0002", "  "), "ASM-0002.FCStd")
        self.assertEqual(binding.file_name_for("PRT-0003", "../../etc/passwd"), "PRT-0003-etc-passwd.FCStd")
        self.assertLessEqual(len(binding.file_name_for("PRT-0001", "x" * 200)), len("PRT-0001-.FCStd") + 40)


if __name__ == "__main__":
    unittest.main()
