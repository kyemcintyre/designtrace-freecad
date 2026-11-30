# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Turn the links found in a FreeCAD document into DesignTrace links. Pure Python, no FreeCAD.

A document's references (other files it links to) are found by `docs.references()`. Each one is resolved to a
component through the manifest, and pins the revision that file was last pulled or pushed as.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import model, sync
from .sync import Manifest, ManifestEntry

LINK, VIEW, OTHER = "link", "view", "other"   # an App::Link, a TechDraw view's source, anything else
PREFIX_TYPE = {"PRT": "part", "ASM": "assembly", "DRW": "drawing"}


@dataclass
class Reference:
    path: str            # file of the other document
    kind: str = LINK
    qty: float = 1


@dataclass
class WantedLink:
    child_component_id: int
    child_ref: str
    child_revision_id: int
    child_rev: str
    type: str            # uses | depicts | references
    qty: float | None    # uses only
    path: str            # relative to the work folder


def component_type(ref: str) -> str:
    return PREFIX_TYPE.get(ref.split("-", 1)[0], "part")


def link_type(parent_type: str, child_type: str, kinds: set[str]) -> str:
    """Which DesignTrace link a reference becomes. The server only allows Uses from an assembly to a part or assembly and
    Depicts from a drawing to a part or assembly, so anything else is a plain reference."""
    solid = child_type in ("part", "assembly")
    if parent_type == "drawing" and solid and VIEW in kinds:
        return "depicts"
    if parent_type == "assembly" and solid and LINK in kinds:
        return "uses"
    return "references"


def _entry(manifest: Manifest, path: str) -> ManifestEntry | None:
    p = Path(path)
    for candidate in (p, p.resolve()):
        for root in (manifest.workdir, manifest.workdir.resolve()):
            try:
                return manifest.entries.get(candidate.relative_to(root).as_posix())
            except ValueError:
                continue
    return None


def resolve(parent: model.ComponentInfo, refs: list[Reference], manifest: Manifest,
            own_path: str | Path | None = None) -> tuple[list[WantedLink], list[str]]:
    """The links `refs` stand for, and the paths that are not DesignTrace files known to the manifest."""
    own = Path(own_path).resolve() if own_path else None
    grouped: dict[int, dict] = {}
    unresolved: list[str] = []
    for ref in refs:
        if own is not None and Path(ref.path).resolve() == own:
            continue
        entry = _entry(manifest, ref.path)
        if entry is None:
            if ref.path not in unresolved:
                unresolved.append(ref.path)
            continue
        if entry.component_id == parent.id:
            continue
        g = grouped.setdefault(entry.component_id, {"entry": entry, "kinds": set(), "qty": 0.0})
        g["kinds"].add(ref.kind)
        if ref.kind == LINK:
            g["qty"] += max(ref.qty, 1)
    wanted = []
    for cid, g in grouped.items():
        e: ManifestEntry = g["entry"]
        kind = link_type(parent.type, component_type(e.component_ref), g["kinds"])
        wanted.append(WantedLink(cid, e.component_ref, e.revision_id, e.rev, kind,
                                 (g["qty"] or 1.0) if kind == "uses" else None, e.path))
    wanted.sort(key=lambda w: w.child_ref)
    return wanted, unresolved


def payload(wanted: list[WantedLink]) -> list[dict]:
    out = []
    for w in wanted:
        item: dict = {"child_revision_id": w.child_revision_id, "type": w.type}
        if w.qty is not None:
            item["qty"] = w.qty
        out.append(item)
    return out


@dataclass
class LinkDiff:
    add: list[WantedLink]
    change: list[WantedLink]
    remove: list[model.LinkInfo]

    @property
    def same(self) -> bool:
        return not (self.add or self.change or self.remove)

    def lines(self, names: dict[int, str] | None = None) -> list[str]:
        names = names or {}
        out = [f"+ {w.type} {w.child_ref} {w.child_rev}" + (f" x{w.qty:g}" if w.qty else "") for w in self.add]
        out += [f"~ {w.type} {w.child_ref} {w.child_rev}" + (f" x{w.qty:g}" if w.qty else "") for w in self.change]
        out += [f"- {l.type} {names.get(l.child_component_id, f'component {l.child_component_id}')}" for l in self.remove]
        return out


def diff(wanted: list[WantedLink], current: list[model.LinkInfo]) -> LinkDiff:
    have = {l.child_component_id: l for l in current}
    add, change = [], []
    for w in wanted:
        l = have.pop(w.child_component_id, None)
        if l is None:
            add.append(w)
        elif l.child_revision_id != w.child_revision_id or l.type != w.type or (w.qty or 0) != (l.qty or 0):
            change.append(w)
    return LinkDiff(add, change, list(have.values()))


