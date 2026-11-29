# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import os
import tempfile
import unittest

from designtrace_fc import config


class FakeGroup:
    def __init__(self, contents):
        self.contents = contents

    def GetContents(self):
        return self.contents


class FakeOld:
    def __init__(self, contents):
        self._group = FakeGroup(contents)


class FileStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "settings.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_persists_across_instances(self):
        a = config.FileStore(self.path)
        a.set_string("ServerUrl", "https://x")
        a.set_bool("AllowPlaintextKey", True)
        b = config.FileStore(self.path)
        self.assertEqual(b.get_string("ServerUrl"), "https://x")
        self.assertTrue(b.get_bool("AllowPlaintextKey"))

    def test_remove(self):
        a = config.FileStore(self.path)
        a.set_string("k", "v")
        a.remove("k")
        self.assertEqual(config.FileStore(self.path).get_string("k", "none"), "none")

    def test_migrates_once_from_old_params(self):
        old = FakeOld([("String", "ServerUrl", "https://old"), ("Boolean", "AllowPlaintextKey", True)])
        store = config.FileStore(self.path, migrate_from=old)
        self.assertEqual(store.get_string("ServerUrl"), "https://old")
        self.assertTrue(store.get_bool("AllowPlaintextKey"))
        store.set_string("ServerUrl", "https://new")
        again = config.FileStore(self.path, migrate_from=old)
        self.assertEqual(again.get_string("ServerUrl"), "https://new")

    def test_corrupt_file_reads_empty(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as fh:
            fh.write("{broken")
        self.assertEqual(config.FileStore(self.path).get_string("a", "d"), "d")

    def test_works_with_settings(self):
        s = config.Settings(config.FileStore(self.path), keyring_module=None, environ={})
        s.url = "https://example.com/"
        self.assertEqual(config.Settings(config.FileStore(self.path), environ={}).url, s.url)


if __name__ == "__main__":
    unittest.main()
