# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""3MF files with one named object per part. Pure Python (no FreeCAD).

FreeCAD's own 3MF export leaves parts unnamed, so the file is written here from tessellated shapes.
Based on Kye's Export_Selected_3MF macro. Units are millimetres.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Iterable, Sequence
from xml.sax.saxutils import quoteattr

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    "</Types>\n"
)
RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    ' <Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    "</Relationships>\n"
)

Vertex = tuple[float, float, float]
Triangle = tuple[int, int, int]
Part = tuple[str, list[Vertex], list[Triangle]]


def safe_name(label: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", label).strip() or "Part"


def clean_label(label: str, is_link: bool = False) -> str:
    """A link's label without its trailing '_Link'."""
    if is_link and label.endswith("_Link") and len(label) > 5:
        return label[:-5]
    return label


def unique(names: Iterable[str]) -> list[str]:
    """Repeated names get _2, _3, ... so every part in the file has its own."""
    seen: dict[str, int] = {}
    out: list[str] = []
    for n in names:
        if n in seen:
            seen[n] += 1
            out.append(f"{n}_{seen[n]}")
        else:
            seen[n] = 1
            out.append(n)
    return out


def part_names(labels: Iterable[str]) -> list[str]:
    return unique(safe_name(label) for label in labels)


def merge_mesh(points: Sequence[Sequence[float]], triangles: Sequence[Sequence[int]]) -> tuple[list[Vertex], list[Triangle]]:
    """Merge coincident vertices (so neighbouring faces share points) and drop degenerate triangles."""
    index: dict[Vertex, int] = {}
    verts: list[Vertex] = []
    remap: list[int] = []
    for p in points:
        key = (round(float(p[0]), 4), round(float(p[1]), 4), round(float(p[2]), 4))
        if key not in index:
            index[key] = len(verts)
            verts.append(key)
        remap.append(index[key])
    out: list[Triangle] = []
    for a, b, c in triangles:
        a, b, c = remap[a], remap[b], remap[c]
        if a != b and b != c and a != c:
            out.append((a, b, c))
    return verts, out


def model_xml(parts: Sequence[Part], application: str = "FreeCAD (DesignTrace)") -> str:
    objs, items = [], []
    for i, (name, verts, tris) in enumerate(parts, 1):
        v = "".join('<vertex x="%.4f" y="%.4f" z="%.4f"/>' % p for p in verts)
        t = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % tr for tr in tris)
        objs.append(
            '<object id="%d" name=%s type="model"><mesh><vertices>%s</vertices><triangles>%s</triangles></mesh></object>'
            % (i, quoteattr(name), v, t)
        )
        items.append('<item objectid="%d"/>' % i)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        "<metadata name=\"Application\">%s</metadata>\n"
        "<resources>%s</resources>\n<build>%s</build>\n</model>\n"
        % (application.replace("&", "&amp;").replace("<", "&lt;"), "".join(objs), "".join(items))
    )


def write_3mf(path: str | Path, parts: Sequence[Part]) -> Path:
    path = Path(path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", model_xml(parts))
    return path
