# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""The only place that touches FreeCAD documents for binding and saving. FreeCAD is imported lazily."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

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


def mark_saved(doc) -> None:
    """Clear the GUI's modified flag after a save made from Python. FreeCAD only clears it for its own Save command (Std_Save), so without
    this every later has_unsaved_changes() stays True and every push would save again, changing the file's bytes each time."""
    try:
        import FreeCADGui

        FreeCADGui.getDocument(doc.Name).Modified = False
    except Exception:  # no GUI document (headless): nothing to clear
        pass


def save(doc, force: bool = False) -> str:
    """Save in place unless nothing changed (every FreeCAD save alters the file, which would hide "unchanged");
    returns the file name. Raises ValueError for a document that was never saved."""
    if not doc.FileName:
        raise ValueError("Save the document first (File > Save), then try again.")
    if force or has_unsaved_changes(doc):
        doc.save()
        mark_saved(doc)
    return doc.FileName


def save_as(doc, path: str | Path) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.saveAs(str(path))
    mark_saved(doc)
    return doc.FileName


# -- links to other files --------------------------------------------------------------------------


def _external_file(obj, doc) -> str | None:
    """The file of the document `obj` lives in, when that is another document."""
    other = getattr(obj, "Document", None)
    if other is None or other.Name == doc.Name or not other.FileName:
        return None
    return other.FileName


LINK_TYPE_PREFIXES = ("App::Link", "Part::LinkArray")


def is_link(obj) -> bool:
    """An App::Link or a type built on it: App::LinkElement and App::LinkGroup, and the Part link arrays FreeCAD 26.3 added to
    Assembly (Part::LinkArrayLinear, Part::LinkArrayPolar, ...), whose TypeId does not start with App::Link."""
    if str(getattr(obj, "TypeId", "")).startswith(LINK_TYPE_PREFIXES):
        return True
    try:
        return bool(obj.isDerivedFrom("App::Link"))
    except Exception:
        return False


MAX_LINK_DEPTH = 32   # a guard against a link that ends up pointing back at itself


def _linked(obj):
    """The object a link points at directly, or None."""
    linked = getattr(obj, "LinkedObject", None) if is_link(obj) else None
    if isinstance(linked, tuple) and linked:   # a link to a sub-element is (object, "Face1")
        linked = linked[0]
    return linked if linked is not None and hasattr(linked, "Document") else None


def _follow(obj):
    """What a link points at, followed through links in the same file until it reaches another file (itself for anything
    else). FreeCAD only arrays an object of the active document, so in an assembly a link array points at the part's link
    in the same file, which points at the part file. A link into another file is not followed further: that file is the one
    referenced."""
    doc = getattr(obj, "Document", None)
    seen = {id(obj)}
    for _ in range(MAX_LINK_DEPTH):
        linked = _linked(obj)
        if linked is None or id(linked) in seen:
            break
        seen.add(id(linked))
        obj = linked
        if obj.Document != doc:
            break
    return obj


def _instances(obj) -> int:
    """How many copies a link places: 1, or its ElementCount less the elements suppressed in a 26.3 link array."""
    count = int(getattr(obj, "ElementCount", 0) or 0)
    if count <= 0:
        return 1
    suppressed = sum(1 for e in _as_objects(getattr(obj, "ElementList", None)) if getattr(e, "Suppressed", False))
    return max(0, count - suppressed)


def _array_sources(doc) -> set[int]:
    """Hidden links that another link of this document points at: the source an array was made from. FreeCAD hides it and
    keeps it, so it would be counted once more on top of the array's copies."""
    sources = set()
    for obj in doc.Objects:
        linked = _linked(obj)
        if linked is not None and is_link(linked) and not getattr(linked, "Visibility", True):
            sources.add(id(linked))
    return sources


def _as_objects(value):
    """Document objects from a link property's value: an object, a list of them, or (object, [sub-names]) pairs
    (XSource, link lists with sub-elements and some Assembly properties give tuples). Anything else is dropped."""
    if value is None:
        return []
    if hasattr(value, "TypeId"):
        return [value]
    if isinstance(value, (list, tuple)):
        found = []
        for item in value:
            found += _as_objects(item[0] if isinstance(item, tuple) and item else item) if not isinstance(item, str) else []
        return found
    return []


