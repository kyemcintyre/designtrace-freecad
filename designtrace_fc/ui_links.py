# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Show the links found in the open document against DesignTrace's, without pushing anything."""

from __future__ import annotations

from PySide import QtGui, QtWidgets  # FreeCAD's PySide shim

from . import config, docs, links, pushset, sync
from .ui_create import guarded, make_client, run_call

STATE_LABELS = {"same": "in step", "new": "to add", "changed": "to change", "removed": "to remove", "unknown": "not in DesignTrace"}
STATE_COLOURS = {"unknown": "#c62828", "new": "#2e7d32", "changed": "#ef6c00", "removed": "#6a1b9a"}


def compared_with(component) -> tuple[object | None, str]:
    """The revision a push would put the links on (the Draft), else the latest release, and how to say so."""
    draft = component.open_revision if component.open_revision is not None and component.open_revision.status == 0 else None
    if draft is not None:
        return draft, f"its draft {draft.ref}"
    if component.current is not None:
        return component.current, f"its latest release {component.current.ref} (a push would make a new draft)"
    return None, "nothing yet (it has no revision)"


class LinksDialog(QtWidgets.QDialog):
    def __init__(self, component, rows: list[links.PreviewRow], against: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Links of {component.ref}")
        counts = {s: sum(1 for r in rows if r.state == s) for s in STATE_LABELS}
        if not rows:
            summary = "No links found in this document, and none on DesignTrace."
        elif counts["same"] == len(rows):
            summary = "Every link matches DesignTrace."
        else:
            summary = ", ".join(f"{counts[s]} {STATE_LABELS[s]}" for s in ("unknown", "new", "changed", "removed") if counts[s])
            if counts["same"]:
                summary += f", {counts['same']} in step"
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Link", "Detail", "Compared with DesignTrace", "Status"])
        for r in rows:
            n = self.table.rowCount()
            self.table.insertRow(n)
            for col, text in enumerate((r.name, r.detail, r.note, STATE_LABELS[r.state])):
                item = QtWidgets.QTableWidgetItem(text)
                if r.state in STATE_COLOURS and col == 3:
                    item.setForeground(QtGui.QBrush(QtGui.QColor(STATE_COLOURS[r.state])))
                self.table.setItem(n, col, item)
        self.table.resizeColumnsToContents()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        hint = QtWidgets.QLabel("Compared with " + against + ". Nothing is sent; Push to DesignTrace applies these links.")
        hint.setWordWrap(True)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(f"{component.title}: {summary}"))
        layout.addWidget(self.table)
        layout.addWidget(hint)
        layout.addWidget(buttons)
        self.resize(640, 360)


@guarded
def show_links(settings: config.Settings, parent):
    doc = docs.active_document()
    if doc is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Open a document first.")
        return None
    b = docs.read_binding(doc)
    if b is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "This document is not a DesignTrace component yet. Use Add document to DesignTrace.")
        return None
    if not doc.FileName:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Save the document first, so its links can be matched to files in your work folder.")
        return None
    client = make_client(settings, parent)
    if client is None:
        return None
    if b.server.rstrip("/") != client.base_url.rstrip("/"):
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", f"This document belongs to {b.server}, but you are connected to {client.base_url}.")
        return None
    refs = docs.references(doc)   # read here: FreeCAD documents are not touched from the worker thread
    path, work_folder = doc.FileName, settings.work_folder

    def build():
        overviews = pushset.Overviews(client)
        overview = overviews.by_id(b.design_id)
        component = overview.components.get(b.component_id)
        if component is None:
            raise sync.SyncError(f"{b.component_ref} is no longer in {b.design_ref} on the server")
        if component.type not in pushset.LINKED_TYPES:
            return component, None, ""
        revision, against = compared_with(component)
        manifest = sync.Manifest.load(work_folder, client.base_url)
        names = {c.id: c.ref for c in overview.components.values()}
        return component, links.preview(component, refs, manifest, revision.links if revision else [], names, path), against

    built = run_call(parent, build)
    if built is None:
        return None
    component, rows, against = built
    if rows is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", f"{component.ref} is a part: only assemblies and drawings have links.")
        return None
    LinksDialog(component, rows, against, parent).exec()
    return rows
