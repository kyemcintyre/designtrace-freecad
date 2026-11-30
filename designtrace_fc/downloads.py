# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Pure helpers for the browser's "Open in Dolibarr" and "Download presentation files" (no FreeCAD or Qt here)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import api, model

# the module's pages under the Dolibarr address (it lives in htdocs/custom/designtrace)
PAGES = {"design": "design_card.php", "component": "component_card.php", "revision": "componentrevision_card.php"}
MODULE_PATH = "/custom/designtrace"
PRESENTATION = 2   # file role: STEP, STL, 3MF, PDF... made for viewing, not the source and not production


def dolibarr_url(base_url: str, kind: str, object_id: int) -> str:
    """The Dolibarr card page of a design, component or revision."""
    if kind not in PAGES:
        raise ValueError(f"No page for {kind}")
    return f"{base_url.rstrip('/')}{MODULE_PATH}/{PAGES[kind]}?id={int(object_id)}"


def presentation_files(revision: model.RevisionInfo | None) -> list[model.FileInfo]:
    return [f for f in (revision.files if revision else []) if f.role == PRESENTATION]


_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_name(filename: str) -> str:
    """The server's name as a plain file name: no folders, nothing a file system refuses, and no Windows device name
    (CON.step would be written to the console)."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(str(filename).replace("\\", "/")).name).strip(" .")
    if name.split(".")[0].upper() in _WINDOWS_DEVICES:
        name = "_" + name
    return name or "file"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def target_path(folder: Path, file: model.FileInfo) -> tuple[Path, bool]:
    """Where a file goes: (path, already_there). The same file already in the folder (same SHA-256) is left alone;
    a different file with the same name is never overwritten, the new one gets ' (2)', ' (3)'..."""
    name = safe_name(file.filename)
    path = folder / name
    stem, suffix, n = path.stem, path.suffix, 1
    while path.exists():
        if file.sha256 and path.is_file() and sha256_of(path) == file.sha256.lower():
            return path, True
        n += 1
        path = folder / f"{stem} ({n}){suffix}"
    return path, False


@dataclass
class DownloadResult:
    saved: list[Path] = field(default_factory=list)
    already: list[Path] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        lines = []
        if self.saved:
            lines.append(f"{len(self.saved)} downloaded: " + ", ".join(p.name for p in self.saved))
        if self.already:
            lines.append(f"{len(self.already)} already there: " + ", ".join(p.name for p in self.already))
        lines += [f"{name}: {msg}" for name, msg in self.errors]
        return "\n".join(lines) or "Nothing to download"


def download_files(client, files: list[model.FileInfo], folder: str | Path,
                   progress: Callable[[int, int, str], None] | None = None) -> DownloadResult:
    """Download each file into `folder` (checked against the server's SHA-256); one failing does not stop the others."""
    folder = Path(folder)
    result = DownloadResult()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        result.errors.append((str(folder), f"Cannot create the folder: {exc}"))
        return result
    for i, file in enumerate(files):
        if progress:
            progress(i, len(files), file.filename)
        try:
            path, there = target_path(folder, file)
            if there:
                result.already.append(path)
                continue
            client.download_file(file.id, path, file.sha256)
            result.saved.append(path)
        except (api.ApiError, OSError) as exc:
            result.errors.append((file.filename, str(exc)))
    if progress:
        progress(len(files), len(files), "")
    return result
