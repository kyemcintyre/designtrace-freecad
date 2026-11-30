# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""The Files dialog of the browser: see, upload, replace, delete and preview the files of one revision."""

from __future__ import annotations

from PySide import QtCore, QtGui, QtWidgets  # FreeCAD's PySide shim

import functools
import tempfile
from pathlib import Path
from typing import Callable

from . import api, filemgmt, model
from .ui_create import VISIBILITY_CHOICES, run_call


class FilesDialog(QtWidgets.QDialog):
    def __init__(self, client: api.Client, component_ref: str, revision: model.RevisionInfo,
                 reload: Callable[[], model.RevisionInfo | None], parent=None):
        """`reload` fetches the revision again (with its files) after a change."""
        super().__init__(parent)
        self.client, self.revision, self._reload = client, revision, reload
        self.setWindowTitle(f"Files of {revision.ref or component_ref}")
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["File", "Role", "Format", "Size", "Customer can see"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        self.preview = QtWidgets.QLabel("Select a file and press Preview")
        self.preview.setMinimumSize(200, 150)
        self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.preview.setWordWrap(True)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)

        def button(text, slot, tip=""):
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            return b

        self.upload_button = button("Upload files...", self.upload, "Add files to this Draft revision, with the role and visibility you choose")
        self.replace_button = button("Replace...", self.replace, "Put another file in place of the selected one (same name, role and visibility)")
        self.delete_button = button("Delete", self.delete, "Remove the selected file from this Draft revision")
        self.preview_button = button("Preview", self.show_preview, "Download the file and show its picture (images and FreeCAD documents)")
        self.download_button = button("Download...", self.download)
        self.visibility = QtWidgets.QComboBox()
        for value, label in VISIBILITY_CHOICES[1:]:
            self.visibility.addItem(label, value)
        self.visibility_button = button("Set visibility", self.set_visibility, "What customers see of the selected file (never for production files)")
        row1 = QtWidgets.QHBoxLayout()
        for b in (self.upload_button, self.replace_button, self.delete_button, self.preview_button, self.download_button):
            row1.addWidget(b)
        row2 = QtWidgets.QHBoxLayout()
        row2.addWidget(QtWidgets.QLabel("Customer can see:"))
        row2.addWidget(self.visibility)
        row2.addWidget(self.visibility_button)
        row2.addStretch(1)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.table, 3)
        top.addWidget(self.preview, 1)
        layout.addLayout(top)
        layout.addLayout(row1)
        layout.addLayout(row2)
        layout.addWidget(self.note)
        layout.addWidget(close)
        self.resize(820, 420)
        self.fill()

    # -- state ----------------------------------------------------------------------------------

    def selected(self) -> model.FileInfo | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.revision.files[rows[0].row()] if rows and rows[0].row() < len(self.revision.files) else None

    def fill(self, keep_id: int | None = None) -> None:
        self.table.setRowCount(0)
        for f in self.revision.files:
            row = self.table.rowCount()
            self.table.insertRow(row)
            for col, text in enumerate(filemgmt.describe(f)):
                self.table.setItem(row, col, QtWidgets.QTableWidgetItem(text))
            if f.id == keep_id:
                self.table.selectRow(row)
        self.table.resizeColumnsToContents()
        editable = filemgmt.can_edit_files(self.revision)
        self.note.setText("" if editable else f"This revision is {self.revision.status_label.lower()}: files can only be added, replaced or deleted on a Draft. "
                                              "Visibility can still change.")
        self.update_buttons()

    def update_buttons(self) -> None:
        f, editable = self.selected(), filemgmt.can_edit_files(self.revision)
        self.upload_button.setEnabled(editable)
        self.replace_button.setEnabled(editable and f is not None)
        self.delete_button.setEnabled(editable and f is not None)
        self.preview_button.setEnabled(f is not None and filemgmt.can_preview(f))
        self.download_button.setEnabled(f is not None)
        self.visibility_button.setEnabled(f is not None and f.role != 3)
        self.visibility.setEnabled(f is not None and f.role != 3)
        if f is not None and f.role != 3:
            self.visibility.setCurrentIndex(max(0, self.visibility.findData(filemgmt.VISIBILITY_VALUE.get(f.visibility, "hidden"))))

    def refresh(self, keep_id: int | None = None) -> None:
        fresh = self._reload()
        if fresh is not None:
            self.revision = fresh
        self.fill(keep_id)

    def _fail(self, text: str) -> None:
        QtWidgets.QMessageBox.warning(self, "DesignTrace", text)

    # -- actions ----------------------------------------------------------------------------------

    def upload(self) -> None:
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Files to upload")
        if not paths:
            return
        dlg = _UploadOptions(self)
        if not dlg.exec():
            return
        role, visibility = dlg.role(), dlg.visibility()
        result = run_call(self, filemgmt.upload_files, self.client, self.revision.id, paths, role, visibility)
        if result is None:
            return
        stored, problems = result
        self.refresh()
        if problems:
            self._fail("Not uploaded:\n" + "\n".join(problems))
        else:
            self.note.setText(f"Uploaded {', '.join(stored)}.")

    def replace(self) -> None:
        f = self.selected()
        if f is None:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, f"New contents for {f.filename}")
        if not path:
            return
        if run_call(self, filemgmt.replace_file, self.client, self.revision.id, f, path) is not None:
            self.refresh()
            self.note.setText(f"Replaced {f.filename}.")

    def delete(self) -> None:
        f = self.selected()
        if f is None:
            return
        if QtWidgets.QMessageBox.question(self, "Delete file", f"Delete {f.filename} from {self.revision.ref}?") != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        if run_call(self, self.client.delete_revision_file, f.id) is not None:
            self.refresh()

    def set_visibility(self) -> None:
        f = self.selected()
        if f is None:
            return
        if run_call(self, self.client.set_file_visibility, f.id, self.visibility.currentData()) is not None:
            self.refresh(f.id)

    def download(self) -> None:
        f = self.selected()
        if f is None:
            return
        dest, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save file", f.filename)
        if dest and run_call(self, self.client.download_file, f.id, dest, f.sha256) is not None:
            self.note.setText(f"Saved {dest}.")

    def show_preview(self) -> None:
        f = self.selected()
        if f is None:
            return
        with tempfile.TemporaryDirectory() as tmp:
            path = run_call(self, filemgmt.download_to_temp, self.client, f, tmp)
            if path is None:
                return
            data = filemgmt.thumbnail_bytes(path)
        image = QtGui.QImage()
        if not data or not image.loadFromData(data):
            self.preview.setPixmap(QtGui.QPixmap())
            self.preview.setText("No picture in this file")
            return
        pixmap = QtGui.QPixmap.fromImage(image)
        self.preview.setPixmap(pixmap.scaled(self.preview.size(), QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation))


class _UploadOptions(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Upload files")
        self._role, self._visibility = QtWidgets.QComboBox(), QtWidgets.QComboBox()
        for value, label in filemgmt.ROLE_CHOICES:
            self._role.addItem(label, value)
        for value, label in VISIBILITY_CHOICES:
            self._visibility.addItem(label, value)
        self._role.currentIndexChanged.connect(self._sync)
        form = QtWidgets.QFormLayout(self)
        form.addRow("Role", self._role)
        form.addRow("Customer can see", self._visibility)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _sync(self) -> None:
        production = self._role.currentData() == "production"   # never shown to customers
        self._visibility.setEnabled(not production)
        if production:
            self._visibility.setCurrentIndex(0)

    def role(self) -> str:
        return self._role.currentData() or ""

    def visibility(self) -> str:
        return self._visibility.currentData() or ""
