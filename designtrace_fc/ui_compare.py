# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Files of two revisions side by side, from GET staff/components/{id}/compare."""

from __future__ import annotations

from PySide import QtWidgets  # FreeCAD's PySide shim

from . import compare, model

class CompareDialog(QtWidgets.QDialog):
    def __init__(self, component: model.ComponentInfo, raw: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Compare {component.ref}")
        old_rev, new_rev = compare.revision_letter(raw.get("from")), compare.revision_letter(raw.get("to"))
        title = f"{component.title}: {old_rev or '-'} to {new_rev or '-'}"
        table = QtWidgets.QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["File", "Change", old_rev or "Old", new_rev or "New"])
        for r in compare.rows(raw):
            table.insertRow(table.rowCount())
            for col, text in enumerate(r):
                table.setItem(table.rowCount() - 1, col, QtWidgets.QTableWidgetItem(text))
        table.resizeColumnsToContents()
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(title))
        layout.addWidget(table)
        layout.addWidget(buttons)
        self.resize(560, 320)
