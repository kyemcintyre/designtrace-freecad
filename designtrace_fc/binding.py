# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Which DesignTrace component a FreeCAD document is, kept in the document's own metadata (Doc.Meta).

Pure Python: `meta` is the dict FreeCAD gives as `doc.Meta`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PREFIX = "DesignTrace."
KEYS = ("ServerUrl", "DesignId", "DesignRef", "ComponentId", "ComponentRef", "ComponentType")


@dataclass
class Binding:
    server: str
    design_id: int
    design_ref: str
    component_id: int
    component_ref: str
    component_type: str


def read(meta: dict[str, str]) -> Binding | None:
    """The binding stored in a document's Meta, or None if it is not (completely) bound."""
    try:
        return Binding(meta[PREFIX + "ServerUrl"], int(meta[PREFIX + "DesignId"]), meta[PREFIX + "DesignRef"],
                       int(meta[PREFIX + "ComponentId"]), meta[PREFIX + "ComponentRef"], meta.get(PREFIX + "ComponentType", ""))
    except (KeyError, ValueError):
        return None


def write(meta: dict[str, str], b: Binding) -> dict[str, str]:
    """A copy of `meta` with the binding set (other keys kept); FreeCAD wants string values."""
    out = dict(meta)
    out.update({PREFIX + "ServerUrl": b.server, PREFIX + "DesignId": str(b.design_id), PREFIX + "DesignRef": b.design_ref,
                PREFIX + "ComponentId": str(b.component_id), PREFIX + "ComponentRef": b.component_ref,
                PREFIX + "ComponentType": b.component_type})
    return out


def clear(meta: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in meta.items() if not k.startswith(PREFIX)}


def guess_component_type(type_ids: list[str]) -> str:
    """part, assembly or drawing, from the TypeIds of a document's objects."""
    if any(t.startswith("TechDraw::DrawPage") for t in type_ids):
        return "drawing"
    if any(t == "Assembly::AssemblyObject" for t in type_ids):
        return "assembly"
    return "part"


def file_name_for(component_ref: str, label: str) -> str:
    """<component number>-<label>.FCStd, so the number leads (the server expects it)."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", label.strip()).strip("-")[:40]
    return f"{component_ref}-{slug}.FCStd" if slug else f"{component_ref}.FCStd"