def references(doc):
    """The other files this document links to: App::Links (assemblies), the sources of TechDraw views, other external objects."""
    from .links import LINK, OTHER, VIEW, Reference

    refs: list[Reference] = []
    sources = _array_sources(doc)
    for obj in doc.Objects:
        tid = obj.TypeId
        if tid == "App::LinkElement" or id(obj) in sources:
            continue   # an array's own elements (its ElementCount covers them) or the hidden link it was made from
        if is_link(obj):
            path = _external_file(_follow(obj), doc)
            count = _instances(obj)
            if path and count:
                refs.append(Reference(path, LINK, count))
        elif tid.startswith("TechDraw::DrawView"):
            for prop in ("Source", "XSource"):
                for src in _as_objects(getattr(obj, prop, None)):
                    path = _external_file(_follow(src), doc)
                    if path:
                        refs.append(Reference(path, VIEW))
        elif tid.startswith("TechDraw::"):
            continue
        else:
            for dep in _as_objects(getattr(obj, "OutList", None)):
                path = _external_file(dep, doc)
                if path:
                    refs.append(Reference(path, OTHER))
    return refs


def top_level_objects(doc, visible_only: bool = True) -> list:
    """The objects of a document that sit directly in it: not inside another object's Group (a Body's features, an assembly's
    parts). FreeCAD's `RootObjects` is not this: it leaves out any object something else refers to (a Binder or Link of a Body, a
    sketch used elsewhere), so a part whose bodies are linked into an assembly has no RootObjects at all.
    With `visible_only` (default) hidden objects are left out, and TechDraw pages always are."""
    inside = {c.Name for o in doc.Objects for c in _as_objects(getattr(o, "Group", None)) + _as_objects(getattr(o, "OriginFeatures", None))}
    return [o for o in doc.Objects if o.Name not in inside and not o.TypeId.startswith("TechDraw::") and o.TypeId != "App::Origin"
            and (not visible_only or getattr(o, "Visibility", False))]


def pick_root(objects):
    """The object of a document an assembly should link to: the first top-level object that is not FreeCAD's origin (a Body, a
    shape or a group). None when there is nothing to link."""
    candidates = [o for o in objects if not str(getattr(o, "TypeId", "")).startswith(("App::Origin", "App::Line", "App::Plane", "App::Placement"))
                  and not str(getattr(o, "TypeId", "")).startswith("TechDraw::")]
    return candidates[0] if candidates else None


def insert_link(doc, path: str | Path) -> str:
    """Add an App::Link to the file at `path` (opened if it is not) to `doc`; returns the link's name.
    Raises ValueError when `doc` already links to that file or the file has nothing to link to."""
    app = _app()
    if doc.FileName and Path(path).resolve() == Path(doc.FileName).resolve():
        raise ValueError("A document cannot be inserted into itself.")
    if any(r.path and Path(r.path).resolve() == Path(path).resolve() for r in references(doc)):
        raise ValueError(f"{doc.Label} already links to {Path(path).name}.")
    other = loaded_document(path) or app.openDocument(str(path))
    target = pick_root(top_level_objects(other, visible_only=False))
    if target is None:
        raise ValueError(f"{Path(path).name} has nothing to link to.")
    link = doc.addObject("App::Link", target.Label)
    link.setLink(target)
    link.Label = target.Label
    doc.recompute()
    return link.Name


def loaded_document(path: str | Path):
    """The open document that is this file, or None."""
    want = Path(path).resolve()
    for d in _app().listDocuments().values():
        if d.FileName and Path(d.FileName).resolve() == want:
            return d
    return None


def references_of_path(path: str | Path):
    """References of an open document, None when the file is not open (its links cannot be read without opening it)."""
    doc = loaded_document(path)
    return None if doc is None else references(doc)


def path_key(path: str | Path) -> str:
    return str(Path(path).resolve())


