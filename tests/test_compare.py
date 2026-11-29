# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import unittest

from designtrace_fc import compare as c


class CompareRowsTest(unittest.TestCase):
    RAW = {"component_id": 1, "from": {"id": 1, "rev": "A"}, "to": {"id": 2, "rev": "B"}, "files": [
        {"name": "z-unchanged.FCStd", "change": "unchanged", "from": {"sha256": "a", "size": 10}, "to": {"sha256": "a", "size": 10}},
        {"name": "b.step", "change": "added", "from": None, "to": {"sha256": "b", "size": 2048}},
        {"name": "a.FCStd", "change": "changed", "from": {"sha256": "a", "size": 1024}, "to": {"sha256": "c", "size": 2048}},
        {"name": "old.pdf", "change": "removed", "from": {"sha256": "d", "size": 5}, "to": None}]}

    def test_changed_files_first_and_sizes(self):
        self.assertEqual(c.rows(self.RAW), [("a.FCStd", "changed", "1.0 KB", "2.0 KB"), ("b.step", "added", "", "2.0 KB"),
                                           ("old.pdf", "removed", "5 B", ""), ("z-unchanged.FCStd", "unchanged", "10 B", "10 B")])

    def test_revision_letter(self):
        self.assertEqual((c.revision_letter(self.RAW["from"]), c.revision_letter(None)), ("A", ""))


if __name__ == "__main__":
    unittest.main()
