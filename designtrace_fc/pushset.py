# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Push a document together with the changed files it links to, children first, then sync the links.

Pure Python: the document's references come from a `get_refs(path)` callable (FreeCAD-facing, see docs.py).
Only assemblies and drawings have their links synced: a part's links are left as they are on the server.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import tempfile

from . import api, exports, links, model, sync

LINKED_TYPES = ("assembly", "drawing")


class Overviews:
    """Design overviews fetched on demand, by id or by design number."""

    def __init__(self, client: api.Client):
        self.client = client
        self._by_id: dict[int, model.DesignOverview] = {}
        self._ids: dict[str, int] = {}

    def by_id(self, design_id: int) -> model.DesignOverview:
        if design_id not in self._by_id:
            ov = model.DesignOverview.parse(self.client.staff_design_overview(design_id))
            if ov.too_old:
                raise sync.SyncError(model.OLD_SERVER_MESSAGE)
            self._by_id[design_id] = ov
            self._ids[ov.ref] = design_id
        return self._by_id[design_id]

    def by_ref(self, ref: str) -> model.DesignOverview:
        if ref not in self._ids:
            page = model.DesignPage.parse(self.client.staff_designs(ref, 0, 20))
            hit = next((d for d in page.items if d.ref == ref), None)
            if hit is None:
                raise sync.SyncError(f"Design {ref} was not found on the server")
            self._ids[ref] = hit.id
        return self.by_id(self._ids[ref])

    def component(self, design_ref: str, component_id: int) -> model.ComponentInfo:
        comp = self.by_ref(design_ref).components.get(component_id)
        if comp is None or comp.external:
            raise sync.SyncError(f"Component {component_id} is no longer in {design_ref} on the server")
        return comp


@dataclass
class SetItem:
    path: Path
    component: model.ComponentInfo
    plan: sync.PushPlan
    refs: list[links.Reference] | None = None   # None: links are not synced for this one
    diff: links.LinkDiff | None = None
    children: list[int] = field(default_factory=list)  # components of this set it links to that are pushed first
    repin: bool = False  # the file is the released one, but it now links to other revisions: a new revision re-pins them

    @property
    def links_only(self) -> bool:
        """The file is already on the open Draft but its links differ."""
        t = self.plan.target
        return bool(not self.plan.will_push and not self.plan.blocked and self.diff and not self.diff.same and t and t.status == 0)

    @property
    def active(self) -> bool:
        return self.plan.will_push or self.links_only

    @property
    def export_target(self) -> model.RevisionInfo | None:
        """The Draft that already has this file: presentation files can still be added to it (a released revision is locked)."""
        t = self.plan.target
        return t if t is not None and self.plan.unchanged and not self.plan.blocked and t.status == 0 else None


@dataclass
class PushSet:
    items: list[SetItem] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)  # things to tell the user that do not stop the push
    names: dict[int, str] = field(default_factory=dict)  # component id -> number, for describing removed links

    @property
    def ready(self) -> bool:
        return not self.problems and any(i.active for i in self.items)


@dataclass
class SetResult:
    path: Path
    component_ref: str
    revision_ref: str
    created_revision: bool
    pushed_file: bool
    links_synced: int | None
    exported: list[str] = field(default_factory=list)       # presentation files uploaded
    export_errors: list[str] = field(default_factory=list)  # exports that failed (the push itself went through)


def plan_set(root_path: str | Path, root: model.ComponentInfo, manifest: sync.Manifest, overviews: Overviews,
             get_refs: Callable[[Path], list[links.Reference] | None]) -> PushSet:
    return plan_many([(root_path, root)], manifest, overviews, get_refs)


def changed_entries(overview: model.DesignOverview, manifest: sync.Manifest) -> list[tuple[Path, model.ComponentInfo]]:
    """The components of this design whose local file differs from what was last pulled or pushed, in tree order (path, component)."""
    out = []
    seen: set[int] = set()
    for _depth, comp, _link in overview.walk():
        if comp.id in seen or comp.external:
            continue
        seen.add(comp.id)
        entry = next((e for e in manifest.entries.values() if e.component_id == comp.id), None)
        if entry is None:
            continue
        path = manifest.workdir / entry.path
        if path.is_file() and sync.file_sha256(path) != entry.sha256:
            out.append((path, comp))
    return out


def split_blocked(roots: list[tuple[str | Path, model.ComponentInfo]]) -> tuple[list[tuple[str | Path, model.ComponentInfo]], list[str]]:
    """Roots that can be pushed, and a note for each that cannot (its revision is in review, say): one of them does not stop the rest."""
    ok, notes = [], []
    for path, comp in roots:
        blocked = sync.plan_push(comp, Path(path)).blocked
        if blocked:
            notes.append(f"{comp.ref} was left out: {blocked}")
        else:
            ok.append((path, comp))
    return ok, notes


