# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import exports


class ExportsTest(unittest.TestCase):
    def test_parse_and_filter(self):
        self.assertEqual(exports.parse_formats("STEP, .pdf; step, nope, 3mf"), ["step", "pdf", "3mf"])
        self.assertEqual(exports.parse_formats(""), [])
        sel = ["step", "stl", "pdf"]
        self.assertEqual(exports.formats_for("part", sel), ["step", "stl"])
        self.assertEqual(exports.formats_for("assembly", sel), ["step", "stl"])
        self.assertEqual(exports.formats_for("drawing", sel), ["pdf"])

    def test_export_path_keeps_the_component_number(self):
        self.assertEqual(exports.export_path("/w/DSN-0001/PRT-0001-bracket.FCStd", "step", "/tmp/o"), Path("/tmp/o/PRT-0001-bracket.step"))

    def test_upload_checks_the_file_and_the_hash(self):
        class C:
            def __init__(self, sha=None): self.sha, self.sent = sha, []
            def upload_revision_file(self, rid, path, role):
                import hashlib
                self.sent.append((rid, Path(path).name, role))
                return {"file_id": 7, "filename": Path(path).name, "sha256": self.sha or hashlib.sha256(Path(path).read_bytes()).hexdigest()}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "PRT-0001-a.step"); p.write_bytes(b"step data")
            c = C()
            self.assertEqual(exports.upload(c, 5, p), "PRT-0001-a.step")
            self.assertEqual(c.sent, [(5, "PRT-0001-a.step", "presentation")])
            seen = []
            c.set_file_visibility = lambda fid, vis: seen.append((fid, vis))
            exports.upload(c, 5, p, "now")
            self.assertEqual(seen, [(7, "now")])
            exports.upload(c, 5, p, "now", role="production")   # production files stay hidden: no visibility call
            self.assertEqual(seen, [(7, "now")])
            with self.assertRaises(exports.ExportError):
                exports.upload(C("0" * 64), 5, p)
            empty = Path(d, "x.step"); empty.write_bytes(b"")
            with self.assertRaises(exports.ExportError):
                exports.upload(c, 5, empty)
            with self.assertRaises(exports.ExportError):
                exports.upload(c, 5, Path(d, "missing.step"))


class PartNamesTest(unittest.TestCase):
    def test_export_path_with_and_without_a_part(self):
        self.assertEqual(exports.export_path("/w/PRT-0001-a.FCStd", "stl", "/o").name, "PRT-0001-a.stl")
        self.assertEqual(exports.export_path("/w/PRT-0001-a.FCStd", "stl", "/o", "lid").name, "PRT-0001-a-lid.stl")

    def test_as_list(self):
        self.assertEqual([p.name for p in exports.as_list("/o/a.stl")], ["a.stl"])
        self.assertEqual([p.name for p in exports.as_list(["/o/a.stl", "/o/b.stl"])], ["a.stl", "b.stl"])



if __name__ == "__main__":
    unittest.main()
