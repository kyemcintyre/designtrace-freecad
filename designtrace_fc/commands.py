# SPDX-License-Identifier: GPL-3.0-or-later
"""FreeCAD commands of the workbench. More commands (browse, pull, push) are added in later steps."""

import os

import FreeCADGui

COMMAND_NAMES = ["DesignTrace_Settings"]

_ICON = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Resources", "designtrace.svg")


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

        SettingsDialog(parent=FreeCADGui.getMainWindow()).exec_()


def register():
    if "DesignTrace_Settings" not in FreeCADGui.listCommands():
        FreeCADGui.addCommand("DesignTrace_Settings", SettingsCommand())
