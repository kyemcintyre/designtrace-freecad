# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Reading the server's compare answer (GET staff/components/{id}/compare). Pure Python."""

from __future__ import annotations

from . import model

CHANGE_LABEL = {"added": "added", "removed": "removed", "changed": "changed", "unchanged": "unchanged"}


def rows(raw: dict) -> list[tuple[str, str, str, str]]:
    """(file, change, old size, new size) for each file, changed ones first."""
    def size(side) -> str:
        return model.human_size(int(side.get("size") or 0)) if isinstance(side, dict) else ""

    out = [(str(f.get("name", "")), CHANGE_LABEL.get(f.get("change"), str(f.get("change", ""))), size(f.get("from")), size(f.get("to")))
           for f in raw.get("files") or []]
    return sorted(out, key=lambda r: (r[1] == "unchanged", r[0]))


def revision_letter(side) -> str:
    """The server describes each side as {id, rev, ref, status...}."""
    return str(side.get("rev", "")) if isinstance(side, dict) else ""