def reference_map(doc) -> dict[str, list]:
    """References of this document and of every open document it links to, directly or not, by path_key(file). Files that are not open are
    absent (their links cannot be read). Read on the GUI thread so a worker thread never has to touch FreeCAD."""
    found: dict[str, list] = {}
    todo = [doc]
    while todo:
        current = todo.pop()
        if not current.FileName or path_key(current.FileName) in found:
            continue
        refs = references(current)
        found[path_key(current.FileName)] = refs
        for ref in refs:
            other = loaded_document(ref.path)
            if other is not None:
                todo.append(other)
    return found


def save_linked_changes(doc) -> list[str]:
    """Save every open document this one links to (directly or not) that has unsaved changes; returns their file names."""
    saved, seen, todo = [], {doc.Name}, [doc]
    while todo:
        for ref in references(todo.pop()):
            other = loaded_document(ref.path)
            if other is None or other.Name in seen:
                continue
            seen.add(other.Name)
            todo.append(other)
            if has_unsaved_changes(other):
                other.save()
                mark_saved(other)
                saved.append(other.FileName)
    return saved


# -- presentation exports --------------------------------------------------------------------------


def _prepare_pdf(doc, out: Path, names: list[str] | None):
    """Draw each chosen TechDraw page to its own PDF (GUI thread); returns the `finish()` that joins them into `out`."""
    import functools
    import shutil
    import tempfile

    from . import pdfmerge
    from .exports import ExportError

    by_name = {o.Name: o for o in doc.Objects if o.TypeId == "TechDraw::DrawPage"}
    if not by_name:
        raise ExportError("the document has no TechDraw page")
    chosen = [n for n in (names if names is not None else [n for n, _l in pdf_pages(doc)]) if n in by_name]
    if not chosen:
        raise ExportError("no TechDraw page is selected for the PDF")
    if len(chosen) == 1:
        import TechDrawGui

        TechDrawGui.exportPageAsPdf(by_name[chosen[0]], str(out))
        return functools.partial(pdfmerge.repair, out)
    import TechDrawGui

    tmp = Path(tempfile.mkdtemp(prefix="designtrace-pdf-"))
    try:
        files = []
        for i, name in enumerate(chosen):
            path = tmp / f"page-{i:03d}.pdf"
            TechDrawGui.exportPageAsPdf(by_name[name], str(path))
            files.append(path)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    def finish() -> None:
        try:
            if not all(f.is_file() and f.stat().st_size for f in files):
                raise ExportError("a TechDraw page was not written to PDF")
            try:
                pdfmerge.merge(files, out)
                pdfmerge.repair(out)
            except pdfmerge.MergeError as exc:
                raise ExportError(str(exc)) from None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    return finish


def pdf_pages(doc) -> list[tuple[str, str]]:
    """The TechDraw pages of a document as (object name, label), in the order of the tree view (groups walked in place)."""
    found: list = []

    def walk(objs) -> None:
        for o in objs:
            if o.TypeId == "TechDraw::DrawPage":
                found.append(o)
            group = getattr(o, "Group", None)
            if isinstance(group, (list, tuple)):
                walk(group)

    walk(doc.RootObjects)
    seen = {o.Name for o in found}
    found += [o for o in doc.Objects if o.TypeId == "TechDraw::DrawPage" and o.Name not in seen]   # any the walk did not reach
    return [(o.Name, o.Label) for o in found]


def export(source: str | Path, fmt: str, outdir: str | Path, split: bool | None = None, pages: list[str] | None = None,
           bodies: list[str] | None = None) -> "Path | list[Path]":
    """Write the open document's STEP, STL, 3MF or PDF (its first TechDraw page) into `outdir`; raises ExportError.
    Returns the file, or the list of files when split into one per part."""
    jobs = prepare_export(source, fmt, outdir, split, pages, bodies)
    for _target, finish in jobs:
        finish()
    return jobs[0][0] if len(jobs) == 1 else [t for t, _ in jobs]


def solid_parts(doc) -> list[str]:
    """The names a solid export (STEP, STL, 3MF) of this open document would give its parts, in order: the bodies the Push dialog
    lets you choose from. Empty when nothing visible has a solid shape. GUI thread."""
    from . import config

    objs = top_level_objects(doc)
    if not objs:
        return []
    shapes, _hardware, _noshape = gather_shapes(objs, config.Settings().include_hardware, visible_only=True)
    return [name for name, _shape in shapes]


