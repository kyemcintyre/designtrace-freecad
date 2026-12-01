# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Dialogs for creating a design, adding the open document as a component, and pushing it."""

from __future__ import annotations

from pathlib import Path

from PySide import QtCore, QtWidgets  # FreeCAD's PySide shim

import functools

from . import api, binding, config, docs, errors, exports, model, pushset, sync, ui_worker, worker

TYPES = [("Part", "part"), ("Assembly", "assembly"), ("Drawing", "drawing")]
DRAWING_TYPES = [("Concept", "concept"), ("Proof", "proof"), ("TDS", "tds")]
OWNERSHIP = [("Workshop", "workshop"), ("Customer", "customer"), ("Shared", "shared")]


def make_client(settings: config.Settings, parent) -> api.Client | None:
    key = settings.get_api_key()
    if not settings.url or not key:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", "Not connected. Open Settings to add the server address and your API key.")
        return None
    try:
        return api.Client(settings.url, key)
    except ValueError as exc:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", str(exc))
        return None


def run_call(parent, func, *args, **kwargs):
    """Run a client call on a worker thread behind a wait cursor. Shows the server's message and returns None on failure.
    func must not touch FreeCAD or Qt (hand that back with worker.on_gui())."""
    try:
        return ui_worker.run(functools.partial(func, *args, **kwargs), "Talking to DesignTrace...")
    except Exception as exc:  # shown to the user; the unexpected ones are also logged
        errors.log_unexpected(exc)
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", errors.describe(exc))
        return None


def guarded(func):
    """A flow started from a command (settings, parent, ...) never raises into Qt: whatever goes wrong is shown, and returns None."""
    @functools.wraps(func)
    def wrapper(settings, parent, *args, **kwargs):
        try:
            return func(settings, parent, *args, **kwargs)
        except Exception as exc:
            errors.log_unexpected(exc)
            QtWidgets.QMessageBox.warning(parent, "DesignTrace", errors.describe(exc))
            return None
    return wrapper


def _combo(items) -> QtWidgets.QComboBox:
    box = QtWidgets.QComboBox()
    for label, value in items:
        box.addItem(label, value)
    return box


class CreateDesignDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New design")
        self.label = QtWidgets.QLineEdit()
        self.description = QtWidgets.QPlainTextEdit()
        self.description.setFixedHeight(70)
        self.ownership = _combo(OWNERSHIP)
        form = QtWidgets.QFormLayout()
        form.addRow("Name", self.label)
        form.addRow("Description", self.description)
        form.addRow("Ownership", self.ownership)
        note = QtWidgets.QLabel("The customer and project can be set in DesignTrace afterwards.")
        note.setWordWrap(True)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.setMinimumWidth(380)

    def accept(self) -> None:
        if not self.label.text().strip():
            QtWidgets.QMessageBox.warning(self, "DesignTrace", "Give the design a name.")
            return
        super().accept()

    def values(self) -> tuple[str, str, str]:
        return self.label.text().strip(), self.description.toPlainText().strip(), self.ownership.currentData()


@guarded
def create_design(settings: config.Settings, parent) -> dict | None:
    dlg = CreateDesignDialog(parent)
    if not dlg.exec():
        return None
    client = make_client(settings, parent)
    if client is None:
        return None
    label, description, ownership = dlg.values()
    return run_call(parent, client.create_design, label, description, ownership)


