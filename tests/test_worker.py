# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""worker.py: the call runs off the calling thread, hands GUI work back, and passes errors on."""

import threading
import time
import unittest

from designtrace_fc import worker


def run_to_end(job, gui_thread=None):
    job.start()
    for _ in range(2000):
        if job.pump():
            return
        time.sleep(0.002)
    raise AssertionError("job did not finish")


class JobTest(unittest.TestCase):
    def test_runs_on_another_thread_and_returns_the_value(self):
        seen = []
        job = worker.Job(lambda: seen.append(threading.current_thread()) or 42)
        run_to_end(job)
        self.assertEqual(job.result(), 42)
        self.assertIsNot(seen[0], threading.current_thread())

    def test_error_is_raised_by_result(self):
        def boom():
            raise ValueError("nope")

        job = worker.Job(boom)
        run_to_end(job)
        with self.assertRaises(ValueError):
            job.result()

    def test_on_gui_runs_on_the_pumping_thread_and_returns(self):
        where = []

        def work():
            return worker.on_gui(lambda x: where.append(threading.current_thread()) or x * 2, 21)

        job = worker.Job(work)
        run_to_end(job)
        self.assertEqual(job.result(), 42)
        self.assertIs(where[0], threading.current_thread())

    def test_on_gui_error_comes_back_to_the_worker(self):
        def work():
            try:
                worker.on_gui(lambda: 1 / 0)
            except ZeroDivisionError:
                return "caught"

        job = worker.Job(work)
        run_to_end(job)
        self.assertEqual(job.result(), "caught")

    def test_post_gui_runs_before_the_job_counts_as_finished(self):
        got = []
        job = worker.Job(lambda: [worker.post_gui(got.append, n) for n in range(5)] and None)
        run_to_end(job)
        self.assertEqual(got, [0, 1, 2, 3, 4])

    def test_post_gui_swallows_errors_in_the_callback(self):
        job = worker.Job(lambda: worker.post_gui(lambda: 1 / 0) or "fine")
        run_to_end(job)
        self.assertEqual(job.result(), "fine")

    def test_on_gui_and_post_gui_just_call_on_the_gui_thread(self):
        out = []
        self.assertEqual(worker.on_gui(lambda: 7), 7)
        worker.post_gui(out.append, 1)
        self.assertEqual(out, [1])


if __name__ == "__main__":
    unittest.main()
