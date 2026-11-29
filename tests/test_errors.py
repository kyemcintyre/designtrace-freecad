# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import io
import unittest
from contextlib import redirect_stderr

from designtrace_fc import api, errors, sync


class ErrorsTest(unittest.TestCase):
    def test_expected_errors_keep_their_message(self):
        for exc in (api.ApiError(409, "not a Draft"), sync.SyncError("bad name"), ValueError("enter an address")):
            self.assertTrue(errors.expected(exc))
        self.assertEqual(errors.describe(api.ApiError(409, "not a Draft")), "409: not a Draft")
        self.assertEqual(errors.describe(sync.SyncError("bad name")), "bad name")

    def test_files_and_the_unexpected(self):
        self.assertEqual(errors.describe(PermissionError("denied")), "A file problem: denied")
        text = errors.describe(KeyError("id"))
        self.assertIn("KeyError", text)
        self.assertIn("Report view", text)

    def test_only_unexpected_errors_are_logged(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            errors.log_unexpected(sync.SyncError("x"))
            errors.log_unexpected(OSError("x"))
            self.assertEqual(buf.getvalue(), "")
            try:
                {}["id"]
            except KeyError as exc:
                errors.log_unexpected(exc)
        self.assertIn("KeyError", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
