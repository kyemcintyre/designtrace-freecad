# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Run a slow call (the network) on a worker thread while the GUI thread keeps its event loop going. Pure Python: no Qt, no FreeCAD.

FreeCAD's document API and Qt are only safe on the GUI thread, so code running in the worker that must touch them (an export, a progress
dialog) hands the work back with on_gui() / post_gui(); the GUI thread runs it from Job.pump(). On the GUI thread itself both just call."""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable

_local = threading.local()


class Job:
    def __init__(self, func: Callable[[], Any]):
        self._func = func
        self._calls: queue.Queue = queue.Queue()
        self._done = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="designtrace-worker", daemon=True)

    def _run(self) -> None:
        _local.job = self
        try:
            self.value = self._func()
        except BaseException as exc:  # handed to the GUI thread by result()
            self.error = exc
        finally:
            self._done.set()

    def start(self) -> None:
        self._thread.start()

    def pump(self) -> bool:
        """Run what the worker handed back (on the GUI thread); True once the call is over and nothing is left to run."""
        while True:
            try:
                func, args, slot = self._calls.get_nowait()
            except queue.Empty:
                break
            try:
                outcome = (func(*args), None)
            except BaseException as exc:
                outcome = (None, exc)
            if slot is not None:
                slot.put(outcome)
        return self._done.is_set() and self._calls.empty()

    def result(self) -> Any:
        if self.error is not None:
            raise self.error
        return self.value

    def call_gui(self, func: Callable, args: tuple, wait: bool) -> Any:
        slot: queue.Queue | None = queue.Queue(1) if wait else None
        self._calls.put((func, args, slot))
        if slot is None:
            return None
        value, error = slot.get()
        if error is not None:
            raise error
        return value


def on_gui(func: Callable, *args: Any) -> Any:
    """Run func on the GUI thread and return its result (raises what it raised). Called from the GUI thread: just calls it."""
    job = getattr(_local, "job", None)
    return func(*args) if job is None else job.call_gui(func, args, True)


def post_gui(func: Callable, *args: Any) -> None:
    """Run func on the GUI thread without waiting (progress updates). Errors in it are dropped."""
    job = getattr(_local, "job", None)
    if job is None:
        func(*args)
    else:
        job.call_gui(_quiet(func), args, False)


def _quiet(func: Callable) -> Callable:
    def run(*args: Any) -> None:
        try:
            func(*args)
        except Exception:
            pass

    return run
