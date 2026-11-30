# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Managing the files of one revision from the browser: upload (any role), replace, delete, preview. No FreeCAD or Qt in here."""

from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

from . import api, exports, model

ROLE_CHOICES = [("", "Automatic (by extension)"), ("source", "Source"), ("presentation", "Presentation"), ("production", "Production (slicer project, G-code)")]
VISIBILITY_LABEL = {0: "Hidden", 1: "Visible now", 2: "Visible on completion"}
VISIBILITY_VALUE = {0: "hidden", 1: "now", 2: "on_completion"}
IMAGE_FORMATS = ("png", "jpg", "jpeg", "gif", "bmp")
PREVIEW_MAX_BYTES = 25 << 20   # a bigger file is not downloaded just to look at it


def can_edit_files(revision: model.RevisionInfo) -> bool:
    """The API adds, replaces and deletes files only on a Draft revision (visibility can change on any)."""
    return revision.status == 0


def can_preview(file: model.FileInfo) -> bool:
    fmt = file.format.lower() or Path(file.filename).suffix.lstrip(".").lower()
    return file.size <= PREVIEW_MAX_BYTES and (fmt in IMAGE_FORMATS or fmt == "fcstd")


def thumbnail_bytes(path: str | Path) -> bytes | None:
    """The picture to show for a downloaded file: itself when it is an image, the thumbnail FreeCAD stores inside a .FCStd, else None."""
    path = Path(path)
    suffix = path.suffix.lstrip(".").lower()
    if suffix in IMAGE_FORMATS:
        return path.read_bytes()
    if suffix == "fcstd":
        try:
            with zipfile.ZipFile(path) as z:
                for name in z.namelist():
                    if name.lower() == "thumbnails/thumbnail.png":
                        return z.read(name)
        except (zipfile.BadZipFile, OSError):
            return None
    return None


def upload_files(client: api.Client, revision_id: int, paths: list[str | Path], role: str = "", visibility: str = "") -> tuple[list[str], list[str]]:
    """Upload each file with `role` ('' = the server guesses) and an optional visibility; returns (stored names, 'name: problem' lines).
    One failing file does not stop the others."""
    stored, problems = [], []
    for path in paths:
        try:
            stored.append(exports.upload(client, revision_id, path, visibility, role))
        except (exports.ExportError, api.ApiError, OSError, ValueError) as exc:
            problems.append(f"{Path(path).name}: {exc}")
    return stored, problems


def replace_file(client: api.Client, revision_id: int, existing: model.FileInfo, source: str | Path,
                 keep_visibility: bool = True) -> str:
    """Put the contents of `source` in place of `existing`: it is uploaded under the existing name (the server replaces a file of the
    same name), with the same role and, by default, the same visibility. Returns the stored name."""
    role = model.FILE_ROLE.get(existing.role, "")
    visibility = VISIBILITY_VALUE.get(existing.visibility, "") if keep_visibility else ""
    with tempfile.TemporaryDirectory() as tmp:
        renamed = Path(tmp) / existing.filename
        shutil.copyfile(source, renamed)
        return exports.upload(client, revision_id, renamed, visibility, role)


def download_to_temp(client: api.Client, file: model.FileInfo, folder: str | Path) -> Path:
    """Download one file into `folder` (checked against its SHA-256) and return its path."""
    dest = Path(folder) / Path(file.filename).name
    client.download_file(file.id, dest, file.sha256)
    return dest


def describe(file: model.FileInfo) -> list[str]:
    """The cells of a file's row: name, role, format, size, who may see it."""
    return [file.filename, file.role_label, file.format.upper(), model.human_size(file.size),
            "never (production)" if file.role == 3 else VISIBILITY_LABEL.get(file.visibility, "")]
