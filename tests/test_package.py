# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""The things the Addon Manager and FreeCAD need to find, checked without FreeCAD."""

import ast
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NS = {"p": "https://wiki.freecad.org/Package_Metadata"}


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.tree = ET.parse(ROOT / "package.xml").getroot()

    def test_metadata_points_at_files_that_exist(self):
        self.assertEqual(self.tree.get("format"), "1")
        self.assertTrue((ROOT / self.tree.findtext("p:icon", namespaces=NS)).is_file())
        self.assertTrue((ROOT / self.tree.find("p:license", NS).get("file")).is_file())
        self.assertTrue((ROOT / "Init.py").is_file() and (ROOT / "InitGui.py").is_file())
        for tag in ("name", "description", "version", "date"):
            self.assertTrue(self.tree.findtext(f"p:{tag}", namespaces=NS), tag)

    def test_workbench_class_is_the_one_in_initgui(self):
        wb = self.tree.find("p:content/p:workbench", NS)
        self.assertIn(f"class {wb.findtext('p:classname', namespaces=NS)}", (ROOT / "InitGui.py").read_text())
        self.assertEqual(wb.findtext("p:freecadmin", namespaces=NS), "1.1.0")

    def test_every_listed_command_is_registered(self):
        mod = ast.parse((ROOT / "designtrace_fc" / "commands.py").read_text())
        listed = next(ast.literal_eval(n.value) for n in mod.body if isinstance(n, ast.Assign) and n.targets[0].id == "COMMAND_NAMES")
        register = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == "register")
        registered = next(ast.literal_eval(ast.Dict(keys=n.value.keys, values=[ast.Constant("x")] * len(n.value.keys)))
                          for n in ast.walk(register) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict))
        self.assertEqual(sorted(listed), sorted(registered))
        classes = {n.name for n in mod.body if isinstance(n, ast.ClassDef)}
        values = [v.id for n in ast.walk(register) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict) for v in n.value.values]
        self.assertTrue(set(values) <= classes)

    def test_no_secret_or_cad_files_are_tracked(self):
        ignore = (ROOT / ".gitignore").read_text()
        for pattern in ("*.FCStd", "__pycache__"):
            self.assertIn(pattern, ignore)


if __name__ == "__main__":
    unittest.main()
