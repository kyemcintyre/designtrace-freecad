# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import hashlib
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import model, status, sync
from tests.test_sync import comp, f, link, rev

sha = lambda b: hashlib.sha256(b).hexdigest()


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        (self.work / "DSN-0001").mkdir()
        self.m = sync.Manifest(self.work, "https://d")

    def tearDown(self):
        self.tmp.cleanup()

    def setup_file(self, local=b"v1", pulled=b"v1"):
        p = self.work / "DSN-0001" / "PRT-0001-a.FCStd"
        p.write_bytes(local)
        self.m.entries["DSN-0001/PRT-0001-a.FCStd"] = sync.ManifestEntry("DSN-0001/PRT-0001-a.FCStd", "DSN-0001", 11, "PRT-0001", 110, "A", 1, sha(pulled), 2)
        return p

    def component(self, server=b"v1", status_=2):
        return model.ComponentInfo.parse(comp(11, "PRT-0001", "part", [rev(110, "A", [f(1, "PRT-0001-a.FCStd", server)], status=status_, current=status_ == 2)]))

    def test_states(self):
        c = self.component()
        self.assertEqual(status.local_status(c, self.m).state, status.NOT_PULLED)
        self.setup_file()
        self.assertEqual(status.local_status(c, self.m).state, status.IN_SYNC)
        self.setup_file(local=b"v1 edited")
        self.assertEqual(status.local_status(c, self.m).state, status.LOCAL)
        self.setup_file()
        self.assertEqual(status.local_status(self.component(b"v2"), self.m).state, status.SERVER)
        self.setup_file(local=b"mine")
        s = status.local_status(self.component(b"v2"), self.m)
        self.assertEqual(s.state, status.BOTH)
        self.assertTrue(s.needs_attention)

    def test_missing_file(self):
        p = self.setup_file()
        p.unlink()
        self.assertEqual(status.local_status(self.component(), self.m).state, status.MISSING)

    def test_component_without_a_source_is_in_sync(self):
        self.setup_file()
        c = model.ComponentInfo.parse(comp(11, "PRT-0001", "part", [rev(110, "A", [])]))
        self.assertEqual(status.local_status(c, self.m).state, status.IN_SYNC)

    def test_stale_links(self):
        data = {"id": 1, "ref": "DSN-0001", "label": "x", "roots": [10], "tree": [
            comp(10, "ASM-0001", "assembly", [rev(100, "A", [], [link(1, 110, 11), link(2, 120, 12), link(3, 131, 13)])]),
            comp(11, "PRT-0001", "part", [rev(110, "A", [], current=False), rev(111, "B", [])]),   # newer released: stale
            comp(12, "PRT-0002", "part", [rev(120, "A", [])]),                                    # up to date
            comp(13, "PRT-0003", "part", [rev(130, "A", [], current=True), rev(131, "B", [], status=0, current=False)])]}  # pinned to a draft
        data["tree"][1]["current_revision"] = 111
        data["tree"][2]["current_revision"] = 120
        data["tree"][3]["current_revision"] = 130
        data["tree"][0]["current_revision"] = 100
        ov = model.DesignOverview.parse(data)
        stale = status.stale_links(ov, ov.components[10])
        self.assertEqual([(s.link_id, s.child.ref, s.pinned.rev, s.newest.rev) for s in stale], [(1, "PRT-0001", "A", "B")])
        self.assertEqual(status.stale_links(ov, ov.components[11]), [])


if __name__ == "__main__":
    unittest.main()
