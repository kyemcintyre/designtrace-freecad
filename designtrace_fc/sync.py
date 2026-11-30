# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Pull: work out what to download for a revision (and everything it pins), then download it.

Layout: <work folder>/<design ref>/<file name>, one flat folder per design, so FreeCAD's relative links
between files stay valid (a part of another design sits in its own folder next to this one).
A manifest (<work folder>/.designtrace/manifest.json) remembers the SHA-256 of every file as pulled, to tell
"changed on the server" from "changed here". No FreeCAD or Qt in here.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import api, model

MANIFEST_DIR = ".designtrace"
MANIFEST_NAME = "manifest.json"
FOLLOW_LINKS = ("uses", "depicts", "references")

# actions of a plan item
DOWNLOAD = "download"      # not here, or here unchanged since the last pull: fetch it
CURRENT = "current"        # already the server's version
CONFLICT = "conflict"      # here and different, and changed here (or never pulled)
NO_SOURCE = "no_source"    # the revision has no source file
NO_REVISION = "no_revision"  # the component has no revision to pull
MISSING = "missing"        # linked but not in the overview


class SyncError(Exception):
    pass


_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_BAD_CHARS = set('<>:"|?*/\\') | {chr(i) for i in range(32)}


def safe_name(name: str) -> str:
    """A file or folder name from the server, refused unless it is safe on every system we run on.

    Besides path separators and "..", that means no ":" (on Windows `D:x` jumps to another drive and `a:b` writes a hidden stream),
    none of Windows' other forbidden characters, no leading or trailing space or trailing dot, and no device names (CON, NUL, COM1...).
    """
    name = str(name or "")
    if (not name or name in (".", "..") or name.startswith("..") or any(c in _BAD_CHARS for c in name)
            or name != name.strip() or name.endswith(".") or name.split(".")[0].upper() in _WINDOWS_RESERVED):
        raise SyncError(f"Refusing a name from the server that is not a safe file name: {name!r}")
    return name


def local_path(workdir: str | Path, design_ref: str, filename: str) -> Path:
    return Path(workdir) / safe_name(design_ref) / safe_name(filename)


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class ManifestEntry:
    path: str  # relative to the work folder, with /
    design_ref: str
    component_id: int
    component_ref: str
    revision_id: int
    rev: str
    file_id: int
    sha256: str
    size: int


_ENTRY_FIELDS = tuple(ManifestEntry.__dataclass_fields__)
_ENTRY_TYPES = {f: (int if f in ("component_id", "revision_id", "file_id", "size") else str) for f in _ENTRY_FIELDS}


class Manifest:
    def __init__(self, workdir: str | Path, server: str):
        self.workdir = Path(workdir)
        self.server = server
        self.entries: dict[str, ManifestEntry] = {}

    @property
    def file(self) -> Path:
        return self.workdir / MANIFEST_DIR / MANIFEST_NAME

    @classmethod
    def load(cls, workdir: str | Path, server: str) -> "Manifest":
        manifest = cls(workdir, server)
        if not manifest.file.exists():
            return manifest
        try:
            data = json.loads(manifest.file.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("files", {}), dict):
                raise ValueError("it is not a DesignTrace manifest")
            saved = str(data.get("server", ""))
            entries = {}
            for key, value in data.get("files", {}).items():
                if not isinstance(value, dict):
                    raise ValueError(f"the entry for {key} is damaged")
                missing = [f for f in _ENTRY_FIELDS if f not in value]
                if missing:
                    raise ValueError(f"the entry for {key} has no {', '.join(missing)}")
                wrong = [f for f in _ENTRY_FIELDS if not isinstance(value[f], _ENTRY_TYPES[f])]
                if wrong:
                    raise ValueError(f"the entry for {key} has a wrong value for {', '.join(wrong)}")
                entries[key] = ManifestEntry(**{f: value[f] for f in _ENTRY_FIELDS})  # fields from a newer version are ignored
        except (ValueError, OSError, TypeError) as exc:
            raise SyncError(f"Cannot read {manifest.file}: {exc}. Fix or move that file; your pulled files are not touched.") from None
        if saved and saved != server:
            raise SyncError(f"This work folder belongs to {saved}, not {server}. Pick another folder in Settings.")
        manifest.entries = entries
        return manifest

    def save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, "server": self.server, "files": {k: asdict(v) for k, v in sorted(self.entries.items())}}
        tmp = self.file.with_name(self.file.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.file)

    def rel(self, path: Path) -> str:
        return Path(path).relative_to(self.workdir).as_posix()


@dataclass
class PullItem:
    action: str
    component: model.ComponentInfo
    revision: model.RevisionInfo | None = None
    file: model.FileInfo | None = None
    path: Path | None = None
    reason: str = ""
    replaceable: bool = True  # a conflict the user may resolve by replacing the local file