def plan_many(roots: list[tuple[str | Path, model.ComponentInfo]], manifest: sync.Manifest, overviews: Overviews,
              get_refs: Callable[[Path], list[links.Reference] | None]) -> PushSet:
    """One set for several roots (everything changed in a design): each root and the changed files below it, children before parents,
    every component once."""
    result = PushSet()
    done: set[int] = set()

    def visit(path: Path, comp: model.ComponentInfo, stack: tuple[int, ...]) -> None:
        if comp.id in done:
            return
        result.names.update({c.id: c.ref for c in overviews.by_ref(comp.design_ref).components.values()})
        plan = sync.plan_push(comp, path)
        refs = get_refs(path) if comp.type in LINKED_TYPES else None
        wanted: list[links.WantedLink] = []
        item = SetItem(path, comp, plan, refs)
        if refs is not None:
            wanted, unresolved = links.resolve(comp, refs, manifest, path)
            for u in unresolved:
                result.problems.append(f"{comp.ref} links to {Path(u).name}, which is not a DesignTrace file yet "
                                       f"(add it to DesignTrace or pull it first)")
            for w in wanted:
                entry = manifest.entries[w.path]
                child_file = manifest.workdir / w.path
                if child_file.is_file() and sync.file_sha256(child_file) != entry.sha256:
                    if w.child_component_id in stack + (comp.id,):
                        result.problems.append(f"{comp.ref} and {w.child_ref} link to each other")
                        continue
                    visit(child_file, overviews.component(entry.design_ref, entry.component_id), stack + (comp.id,))
                    item.children.append(w.child_component_id)
            target = plan.target if plan.target is not None and plan.target.status == 0 else None
            item.diff = links.diff(wanted, target.links if target else [])
            base = comp.current
            if plan.unchanged and plan.target is None and base is not None and not plan.blocked:
                # nothing changed in the file, but the links may now point at newer revisions (a child was released and pulled)
                released = links.diff(wanted, base.links)
                if not released.same:
                    plan.unchanged, plan.new_revision, item.repin, item.diff = "", True, True, released
        if refs is None and comp.type in LINKED_TYPES and plan.will_push:
            # The links live in the open document: a file that is not open cannot be read, and a new Draft revision starts without links
            result.warnings.append(f"{comp.ref} ({path.name}) is not open in FreeCAD, so its links were not read and "
                                   f"{'its new revision will have none' if plan.new_revision else 'its links are left as they are'}. "
                                   "Open it and push it again to link it.")
        if plan.blocked:
            result.problems.append(f"{comp.ref}: {plan.blocked}")
        done.add(comp.id)
        result.items.append(item)

    for root_path, root in roots:
        visit(Path(root_path), root, ())
    return result


def execute_set(pset: PushSet, client: api.Client, manifest: sync.Manifest, description: str = "", eco_id: int | None = None,
                progress: Callable[[int, int, str], None] | None = None, formats: list[str] | None = None,
                exporter: exports.Exporter | None = None, details: dict[str, str] | None = None, visibility: str = "") -> list[SetResult]:
    """`details` (material, process, machine) and `eco_id` go on the revisions this push creates; `visibility` on the presentation files."""
    if pset.problems:
        raise sync.SyncError(pset.problems[0])
    todo = [i for i in pset.items if i.active]
    out: list[SetResult] = []
    for n, item in enumerate(todo):
        if progress:
            progress(n, len(todo), item.component.ref)
        pushed = item.plan.will_push
        if pushed:
            res = sync.execute_push(item.plan, client, manifest, description, eco_id, details)
            rev_id, rev_ref, created = res.revision_id, res.revision_ref, res.created_revision
        else:
            rev_id, rev_ref, created = item.plan.target.id, item.plan.target.ref, False
        synced = None
        if item.refs is not None:
            wanted, unresolved = links.resolve(item.component, item.refs, manifest, item.path)  # pins of children pushed just now
            if unresolved:
                raise sync.SyncError(f"{item.component.ref} links to {Path(unresolved[0]).name}, which is not a DesignTrace file")
            had = bool(item.plan.target and item.plan.target.status == 0 and item.plan.target.links)
            if wanted or had:
                client.sync_children(rev_id, links.payload(wanted))
                synced = len(wanted)
        result = SetResult(item.path, item.component.ref, rev_ref, created, pushed, synced)
        if pushed or item.export_target is not None:   # a Draft that already has its source (links only) takes the files too
            _export_item(item, rev_id, client, formats, exporter, result, visibility)
        out.append(result)
    if progress:
        progress(len(todo), len(todo), "")
    return out


def _export_item(item: SetItem, rev_id: int, client: api.Client, formats: list[str] | None, exporter: exports.Exporter | None,
                 result: SetResult, visibility: str = "") -> None:
    """Make the wanted presentation files of this document and upload them to the revision; failures are listed, not raised."""
    wanted = exports.formats_for(item.component.type, formats or [])
    if exporter is None or not wanted:
        return
    with tempfile.TemporaryDirectory(prefix="designtrace-export-") as tmp:
        for fmt in wanted:
            try:
                for written in exports.as_list(exporter(item.path, fmt, Path(tmp))):
                    result.exported.append(exports.upload(client, rev_id, written, visibility))
            except exports.VisibilityError as exc:   # the file is there, only its visibility is not as chosen
                result.exported.append(exc.name)
                result.export_errors.append(f"{fmt.upper()}: {exc}")
            except (exports.ExportError, api.ApiError, OSError, RuntimeError) as exc:
                result.export_errors.append(f"{fmt.upper()}: {exc}")


def exportable(pset: PushSet) -> list[SetItem]:
    """Items whose source is already on the server in a Draft: nothing to push, but presentation files can be uploaded."""
    return [i for i in pset.items if i.export_target is not None]


def export_unchanged(pset: PushSet, client: api.Client, formats: list[str], exporter: exports.Exporter,
                     progress: Callable[[int, int, str], None] | None = None, visibility: str = "") -> list[SetResult]:
    """Upload presentation files to the Drafts that already have their source (same-named files are replaced)."""
    if pset.problems:
        raise sync.SyncError(pset.problems[0])
    todo = exportable(pset)
    out: list[SetResult] = []
    for n, item in enumerate(todo):
        if progress:
            progress(n, len(todo), item.component.ref)
        target = item.export_target
        result = SetResult(item.path, item.component.ref, target.ref, False, False, None)
        _export_item(item, target.id, client, formats, exporter, result, visibility)
        out.append(result)
    if progress:
        progress(len(todo), len(todo), "")
    return out