def prepare_export(source: str | Path, fmt: str, outdir: str | Path, split: bool | None = None,
                   pages: list[str] | None = None, bodies: list[str] | None = None) -> "list[tuple[Path, Callable[[], None]]]":
    """The part of an export that needs FreeCAD (run on the GUI thread): reads the document and returns, for each file to make,
    its path and a `finish()` that completes it. For a 3MF the slow pure-Python part (merging vertices, writing the file) is in
    `finish()`, so a push can run it off the GUI thread; the other formats are written here and `finish()` does nothing.

    With `split` (default: the remembered setting, chosen in the Push dialog), a STEP, STL or 3MF is one file for every part found
    (`<source>-<part>.<fmt>`), so a component can carry several; otherwise one file.

    A PDF has one page per TechDraw page: those named in `pages`, in that order (default: all of them, in tree order). Each page is
    drawn here and the pages are joined in `finish()`.

    A STEP, STL or 3MF holds only the parts named in `bodies` (default: all of them), in that order, as `solid_parts()` names them."""
    from . import config
    from .exports import ExportError, export_path

    doc = loaded_document(source)
    if doc is None:
        raise ExportError("the document is not open in FreeCAD, so it cannot be exported")
    out = export_path(source, fmt, outdir)
    if fmt == "pdf":
        return [(out, _prepare_pdf(doc, out, pages))]
    objs = top_level_objects(doc)
    if not objs:
        raise ExportError("nothing visible to export")
    # every solid format is made from the gathered parts, so hidden objects and hardware are treated alike in all of them
    settings = config.Settings()
    shapes, hardware, _noshape = gather_shapes(objs, settings.include_hardware, visible_only=True)
    if not shapes:
        if fmt == "stl" and any(hasattr(o, "Mesh") for o in objs):   # a document of mesh objects has no solids to gather
            import Mesh

            Mesh.export([o for o in objs if hasattr(o, "Mesh")], str(out))
            return [(out, _nothing)]
        if hardware:
            raise ExportError("everything visible is hardware linked from another folder; tick Include hardware in Settings to export it")
        if any(hasattr(o, "Mesh") for o in objs):
            raise ExportError("the document only has mesh objects, which can be exported as STL but not as STEP or 3MF")
        raise ExportError("no solid shapes to export")
    if bodies is not None:
        by_name = dict(shapes)
        shapes = [(name, by_name[name]) for name in bodies if name in by_name]   # in the order chosen in the dialog
        if not shapes:
            raise ExportError(f"no body is selected for the {fmt.upper()}")
    if split is None:
        split = settings.split_exports
    if split and len(shapes) > 1:
        jobs = []
        for name, shape in shapes:
            target = export_path(source, fmt, outdir, name)
            jobs.append((target, _make_file([(name, shape)], fmt, target)))
        return jobs
    return [(out, _make_file(shapes, fmt, out))]


def _nothing() -> None:
    return None


def _mesh_of(shape):
    import MeshPart

    return MeshPart.meshFromShape(Shape=shape, LinearDeflection=0.1, AngularDeflection=0.5)


def _make_file(shapes, fmt: str, target: Path) -> "Callable[[], None]":
    """One file from named shapes: a 3MF with an object per part, a STEP with a named product per part, a binary STL.

    STEP and STL are written now (FreeCAD, GUI thread). For a 3MF only the tessellation happens now; the returned function merges
    the vertices and writes the file and needs no FreeCAD, so it can run on another thread."""
    if fmt == "3mf":
        from . import threemf

        raw = []
        for name, shape in shapes:
            points, triangles = shape.tessellate(TESSELLATION_TOLERANCE)
            raw.append((name, [(p.x, p.y, p.z) for p in points], [tuple(t) for t in triangles]))

        def finish() -> None:
            parts = []
            for name, points, triangles in raw:
                verts, tris = threemf.merge_mesh(points, triangles)
                parts.append((name, verts, tris))
            threemf.write_3mf(target, parts)

        return finish
    if fmt == "step":
        _write_step(shapes, target)
    else:
        import Mesh

        mesh = Mesh.Mesh()
        for _name, shape in shapes:
            mesh.addMesh(_mesh_of(shape))
        mesh.write(str(target))
    return _nothing


