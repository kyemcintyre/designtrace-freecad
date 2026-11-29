# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""DesignTrace workbench: registers the workbench and its commands in the FreeCAD GUI."""

import FreeCAD
import FreeCADGui

# FreeCAD runs this file with exec() and separate globals and locals, so a name defined here at module level (a helper function, an import)
# is not visible inside the methods below. Everything they need is imported or computed inside them.


class DesignTraceWorkbench(FreeCADGui.Workbench):
    MenuText = "DesignTrace"
    ToolTip = "Sync designs, parts and assemblies with DesignTrace"

    def __init__(self):
        import os
        import sys

        mod_dir = None
        try:
            here = os.path.dirname(os.path.abspath(__file__))  # __file__ may be missing, or be FreeCAD's own file
            if os.path.isfile(os.path.join(here, "designtrace_fc", "__init__.py")):
                mod_dir = here
        except NameError:
            pass
        if mod_dir is None:
            for folder in sys.path:  # FreeCAD puts every Mod/<addon> folder on sys.path
                if folder and os.path.isfile(os.path.join(folder, "designtrace_fc", "__init__.py")):
                    mod_dir = folder
                    break
        if mod_dir is None:
            mod_dir = os.path.join(FreeCAD.getUserAppDataDir(), "Mod", "DesignTrace")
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
