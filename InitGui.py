# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""DesignTrace workbench: registers the workbench and its commands in the FreeCAD GUI."""

import os
import sys

import FreeCAD
import FreeCADGui


def _mod_dir() -> str:
    """The folder this file is in. FreeCAD runs InitGui.py with exec(), where __file__ may be missing or point at FreeCAD's own files."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if os.path.isfile(os.path.join(here, "designtrace_fc", "__init__.py")):
            return here
    except NameError:
        pass
    for folder in sys.path:  # FreeCAD puts every Mod/<addon> folder on sys.path
        if folder and os.path.isfile(os.path.join(folder, "designtrace_fc", "__init__.py")):
            return folder
    return os.path.join(FreeCAD.getUserAppDataDir(), "Mod", "DesignTrace")


class DesignTraceWorkbench(FreeCADGui.Workbench):
    MenuText = "DesignTrace"
    ToolTip = "Sync designs, parts and assemblies with DesignTrace"

    def __init__(self):
        self.__class__.Icon = os.path.join(_mod_dir(), "Resources", "designtrace.svg")

    def Initialize(self):
        from designtrace_fc import commands

        commands.register()
        self.appendToolbar("DesignTrace", commands.COMMAND_NAMES)
        self.appendMenu("DesignTrace", commands.COMMAND_NAMES)

    def Activated(self):
        pass

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"


FreeCADGui.addWorkbench(DesignTraceWorkbench())
FreeCAD.Console.PrintLog("DesignTrace workbench registered\n")
