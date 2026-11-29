# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import unittest

from designtrace_fc import config


class FakeKeyring:
    def __init__(self, fail=False):
        self.data = {}
        self.fail = fail

    def get_password(self, service, user):
        return self.data.get((service, user))

    def set_password(self, service, user, password):
        if self.fail:
            raise RuntimeError("locked")
        self.data[(service, user)] = password

    def delete_password(self, service, user):
        self.data.pop((service, user), None)


def make(keyring=None, environ=None):
    s = config.Settings(store=config.MemoryStore(), keyring_module=keyring, environ=environ if environ is not None else {})
    s.url = "https://dolibarr.example.com/"
    return s


class SettingsTest(unittest.TestCase):
    def test_url_is_normalised_and_can_be_cleared(self):
        s = make()
        self.assertEqual(s.url, "https://dolibarr.example.com")
        s.url = ""
        self.assertEqual(s.url, "")

    def test_key_goes_to_the_keyring_per_server(self):
        kr = FakeKeyring()
        s = make(kr)
        self.assertEqual(s.set_api_key(" k1 "), "keyring")
        self.assertEqual(s.get_api_key(), "k1")
        self.assertEqual(s.key_source(), "keyring")
        s.url = "https://other.example.com"
        self.assertEqual(s.get_api_key(), "", "another server has its own key")
        self.assertEqual(s.store.get_string("ApiKeyPlaintext"), "")

    def test_environment_variable_wins(self):
        s = make(FakeKeyring(), {config.ENV_API_KEY: "from-env"})
        s.set_api_key("from-keyring")
        self.assertEqual(s.get_api_key(), "from-env")
        self.assertEqual(s.key_source(), "environment")

    def test_no_keyring_refuses_unless_plaintext_is_allowed(self):
        s = make(None)
        with self.assertRaises(config.KeyUnavailable) as ctx:
            s.set_api_key("k")
        self.assertIn("keyring", str(ctx.exception))
        self.assertEqual(s.get_api_key(), "")
        s.plaintext_allowed = True
        self.assertEqual(s.set_api_key("k"), "plaintext")
        self.assertEqual((s.get_api_key(), s.key_source()), ("k", "plaintext"))

    def test_turning_plaintext_off_removes_the_stored_key(self):
        s = make(None)
        s.plaintext_allowed = True
        s.set_api_key("k")
        s.plaintext_allowed = False
        self.assertEqual(s.get_api_key(), "")
        self.assertEqual(s.store.get_string("ApiKeyPlaintext"), "")

    def test_broken_keyring_falls_back_only_when_allowed(self):
        s = make(FakeKeyring(fail=True))
        with self.assertRaises(config.KeyUnavailable):
            s.set_api_key("k")
        s.plaintext_allowed = True
        self.assertEqual(s.set_api_key("k"), "plaintext")

    def test_keyring_save_clears_an_old_plaintext_copy(self):
        kr = FakeKeyring()
        s = make(kr)
        s.plaintext_allowed = True
        s.store.set_string("ApiKeyPlaintext", "old")
        s.set_api_key("new")
        self.assertEqual(s.store.get_string("ApiKeyPlaintext"), "")

    def test_clear_and_validation(self):
        kr = FakeKeyring()
        s = make(kr)
        s.set_api_key("k")
        s.clear_api_key()
        self.assertEqual(s.get_api_key(), "")
        with self.assertRaises(ValueError):
            s.set_api_key("  ")
        s.url = ""
        with self.assertRaises(config.KeyUnavailable):
            s.set_api_key("k")


class ExportFormatsTest(unittest.TestCase):
    def test_default_none_and_round_trip_drops_unknown(self):
        s = config.Settings(store=config.MemoryStore(), keyring_module=None, environ={})
        self.assertEqual(s.export_formats, [])
        s.export_formats = ["STEP", "pdf", "exe", "step"]
        self.assertEqual(s.export_formats, ["step", "pdf"])


if __name__ == "__main__":
    unittest.main()