class AddComponentDialog(QtWidgets.QDialog):
    """Pick the design, the type and the name for the open document."""

    def __init__(self, page: model.DesignPage, suggested_type: str, suggested_label: str, parent=None, search=None):
        """`search(text)` returns a DesignPage for what was typed (None when the call failed); without it there is no search box."""
        super().__init__(parent)
        self.setWindowTitle("Add document to DesignTrace")
        self._search = search
        self.designs: list[model.DesignSummary] = []
        self.design = QtWidgets.QComboBox()
        self.find = QtWidgets.QLineEdit()
        self.find.setPlaceholderText("Search designs (number, name, customer) and press Enter")
        self.find.setVisible(search is not None)
        self.find.returnPressed.connect(self._do_search)
        self.shown = QtWidgets.QLabel()
        self.shown.setWordWrap(True)
        self._fill(page)
        self.type = _combo(TYPES)
        self.type.setCurrentIndex(max(0, self.type.findData(suggested_type)))
        self.drawing_type = _combo(DRAWING_TYPES)
        self.label = QtWidgets.QLineEdit(suggested_label)
        form = QtWidgets.QFormLayout()
        form.addRow("Find", self.find)
        form.addRow("Design", self.design)
        form.addRow("", self.shown)
        form.addRow("Type", self.type)
        self.drawing_row_label = QtWidgets.QLabel("Drawing type")
        form.addRow(self.drawing_row_label, self.drawing_type)
        form.addRow("Name", self.label)
        self.type.currentIndexChanged.connect(self._type_changed)
        self._type_changed()
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.setMinimumWidth(380)

    def _fill(self, page: model.DesignPage) -> None:
        self.designs = list(page.items)
        self.design.clear()
        for d in self.designs:
            self.design.addItem(d.title, d.id)
        more = page.total > len(page.items)
        self.shown.setText(f"Showing {len(page.items)} of {page.total} designs. Search to find the others." if more else "")
        self.shown.setVisible(more)

    def _do_search(self) -> None:
        if self._search is None:
            return
        page = self._search(self.find.text().strip())
        if page is not None:
            self._fill(page)

    def design_ref(self) -> str:
        return next((d.ref for d in self.designs if d.id == self.design.currentData()), "")

    def _type_changed(self) -> None:
        show = self.type.currentData() == "drawing"
        self.drawing_type.setVisible(show)
        self.drawing_row_label.setVisible(show)

    def accept(self) -> None:
        if self.design.currentData() is None:
            QtWidgets.QMessageBox.warning(self, "DesignTrace", "There is no design to add it to. Create one first.")
            return
        if not self.label.text().strip():
            QtWidgets.QMessageBox.warning(self, "DesignTrace", "Give the component a name.")
            return
        super().accept()

    def values(self) -> dict:
        kind = self.type.currentData()
        return {"design_id": self.design.currentData(), "type": kind, "label": self.label.text().strip(),
                "drawing_type": self.drawing_type.currentData() if kind == "drawing" else None}


