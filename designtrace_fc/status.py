# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Where a local file stands against the server, and which links need attention. Pure Python."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import model, sync

NOT_PULLED = "not pulled"
MISSING = "missing here"
IN_SYNC = "in sync"
LOCAL = "local changes"
SERVER = "newer on server"
BOTH = "changed in both"


@dataclass
class Status:
    state: str
    detail: str = ""

    @property
    def needs_attention(self) -> bool:
        return self.state in (LOCAL, SERVER, BOTH, MISSING)


def local_status(component: model.ComponentInfo, manifest: sync.Manifest, workdir: str | Path | None = None) -> Status:
    """Compare the local file (as the manifest last saw it) with what the server holds for the revision to work on."""
    entry = next((e for e in manifest.entries.values() if e.component_id == component.id), None)
    if entry is None:
        return Status(NOT_PULLED)
    path = manifest.workdir / entry.path
    if not path.is_file():
        return Status(MISSING, entry.path)
    rev = component.default_revision()
    src = rev.source_file() if rev else None
    local_changed = sync.file_sha256(path) != entry.sha256
    server_changed = bool(src) and src.sha256.lower() != entry.sha256.lower()
    if local_changed and server_changed:
        return Status(BOTH, f"{rev.ref} has a different file than the one you pulled")
    if local_changed:
        return Status(LOCAL)
    if server_changed:
        return Status(SERVER, f"{rev.ref} {rev.status_label}")
    return Status(IN_SYNC)


@dataclass
class StaleLink:
    link_id: int
    parent: model.ComponentInfo
    parent_revision: model.RevisionInfo
    child: model.ComponentInfo
    pinned: model.RevisionInfo | None
    newest: model.RevisionInfo


def stale_links(overview: model.DesignOverview, component: model.ComponentInfo) -> list[StaleLink]:
    """The links of the component's current revision that pin an older revision of a child than the child's current one.
    These are what the server flags as 'needs update'."""
    parent_rev = component.current
    if parent_rev is None:
        return []
    out = []
    for link in parent_rev.links:
        child = overview.components.get(link.child_component_id)
        if child is None or child.current is None or child.current.id == link.child_revision_id:
            continue
        pinned = child.revision(link.child_revision_id)
        if pinned is not None and child.current.id < pinned.id:
            continue  # pinned to something newer than the current one (a draft): not stale
        out.append(StaleLink(link.id, component, parent_rev, child, pinned, child.current))
    return out
