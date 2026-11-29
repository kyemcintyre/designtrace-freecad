# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""The release package: right folder, the version set only inside the zip, development files left out."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "package.py"


def in_git_checkout() -> bool:
    return subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=ROOT, capture_output=True).returncode == 0


@unittest.skipUnless(SCRIPT.is_file() and in_git_checkout(), "needs the repository checkout")
class PackageScriptTest(unittest.TestCase):
    def build(self, version="1.2.3", notes=None):
        out = tempfile.mkdtemp()
        args = [sys.executable, str(SCRIPT), version, out]
        if notes is not None:
            notes_file = Path(out) / "notes.md"
            notes_file.write_text(notes, encoding="utf-8")
            args.append(str(notes_file))
        run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
        return run, Path(out) / f"designtrace-freecad-{version}.zip"

    def test_zip_has_one_folder_and_the_version_inside_only(self):
        run, target = self.build("1.2.3", "## 1.2.3\n\n* something\n")
        self.assertEqual(run.returncode, 0, run.stderr)
        with zipfile.ZipFile(target) as zf:
            names = zf.namelist()
            self.assertTrue(all(n.startswith("DesignTrace/") for n in names))
            for needed in ("Init.py", "InitGui.py", "package.xml", "LICENSE", "designtrace_fc/api.py", "Resources/designtrace.svg", "CHANGELOG.md"):
                self.assertIn("DesignTrace/" + needed, names)
            for left_out in ("tests/", ".github/", "package.json", ".releaserc.json", ".gitignore"):
                self.assertFalse([n for n in names if n.startswith("DesignTrace/" + left_out)], left_out)
            self.assertIn("<version>1.2.3</version>", zf.read("DesignTrace/package.xml").decode())
            self.assertIn('__version__ = "1.2.3"', zf.read("DesignTrace/designtrace_fc/__init__.py").decode())
            self.assertIn("something", zf.read("DesignTrace/CHANGELOG.md").decode())
        # the repository itself keeps its own version
        self.assertNotIn("1.2.3", (ROOT / "package.xml").read_text())
        self.assertNotIn("1.2.3", (ROOT / "designtrace_fc" / "__init__.py").read_text())

    def test_bad_version_is_refused(self):
        run = subprocess.run([sys.executable, str(SCRIPT), "latest"], cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("Usage", run.stderr)

    def test_release_config_matches_the_script(self):
        cfg = json.loads((ROOT / ".releaserc.json").read_text())
        self.assertEqual(cfg["branches"], ["main"])
        self.assertEqual(cfg["tagFormat"], "v${version}")
        text = json.dumps(cfg)
        self.assertIn(".github/scripts/package.py", text)
        self.assertTrue(re.search(r"dist/designtrace-freecad-\*\.zip", text))
