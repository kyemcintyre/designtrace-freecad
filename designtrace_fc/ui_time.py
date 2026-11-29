# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Start and stop the CAD timer for the open document's component, and log the time to DesignTrace."""

from __future__ import annotations

from PySide import QtWidgets  # FreeCAD's PySide shim

from . import config, docs, timer
from .ui_create import guarded, make_client, run_call


class TimeDialog(QtWidgets.QDialog):
    def __init__(self, ref: str, seconds: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Log CAD time on {ref}")
        self.minutes = QtWidgets.QSpinBox()
        self.minutes.setRange(0, 24 * 60)
        self.minutes.setSuffix(" min")
        self.minutes.setValue(timer.minutes_for(seconds))
        self.note = QtWidgets.QLineEdit()
        self.note.setPlaceholderText("What you worked on (optional)")
        form = QtWidgets.QFormLayout()
        form.addRow("Time", self.minutes)
        form.addRow("Note", self.note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Log")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)


@guarded
def start(settings: config.Settings, parent) -> str | None:
    """Start timing the open document's component; returns its number, or None."""
    doc = docs.active_document()
    b = docs.read_binding(doc) if doc is not None else None
    if b is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Open a document that is a DesignTrace component first.")
        return None
    t = timer.CadTimer(settings.store)
    if t.running() is not None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", f"The timer is already running on {t.running().component_ref}.")
        return None
    t.start(b.component_id, b.component_ref, b.server)
    return b.component_ref


@guarded
def stop(settings: config.Settings, parent) -> int | None:
    """Stop, ask how much to log, send it. Returns the minutes logged. Cancelling keeps the timer running."""
    t = timer.CadTimer(settings.store)
    r = t.running()
    if r is None:
        return None
    dlg = TimeDialog(r.component_ref, r.seconds, parent)
    if not dlg.exec():
        return None
    minutes = dlg.minutes.value()
    if minutes > 0:
        client = make_client(settings, parent)
        if client is None:
            return None
        if r.server.rstrip("/") != client.base_url.rstrip("/"):
            QtWidgets.QMessageBox.warning(parent, "DesignTrace", f"The timer was started against {r.server}, but you are connected to {client.base_url}.")
            return None
        if run_call(parent, client.log_time, r.component_id, minutes * 60, dlg.note.text().strip()) is None:
            return None   # the timer keeps running so nothing is lost
    t.clear()
    return minutes
