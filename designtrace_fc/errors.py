# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Turning an exception into something to show the user. A button must never raise into Qt (FreeCAD would print a traceback and carry on)."""

from __future__ import annotations

import sys
import traceback

from .api import ApiError
from .sync import SyncError


def expected(exc: BaseException) -> bool:
    """Errors the plugin raises on purpose, with a message written for the user."""
    return isinstance(exc, (ApiError, SyncError, ValueError))


def describe(exc: BaseException) -> str:
    if expected(exc):
        return str(exc)
    if isinstance(exc, OSError):
        return f"A file problem: {exc}"
    return (f"Something unexpected went wrong ({type(exc).__name__}: {exc}). If your DesignTrace server is older than the plugin expects it may not "
            "support this; otherwise please report it. The details are in the Report view.")


def log_unexpected(exc: BaseException) -> None:
    """Put the traceback of an unexpected error where a bug report can find it (FreeCAD's Report view, else stderr)."""
    if expected(exc) or isinstance(exc, OSError):
        return
    text = "DesignTrace: " + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        import FreeCAD

        FreeCAD.Console.PrintError(text)
    except (ImportError, AttributeError):  # no FreeCAD, or not the real one
        sys.stderr.write(text)