def _write_step(shapes, target: Path) -> None:
    """STEP through core's exporter from a scratch document, so each part keeps its name (a bare shape export drops it)."""
    import FreeCAD
    import Import

    previous = FreeCAD.ActiveDocument
    scratch = FreeCAD.newDocument("DesignTraceExport", hidden=True)
    try:
        feats = []
        for name, shape in shapes:
            feat = scratch.addObject("Part::Feature", "Part")
            feat.Label = name
            feat.Shape = shape
            feats.append(feat)
        Import.export(feats, str(target))
    finally:
        FreeCAD.closeDocument(scratch.Name)
        if previous is not None:
            try:
                FreeCAD.setActiveDocument(previous.Name)
            except Exception:
                pass


# -- named parts for 3MF ---------------------------------------------------------------------------

CONTAINERS = ("Assembly::AssemblyObject", "App::Part", "App::DocumentObjectGroup")
# An assembly's bookkeeping groups: joints, exploded views, bill of materials, simulations and (26.3) snapshots. None has a solid.
SKIPPED_CHILDREN = ("App::Origin", "Assembly::JointGroup", "Assembly::ViewGroup", "Assembly::BomGroup", "Assembly::SimulationGroup",
                    "Assembly::SnapshotGroup")
TESSELLATION_TOLERANCE = 0.05   # mm


def _shape_of(root, sub=""):
    import Part

    shp = None
    try:
        shp = Part.getShape(root, sub)
    except Exception:
        shp = None
    if (shp is None or shp.isNull()) and not sub:
        shp = getattr(root, "Shape", None)
    if shp is None or shp.isNull() or not shp.Faces:
        return None
    return shp.copy()


def export_label(obj) -> str:
    """The name a part is exported under: its label, less a link's trailing '_Link'. A link whose label is still its internal
    name (FreeCAD labels a new link array 'PolarLinkArray', 'LinearLinkArray001', ...) is named after what it points at, so a
    polar array of the bolt's link exports as 'Bolt'. A label the user gave it is kept."""
    from . import threemf

    if not is_link(obj):
        return obj.Label
    if obj.Label == getattr(obj, "Name", None):
        target = _linked(obj)
        if target is not None and getattr(target, "Label", ""):
            return threemf.clean_label(target.Label, is_link(target))
    return threemf.clean_label(obj.Label, True)


def is_foreign_link(obj) -> bool:
    """A link to an object in a file in a different folder (a shared library: hardware), not a part of this project."""
    try:
        if is_link(obj):
            linked = _follow(obj)
            if linked is obj or linked.Document == obj.Document:
                return False
            import os

            here = os.path.normcase(os.path.dirname(os.path.abspath(obj.Document.FileName)))
            there = os.path.normcase(os.path.dirname(os.path.abspath(linked.Document.FileName)))
            return here != there
    except Exception:
        pass
    return False


def gather_shapes(objs, include_hardware: bool = False, visible_only: bool = False):
    """Open assemblies, parts and groups; every solid inside becomes one named shape at its assembled position.
    With `visible_only`, a hidden object inside a container is left out (construction bodies, say).

    Returns (shapes [(name, shape)], hardware labels skipped, labels with no solid shape).
    """
    from . import threemf

    shapes, hardware, noshape = [], [], []

    def walk(root, obj, sub, top):
        if obj.TypeId in CONTAINERS:
            for child in _as_objects(getattr(obj, "Group", None)):
                if child.TypeId in SKIPPED_CHILDREN or child.TypeId.startswith("Sketcher"):
                    continue
                if visible_only and not getattr(child, "Visibility", True):
                    continue
                walk(root, child, sub + child.Name + ".", False)
            return
        if is_foreign_link(obj) and not include_hardware:
            hardware.append(obj.Label)
            return
        shape = _shape_of(root, sub)
        if shape is None:
            if top:
                noshape.append(obj.Label)
            return
        shapes.append((export_label(obj), shape))

    for o in objs:
        walk(o, o, "", True)
    names = threemf.part_names(label for label, _ in shapes)
    return [(name, shape) for name, (_label, shape) in zip(names, shapes)], hardware, noshape