@guarded
def add_document(settings: config.Settings, parent, design_id: int | None = None) -> binding.Binding | None:
    """Make the open document a new component: create it on the server, save it under its number, bind it, push it."""
    doc = docs.active_document()
    if doc is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Open or create a document first.")
        return None
    if docs.read_binding(doc) is not None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "This document is already a DesignTrace component. Use Push to send changes.")
        return None
    client = make_client(settings, parent)
    if client is None:
        return None
    raw = run_call(parent, client.staff_designs, "", 0, 200, status="active")
    if raw is None:
        return None
    page = model.DesignPage.parse(raw)

    def search(text: str) -> model.DesignPage | None:
        found = run_call(parent, client.staff_designs, text, 0, 200, status="active")
        return None if found is None else model.DesignPage.parse(found)

    dlg = AddComponentDialog(page, binding.guess_component_type(docs.type_ids(doc)), doc.Label, parent, search)
    if design_id is not None and dlg.design.findData(design_id) >= 0:
        dlg.design.setCurrentIndex(dlg.design.findData(design_id))
    if not dlg.exec():
        return None
    v = dlg.values()
    created = run_call(parent, client.create_component, v["design_id"], v["type"], v["label"], v["drawing_type"])
    if created is None:
        return None
    design_ref = dlg.design_ref()
    b = binding.Binding(client.base_url, v["design_id"], design_ref, int(created["id"]), created["ref"], v["type"])
    target = Path(settings.work_folder) / design_ref / binding.file_name_for(b.component_ref, v["label"])
    try:
        docs.save_as(doc, target)
        docs.write_binding(doc, b)
        docs.save(doc, force=True)
    except (OSError, ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(
            parent, "DesignTrace",
            f"{b.component_ref} was created on the server, but the document could not be saved to {target}:\n{exc}\n"
            "Save it there yourself and use Push.")
        return None
    return b


def describe_uploads(pset: pushset.PushSet) -> str:
    """What uploading presentation files to the Drafts that already have their source will do."""
    blocks = [f"{i.component.ref}  {i.plan.path.name}: the source is already in Draft {i.export_target.rev}; presentation files are added to it "
              "(a file of the same name is replaced)" for i in pushset.exportable(pset)]
    return "\n\n".join(blocks)


def describe_set(pset: pushset.PushSet) -> str:
    """What a push will do, one block per file, children first."""
    blocks = []
    for item in pset.items:
        if not item.active:
            continue
        plan = item.plan
        if item.repin:
            what = "new Draft revision with the same file, re-pinned to the revisions it now links to"
        elif plan.will_push and plan.target is not None:
            what = f"replace the file in Draft {plan.target.rev}"
        elif plan.will_push:
            what = "new Draft revision with the file"
        else:
            what = "links only (the Draft already has the file)"
        lines = [f"{item.component.ref}  {plan.path.name} ({model.human_size(plan.size)}): {what}"]
        if item.diff is not None and not item.diff.same:
            lines += ["    " + text for text in item.diff.lines(pset.names)]
        lines += [f"    warning: {w}" for w in plan.warnings]
        blocks.append("\n".join(lines))
    blocks += [f"warning: {w}" for w in pset.warnings]
    return "\n\n".join(blocks)


VISIBILITY_CHOICES = [("", "Server default"), ("hidden", "Hidden"), ("now", "Visible now"), ("on_completion", "Visible on completion")]


class PushDialog(QtWidgets.QDialog):
    def __init__(self, pset: pushset.PushSet, parent=None, formats: list[str] | None = None, split: bool = False,
                 pages: dict[str, list[tuple[str, str]]] | None = None, upload_only: bool = False,
                 ecos: list[dict] | None = None, visibility: str = "", title: str = "",
                 bodies: dict[str, list[str]] | None = None):
        """`pages` maps a drawing document's path to its TechDraw pages as (name, label) in tree order: they are listed under the PDF
        box to choose and reorder, for each document with more than one."""
        super().__init__(parent)
        root = pset.items[-1].component
        self.setWindowTitle(title or f"{'Upload files for' if upload_only else 'Push'} {root.ref}")
        summary = QtWidgets.QPlainTextEdit(describe_uploads(pset) if upload_only else describe_set(pset))
        summary.setReadOnly(True)
        self.notes = QtWidgets.QPlainTextEdit()
        self.notes.setFixedHeight(70)
        self.notes.setPlaceholderText("What changed (optional)")
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("Everything is in sync with the server. This will:" if upload_only else "This will:"))
        layout.addWidget(summary)
        if not upload_only and any(i.plan.new_revision for i in pset.items):
            layout.addWidget(QtWidgets.QLabel("Change notes for the new revisions"))
            layout.addWidget(self.notes)
            self._add_details(layout, ecos or [])
        self.format_boxes: dict[str, QtWidgets.QCheckBox] = {}
        kinds = {i.component.type for i in (pushset.exportable(pset) if upload_only else pset.items) if upload_only or i.plan.will_push or i.export_target is not None}
        shown = [f for f in exports.ALL_FORMATS if any(f in exports.formats_for(k, list(exports.ALL_FORMATS)) for k in kinds)]
        if shown:
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel("Also upload:"))
            for fmt in shown:
                box = QtWidgets.QCheckBox(fmt.upper())
                box.setChecked(fmt in (formats or []))
                self.format_boxes[fmt] = box
                row.addWidget(box)
            row.addStretch(1)
            layout.addLayout(row)
        self.visibility_box = None
        if shown:
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel("Customer can see these files:"))
            self.visibility_box = QtWidgets.QComboBox()
            for value, label in VISIBILITY_CHOICES:
                self.visibility_box.addItem(label, value)
            self.visibility_box.setCurrentIndex(max(0, self.visibility_box.findData(visibility)))
            row.addWidget(self.visibility_box)
            row.addStretch(1)
            layout.addLayout(row)
        self.split_box = None
        if any(f in exports.SOLID_FORMATS for f in shown):
            self.split_box = QtWidgets.QCheckBox("One file per part (STEP, STL, 3MF: a file for each part of an assembly)")
            self.split_box.setChecked(split)
            layout.addWidget(self.split_box)
        self.page_lists: dict[str, QtWidgets.QListWidget] = {}
        self.page_groups: list[QtWidgets.QGroupBox] = []
        refs = {str(i.path): i.component.ref for i in pset.items}
        for path, found in (pages or {}).items():
            if len(found) > 1 and "pdf" in self.format_boxes:
                self._add_page_chooser(layout, path, refs.get(path, Path(path).stem), found)
        if self.page_groups and "pdf" in self.format_boxes:
            self.format_boxes["pdf"].toggled.connect(self._show_pages)
            self._show_pages()
        self.body_lists: dict[str, dict[str, QtWidgets.QListWidget]] = {}   # format -> document path -> list
        self.body_groups: dict[str, list[QtWidgets.QGroupBox]] = {}
        for fmt in exports.SOLID_FORMATS:
            if fmt not in self.format_boxes:
                continue
            for path, names in (bodies or {}).items():
                if len(names) > 1:
                    self._add_body_chooser(layout, fmt, refs.get(path, Path(path).stem), path, names)
            if self.body_groups.get(fmt):
                self.format_boxes[fmt].toggled.connect(functools.partial(self._show_bodies, fmt))
                self._show_bodies(fmt)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Upload" if upload_only else "Push")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setMinimumSize(460, 300)

    def _add_details(self, layout, ecos: list[dict]) -> None:
        """Material, process, machine and change order for the revisions this push creates (the API only takes them at creation)."""
        group = QtWidgets.QGroupBox("Revision details (optional, for every new revision in this push)")
        form = QtWidgets.QFormLayout(group)
        self.material, self.process, self.machine = (QtWidgets.QLineEdit() for _ in range(3))
        form.addRow("Material", self.material)
        form.addRow("Process", self.process)
        form.addRow("Machine", self.machine)
        self.eco_box = QtWidgets.QComboBox()
        self.eco_box.addItem("None", 0)
        for eco in ecos:
            self.eco_box.addItem(f"{eco.get('ref', '')}  {eco.get('summary', '')}".strip(), int(eco["id"]))
        form.addRow("Change order", self.eco_box)
        layout.addWidget(group)

    def revision_details(self) -> dict[str, str]:
        """Material, process and machine entered (empty ones left out)."""
        if not hasattr(self, "material"):
            return {}
        values = {"material": self.material.text(), "process": self.process.text(), "machine": self.machine.text()}
        return {k: v.strip() for k, v in values.items() if v.strip()}

    def chosen_eco(self) -> int | None:
        return (self.eco_box.currentData() or None) if hasattr(self, "eco_box") else None

    def chosen_visibility(self) -> str:
        return (self.visibility_box.currentData() or "") if self.visibility_box is not None else ""

    def _add_page_chooser(self, layout, path: str, ref: str, found: list[tuple[str, str]]) -> None:
        group, lst = self._add_chooser(layout, f"Pages of the {ref} PDF (tick to include, drag or use the buttons to reorder)", found)
        self.page_lists[path] = lst
        self.page_groups.append(group)

    def _add_body_chooser(self, layout, fmt: str, ref: str, path: str, names: list[str]) -> None:
        """Which bodies of a document go into its STEP, STL or 3MF; a 3MF also takes them in the order shown (STEP and STL do not care)."""
        label = fmt.upper()
        title = (f"Bodies of {ref} in the {label} (tick to include, drag or use the buttons to reorder)" if fmt == "3mf"
                 else f"Bodies of {ref} to export as {label} (tick to include)")
        group, lst = self._add_chooser(layout, title, [(n, n) for n in names], reorder=fmt == "3mf")
        self.body_lists.setdefault(fmt, {})[path] = lst
        self.body_groups.setdefault(fmt, []).append(group)

    def _add_chooser(self, layout, title: str, found: list[tuple[str, str]], reorder: bool = True):
        """A tick-and-reorder list, the same for the pages of a PDF and the bodies of a 3MF; returns (group box, list)."""
        group = QtWidgets.QGroupBox(title)
        lst = QtWidgets.QListWidget()
        if reorder:
            lst.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)
            lst.setDefaultDropAction(QtCore.Qt.DropAction.MoveAction)
        lst.setMinimumHeight(110)
        for name, label in found:
            item = QtWidgets.QListWidgetItem(label if label == name else f"{label}  ({name})")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.CheckState.Checked)
            lst.addItem(item)
        lst.setCurrentRow(0)
        row = QtWidgets.QHBoxLayout(group)
        row.addWidget(lst, 1)
        if reorder:
            up, down = QtWidgets.QPushButton("Move up"), QtWidgets.QPushButton("Move down")
            up.clicked.connect(lambda: self._move_page(lst, -1))
            down.clicked.connect(lambda: self._move_page(lst, 1))
            buttons = QtWidgets.QVBoxLayout()
            buttons.addWidget(up)
            buttons.addWidget(down)
            buttons.addStretch(1)
            row.addLayout(buttons)
        layout.addWidget(group)
        return group, lst

    def _show_bodies(self, fmt: str) -> None:
        on = self.format_boxes[fmt].isChecked()
        for group in self.body_groups.get(fmt, []):
            group.setVisible(on)

    def chosen_bodies(self) -> dict[str, dict[str, list[str]]]:
        """For each solid format and each document with a body list: the ticked bodies (names as the export gives them), in the order shown."""
        return {fmt: {path: [lst.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(lst.count())
                             if lst.item(i).checkState() == QtCore.Qt.CheckState.Checked]
                      for path, lst in lists.items()}
                for fmt, lists in self.body_lists.items()}

    @staticmethod
    def _move_page(lst: QtWidgets.QListWidget, step: int) -> None:
        row = lst.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < lst.count():
            return
        item = lst.takeItem(row)
        lst.insertItem(target, item)
        lst.setCurrentRow(target)

    def _show_pages(self) -> None:
        on = self.format_boxes["pdf"].isChecked()
        for group in self.page_groups:
            group.setVisible(on)

    def chosen_pages(self) -> dict[str, list[str]]:
        """For each document with a page list: the ticked TechDraw pages, in the order shown."""
        out = {}
        for path, lst in self.page_lists.items():
            names = [lst.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(lst.count())
                     if lst.item(i).checkState() == QtCore.Qt.CheckState.Checked]
            out[path] = names
        return out

    def accept(self) -> None:
        if "pdf" in self.format_boxes and self.format_boxes["pdf"].isChecked() and any(not names for names in self.chosen_pages().values()):
            QtWidgets.QMessageBox.warning(self, "DesignTrace", "Tick at least one page for the PDF, or untick PDF.")
            return
        for fmt, per_doc in self.chosen_bodies().items():
            if self.format_boxes[fmt].isChecked() and any(not names for names in per_doc.values()):
                QtWidgets.QMessageBox.warning(self, "DesignTrace", f"Tick at least one body for the {fmt.upper()}, or untick {fmt.upper()}.")
                return
        super().accept()

    def chosen_formats(self) -> list[str]:
        return [f for f, box in self.format_boxes.items() if box.isChecked()]

    def chosen_split(self) -> bool:
        return self.split_box is not None and self.split_box.isChecked()


