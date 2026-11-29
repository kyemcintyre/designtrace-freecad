# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only browser dock: the server's designs, and the component tree of the one you pick.

Network calls run on the GUI thread behind a wait cursor (the client times out after 30 s).
"""

from __future__ import annotations

from PySide import QtCore, QtGui, QtWidgets  # FreeCAD's PySide shim

from . import api, config, model

ITEM_DATA = QtCore.Qt.ItemDataRole.UserRole
PAGE_SIZE = 50


class BrowserPanel(QtWidgets.QWidget):
    def __init__(self, settings: config.Settings | None = None, parent=None):
        super().__init__(parent)
        self.settings = settings or config.Settings()
        self._designs: list[model.DesignSummary] = []
        self._page = 0
        self._query = ""
        self._warn_brush = QtGui.QBrush(QtGui.QColor("#c26a00"))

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
        self.design_tree.setHeaderLabels(["Design", "Customer", "State"])
        self.design_tree.setRootIsDecorated(False)
        self.design_tree.itemSelectionChanged.connect(self.design_selected)
        self.more_button = QtWidgets.QPushButton("Load more designs")
        self.more_button.clicked.connect(self.load_more)
        self.more_button.hide()
        top_box = QtWidgets.QWidget()
        top_layout = QtWidgets.QVBoxLayout(top_box)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.addWidget(self.design_tree)
        top_layout.addWidget(self.more_button)

        self.component_tree = QtWidgets.QTreeWidget()
        self.component_tree.setHeaderLabels(["Component", "Type", "State"])
        self.component_tree.setAlternatingRowColors(True)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        splitter.addWidget(top_box)
        splitter.addWidget(self.component_tree)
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
        """Run a client call behind a wait cursor; return None (and say why) when it fails."""
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            return func(*args, **kwargs)
        except api.ApiError as exc:
            self.say(str(exc), error=True)
            return None
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _design_item(self, d: model.DesignSummary) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([d.title, d.customer, ", ".join(d.badges)])
        item.setData(0, ITEM_DATA, d.id)
        item.setToolTip(0, f"{d.parts} parts, {d.assemblies} assemblies, {d.drawings} drawings")
        if d.needs_action:
            item.setForeground(2, self._warn_brush)
        return item

    # -- actions ------------------------------------------------------------------------------

    def open_settings(self) -> None:
        from .ui_settings import SettingsDialog

        if SettingsDialog(self.settings, self).exec():
            self.refresh()

    def refresh(self) -> None:
        self.reload_designs()

    def reload_designs(self) -> None:
        self._query = self.search.text().strip()
        self._page = 0
        self._designs = []
        self.design_tree.clear()
        self.component_tree.clear()
        self.more_button.hide()
        self._load_page()

    def load_more(self) -> None:
        self._page += 1
        self._load_page()

    def _load_page(self) -> None:
        client = self._client()
        if client is None:
            return
        raw = self._call(client.staff_designs, self._query, self._page, PAGE_SIZE)
        if raw is None:
            return
        page = model.DesignPage.parse(raw)
        self._designs += page.items
        for d in page.items:
            self.design_tree.addTopLevelItem(self._design_item(d))
        for col in range(3):
            self.design_tree.resizeColumnToContents(col)
        self.more_button.setVisible(page.has_more)
        self.say(f"{len(self._designs)} of {page.total} designs")

    def design_selected(self) -> None:
        items = self.design_tree.selectedItems()
        self.component_tree.clear()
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
        self.component_tree.expandAll()
        for col in range(3):
            self.component_tree.resizeColumnToContents(col)
        self.say(f"{overview.ref}: {count} components")

    def _component_item(self, comp: model.ComponentInfo, link: str) -> QtWidgets.QTreeWidgetItem:
        title = f"{link}: {comp.title}" if link else comp.title
        item = QtWidgets.QTreeWidgetItem([title, comp.type_label, ", ".join(comp.badges)])
        item.setData(0, ITEM_DATA, comp.id)
        if comp.external:
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setToolTip(0, f"Belongs to {comp.design_ref}")
        if comp.flag:
            item.setForeground(2, self._warn_brush)
            item.setToolTip(2, comp.flag_label)
        for rev in reversed(comp.revisions):
            rev_item = QtWidgets.QTreeWidgetItem([f"Rev {rev.rev}", "revision", ", ".join(rev.badges)])
            rev_item.setData(0, ITEM_DATA, rev.id)
            for f in rev.files:
                rev_item.addChild(QtWidgets.QTreeWidgetItem([f.filename, f.role_label, model.human_size(f.size)]))
            item.addChild(rev_item)
        return item
