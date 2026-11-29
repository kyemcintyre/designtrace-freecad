# SPDX-License-Identifier: GPL-3.0-or-later
"""FreeCAD commands of the workbench. More commands (pull, push, create) are added in later steps."""

import os

import FreeCADGui
from PySide import QtCore, QtWidgets

COMMAND_NAMES = ["DesignTrace_Browse", "DesignTrace_Settings"]

_ICON = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Resources", "designtrace.svg")
_DOCK_NAME = "DesignTraceBrowser"


class BrowseCommand:
    def GetResources(self):
        return {
            "Pixmap": _ICON,
            "MenuText": "Browse designs",
            "ToolTip": "Show the designs, parts and assemblies on the DesignTrace server",
        }

    def IsActive(self):
        return True

    def Activated(self):
        from .ui_browser import BrowserPanel

        main = FreeCADGui.getMainWindow()
        dock = main.findChild(QtWidgets.QDockWidget, _DOCK_NAME)
        if dock is None:
            dock = QtWidgets.QDockWidget("DesignTrace", main)
            dock.setObjectName(_DOCK_NAME)
            dock.setWidget(BrowserPanel(parent=dock))
            main.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.show()
        dock.raise_()


class SettingsCommand:
    def GetResources(self):
        return {
            "Pixmap": _ICON,
            "MenuText": "Settings...",
            "ToolTip": "Set the DesignTrace server address and API key, and test the connection",
        }

    def IsActive(self):
        return True

    def Activated(self):
        from .ui_settings import SettingsDialog

        SettingsDialog(parent=FreeCADGui.getMainWindow()).exec()


def register():
    commands = {"DesignTrace_Browse": BrowseCommand, "DesignTrace_Settings": SettingsCommand}
    known = FreeCADGui.listCommands()
    for name, cls in commands.items():
        if name not in known:
            FreeCADGui.addCommand(name, cls())