def _upload_only(settings: config.Settings, parent, client, pset: pushset.PushSet, b) -> list[pushset.SetResult] | None:
    """Everything is on the server already: offer to upload presentation files to the Draft that has the source."""
    if not pushset.exportable(pset):
        released = next((i.plan.unchanged for i in pset.items if i.plan.unchanged), "")
        QtWidgets.QMessageBox.information(
            parent, "DesignTrace",
            f"Nothing to push: {b.component_ref} and its links are already on the server" + (f" ({released})" if released else "") + ".\n\n"
            "There is no Draft revision to add presentation files to: files of a released revision are locked. "
            "Change the document and push to start a new revision, or unlock the revision in DesignTrace.")
        return None
    dlg = PushDialog(pset, parent, settings.export_formats, settings.split_exports, _drawing_pages(pset, upload_only=True), upload_only=True,
                     visibility=settings.file_visibility, bodies=_solid_bodies(pset, upload_only=True))
    if not dlg.format_boxes:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Nothing to push, and no presentation format applies to this component.")
        return None
    if not dlg.exec():
        return None
    formats = dlg.chosen_formats()
    if not formats:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Tick at least one format to upload.")
        return None
    settings.export_formats = formats
    if dlg.split_box is not None:
        settings.split_exports = dlg.chosen_split()
    settings.file_visibility = dlg.chosen_visibility()
    results = run_call(parent, pushset.export_unchanged, pset, client, formats,
                       functools.partial(_export_off_gui, split=dlg.chosen_split(), pages=dlg.chosen_pages(), bodies=dlg.chosen_bodies()),
                       visibility=dlg.chosen_visibility())
    if results is not None:
        lines = []
        for r in results:
            line = f"{r.component_ref} ({r.revision_ref}): " + ("uploaded " + ", ".join(r.exported) if r.exported else "nothing uploaded")
            lines.append(line)
            lines += [f"    {err}" for err in r.export_errors]
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "\n".join(lines))
    return results