@dataclass
class PullPlan:
    root_component: int
    root_revision: int | None
    items: list[PullItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def of(self, *actions: str) -> list[PullItem]:
        return [i for i in self.items if i.action in actions]

    @property
    def downloads(self) -> list[PullItem]:
        return self.of(DOWNLOAD)

    @property
    def conflicts(self) -> list[PullItem]:
        return self.of(CONFLICT)

    @property
    def problems(self) -> list[PullItem]:
        return self.of(NO_REVISION, MISSING)

    def root_paths(self) -> list[Path]:
        """Local source files of the revision that was asked for (what to open afterwards)."""
        return [i.path for i in self.items if i.path and i.component.id == self.root_component and i.revision and
                (self.root_revision is None or i.revision.id == self.root_revision) and i.action in (DOWNLOAD, CURRENT)]


def plan_pull(overview: model.DesignOverview, component_id: int, revision_id: int | None, workdir: str | Path,
              manifest: Manifest, follow: tuple[str, ...] = FOLLOW_LINKS) -> PullPlan:
    """What pulling this revision (default: the open or current one) and everything it pins would do."""
    if overview.too_old:
        raise SyncError(model.OLD_SERVER_MESSAGE)
    root = overview.components.get(component_id)
    if root is None:
        raise SyncError("That component is not in the design")
    start = root.revision(revision_id) if revision_id else root.default_revision()
    plan = PullPlan(component_id, start.id if start else None)
    if start is None:
        plan.items.append(PullItem(NO_REVISION, root, reason="It has no revisions yet"))
        return plan

    seen: set[int] = set()
    claimed: dict[Path, model.RevisionInfo] = {}

    def visit(comp: model.ComponentInfo, rev: model.RevisionInfo) -> None:
        if rev.id in seen:
            return
        seen.add(rev.id)
        design_ref = comp.design_ref or overview.ref
        sources = [f for f in rev.files if f.role == 1]
        if len(sources) > 1:
            plan.warnings.append(f"{rev.ref} has {len(sources)} source files ({', '.join(f.filename for f in sources)}); all are pulled. "
                                 "Delete the stale ones in DesignTrace.")
        if not sources:
            plan.items.append(PullItem(NO_SOURCE, comp, rev, reason="No source file on this revision"))
        for f in sources:
            path = local_path(workdir, design_ref, f.filename)
            first = claimed.get(path)
            if first is not None and first.id != rev.id:
                plan.items.append(PullItem(CONFLICT, comp, rev, f, path,
                                           f"Revisions {first.rev} and {rev.rev} of {comp.ref} are both pinned, and share the file name {f.filename}",
                                           replaceable=False))
                continue
            claimed[path] = rev
            plan.items.append(_decide(comp, rev, f, path, manifest))
        for link in rev.links:
            if link.type not in follow:
                continue
            child = overview.components.get(link.child_component_id)
            child_rev = child.revision(link.child_revision_id) if child else None
            if child is None or child_rev is None:
                plan.items.append(PullItem(MISSING, comp, rev, reason=f"A {link.type} link points at a component the server did not list"))
                continue
            visit(child, child_rev)

    visit(root, start)
    return plan


def _decide(comp: model.ComponentInfo, rev: model.RevisionInfo, f: model.FileInfo, path: Path, manifest: Manifest) -> PullItem:
    if not path.exists():
        return PullItem(DOWNLOAD, comp, rev, f, path, "new")
    local = file_sha256(path)
    if local == f.sha256.lower():
        return PullItem(CURRENT, comp, rev, f, path)
    entry = manifest.entries.get(manifest.rel(path))
    if entry is not None and entry.sha256 == local:
        return PullItem(DOWNLOAD, comp, rev, f, path, "updated on the server")
    why = "changed here since it was pulled" if entry is not None else "a different file with this name is already here"
    return PullItem(CONFLICT, comp, rev, f, path, why)


@dataclass
class PullResult:
    downloaded: list[Path] = field(default_factory=list)
    current: list[Path] = field(default_factory=list)
    replaced: list[tuple[Path, Path]] = field(default_factory=list)  # (file, backup of the local version)
    skipped: list[PullItem] = field(default_factory=list)
    errors: list[tuple[PullItem, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def execute_pull(plan: PullPlan, client: api.Client, manifest: Manifest, replace_conflicts: bool = False,
                 progress: Callable[[int, int, str], None] | None = None) -> PullResult:
    """Download what the plan says. A conflicting file is only replaced (its local version kept as a
    `.local-<time>` backup next to it) when `replace_conflicts` is true; a conflict between two pinned
    revisions is never replaced."""
    result = PullResult()
    todo = [i for i in plan.items if i.action in (DOWNLOAD, CURRENT, CONFLICT)]
    try:
        for n, item in enumerate(todo):
            assert item.file is not None and item.path is not None and item.revision is not None
            if progress:
                progress(n, len(todo), item.file.filename)
            if item.action == CURRENT:
                _record(manifest, item, item.file.sha256.lower())
                result.current.append(item.path)
                continue
            backup = None
            if item.action == CONFLICT:
                if not replace_conflicts or not item.replaceable:
                    result.skipped.append(item)
                    continue
                backup = item.path.with_name(f"{item.path.name}.local-{time.strftime('%Y%m%d-%H%M%S')}")
                os.replace(item.path, backup)
            try:
                sha = client.download_file(item.file.id, item.path, item.file.sha256)
            except api.ApiError as exc:
                if backup is not None:
                    os.replace(backup, item.path)  # put the local version back
                result.errors.append((item, str(exc)))
                continue
            _record(manifest, item, sha)
            result.downloaded.append(item.path)
            if backup is not None:
                result.replaced.append((item.path, backup))
    finally:
        manifest.save()
    if progress:
        progress(len(todo), len(todo), "")
    return result


def _record(manifest: Manifest, item: PullItem, sha: str) -> None:
    assert item.file is not None and item.path is not None and item.revision is not None
    manifest.entries[manifest.rel(item.path)] = ManifestEntry(
        manifest.rel(item.path), item.component.design_ref, item.component.id, item.component.ref,
        item.revision.id, item.revision.rev, item.file.id, sha, item.file.size)


# -- push ----------------------------------------------------------------------------------------


@dataclass
class PushPlan:
    component: model.ComponentInfo
    path: Path
    sha256: str
    size: int
    target: model.RevisionInfo | None = None  # the Draft that takes the file, None when a new revision is needed
    new_revision: bool = False
    unchanged: str = ""   # why there is nothing to push ("" when there is)
    blocked: str = ""     # why it cannot be pushed ("" when it can)
    warnings: list[str] = field(default_factory=list)  # things to tell the user that do not stop the push

    @property
    def will_push(self) -> bool:
        return not self.blocked and not self.unchanged


def plan_push(component: model.ComponentInfo, path: str | Path) -> PushPlan:
    """What pushing this file as the component's source would do. Files overwrite: there is no conflict check."""
    path = Path(path)
    if not path.is_file():
        raise SyncError(f"{path} does not exist; save the document first")
    plan = PushPlan(component, path, file_sha256(path), path.stat().st_size)

    def same(rev: model.RevisionInfo | None) -> bool:
        return rev is not None and any(f.role == 1 and f.filename == path.name and f.sha256.lower() == plan.sha256 for f in rev.files)

    open_rev = component.open_revision
    if open_rev is not None:
        if open_rev.status != 0:
            plan.blocked = f"{open_rev.ref} is {open_rev.status_label}: send it back to Draft in Dolibarr before changing it"
        elif same(open_rev):
            plan.unchanged = f"{open_rev.ref} already has this file"
        else:
            others = [f.filename for f in open_rev.files if f.role == 1 and f.filename != path.name]
            if others:
                plan.warnings.append(
                    f"{open_rev.ref} already has the source file {', '.join(others)}; this file is named {path.name}, so it is added next to it "
                    "(the server only replaces a file of the same name). If you renamed the document, delete the old file in DesignTrace.")
        plan.target = open_rev
        return plan
    base = component.current or component.latest
    if same(base):
        plan.unchanged = f"identical to {base.ref}" if base else ""
        return plan
    plan.new_revision = True
    return plan


@dataclass
class PushResult:
    revision_id: int
    revision_ref: str
    created_revision: bool
    file_id: int
    filename: str
    sha256: str


def execute_push(plan: PushPlan, client: api.Client, manifest: Manifest | None = None, description: str = "",
                 eco_id: int | None = None, details: dict[str, str] | None = None) -> PushResult:
    """Create the Draft revision if needed, upload the file, check the server's SHA-256 against ours and record it."""
    if not plan.will_push:
        raise SyncError(plan.blocked or plan.unchanged or "Nothing to push")
    created = False
    if plan.target is not None:
        rev_id, rev_ref = plan.target.id, plan.target.ref
    else:
        made = client.create_revision(plan.component.id, eco_id, description, **(details or {}))
        rev_id, rev_ref, created = int(made["id"]), str(made["ref"]), True
    reply = client.upload_revision_file(rev_id, plan.path, "source")
    sha = str(reply.get("sha256", "")).lower()
    if sha != plan.sha256:
        raise SyncError(f"The server stored a different file than was sent for {plan.path.name} (SHA-256 mismatch); "
                        f"revision {rev_ref} is left as a Draft")
    name = str(reply.get("filename", plan.path.name))
    if name != plan.path.name:
        raise SyncError(f"The server renamed {plan.path.name} to {name}; name files after their component number "
                        f"({plan.component.ref}-...). The upload is on revision {rev_ref}.")
    if manifest is not None:
        try:
            rel = manifest.rel(plan.path)
        except ValueError:
            rel = ""  # outside the work folder: not tracked
        if rel:
            manifest.entries[rel] = ManifestEntry(rel, plan.component.design_ref, plan.component.id, plan.component.ref,
                                                  rev_id, rev_ref.rsplit("-", 1)[-1], int(reply["file_id"]), sha, plan.size)
            manifest.save()
    return PushResult(rev_id, rev_ref, created, int(reply["file_id"]), name, sha)
