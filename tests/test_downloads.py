# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import hashlib
import tempfile
import unittest
from pathlib import Path

from designtrace_fc import api, config, downloads, model


def file(i, name, role=2, data=b"x"):
    return model.FileInfo(i, name, role, name.rsplit(".", 1)[-1], len(data), hashlib.sha256(data).hexdigest(), 1)


class FakeClient:
    def __init__(self, data=None, fail=()):
        self.data, self.fail, self.calls = data or {}, set(fail), []

    def download_file(self, file_id, dest, expected_sha256=""):
        self.calls.append(file_id)
        if file_id in self.fail:
            raise api.ApiError(404, "gone")
        Path(dest).write_bytes(self.data.get(file_id, b"x"))
        return expected_sha256


class UrlTest(unittest.TestCase):
    def test_pages(self):
        self.assertEqual(downloads.dolibarr_url("https://d.example.com/", "design", 3), "https://d.example.com/custom/designtrace/design_card.php?id=3")
        self.assertEqual(downloads.dolibarr_url("https://d.example.com/erp", "revision", "12"), "https://d.example.com/erp/custom/designtrace/componentrevision_card.php?id=12")
        self.assertTrue(downloads.dolibarr_url("http://localhost", "component", 1).endswith("component_card.php?id=1"))
        with self.assertRaises(ValueError):
            downloads.dolibarr_url("https://d", "job", 1)


class FilesTest(unittest.TestCase):
    def test_only_presentation_files(self):
        rev = model.RevisionInfo(1, "A", "PRT-0001-A", 2, True, False, None, [file(1, "a.fcstd", 1), file(2, "a.step"), file(3, "a.gcode", 3), file(4, "a.pdf")])
        self.assertEqual([f.id for f in downloads.presentation_files(rev)], [2, 4])
        self.assertEqual(downloads.presentation_files(None), [])

    def test_safe_name(self):
        self.assertEqual(downloads.safe_name("../../etc/passwd"), "passwd")
        self.assertEqual(downloads.safe_name("a:b*c.step"), "a_b_c.step")
        self.assertEqual(downloads.safe_name("..."), "file")

    def test_windows_device_names_are_not_used(self):
        for bad, good in (("CON.step", "_CON.step"), ("nul.pdf", "_nul.pdf"), ("Com1", "_Com1"), ("LPT9.stl", "_LPT9.stl")):
            self.assertEqual(downloads.safe_name(bad), good)
        self.assertEqual(downloads.safe_name("CONSOLE.step"), "CONSOLE.step")
        self.assertEqual(downloads.safe_name("PRT-0001-con.step"), "PRT-0001-con.step")


class DownloadTest(unittest.TestCase):
    def run_in(self, fn):
        with tempfile.TemporaryDirectory() as d:
            return fn(Path(d))

    def test_downloads_and_reports_progress(self):
        def go(d):
            seen = []
            r = downloads.download_files(FakeClient(), [file(1, "a.step"), file(2, "a.stl")], d / "sub", lambda *a: seen.append(a))
            self.assertTrue(r.ok)
            self.assertEqual(sorted(p.name for p in r.saved), ["a.step", "a.stl"])
            self.assertEqual(seen[-1][:2], (2, 2))
        self.run_in(go)

    def test_same_file_is_left_alone_and_different_one_not_overwritten(self):
        def go(d):
            (d / "a.step").write_bytes(b"x")
            (d / "b.step").write_bytes(b"other")
            client = FakeClient({2: b"new"})
            r = downloads.download_files(client, [file(1, "a.step", data=b"x"), file(2, "b.step", data=b"new")], d)
            self.assertEqual([p.name for p in r.already], ["a.step"])
            self.assertEqual([p.name for p in r.saved], ["b (2).step"])
            self.assertEqual((d / "b.step").read_bytes(), b"other")
            self.assertEqual(client.calls, [2])
        self.run_in(go)

    def test_one_failure_does_not_stop_the_rest(self):
        def go(d):
            r = downloads.download_files(FakeClient(fail=[1]), [file(1, "a.step"), file(2, "a.stl")], d)
            self.assertFalse(r.ok)
            self.assertEqual([p.name for p in r.saved], ["a.stl"])
            self.assertIn("a.step: 404: gone", r.summary())
        self.run_in(go)


class FolderErrorTest(unittest.TestCase):
    def test_unusable_folder_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = Path(d) / "file.txt"
            blocker.write_text("x")
            client = FakeClient()
            r = downloads.download_files(client, [file(1, "a.step")], blocker / "sub")   # a folder under a file cannot be made
            self.assertFalse(r.ok)
            self.assertIn("Cannot create the folder", r.summary())
            self.assertEqual(client.calls, [])


class FolderSettingTest(unittest.TestCase):
    def test_default_and_remembered(self):
        s = config.Settings(config.MemoryStore(), environ={})
        self.assertTrue(s.download_folder.endswith("Downloads"))
        s.download_folder = "/tmp/x"
        self.assertTrue(s.download_folder.endswith("x"))


if __name__ == "__main__":
    unittest.main()