def _drawing_pages(pset: pushset.PushSet, upload_only: bool = False) -> dict[str, list[tuple[str, str]]]:
    """The TechDraw pages (name, label) of each drawing document in the push (or upload) that is open in FreeCAD, in tree order."""
    found = {}
    for item in pset.items:
        if item.component.type == "drawing" and (item.export_target is not None if upload_only else item.plan.will_push or item.export_target is not None):
            doc = docs.loaded_document(item.path)
            if doc is not None:
                found[str(item.path)] = docs.pdf_pages(doc)
    return found


def _solid_bodies(pset: pushset.PushSet, upload_only: bool = False) -> dict[str, list[str]]:
    """The bodies (names) of each part or assembly document in the push (or upload) that is open in FreeCAD, for the 3MF chooser.
    Only documents with more than one body are listed. GUI thread."""
    found = {}
    for item in pset.items:
        takes_files = item.export_target is not None if upload_only else (item.plan.will_push or item.export_target is not None)
        if item.component.type in ("part", "assembly") and takes_files:
            doc = docs.loaded_document(item.path)
            if doc is not None:
                try:
                    names = docs.solid_parts(doc)
                except Exception:   # a document whose shapes cannot be read: no chooser, the export reports its own problem
                    continue
                if len(names) > 1:
                    found[str(item.path)] = names
    return found


