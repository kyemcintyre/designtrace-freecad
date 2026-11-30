# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import hashlib
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import model, sync


def sha(b):
    return hashlib.sha256(b).hexdigest()


class ChangedEntriesTest(unittest.TestCase):
    def test_lists_only_components_whose_file_differs_from_the_manifest(self):
        from designtrace_fc import pushset
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            m = sync.Manifest(work, "https://d")
            for cid, ref, data, pushed in ((1, "PRT-0001", b"new", b"old"), (2, "PRT-0002", b"same", b"same")):
                (work / f"{ref}.FCStd").write_bytes(data)
                m.entries[f"{ref}.FCStd"] = sync.ManifestEntry(f"{ref}.FCStd", "DSN-0001", cid, ref, 10 + cid, "A", cid, sha(pushed), len(data))
            tree = [{"id": c, "ref": r, "type": "part", "label": r, "revisions": [], "flag": "", "roots": []} for c, r in ((1, "PRT-0001"), (2, "PRT-0002"), (3, "PRT-0003"))]
            ov = model.DesignOverview.parse({"id": 1, "ref": "DSN-0001", "label": "x", "roots": [1, 2, 3], "tree": tree})
            self.assertEqual([c.ref for _p, c in pushset.changed_entries(ov, m)], ["PRT-0001"])


if __name__ == "__main__":
    unittest.main()
