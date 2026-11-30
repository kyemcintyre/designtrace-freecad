# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""FreeCAD commands of the workbench."""

import os

import FreeCAD
import FreeCADGui
from PySide import QtCore, QtWidgets

from . import config, docs, timer

COMMAND_NAMES = ["DesignTrace_Browse", "DesignTrace_NewDesign", "DesignTrace_AddDocument", "DesignTrace_Push", "DesignTrace_Links", "DesignTrace_StartTimer", "DesignTrace_StopTimer", "DesignTrace_Settings"]

_RESOURCES = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Resources")


def _icon(name: str) -> str:
    """One icon per command (Resources/designtrace_<name>.svg), each its own colour and shape so the toolbar buttons can be told apart."""
    return os.path.join(_RESOURCES, f"designtrace_{name}.svg")

_DOCK_NAME = "DesignTraceBrowser"


class BrowseCommand:
    def GetResources(self):
        return {
            "Pixmap": _icon("browse"),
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
            "Pixmap": _icon("settings"),
            "MenuText": "Settings...",
            "ToolTip": "Set the DesignTrace server address and API key, and test the connection",
        }

    def IsActive(self):
        return True

    def Activated(self):
        from .ui_settings import SettingsDialog

        if SettingsDialog(parent=FreeCADGui.getMainWindow()).exec():
            dock = FreeCADGui.getMainWindow().findChild(QtWidgets.QDockWidget, _DOCK_NAME)
            if dock is not None:
                dock.widget().apply_refresh_interval()   # a new refresh interval takes effect now


def _settings() -> config.Settings:
    return config.Settings()


def refresh_browser(design_id: int | None = None) -> None:
    """Update the DesignTrace browser, if it is open, after something changed on the server; `design_id` opens that design."""
    dock = FreeCADGui.getMainWindow().findChild(QtWidgets.QDockWidget, _DOCK_NAME)
    if dock is not None:
        try:
            design_id = int(design_id) if design_id is not None else None
        except (TypeError, ValueError):
            design_id = None
        dock.widget().refresh_keep(design_id)


def _message(text: str) -> None:
    FreeCAD.Console.PrintMessage(f"DesignTrace: {text}\n")


class NewDesignCommand:
    def GetResources(self):
        return {"Pixmap": _icon("new_design"), "MenuText": "New design...", "ToolTip": "Create a design on the DesignTrace server"}

    def IsActive(self):
        return True

    def Activated(self):
        from . import ui_create

        design = ui_create.create_design(_settings(), FreeCADGui.getMainWindow())
        if design:
            _message(f"created {design.get('ref')} {design.get('label', '')}")
            refresh_browser(design.get("id"))


class AddDocumentCommand:
    def GetResources(self):
        return {
            "Pixmap": _icon("add_document"),
            "MenuText": "Add document to DesignTrace...",
            "ToolTip": "Make the open document a part, assembly or drawing of a design and push it",
        }

    def IsActive(self):
        return FreeCAD.ActiveDocument is not None

    def Activated(self):
        from . import ui_create

        main = FreeCADGui.getMainWindow()
        b = ui_create.add_document(_settings(), main)
        if b is None:
            return
        _message(f"{b.component_ref} created in {b.design_ref}; document saved in the work folder")
        ui_create.push_document(_settings(), main)
        refresh_browser(b.design_id)   # once, after the push: the new component is on the server whether or not the push went through


class PushCommand:
    def GetResources(self):
        return {
            "Pixmap": _icon("push"),
            "MenuText": "Push to DesignTrace...",
            "ToolTip": "Save the open document and send it to DesignTrace as the source file of its component",
        }

    def IsActive(self):
        return FreeCAD.ActiveDocument is not None

    def Activated(self):
        from . import ui_create

        pushed = docs.read_binding(FreeCAD.ActiveDocument) if FreeCAD.ActiveDocument is not None else None   # before the push: the design of the document being pushed
        results = ui_create.push_document(_settings(), FreeCADGui.getMainWindow())
        if results:
            verb = "pushed" if any(r.pushed_file or r.links_synced is not None for r in results) else "uploaded files for"
            _message(f"{verb} " + ", ".join(f"{r.component_ref} -> {r.revision_ref}" for r in results))
            refresh_browser(pushed.design_id if pushed is not None else None)


class LinksCommand:
    def GetResources(self):
        return {
            "Pixmap": _icon("links"),
            "MenuText": "Show links...",
            "ToolTip": "Show the links in the open document against DesignTrace's, without pushing",
        }

    def IsActive(self):
        return FreeCAD.ActiveDocument is not None

    def Activated(self):
        from . import ui_links

        ui_links.show_links(_settings(), FreeCADGui.getMainWindow())


class StartTimerCommand:
    def GetResources(self):
        return {"Pixmap": _icon("timer_start"), "MenuText": "Start CAD timer", "ToolTip": "Start timing CAD work on the open document's component"}

    def IsActive(self):
        return FreeCAD.ActiveDocument is not None and timer.CadTimer(_settings().store).running() is None

    def Activated(self):
        from . import ui_time

        ref = ui_time.start(_settings(), FreeCADGui.getMainWindow())
        if ref:
            _message(f"timer started on {ref}")


class StopTimerCommand:
    def GetResources(self):
        return {"Pixmap": _icon("timer_stop"), "MenuText": "Stop CAD timer and log time...", "ToolTip": "Stop the timer and log the time on the component in DesignTrace"}

    def IsActive(self):
        return timer.CadTimer(_settings().store).running() is not None

    def Activated(self):
        from . import ui_time

        minutes = ui_time.stop(_settings(), FreeCADGui.getMainWindow())
        if minutes is not None:
            _message(f"logged {minutes} min")


def register():
    commands = {
        "DesignTrace_Browse": BrowseCommand,
        "DesignTrace_NewDesign": NewDesignCommand,
        "DesignTrace_AddDocument": AddDocumentCommand,
        "DesignTrace_Push": PushCommand,
        "DesignTrace_Links": LinksCommand,
        "DesignTrace_StartTimer": StartTimerCommand,
        "DesignTrace_StopTimer": StopTimerCommand,
        "DesignTrace_Settings": SettingsCommand,
    }
    known = FreeCADGui.listCommands()
    for name, cls in commands.items():
        if name not in known:
            FreeCADGui.addCommand(name, cls())