def _export_off_gui(source, fmt, outdir, split=None, pages=None, bodies=None):
    """Reading the document needs the GUI thread; the slow pure-Python part of a 3MF (or the joining of PDF pages) runs here, on the worker.
    `pages` maps a document's path to the TechDraw pages to put in its PDF, in order; `bodies` maps a solid format to each document's bodies to export."""
    jobs = worker.on_gui(docs.prepare_export, source, fmt, outdir, split, (pages or {}).get(str(source)), ((bodies or {}).get(fmt) or {}).get(str(source)))
    for _target, finish in jobs:
        finish()
    return [target for target, _ in jobs]


def _run_push(settings: config.Settings, parent, client, manifest, pset: pushset.PushSet, ecos: list[dict],
              title: str = "") -> list[pushset.SetResult] | None:
    """Ask what to push (notes, details, formats, visibility), push the set and report."""
    dlg = PushDialog(pset, parent, settings.export_formats, settings.split_exports, _drawing_pages(pset),
                     ecos=ecos, visibility=settings.file_visibility, title=title, bodies=_solid_bodies(pset))
    if not dlg.exec():
        return None
    formats = dlg.chosen_formats()
    pages = dlg.chosen_pages()
    split = dlg.chosen_split()
    if dlg.format_boxes:
        settings.export_formats = formats
    if dlg.split_box is not None:
        settings.split_exports = split
    if dlg.visibility_box is not None:
        settings.file_visibility = dlg.chosen_visibility()
    results = run_call(parent, pushset.execute_set, pset, client, manifest, dlg.notes.toPlainText().strip(), dlg.chosen_eco(),
                       formats=formats, exporter=functools.partial(_export_off_gui, split=split, pages=pages, bodies=dlg.chosen_bodies()),
                       details=dlg.revision_details(), visibility=dlg.chosen_visibility())
    if results is not None:
        lines = []
        for r in results:
            line = f"{r.component_ref} -> {r.revision_ref}" + (f" ({r.links_synced} links)" if r.links_synced is not None else "")
            if r.exported:
                line += ", uploaded " + ", ".join(Path(n).suffix.lstrip(".").upper() for n in r.exported)
            lines.append(line)
            lines += [f"    {err}" for err in r.export_errors]
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Pushed:\n" + "\n".join(lines))
    return results


