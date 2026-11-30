# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from designtrace_fc import api, filemgmt, model


class Client:
    def __init__(self, fail=()):
        self.fail, self.sent, self.vis, self.next = set(fail), [], [], 0

    def upload_revision_file(self, rid, path, role=""):
        path = Path(path)
        if path.name in self.fail:
            raise api.ApiError(400, "refused")
        data = path.read_bytes()
        self.next += 1
        self.sent.append((rid, path.name, role, data))
        return {"file_id": self.next, "filename": path.name, "sha256": hashlib.sha256(data).hexdigest()}

    def set_file_visibility(self, fid, vis):
        self.vis.append((fid, vis))


def finfo(**kw):
    base = dict(id=5, filename="PRT-0001-a.step", role=2, format="step", size=10, sha256="", visibility=1)
    base.update(kw)
    return model.FileInfo(**base)


def rev(status):
    return model.RevisionInfo(1, "A", "PRT-0001-A", status, False, False, None)


class FileMgmtTest(unittest.TestCase):
    def test_only_a_draft_takes_file_changes(self):
        self.assertEqual([filemgmt.can_edit_files(rev(s)) for s in (0, 1, 2, 8, 9)], [True, False, False, False, False])

    def test_upload_files_reports_each_failure_and_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.3mf", "bad.gcode", "c.stl"):
                Path(d, n).write_bytes(n.encode())
            c = Client(fail=["bad.gcode"])
            stored, problems = filemgmt.upload_files(c, 9, [Path(d, n) for n in ("a.3mf", "bad.gcode", "c.stl")], "production", "now")
            self.assertEqual(stored, ["a.3mf", "c.stl"])
            self.assertEqual(len(problems), 1)
            self.assertTrue(problems[0].startswith("bad.gcode:"))
            self.assertEqual([s[2] for s in c.sent], ["production", "production"])
            self.assertEqual(c.vis, [])   # production files stay hidden

    def test_visibility_is_set_for_other_roles(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "a.pdf").write_bytes(b"x")
            c = Client()
            filemgmt.upload_files(c, 9, [Path(d, "a.pdf")], "", "on_completion")
            self.assertEqual(c.vis, [(1, "on_completion")])

    def test_replace_uploads_under_the_old_name_with_its_role_and_visibility(self):
        with tempfile.TemporaryDirectory() as d:
            new = Path(d, "export-final.step")
            new.write_bytes(b"new contents")
            c = Client()
            name = filemgmt.replace_file(c, 9, finfo(visibility=2), new)
            self.assertEqual(name, "PRT-0001-a.step")
            self.assertEqual(c.sent, [(9, "PRT-0001-a.step", "presentation", b"new contents")])
            self.assertEqual(c.vis, [(1, "on_completion")])

    def test_replace_can_drop_the_old_visibility(self):
        with tempfile.TemporaryDirectory() as d:
            new = Path(d, "x.step")
            new.write_bytes(b"1")
            c = Client()
            filemgmt.replace_file(c, 9, finfo(), new, keep_visibility=False)
            self.assertEqual(c.vis, [])

    def test_thumbnail_of_an_image_and_of_a_freecad_file(self):
        with tempfile.TemporaryDirectory() as d:
            png = Path(d, "a.PNG")
            png.write_bytes(b"png")
            self.assertEqual(filemgmt.thumbnail_bytes(png), b"png")
            fc = Path(d, "p.FCStd")
            with zipfile.ZipFile(fc, "w") as z:
                z.writestr("Document.xml", "<x/>")
                z.writestr("thumbnails/Thumbnail.png", b"thumb")
            self.assertEqual(filemgmt.thumbnail_bytes(fc), b"thumb")
            empty = Path(d, "q.FCStd")
            with zipfile.ZipFile(empty, "w") as z:
                z.writestr("Document.xml", "<x/>")
            self.assertIsNone(filemgmt.thumbnail_bytes(empty))
            junk = Path(d, "r.FCStd")
            junk.write_bytes(b"not a zip")
            self.assertIsNone(filemgmt.thumbnail_bytes(junk))
            self.assertIsNone(filemgmt.thumbnail_bytes(Path(d, "s.step")))

    def test_preview_only_for_pictures_and_small_files(self):
        self.assertTrue(filemgmt.can_preview(finfo(filename="a.FCStd", format="fcstd")))
        self.assertTrue(filemgmt.can_preview(finfo(filename="a.png", format="")))
        self.assertFalse(filemgmt.can_preview(finfo()))
        self.assertFalse(filemgmt.can_preview(finfo(filename="a.fcstd", format="fcstd", size=filemgmt.PREVIEW_MAX_BYTES + 1)))

    def test_row_text(self):
        self.assertEqual(filemgmt.describe(finfo())[4], "Visible now")
        self.assertEqual(filemgmt.describe(finfo(role=3))[4], "never (production)")


if __name__ == "__main__":
    unittest.main()
