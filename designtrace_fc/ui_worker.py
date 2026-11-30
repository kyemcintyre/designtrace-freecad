# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Run a slow call off the GUI thread behind a wait cursor, keeping FreeCAD repainting (no "not responding") while it runs."""

from __future__ import annotations

from typing import Any, Callable

from PySide import QtCore, QtWidgets  # FreeCAD's PySide shim

from . import worker

_dialog: QtWidgets.QProgressDialog | None = None
_running = 0   # calls in progress: run() spins a nested event loop, in which timers (the browser's refresh) still fire


def is_running() -> bool:
    return _running > 0


def set_label(text: str) -> None:
    """From the worker or the GUI thread: change the text of the wait dialog (if it is showing)."""
    worker.post_gui(_set_label, text)


def _set_label(text: str) -> None:
    if _dialog is not None:
        _dialog.setLabelText(text)


def run(func: Callable[[], Any], label: str = "") -> Any:
    """Call func() on a worker thread and return its result, or raise what it raised. User input is ignored meanwhile.
    A non-empty label shows a small wait dialog when the call takes longer than a moment."""
    global _dialog, _running
    _running += 1
    try:
        return _run(func, label)
    finally:
        _running -= 1


def _run(func: Callable[[], Any], label: str) -> Any:
    global _dialog
    job = worker.Job(func)
    loop = QtCore.QEventLoop()
    timer = QtCore.QTimer()
    timer.setInterval(20)

    def tick() -> None:
        if job.pump():
            loop.quit()

    timer.timeout.connect(tick)
    previous = _dialog
    if label:
        _dialog = QtWidgets.QProgressDialog(label, "", 0, 0)
        _dialog.setCancelButton(None)
        _dialog.setWindowTitle("DesignTrace")
        _dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        _dialog.setMinimumDuration(400)
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
    job.start()
    timer.start()
    try:
        loop.exec(QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    finally:
        timer.stop()
        QtWidgets.QApplication.restoreOverrideCursor()
        if label and _dialog is not None:
            _dialog.close()
            _dialog.deleteLater()
        _dialog = previous
    return job.result()
