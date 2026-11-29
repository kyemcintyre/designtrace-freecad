# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
import unittest

from designtrace_fc import config, timer


class TimerTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.store = config.MemoryStore()
        self.t = timer.CadTimer(self.store, lambda: self.now)

    def test_start_elapsed_clear(self):
        self.assertIsNone(self.t.running())
        self.t.start(11, "PRT-0001", "https://d")
        self.now += 754
        r = self.t.running()
        self.assertEqual((r.component_id, r.component_ref, r.server, r.seconds), (11, "PRT-0001", "https://d", 754))
        self.t.clear()
        self.assertIsNone(self.t.running())

    def test_survives_a_restart(self):
        self.t.start(11, "PRT-0001", "https://d")
        again = timer.CadTimer(self.store, lambda: self.now + 60)
        self.assertEqual(again.running().seconds, 60)

    def test_damaged_state_is_ignored(self):
        self.store.set_string(timer.KEY_START, "abc")
        self.assertIsNone(self.t.running())

    def test_minutes(self):
        self.assertEqual([timer.minutes_for(s) for s in (0, 29, 30, 89, 90, 3600, 3629)], [0, 0, 1, 1, 2, 60, 60])


if __name__ == "__main__":
    unittest.main()
