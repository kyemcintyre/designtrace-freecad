# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Read-only browser dock: the server's designs, and the component tree of the one you pick.

Network calls run on the GUI thread behind a wait cursor (the client times out after 30 s).
"""

from __future__ import annotations

from PySide import QtCore, QtGui, QtWidgets  # FreeCAD's PySide shim

import functools

from pathlib import Path

from . import api, config, docs, downloads, errors, links, model, status, sync, ui_worker, worker

ITEM_DATA = QtCore.Qt.ItemDataRole.UserRole
ITEM_KIND = QtCore.Qt.ItemDataRole.UserRole + 1  # "component" or "revision"
ITEM_COMPONENT = QtCore.Qt.ItemDataRole.UserRole + 2  # a revision item's component id
PAGE_SIZE = 50


def _guarded(method):
    """A slot never raises into Qt: whatever goes wrong is said in the panel (the unexpected ones are also logged)."""
    @functools.wraps(method)
    def wrapper(self):  # only self: Qt's clicked(bool) must not pass its flag on to slots that take nothing
        try:
            return method(self)
        except Exception as exc:
            errors.log_unexpected(exc)
            if not getattr(self, "_quiet", False):   # the timed refresh stays silent
                self.say(errors.describe(exc), error=True)
            return None
    return wrapper


class BrowserPanel(QtWidgets.QWidget):
    def __init__(self, settings: config.Settings | None = None, parent=None):
        super().__init__(parent)
        self.settings = settings or config.Settings()
        self._designs: list[model.DesignSummary] = []
        self._page = 0
        self._query = ""
        self._warn_brush = QtGui.QBrush(QtGui.QColor("#c26a00"))
        self._quiet = False   # set during the timed refresh: a failure leaves the screen alone instead of showing an error
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self.auto_refresh)
        self.apply_refresh_interval()

        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search designs (DSN, name, customer, part number)")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.reload_designs)
        refresh = QtWidgets.QToolButton()
        refresh.setText("Refresh")
        refresh.clicked.connect(self.refresh)
        settings_button = QtWidgets.QToolButton()
        settings_button.setText("Settings")
        settings_button.clicked.connect(self.open_settings)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(refresh)
        top.addWidget(settings_button)

        self.design_tree = QtWidgets.QTreeWidget()
        self.design_tree.setHeaderLabels(["Design", "Customer", "State", "Updated"])
        self.design_tree.setRootIsDecorated(False)
        self.design_tree.itemSelectionChanged.connect(self.design_selected)
        self.design_tree.itemSelectionChanged.connect(self.update_buttons)   # "Open in Dolibarr" works on a design too
        self.more_button = QtWidgets.QPushButton("Load more designs")
        self.more_button.clicked.connect(self.load_more)
        self.more_button.hide()
        top_box = QtWidgets.QWidget()
        top_layout = QtWidgets.QVBoxLayout(top_box)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.addWidget(self.design_tree)
        top_layout.addWidget(self.more_button)

        self.component_tree = QtWidgets.QTreeWidget()
        self.component_tree.setHeaderLabels(["Component", "Type", "State", "Local", "Released"])
        self.component_tree.setAlternatingRowColors(True)
        self.component_tree.itemSelectionChanged.connect(self.update_buttons)
        self.pull_button = QtWidgets.QPushButton("Pull && open")
        self.pull_button.setToolTip("Download the selected component or revision, and everything it pins, and open it")
        self.pull_button.clicked.connect(self.pull_selected)
        self.pull_button.setEnabled(False)
        bottom_box = QtWidgets.QWidget()
        bottom_layout = QtWidgets.QVBoxLayout(bottom_box)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.addWidget(self.component_tree)
        bottom_layout.addWidget(self.pull_button)
        self.open_button = QtWidgets.QPushButton("Open in Dolibarr")
        self.open_button.setToolTip("Open the selected revision, component or design in your web browser")
        self.open_button.clicked.connect(self.open_selected)
        self.download_button = QtWidgets.QPushButton("Download presentation files...")
        self.download_button.setToolTip("Save the STEP, STL, 3MF and PDF files of the selected revision to a folder you choose")
        self.download_button.clicked.connect(self.download_selected)
        files_row = QtWidgets.QHBoxLayout()
        for button in (self.open_button, self.download_button):
            button.setEnabled(False)
            files_row.addWidget(button)
        bottom_layout.addLayout(files_row)
        for tree in (self.design_tree, self.component_tree):
            tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
            tree.customContextMenuRequested.connect(lambda pos, t=tree: self.show_menu(t, pos))
        self.submit_button = QtWidgets.QPushButton("Submit for review")
        self.release_button = QtWidgets.QPushButton("Release...")
        self.compare_button = QtWidgets.QPushButton("Compare")
        self.ack_button = QtWidgets.QPushButton("No change needed...")
        self.insert_button = QtWidgets.QPushButton("Insert into assembly")
        self.insert_button.setToolTip("Pull the selected part or assembly and link it into the open assembly, pinned to this revision")
        self.insert_button.clicked.connect(self.insert_selected)
        self.push_all_button = QtWidgets.QPushButton("Push changes...")
        self.push_all_button.setToolTip("Push everything in the selected design whose local file changed, in one go")
        self.push_all_button.clicked.connect(self.push_design_changes)
        self.files_button = QtWidgets.QPushButton("Files...")
        self.files_button.setToolTip("See, upload, replace, delete and preview the files of the selected revision")
        self.files_button.clicked.connect(self.files_selected)
        self.submit_button.setToolTip("Send the Draft revision of the selected component for review")
        self.release_button.setToolTip("Release the revision that is in review (needs the release right)")
        self.compare_button.setToolTip("Files of the selected revision against the one before it (or the latest two revisions)")
        self.ack_button.setToolTip("Say the links flagged 'needs update' are fine with the newer child revision, with a note")
        self.submit_button.clicked.connect(self.submit_selected)
        self.release_button.clicked.connect(self.release_selected)
        self.compare_button.clicked.connect(self.compare_selected)
        self.ack_button.clicked.connect(self.acknowledge_selected)
        workflow = QtWidgets.QHBoxLayout()
        more = QtWidgets.QHBoxLayout()
        for button, row in ((self.submit_button, workflow), (self.release_button, workflow), (self.compare_button, workflow), (self.ack_button, workflow),
                            (self.files_button, more), (self.insert_button, more), (self.push_all_button, more)):
            button.setEnabled(False)
            row.addWidget(button)
        bottom_layout.addLayout(workflow)
        bottom_layout.addLayout(more)
        self._overview: model.DesignOverview | None = None
        self._manifest: sync.Manifest | None = None

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        splitter.addWidget(top_box)
        splitter.addWidget(bottom_box)
        splitter.setStretchFactor(1, 2)

        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.status)

        self.refresh()

    # -- helpers ------------------------------------------------------------------------------

    def _client(self) -> api.Client | None:
        key = self.settings.get_api_key()
        if not self.settings.url or not key:
            if self._quiet:
                return None
            self.say("Not connected. Open Settings to add the server address and your API key.", error=True)
            return None
        try:
            return api.Client(self.settings.url, key)
        except ValueError as exc:
            self.say(str(exc), error=True)
            return None

    def say(self, text: str, error: bool = False) -> None:
        self.status.setStyleSheet("color: #b00020;" if error else "")
        self.status.setText(text)

    def _call(self, func, *args, **kwargs):
        """Run a client call on a worker thread behind a wait cursor; return None (and say why) when it fails."""
        try:
            return ui_worker.run(functools.partial(func, *args, **kwargs))
        except api.ApiError as exc:
            if not self._quiet:
                self.say(str(exc), error=True)
            return None

    def _design_item(self, d: model.DesignSummary) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([d.title, d.customer, ", ".join(d.badges), d.updated_text])
        item.setData(0, ITEM_DATA, d.id)
        item.setToolTip(0, f"{d.parts} parts, {d.assemblies} assemblies, {d.drawings} drawings")
        if d.needs_action:
            item.setForeground(2, self._warn_brush)
        return item

    # -- actions ------------------------------------------------------------------------------

    def open_settings(self) -> None:
        from .ui_settings import SettingsDialog

        if SettingsDialog(self.settings, self).exec():
            self.apply_refresh_interval()
            self.refresh()

    def apply_refresh_interval(self) -> None:
        """(Re)start the timer from the setting; 0 stops it."""
        minutes = self.settings.refresh_minutes
        if minutes:
            self._timer.start(minutes * 60 * 1000)
        else:
            self._timer.stop()

    def auto_refresh(self) -> None:
        """The timer's tick: reload quietly, keeping the selection. Skipped while the panel is hidden, not set up, a call to the server
        is in progress (its event loop lets timers fire) or a dialog is open."""
        if not self.isVisible() or not self.settings.url or ui_worker.is_running() or QtWidgets.QApplication.activeModalWidget() is not None:
            return
        self._quiet = True
        try:
            self.refresh_keep()
        finally:
            self._quiet = False

    @_guarded
    def refresh(self) -> None:
        self.reload_designs()

    def refresh_keep(self, select_design_id: int | None = None) -> None:
        """Reload the design list after something changed on the server (a design or document was created, a push went through),
        keeping the open design and the selected component. `select_design_id` opens that design instead, e.g. one just created.
        Takes an argument, so it is guarded here (`_guarded` is for slots that take only self)."""
        try:
            self._refresh_keep(select_design_id)
        except Exception as exc:
            errors.log_unexpected(exc)
            if not self._quiet:
                self.say(errors.describe(exc), error=True)

    def _refresh_keep(self, select_design_id: int | None) -> None:
        items = self.design_tree.selectedItems()
        if select_design_id is not None:
            design_id = select_design_id
        elif items:
            design_id = int(items[0].data(0, ITEM_DATA))
        else:
            design_id = self._overview.id if self._overview is not None else None   # an open design that is not on the list's first page
        keep = self._selection()
        self.reload_designs()
        if design_id is None:
            return
        found = next((self.design_tree.topLevelItem(i) for i in range(self.design_tree.topLevelItemCount())
                      if int(self.design_tree.topLevelItem(i).data(0, ITEM_DATA)) == design_id), None)
        if found is not None:
            self.design_tree.setCurrentItem(found)   # shows its overview
        else:                                        # not on the first page of the list: show it anyway
            client = self._client()
            raw = self._call(client.staff_design_overview, design_id) if client else None
            if raw is not None:
                self.show_overview(model.DesignOverview.parse(raw))
        if keep and self._overview is not None:
            self._select_component(keep[0], keep[1])

    def _select_component(self, component_id: int, revision_id: int | None = None) -> None:
        """Select the component's row, or its revision's row when that one is given and still listed."""
        found = None
        it = QtWidgets.QTreeWidgetItemIterator(self.component_tree)
        while it.value():
            item = it.value()
            kind = item.data(0, ITEM_KIND)
            if kind == "component" and int(item.data(0, ITEM_DATA)) == component_id and found is None:
                found = item
            elif revision_id is not None and kind == "revision" and int(item.data(0, ITEM_DATA)) == revision_id \
                    and int(item.data(0, ITEM_COMPONENT)) == component_id:
                found = item
                break
            it += 1
        if found is not None:
            self.component_tree.setCurrentItem(found)

    @_guarded
    def reload_designs(self) -> None:
        if not self._quiet:   # the timed refresh keeps the search that was submitted, not text still being typed
            self._query = self.search.text().strip()
        first = None
        if self._quiet:   # timed refresh: fetch before clearing, so a server that is down leaves the list as it was
            client = self._client()
            first = self._call(client.staff_designs, self._query, 0, PAGE_SIZE, sort="updated") if client else None
            if first is None:
                return
        self._page = 0
        self._designs = []
        self.design_tree.clear()
        self.component_tree.clear()
        self._overview = None
        self.more_button.hide()
        self._load_page(first)

    @_guarded
    def load_more(self) -> None:
        self._page += 1
        self._load_page()

    def _load_page(self, raw: dict | None = None) -> None:
        if raw is None:
            client = self._client()
            if client is None:
                return
            raw = self._call(client.staff_designs, self._query, self._page, PAGE_SIZE, sort="updated")  # most recently changed first
            if raw is None:
                return
        page = model.DesignPage.parse(raw)
        self._designs += page.items
        for d in page.items:
            self.design_tree.addTopLevelItem(self._design_item(d))
        for col in range(4):
            self.design_tree.resizeColumnToContents(col)
        self.more_button.setVisible(page.has_more)
        self.say(f"{len(self._designs)} of {page.total} designs")

    @_guarded
    def design_selected(self) -> None:
        items = self.design_tree.selectedItems()
        self.component_tree.clear()
        self._overview = None
        if not items:
            return
        client = self._client()
        if client is None:
            return
        raw = self._call(client.staff_design_overview, items[0].data(0, ITEM_DATA))
        if raw is None:
            return
        self.show_overview(model.DesignOverview.parse(raw))

    def show_overview(self, overview: model.DesignOverview) -> None:
        self._overview = overview
        self._manifest = self._load_manifest()
        if overview.too_old:
            self.say(model.OLD_SERVER_MESSAGE, error=True)
        stack: list[QtWidgets.QTreeWidgetItem] = []
        count = 0
        for depth, comp, link in overview.walk():
            parent = stack[depth - 1] if depth else self.component_tree.invisibleRootItem()
            item = self._component_item(comp, link)
            parent.addChild(item)
            del stack[depth:]
            stack.append(item)
            count += 1
        # Components nothing uses and no root reaches (should not happen) are still listed
        for comp in overview.unreachable():
            self.component_tree.invisibleRootItem().addChild(self._component_item(comp, ""))
            count += 1
        self.component_tree.collapseAll()  # starts collapsed: the top-level components, open the ones you want
        for col in range(4):
            self.component_tree.resizeColumnToContents(col)
        if not overview.too_old:
            self.say(f"{overview.ref}: {count} components")

    def _component_item(self, comp: model.ComponentInfo, link: str) -> QtWidgets.QTreeWidgetItem:
        title = f"{link}: {comp.title}" if link else comp.title
        local = status.local_status(comp, self._manifest) if self._manifest is not None else status.Status("")
        item = QtWidgets.QTreeWidgetItem([title, comp.type_label, ", ".join(comp.badges), local.state if local.state != status.IN_SYNC else "in sync", comp.updated_text])
        item.setToolTip(3, local.detail)
        item.setToolTip(4, "When its newest released revision was released (drafts are not dated)")
        if local.needs_attention:
            item.setForeground(3, self._warn_brush)
        item.setData(0, ITEM_DATA, comp.id)
        item.setData(0, ITEM_KIND, "component")
        if comp.external:
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setToolTip(0, f"Belongs to {comp.design_ref}")
        if comp.flag:
            item.setForeground(2, self._warn_brush)
            item.setToolTip(2, comp.flag_label)
        for rev in reversed(comp.revisions):
            rev_item = QtWidgets.QTreeWidgetItem([f"Rev {rev.rev}", "revision", ", ".join(rev.badges), "", rev.released_text])
            if rev.released_text:
                rev_item.setToolTip(4, "Released")
            rev_item.setData(0, ITEM_DATA, rev.id)
            rev_item.setData(0, ITEM_KIND, "revision")
            rev_item.setData(0, ITEM_COMPONENT, comp.id)
            for f in rev.files:
                rev_item.addChild(QtWidgets.QTreeWidgetItem([f.filename, f.role_label, model.human_size(f.size)]))
            item.addChild(rev_item)
        return item

    # -- pull ---------------------------------------------------------------------------------

    def _load_manifest(self) -> sync.Manifest | None:
        try:
            return sync.Manifest.load(self.settings.work_folder, self.settings.url)
        except (sync.SyncError, OSError):
            return None

    @_guarded
    def update_buttons(self) -> None:
        items = self.component_tree.selectedItems()
        self.pull_button.setEnabled(bool(items) and items[0].data(0, ITEM_KIND) in ("component", "revision"))
        self.open_button.setEnabled(self._web_target() is not None)
        self.download_button.setEnabled(self._download_target()[1] is not None)
        comp = self._selected_component()
        open_rev = comp.open_revision if comp else None
        self.submit_button.setEnabled(bool(open_rev and open_rev.status == 0 and not comp.external))
        self.release_button.setEnabled(bool(open_rev and open_rev.status == 1 and not comp.external))
        self.compare_button.setEnabled(bool(comp and len(comp.revisions) > 1))
        self.ack_button.setEnabled(bool(comp and self._overview and not comp.external and status.stale_links(self._overview, comp)))
        self.files_button.setEnabled(self._files_revision() is not None)
        self.insert_button.setEnabled(bool(comp) and not comp.external and links.component_type(comp.ref) != "drawing")
        self.push_all_button.setEnabled(self._overview is not None)

    def _files_revision(self) -> model.RevisionInfo | None:
        """The revision the Files dialog shows: the selected one, else the component's open (or latest) one."""
        comp = self._selected_component()
        if comp is None or not comp.revisions:
            return None
        picked = self._selection()
        if picked and picked[1] is not None:
            return next((r for r in comp.revisions if r.id == picked[1]), None)
        return comp.open_revision or comp.revisions[-1]

    # -- open in Dolibarr, download presentation files ---------------------------------------

    def _download_target(self) -> tuple[model.ComponentInfo | None, model.RevisionInfo | None]:
        """The component and revision whose files to download: the selected revision, or the component's default one."""
        comp = self._selected_component()
        picked = self._selection()
        if comp is None or picked is None:
            return None, None
        return comp, (comp.revision(picked[1]) if picked[1] else comp.default_revision())

    def _web_target(self, tree=None) -> tuple[str, int] | None:
        """(kind, id) of what to open: the clicked tree's selection (components tree first)."""
        if tree is not self.design_tree:
            picked = self._selection()
            if picked is not None:
                return ("revision", picked[1]) if picked[1] else ("component", picked[0])
        items = self.design_tree.selectedItems()
        if tree is not self.component_tree and items:
            return "design", int(items[0].data(0, ITEM_DATA))
        return None

    def show_menu(self, tree, pos) -> None:
        item = tree.itemAt(pos)
        if item is None:
            return
        tree.setCurrentItem(item)
        menu = QtWidgets.QMenu(self)
        target = self._web_target(tree)
        if target is not None:
            open_action = menu.addAction(f"Open {target[0]} in Dolibarr")
            open_action.triggered.connect(lambda: self.open_selected(tree))
        if tree is self.component_tree and self.download_button.isEnabled():
            menu.addAction("Download presentation files...").triggered.connect(self.download_selected)
        if not menu.isEmpty():
            menu.exec(tree.viewport().mapToGlobal(pos))

    def open_selected(self, tree=None) -> None:
        try:
            if not self.settings.url:
                self.say("Not connected. Open Settings to add the server address.", error=True)
                return
            target = self._web_target(tree if isinstance(tree, QtWidgets.QTreeWidget) else None)
            if target is None:
                return
            url = downloads.dolibarr_url(api.normalise_url(self.settings.url), *target)
            if not QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)):
                self.say(f"Could not open your web browser. The address is {url}", error=True)
        except Exception as exc:
            errors.log_unexpected(exc)
            self.say(errors.describe(exc), error=True)

    @_guarded
    def download_selected(self) -> None:
        comp, rev = self._download_target()
        client = self._client()
        if comp is None or rev is None or client is None:
            return
        files = downloads.presentation_files(rev)
        if not files:
            self.say(f"{rev.ref} has no presentation files (STEP, STL, 3MF, PDF).", error=True)
            return
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, f"Save {len(files)} file(s) of {rev.ref} to", self.settings.download_folder)
        if not folder:
            return
        self.settings.download_folder = folder
        progress = QtWidgets.QProgressDialog("Downloading...", "", 0, max(1, len(files)), self)
        progress.setCancelButton(None)
        progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        progress.show()

        def tick(done: int, total: int, name: str) -> None:
            progress.setMaximum(max(1, total))
            progress.setValue(done)
            progress.setLabelText(f"Downloading {name}" if name else "Done")

        try:
            result = ui_worker.run(lambda: downloads.download_files(
                client, files, folder, lambda done, total, name: worker.post_gui(tick, done, total, name)))
        finally:
            progress.close()
        self.say(f"{rev.ref} to {folder}\n" + result.summary(), error=not result.ok)

    def _selected_component(self) -> model.ComponentInfo | None:
        picked = self._selection()
        if picked is None or self._overview is None:
            return None
        return self._overview.components.get(picked[0])

    # -- revision workflow --------------------------------------------------------------------

    def _reload_overview(self) -> None:
        """Fetch the selected design's overview again and show it, keeping the selected component selected."""
        keep = self._selection()
        self.design_selected()
        if keep and self._overview is not None:
            self._select_component(keep[0], keep[1])

    def _confirm(self, title: str, text: str) -> bool:
        button = QtWidgets.QMessageBox.question(self, title, text, QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                                                QtWidgets.QMessageBox.StandardButton.No)
        return button == QtWidgets.QMessageBox.StandardButton.Yes

    @_guarded
    def submit_selected(self) -> None:
        comp, client = self._selected_component(), self._client()
        rev = comp.open_revision if comp else None
        if not (comp and rev and client and rev.status == 0):
            return
        if not self._confirm("Submit for review", f"Send {rev.ref} ({comp.label}) for review?"):
            return
        if self._call(client.submit_revision, rev.id) is not None:
            self._reload_overview()
            self.say(f"{rev.ref} is now In review")

    @_guarded
    def release_selected(self) -> None:
        comp, client = self._selected_component(), self._client()
        rev = comp.open_revision if comp else None
        if not (comp and rev and client and rev.status == 1):
            return
        if not self._confirm("Release", f"Release {rev.ref} ({comp.label})?\n\nA released revision is read-only. Parents that link to an older revision "
                                        "of this component will be flagged 'needs update'."):
            return
        if self._call(client.release_revision, rev.id) is not None:
            self._reload_overview()
            self.say(f"{rev.ref} is released")

    @_guarded
    def compare_selected(self) -> None:
        comp, client = self._selected_component(), self._client()
        if not (comp and client):
            return
        picked = self._selection()
        older = newer = 0
        if picked and picked[1] is not None:
            ids = [r.id for r in comp.revisions]
            newer = picked[1]
            older = ids[ids.index(newer) - 1] if ids.index(newer) > 0 else 0
        raw = self._call(client.compare_component, comp.id, older, newer)
        if raw is None:
            return
        from .ui_compare import CompareDialog

        CompareDialog(comp, raw, self).exec()

    @_guarded
    def push_design_changes(self) -> None:
        if self._overview is None:
            return
        from .ui_create import push_design

        if push_design(self.settings, self, self._overview.id) is not None:
            self._reload_overview()

    @_guarded
    def files_selected(self) -> None:
        comp, client, rev = self._selected_component(), self._client(), self._files_revision()
        if not (comp and client and rev) or self._overview is None:
            return
        design_id = self._overview.id
        rev_id = rev.id

        def reload():
            raw = self._call(client.staff_design_overview, design_id)
            if raw is None:
                return None
            fresh = model.DesignOverview.parse(raw)
            comp2 = fresh.components.get(comp.id)
            return next((r for r in comp2.revisions if r.id == rev_id), None) if comp2 else None

        from .ui_files import FilesDialog

        FilesDialog(client, comp.ref, rev, reload, self).exec()
        self._reload_overview()

    @_guarded
    def acknowledge_selected(self) -> None:
        comp, client = self._selected_component(), self._client()
        if not (comp and client and self._overview):
            return
        stale = status.stale_links(self._overview, comp)
        if not stale:
            return
        labels = [f"{s.child.ref}: pinned {s.pinned.rev if s.pinned else '?'}, now {s.newest.rev}" for s in stale]
        label, ok = QtWidgets.QInputDialog.getItem(self, "No change needed", f"{comp.ref} links to a newer revision of:", labels, 0, False)
        if not ok:
            return
        chosen = stale[labels.index(label)]
        note, ok = QtWidgets.QInputDialog.getMultiLineText(self, "No change needed", "Why is no change needed? (kept on the link)")
        if not ok or not note.strip():
            return
        if self._call(client.acknowledge_link, chosen.link_id, note.strip()) is not None:
            self._reload_overview()
            self.say(f"{comp.ref}: {chosen.child.ref} {chosen.newest.rev} acknowledged")

    def _selection(self) -> tuple[int, int | None] | None:
        """(component id, revision id or None for the default one) of the selected row."""
        items = self.component_tree.selectedItems()
        if not items:
            return None
        item = items[0]
        if item.data(0, ITEM_KIND) == "revision":
            return int(item.data(0, ITEM_COMPONENT)), int(item.data(0, ITEM_DATA))
        if item.data(0, ITEM_KIND) == "component":
            return int(item.data(0, ITEM_DATA)), None
        return None

    @staticmethod
    def _open_files() -> dict[str, str]:
        """Files of the documents open in FreeCAD: normalised path -> document label."""
        import os

        import FreeCAD

        return {os.path.normcase(os.path.realpath(d.FileName)): d.Label for d in FreeCAD.listDocuments().values() if d.FileName}

    @_guarded
    def pull_selected(self) -> None:
        self._pull()

    @_guarded
    def insert_selected(self) -> None:
        """Pull the selected component (the selected revision) and add it to the open assembly as a link: the push then pins that revision."""
        doc = docs.active_document()
        b = docs.read_binding(doc) if doc is not None else None
        picked = self._selection()
        if b is None or links.component_type(b.component_ref) != "assembly":
            self.say("Open the assembly (a DesignTrace document) you want to insert into first.", error=True)
            return
        if picked is None or picked[0] == b.component_id:
            self.say("Select another component to insert.", error=True)
            return
        comp = self._selected_component()
        if comp is None or links.component_type(comp.ref) == "drawing":
            self.say("Only parts and assemblies can be inserted into an assembly.", error=True)
            return
        self._pull(after=lambda path: self._insert_into(doc, path))

    def _insert_into(self, doc, path) -> None:
        try:
            docs.insert_link(doc, path)
        except (ValueError, RuntimeError, ReferenceError) as exc:   # the assembly may have been closed while the pull ran
            self.say(str(exc), error=True)
            return
        self.say(f"Linked {Path(path).name} into {doc.Label}. Push {doc.Label} to pin this revision.")

    def _pull(self, after=None) -> None:
        import os

        picked = self._selection()
        client = self._client()
        if picked is None or client is None or self._overview is None:
            return
        try:
            manifest = sync.Manifest.load(self.settings.work_folder, client.base_url)
            plan = sync.plan_pull(self._overview, picked[0], picked[1], self.settings.work_folder, manifest)
        except sync.SyncError as exc:
            self.say(str(exc), error=True)
            return
        if not plan.of(sync.DOWNLOAD, sync.CURRENT, sync.CONFLICT):
            self.say("Nothing to pull: " + "; ".join(i.reason for i in plan.items) if plan.items else "Nothing to pull", error=True)
            return
        replace = False
        if plan.conflicts:
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
            box.setWindowTitle("DesignTrace")
            box.setText("These files here differ from the server's:")
            box.setInformativeText("\n".join(f"{i.path.name}: {i.reason}" for i in plan.conflicts))
            replace_button = box.addButton("Replace (keep my copy as a backup)", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Skip these files", QtWidgets.QMessageBox.ButtonRole.RejectRole)
            cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is cancel:
                return
            replace = box.clickedButton() is replace_button
        writing = [i.path for i in plan.downloads] + ([i.path for i in plan.conflicts if i.replaceable] if replace else [])
        try:
            open_now = self._open_files()
        except ImportError:
            open_now = {}
        busy = [open_now[os.path.normcase(os.path.realpath(p))] for p in writing if os.path.normcase(os.path.realpath(p)) in open_now]
        if busy:
            QtWidgets.QMessageBox.warning(self, "DesignTrace", "Close these documents first, then pull again:\n" + "\n".join(busy))
            return
        self._run_pull(plan, client, manifest, replace, after)

    def _run_pull(self, plan: sync.PullPlan, client: api.Client, manifest: sync.Manifest, replace: bool, after=None) -> None:
        progress = QtWidgets.QProgressDialog("Pulling...", "", 0, max(1, len(plan.downloads) + len(plan.conflicts)), self)
        progress.setCancelButton(None)
        progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        progress.show()

        def tick(done: int, total: int, name: str) -> None:
            progress.setMaximum(max(1, total))
            progress.setValue(done)
            progress.setLabelText(f"Pulling {name}" if name else "Done")

        def pull():
            # runs on the worker thread: the dialog is only touched through the GUI thread
            return sync.execute_pull(plan, client, manifest, replace_conflicts=replace,
                                     progress=lambda done, total, name: worker.post_gui(tick, done, total, name))

        try:
            result = ui_worker.run(pull)
        finally:
            progress.close()
        lines = [f"{len(result.downloaded)} downloaded, {len(result.current)} already up to date"]
        if result.replaced:
            lines.append(f"{len(result.replaced)} replaced (your versions kept as .local-* backups)")
        if result.skipped:
            lines.append(f"{len(result.skipped)} skipped: " + ", ".join(i.path.name for i in result.skipped if i.path))
        if plan.of(sync.NO_SOURCE):
            lines.append("No source file on: " + ", ".join(i.component.ref for i in plan.of(sync.NO_SOURCE)))
        lines += [f"{i.file.filename if i.file else i.component.ref}: {msg}" for i, msg in result.errors]
        lines += [f"{i.component.ref}: {i.reason}" for i in plan.problems]
        lines += [f"warning: {w}" for w in plan.warnings]
        self.say("\n".join(lines), error=not result.ok)
        roots = plan.root_paths()
        if roots and result.ok and roots[0].exists():
            if after is not None:
                after(roots[0])
                return
            try:
                import FreeCAD

                FreeCAD.openDocument(str(roots[0]))
            except ImportError:
                pass