@guarded
def push_document(settings: config.Settings, parent) -> list[sync.PushResult] | None:
    """Save the open document (and the open documents it links to), then push it with the changed files it links to."""
    doc = docs.active_document()
    if doc is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "Open a document first.")
        return None
    b = docs.read_binding(doc)
    if b is None:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", "This document is not a DesignTrace component yet. Use Add document to DesignTrace.")
        return None
    client = make_client(settings, parent)
    if client is None:
        return None
    if b.server.rstrip("/") != client.base_url.rstrip("/"):
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", f"This document belongs to {b.server}, but you are connected to {client.base_url}.")
        return None
    try:
        path = docs.save(doc)
        docs.save_linked_changes(doc)
    except (ValueError, RuntimeError, OSError) as exc:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", str(exc))
        return None

    refs_by_path = docs.reference_map(doc)  # read here: FreeCAD documents and settings are not touched from the worker thread
    work_folder = settings.work_folder

    def build():
        overviews = pushset.Overviews(client)
        component = overviews.by_id(b.design_id).components.get(b.component_id)
        if component is None:
            raise sync.SyncError(f"{b.component_ref} is no longer in {b.design_ref} on the server")
        manifest = sync.Manifest.load(work_folder, client.base_url)
        try:
            ecos = client.staff_open_ecos()
        except Exception:  # the ECO list is a convenience: pushing works without it
            ecos = []
        return manifest, pushset.plan_set(path, component, manifest, overviews, lambda p: refs_by_path.get(docs.path_key(p))), ecos

    built = run_call(parent, build)
    if built is None:
        return None
    manifest, pset, ecos = built
    if pset.problems:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", "Cannot push yet:\n\n" + "\n".join(pset.problems))
        return None
    if not pset.ready:
        return _upload_only(settings, parent, client, pset, b)
    return _run_push(settings, parent, client, manifest, pset, ecos)


@guarded
def push_design(settings: config.Settings, parent, design_id: int) -> list[pushset.SetResult] | None:
    """Push everything in a design whose local file changed: saves the open documents involved, then one Push dialog for the lot."""
    client = make_client(settings, parent)
    if client is None:
        return None
    try:
        manifest = sync.Manifest.load(settings.work_folder, client.base_url)
    except (sync.SyncError, OSError) as exc:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", str(exc))
        return None
    raw = run_call(parent, client.staff_design_overview, design_id)
    if raw is None:
        return None
    overview = model.DesignOverview.parse(raw)
    # Open documents with unsaved edits are saved first, so the file on disk is what gets pushed
    saved_docs = []
    try:
        for entry in manifest.entries.values():
            if entry.design_ref != overview.ref:
                continue
            doc = docs.loaded_document(manifest.workdir / entry.path)
            if doc is not None:
                docs.save(doc)
                saved_docs.append(doc)
        for doc in saved_docs:
            docs.save_linked_changes(doc)
    except (ValueError, RuntimeError, OSError) as exc:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", str(exc))
        return None
    changed = pushset.changed_entries(overview, manifest)
    if not changed:
        QtWidgets.QMessageBox.information(parent, "DesignTrace", f"Nothing changed in {overview.ref} since it was last pulled or pushed.")
        return None
    refs_by_path: dict[str, list] = {}
    for doc in saved_docs:
        refs_by_path.update(docs.reference_map(doc))   # read here: FreeCAD documents are not touched from the worker thread

    def build():
        overviews = pushset.Overviews(client)
        found = []
        for path, comp in changed:
            fresh = overviews.by_id(design_id).components.get(comp.id)
            if fresh is not None:
                found.append((path, fresh))
        roots, skipped = pushset.split_blocked(found)
        try:
            ecos = client.staff_open_ecos()
        except Exception:  # the ECO list is a convenience
            ecos = []
        planned = pushset.plan_many(roots, manifest, overviews, lambda p: refs_by_path.get(docs.path_key(p)))
        planned.warnings = skipped + planned.warnings
        return planned, ecos

    built = run_call(parent, build)
    if built is None:
        return None
    pset, ecos = built
    if pset.problems:
        QtWidgets.QMessageBox.warning(parent, "DesignTrace", "Cannot push yet:\n\n" + "\n".join(pset.problems))
        return None
    if not pset.ready:
        why = "\n\n" + "\n".join(pset.warnings) if pset.warnings else ""
        QtWidgets.QMessageBox.information(parent, "DesignTrace", f"Nothing to push in {overview.ref}: the changed files are already on the server." + why)
        return None
    return _run_push(settings, parent, client, manifest, pset, ecos, f"Push changes in {overview.ref}")
