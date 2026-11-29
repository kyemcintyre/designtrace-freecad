# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""DesignTrace workbench: registers the workbench and its commands in the FreeCAD GUI."""

import os

import FreeCAD
import FreeCADGui


class DesignTraceWorkbench(FreeCADGui.Workbench):
    MenuText = "DesignTrace"
    ToolTip = "Sync designs, parts and assemblies with DesignTrace"

    def __init__(self):
        mod_dir = os.path.dirname(__file__)
        self.__class__.Icon = os.path.join(mod_dir, "Resources", "designtrace.svg")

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
