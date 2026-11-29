# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Every command has its own valid icon file, and the package icon exists."""

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "Resources"


class IconTest(unittest.TestCase):
    def test_each_command_has_an_icon_file_and_no_two_share_one(self):
        source = (ROOT / "designtrace_fc" / "commands.py").read_text(encoding="utf-8")
        names = re.findall(r'"Pixmap": _icon\("(\w+)"\)', source)
        self.assertEqual(len(names), 7, names)
        self.assertEqual(len(set(names)), 7, "two commands share an icon")
        for name in names:
            self.assertTrue((RES / f"designtrace_{name}.svg").is_file(), name)

    def test_icons_are_valid_svg_with_their_own_colour(self):
        colours = {}
        for path in sorted(RES.glob("designtrace_*.svg")):
            root = ET.parse(path).getroot()  # raises on malformed XML (e.g. a repeated attribute)
            self.assertTrue(root.tag.endswith("svg"), path.name)
            tile = next(e for e in root if e.tag.endswith("rect"))
            colours[path.name] = tile.get("fill")
        self.assertEqual(len(colours), 7)
        self.assertEqual(len(set(colours.values())), 7, f"tile colours must differ: {colours}")

    def test_package_and_workbench_icon_exists(self):
        self.assertTrue((RES / "designtrace.svg").is_file())
        icon = re.search(r"<icon>([^<]+)</icon>", (ROOT / "package.xml").read_text(encoding="utf-8")).group(1)
        self.assertTrue((ROOT / icon).is_file(), icon)
