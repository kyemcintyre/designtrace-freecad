# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Settings dialog: server address, API key, and a connection test. Needs FreeCAD's Qt."""

from __future__ import annotations

from PySide import QtCore, QtWidgets  # FreeCAD's PySide shim

from . import api, config, ui_worker


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, settings: config.Settings | None = None, parent=None):
        super().__init__(parent)
        self.settings = settings or config.Settings()
        self.setWindowTitle("DesignTrace settings")
        self.setMinimumWidth(480)

        self.url_edit = QtWidgets.QLineEdit(self.settings.url)
        self.url_edit.setPlaceholderText("https://dolibarr.example.com")
        self.folder_edit = QtWidgets.QLineEdit(self.settings.work_folder)
        browse = QtWidgets.QPushButton("Browse...")
        browse.clicked.connect(self.browse_folder)
        folder_row = QtWidgets.QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        self.key_edit = QtWidgets.QLineEdit()
        self.key_edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.key_note = QtWidgets.QLabel()
        self.key_note.setWordWrap(True)
        self.plain_check = QtWidgets.QCheckBox("Store the key in plain text in FreeCAD's settings (not recommended)")
        self.plain_check.setChecked(self.settings.plaintext_allowed)
        self.hardware_check = QtWidgets.QCheckBox("Include hardware (parts linked from another folder) in pushed STEP, STL and 3MF files")
        self.hardware_check.setChecked(self.settings.include_hardware)
        self.refresh_combo = QtWidgets.QComboBox()
        self.refresh_combo.addItem("Never", 0)
        for minutes in config.Settings.REFRESH_CHOICES:
            self.refresh_combo.addItem(f"Every {minutes} minutes", minutes)
        self.refresh_combo.setCurrentIndex(max(0, self.refresh_combo.findData(self.settings.refresh_minutes)))
        self.result = QtWidgets.QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setMaximumHeight(110)

        form = QtWidgets.QFormLayout()
        form.addRow("Server address", self.url_edit)
        form.addRow("Work folder", folder_row)
        form.addRow("API key", self.key_edit)
        form.addRow("", self.key_note)
        form.addRow("", self.plain_check)
        form.addRow("", self.hardware_check)
        form.addRow("Check for changes", self.refresh_combo)

        self.test_button = QtWidgets.QPushButton("Test connection")
        self.test_button.clicked.connect(self.test_connection)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.test_button)
        layout.addWidget(self.result)
        layout.addWidget(buttons)
        self.refresh_key_note()

    def browse_folder(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Work folder", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def refresh_key_note(self) -> None:
        source = self.settings.key_source()
        text = {
            "environment": "The key comes from the DESIGNTRACE_API_KEY environment variable.",
            "keyring": "A key is saved in the OS keyring. Type a new one to replace it.",
            "plaintext": "A key is saved in FreeCAD's settings. Type a new one to replace it.",
            "": "No key saved." if self.settings.keyring_available else "No key saved, and no OS keyring is available (see README).",
        }[source]
        self.key_note.setText(text)

    def _apply_inputs(self) -> str:
        """Save the address and option, and the key if one was typed. Returns where a typed key went."""
        self.settings.url = self.url_edit.text()
        self.settings.work_folder = self.folder_edit.text()
        self.settings.plaintext_allowed = self.plain_check.isChecked()
        self.settings.include_hardware = self.hardware_check.isChecked()
        self.settings.refresh_minutes = int(self.refresh_combo.currentData())
        typed = self.key_edit.text().strip()
        return self.settings.set_api_key(typed) if typed else ""

    def test_connection(self) -> None:
        try:
            self._apply_inputs()
            client = api.Client(self.settings.url, self.settings.get_api_key())
        except (ValueError, config.KeyUnavailable) as exc:
            self.result.setPlainText(str(exc))
            return
        self.test_button.setEnabled(False)
        self.result.setPlainText("Testing...")
        try:
            report = ui_worker.run(client.check_connection)
        finally:
            self.test_button.setEnabled(True)
        self.result.setPlainText(report.summary() + ("\n\nConnected." if report.ok else ""))
        self.key_edit.clear()
        self.refresh_key_note()

    def save(self) -> None:
        try:
            self._apply_inputs()
        except (ValueError, config.KeyUnavailable) as exc:
            QtWidgets.QMessageBox.warning(self, "DesignTrace", str(exc))
            return
        self.accept()
