# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""What the browser shows, parsed from DesignTrace's staff API. No FreeCAD or Qt in here."""

from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass, field
from typing import Any, Iterator

REVISION_STATUS = {0: "Draft", 1: "In review", 2: "Released", 8: "Declined", 9: "Obsolete"}
FILE_ROLE = {1: "source", 2: "presentation", 3: "production"}
LINK_LABEL = {"uses": "uses", "depicts": "depicts", "references": "references"}
TYPE_LABEL = {"part": "Part", "assembly": "Assembly", "drawing": "Drawing"}
DRAWING_TYPE = {1: "concept", 2: "proof", 3: "TDS"}
FLAG_LABEL = {"needs_update": "Needs update", "indirect": "Indirectly affected"}
OPEN_STATUSES = (0, 1)  # a Draft or In review revision: the one being worked on


def _timestamp(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


@dataclass
class FileInfo:
    id: int
    filename: str
    role: int
    format: str
    size: int
    sha256: str
    visibility: int

    @property
    def role_label(self) -> str:
        return FILE_ROLE.get(self.role, "file")

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "FileInfo":
        return cls(int(d["id"]), str(d.get("filename", "")), int(d.get("role", 0)), str(d.get("format", "")),
                   int(d.get("size") or 0), str(d.get("sha256", "")), int(d.get("visibility") or 0))


def time_text(stamp: int | None) -> str:
    """A unix time in the computer's time zone, e.g. '2026-11-30 01:12' ('' when unknown)."""
    if not stamp or stamp <= 0:
        return ""
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


@dataclass
class LinkInfo:
    """A link from a revision to the exact child revision it pins."""

    id: int
    child_revision_id: int
    child_component_id: int
    type: str
    qty: float | None

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "LinkInfo":
        qty = d.get("qty")
        return cls(int(d["id"]), int(d["child_revision_id"]), int(d["child_component_id"]),
                   str(d.get("type", "references")), None if qty is None else float(qty))


@dataclass
class RevisionInfo:
    id: int
    rev: str
    ref: str
    status: int
    is_current: bool
    is_delivered: bool
    date_release: int | None
    files: list[FileInfo] = field(default_factory=list)
    links: list[LinkInfo] = field(default_factory=list)

    @property
    def released_text(self) -> str:
        """When the revision was released ('' for one that has not been)."""
        return time_text(self.date_release)

    @property
    def status_label(self) -> str:
        return REVISION_STATUS.get(self.status, f"Status {self.status}")

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    @property
    def badges(self) -> list[str]:
        out = [self.status_label]
        if self.is_current:
            out.append("current")
        if self.is_delivered:
            out.append("delivered")
        return out

    def source_file(self) -> FileInfo | None:
        return next((f for f in self.files if f.role == 1), None)

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "RevisionInfo":
        return cls(int(d["id"]), str(d.get("rev", "")), str(d.get("ref", "")), int(d.get("status") or 0),
                   bool(d.get("is_current")), bool(d.get("is_delivered")), d.get("date_release") or None,
                   [FileInfo.parse(f) for f in d.get("files") or []],
                   [LinkInfo.parse(x) for x in d.get("links") or []])


@dataclass
class ComponentInfo:
    id: int
    ref: str
    label: str
    type: str
    drawing_type: int | None
    external: bool
    design_ref: str
    flag: str | None
    current_revision: int | None
    revisions: list[RevisionInfo] = field(default_factory=list)
    children: list[tuple[int, str]] = field(default_factory=list)  # (component id, link type)

    @property
    def type_label(self) -> str:
        base = TYPE_LABEL.get(self.type, self.type.title())
        if self.type == "drawing" and self.drawing_type in DRAWING_TYPE:
            return f"{base} ({DRAWING_TYPE[self.drawing_type]})"
        return base

    @property
    def title(self) -> str:
        return f"{self.ref}  {self.label}".strip()

    @property
    def flag_label(self) -> str:
        return FLAG_LABEL.get(self.flag or "", "")

    @property
    def open_revision(self) -> RevisionInfo | None:
        """The Draft or In review revision, if one is open (there is at most one)."""
        return next((r for r in reversed(self.revisions) if r.is_open), None)

    @property
    def current(self) -> RevisionInfo | None:
        """The latest released revision."""
        return next((r for r in self.revisions if r.id == self.current_revision), None)

    @property
    def updated_text(self) -> str:
        """When its newest released revision was released ('' while it has none: the server does not date drafts)."""
        stamps = [r.date_release for r in self.revisions if r.date_release]
        return time_text(max(stamps)) if stamps else ""

    @property
    def latest(self) -> RevisionInfo | None:
        return self.revisions[-1] if self.revisions else None

    def default_revision(self) -> RevisionInfo | None:
        """What to work on: the open (Draft or In review) revision, else the latest released one, else the newest."""
        return self.open_revision or self.current or self.latest

    def revision(self, revision_id: int) -> RevisionInfo | None:
        return next((r for r in self.revisions if r.id == revision_id), None)

    @property
    def badges(self) -> list[str]:
        """Short state for the tree: the open or current revision, then the flag and 'external'."""
        out = []
        shown = self.open_revision or self.current or self.latest
        if shown:
            out.append(f"{shown.rev} {shown.status_label}")
        else:
            out.append("no revisions")
        if self.flag_label:
            out.append(self.flag_label)
        if self.external:
            out.append("external")
        return out

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "ComponentInfo":
        return cls(int(d["id"]), str(d.get("ref", "")), str(d.get("label", "")), str(d.get("type", "part")),
                   d.get("drawing_type"), bool(d.get("external")), str(d.get("design_ref", "")), d.get("flag") or None,
                   d.get("current_revision"), [RevisionInfo.parse(r) for r in d.get("revisions") or []],
                   [(int(c["component_id"]), str(c.get("link", "references"))) for c in d.get("children") or []])


OLD_SERVER_MESSAGE = ("This DesignTrace server is older than 0.16: it does not report the links between revisions, so files could be missed. "
                      "Update DesignTrace (0.16 or newer) and try again.")


@dataclass
class DesignOverview:
    id: int
    ref: str
    label: str
    components: dict[int, ComponentInfo]
    roots: list[int]
    too_old: bool = False  # the server does not send the fields added in DesignTrace 0.16 (component flag, revision links)

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "DesignOverview":
        tree = d.get("tree") or []
        comps = {c.id: c for c in (ComponentInfo.parse(x) for x in tree)}
        too_old = any("flag" not in c for c in tree) or any("links" not in r for c in tree for r in c.get("revisions") or [])
        return cls(int(d["id"]), str(d.get("ref", "")), str(d.get("label", "")), comps, [int(r) for r in d.get("roots") or []], too_old)

    def walk(self) -> Iterator[tuple[int, ComponentInfo, str]]:
        """Depth-first from the roots: (depth, component, how its parent links to it; '' for a root).

        A component used by several parents appears under each of them. A repeat on the same path
        (which the server's no-cycles rule should prevent) is skipped.
        """
        def visit(comp_id: int, depth: int, link: str, path: tuple[int, ...]):
            comp = self.components.get(comp_id)
            if comp is None or comp_id in path:
                return
            yield depth, comp, link
            for child_id, child_link in comp.children:
                yield from visit(child_id, depth + 1, child_link, path + (comp_id,))

        for root in self.roots:
            yield from visit(root, 0, "", ())

    def unreachable(self) -> list[ComponentInfo]:
        """Own components that the walk never reaches (should be none)."""
        seen = {c.id for _, c, _ in self.walk()}
        return [c for c in self.components.values() if not c.external and c.id not in seen]


@dataclass
class DesignSummary:
    id: int
    ref: str
    label: str
    status: str
    customer: str
    parts: int
    assemblies: int
    drawings: int
    needs: dict[str, bool | None]
    needs_action: bool
    updated: int = 0  # unix time the design was last modified on the server, 0 when not given

    @property
    def title(self) -> str:
        return f"{self.ref}  {self.label}".strip()

    @property
    def updated_text(self) -> str:
        """The last-modified time in the computer's time zone, e.g. '2026-11-30 01:12' ('' when unknown)."""
        return time_text(self.updated)

    @property
    def badges(self) -> list[str]:
        out = [self.status]
        names = {"approval": "approval", "declined": "declined", "eco": "ECO", "needs_update": "needs update", "licence": "licence"}
        out += [names[k] for k, v in self.needs.items() if v and k in names]
        return out

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "DesignSummary":
        return cls(int(d["id"]), str(d.get("ref", "")), str(d.get("label", "")), str(d.get("status", "")),
                   str(d.get("customer", "")), int(d.get("parts") or 0), int(d.get("assemblies") or 0),
                   int(d.get("drawings") or 0), dict(d.get("needs") or {}), bool(d.get("needs_action")),
                   _timestamp(d.get("date_modification")))


@dataclass
class DesignPage:
    total: int
    page: int
    limit: int
    items: list[DesignSummary]

    @property
    def has_more(self) -> bool:
        return (self.page + 1) * self.limit < self.total

    @classmethod
    def parse(cls, d: dict[str, Any]) -> "DesignPage":
        return cls(int(d.get("total") or 0), int(d.get("page") or 0), int(d.get("limit") or 0),
                   [DesignSummary.parse(i) for i in d.get("items") or []])