@dataclass
class PreviewRow:
    state: str     # same | new | changed | removed | unknown
    name: str      # the linked component (or file, when it is not one)
    detail: str    # what the link is: "uses PRT-0001 B x4"
    note: str      # how it differs from DesignTrace, or what is wrong


STATE_ORDER = {"unknown": 0, "new": 1, "changed": 2, "removed": 3, "same": 4}


def compared_with(component: model.ComponentInfo) -> tuple[model.RevisionInfo | None, str]:
    """The revision whose links a preview compares with, and how to say so: the Draft a push would update, else the latest release.
    A component with a revision In review cannot be pushed until it is back in Draft, which the text says."""
    open_rev = component.open_revision
    if open_rev is not None and open_rev.status == 0:
        return open_rev, f"its draft {open_rev.ref}"
    current = component.current
    if open_rev is not None:
        text = f"{open_rev.ref} is {open_rev.status_label}, so a push is blocked until it is back in Draft"
        return (current, f"its latest release {current.ref}; {text}") if current is not None else (None, f"nothing ({text})")
    if current is not None:
        return current, f"its latest release {current.ref} (a push would make a new draft)"
    return None, "nothing yet (it has no revision)"


def _describe(type_: str, ref: str, rev: str, qty: float | None) -> str:
    return f"{type_} {ref} {rev}".rstrip() + (f" x{qty:g}" if qty else "")


def _outside(manifest: Manifest, path: str) -> bool:
    """Whether a file is outside the work folder (a shared library, say) rather than just not added yet."""
    for root in (manifest.workdir, manifest.workdir.resolve()):
        try:
            Path(path).resolve().relative_to(root.resolve())
            return False
        except ValueError:
            continue
    return True


def _changed_locally(manifest: Manifest, w: WantedLink) -> bool:
    """The child file differs from what was last pulled or pushed, so a push sends it first and the link moves to that new revision."""
    entry, child = manifest.entries.get(w.path), manifest.workdir / w.path
    return entry is not None and child.is_file() and sync.file_sha256(child) != entry.sha256


def preview(parent: model.ComponentInfo, refs: list[Reference], manifest: Manifest, server_links: list[model.LinkInfo],
            names: dict[int, str] | None = None, own_path: str | Path | None = None) -> list[PreviewRow]:
    """Every link the open document has, against what DesignTrace has for it: what a push would add, change or remove, and the
    files it links to that DesignTrace does not know. Nothing is sent. `names` maps component ids to numbers (for removed links)."""
    names = names or {}
    wanted, unresolved = resolve(parent, refs, manifest, own_path)
    d = diff(wanted, server_links)
    have = {l.child_component_id: l for l in server_links}
    added = {w.child_component_id for w in d.add}
    changed = {w.child_component_id for w in d.change}
    rows: list[PreviewRow] = []
    for w in wanted:
        detail = _describe(w.type, w.child_ref, w.child_rev, w.qty)
        local = _changed_locally(manifest, w)
        what: list[str] = []
        if w.child_component_id in added:
            state = "new"
            what.append("not on DesignTrace yet")
        elif w.child_component_id in changed:
            state, old = "changed", have[w.child_component_id]
            if old.child_revision_id != w.child_revision_id:
                what.append("pins another revision")
            if old.type != w.type:
                what.append(f"was {old.type}")
            if (old.qty or 0) != (w.qty or 0):
                what.append(f"quantity was {old.qty or 0:g}")
        else:
            state = "changed" if local else "same"
        if local:
            what.append(f"{w.child_ref} changed here since {w.child_rev}: a push sends it first and links the new revision")
        rows.append(PreviewRow(state, w.child_ref, detail, "; ".join(what)))
    for path in unresolved:
        if _outside(manifest, path):
            note = "outside your work folder (a shared library?): a push stops on it; add it as a component in the work folder"
        else:
            note = "not a DesignTrace file: add it, or pull it, before pushing"
        rows.append(PreviewRow("unknown", Path(path).name, "", note))
    for l in d.remove:
        rows.append(PreviewRow("removed", names.get(l.child_component_id, f"component {l.child_component_id}"),
                               f"{l.type}", "on DesignTrace, no longer in the document"))
    rows.sort(key=lambda r: (STATE_ORDER[r.state], r.name))
    return rows
