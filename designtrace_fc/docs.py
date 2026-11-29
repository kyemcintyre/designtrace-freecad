# SPDX-License-Identifier: GPL-3.0-or-later
"""The only place that touches FreeCAD documents for binding and saving. FreeCAD is imported lazily."""

from __future__ import annotations

from pathlib import Path

from . import binding


def _app():
    import FreeCAD

    return FreeCAD


def active_document():
    return _app().ActiveDocument


def type_ids(doc) -> list[str]:
    return [o.TypeId for o in doc.Objects]


def read_binding(doc) -> binding.Binding | None:
    return binding.read(dict(doc.Meta))


def write_binding(doc, b: binding.Binding) -> None:
    doc.Meta = binding.write(dict(doc.Meta), b)


def has_unsaved_changes(doc) -> bool:
    """True when FreeCAD says the document changed since it was saved (True when that cannot be told)."""
    try:
        import FreeCADGui

        return bool(FreeCADGui.getDocument(doc.Name).Modified)
    except Exception:  # no GUI document: save to be safe
        return True


def save(doc, force: bool = False) -> str:
    """Save in place unless nothing changed (every FreeCAD save alters the file, which would hide "unchanged");
    returns the file name. Raises ValueError for a document that was never saved."""
    if not doc.FileName:
        raise ValueError("Save the document first (File > Save), then try again.")
    if force or has_unsaved_changes(doc):
        doc.save()
    return doc.FileName


def save_as(doc, path: str | Path) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.saveAs(str(path))
    return doc.FileName
