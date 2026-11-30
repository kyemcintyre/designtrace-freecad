# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Presentation files (STEP, STL, 3MF, PDF) made from a document and uploaded next to its source. Pure Python.

The export itself is FreeCAD's (docs.export); this decides which formats suit a component and checks the upload.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Callable

from . import api

SOLID_FORMATS = ("step", "stl", "3mf")
DRAWING_FORMATS = ("pdf",)
ALL_FORMATS = SOLID_FORMATS + DRAWING_FORMATS


def parse_formats(text: str) -> list[str]:
    """'step, pdf' -> ['step', 'pdf'], unknown names dropped, order and duplicates removed."""
    out: list[str] = []
    for part in str(text or "").replace(";", ",").split(","):
        fmt = part.strip().lower().lstrip(".")
        if fmt in ALL_FORMATS and fmt not in out:
            out.append(fmt)
    return out


def formats_for(component_type: str, selected: list[str]) -> list[str]:
    """The selected formats that make sense for the component: solids for parts and assemblies, PDF for drawings."""
    allowed = DRAWING_FORMATS if component_type == "drawing" else SOLID_FORMATS
    return [f for f in selected if f in allowed]


def export_path(source: str | Path, fmt: str, outdir: str | Path, part: str = "") -> Path:
    """<outdir>/<source name without extension>[-<part>].<fmt>, so it keeps the component number the server requires."""
    return Path(outdir) / (Path(source).stem + (f"-{part}" if part else "") + "." + fmt)


class ExportError(Exception):
    pass


class VisibilityError(ExportError):
    """The file is on the server but its visibility could not be set (usually a missing right)."""

    def __init__(self, name: str, message: str):
        super().__init__(message)
        self.name = name


def upload(client: api.Client, revision_id: int, path: str | Path, visibility: str = "", role: str = "presentation") -> str:
    """Upload one export as a presentation file (or `role`) and check the SHA-256 the server stored; returns the stored name.
    A `visibility` ('hidden', 'now', 'on_completion'; empty = the server's default) is set on the stored file."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise ExportError(f"{path.name} was not written")
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    reply = client.upload_revision_file(revision_id, path, role)
    if str(reply.get("sha256", "")).lower() != expected:
        raise ExportError(f"The server stored a different {path.name} than was sent (SHA-256 mismatch)")
    if visibility and role != "production":
        try:
            if not reply.get("file_id"):
                raise api.ApiError(0, "the server did not say which file it stored")
            client.set_file_visibility(int(reply["file_id"]), visibility)
        except api.ApiError as exc:
            raise VisibilityError(reply.get("filename") or path.name, f"{reply.get('filename') or path.name} was uploaded, but its visibility was not set: {exc}") from exc
    return str(reply.get("filename", path.name))


Exporter = Callable[[Path, str, Path], "Path | list[Path]"]   # (source file, format, output folder) -> written file(s)


def as_list(written) -> list[Path]:
    """An exporter may write one file or several (one per part): always a list."""
    return [Path(written)] if isinstance(written, (str, Path)) else [Path(w) for w in written]
