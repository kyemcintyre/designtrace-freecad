# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""InitGui.py run the way FreeCAD runs it (exec in a namespace, maybe without __file__) with a fake FreeCAD."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class InitGuiTest(unittest.TestCase):
    def setUp(self):
        self.added = []
        self.saved = {k: sys.modules.get(k) for k in ("FreeCAD", "FreeCADGui")}
        gui = types.ModuleType("FreeCADGui")
        gui.Workbench = type("Workbench", (), {})
        gui.addWorkbench = self.added.append
        app = types.ModuleType("FreeCAD")
        app.Console = types.SimpleNamespace(PrintLog=lambda *_: None)
        app.getUserAppDataDir = lambda: "/nowhere/"
        sys.modules["FreeCAD"], sys.modules["FreeCADGui"] = app, gui
        sys.path.insert(0, str(ROOT))

    def tearDown(self):
        sys.path.remove(str(ROOT))
        for k, v in self.saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def run_init_gui(self, with_file: bool, file_value=None):
        """Like FreeCAD (FreeCADGuiInit.RunInitGuiPy): exec() inside a function, so globals and locals are different dicts and
        top-level names of the file are not visible from inside its methods."""
        code = compile((ROOT / "InitGui.py").read_text(encoding="utf-8"), str(ROOT / "InitGui.py"), "exec")
        env_globals = {"__name__": "FreeCADGuiInit"}
        if with_file:
            env_globals["__file__"] = file_value or str(ROOT / "InitGui.py")
        exec(code, env_globals, {})

    def test_registers_the_workbench_without___file__(self):
        self.run_init_gui(with_file=False)
        self.assertEqual(len(self.added), 1)
        self.assertTrue(self.added[0].Icon.endswith("designtrace.svg"))
        self.assertTrue(Path(self.added[0].Icon).is_file())

    def test_a___file__that_points_elsewhere_is_ignored(self):
        self.run_init_gui(with_file=True, file_value="/usr/lib/freecad/Ext/FreeCADGuiInit.py")
        self.assertTrue(Path(self.added[0].Icon).is_file())

    def test_registers_with___file__(self):
        self.run_init_gui(with_file=True)
        self.assertTrue(Path(self.added[0].Icon).is_file())


class ManifestTest(unittest.TestCase):
    def test_workbench_is_at_the_repository_root(self):
        """Without <subdirectory>./</subdirectory> FreeCAD looks for Mod/<repo>/DesignTrace/ (a folder named after the item) and never loads the workbench."""
        import xml.etree.ElementTree as ET

        ns = {"p": "https://wiki.freecad.org/Package_Metadata"}
        wb = ET.parse(ROOT / "package.xml").getroot().find("p:content/p:workbench", ns)
        self.assertEqual(wb.findtext("p:subdirectory", namespaces=ns), "./")
        self.assertTrue((ROOT / "InitGui.py").is_file())


if __name__ == "__main__":
    unittest.main()
