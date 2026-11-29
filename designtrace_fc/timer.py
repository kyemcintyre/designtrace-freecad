# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""A stopwatch for CAD time on a component. Its start is kept in the settings so a FreeCAD restart does not lose it. Pure Python."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .config import ParamStore

KEY_START, KEY_ID, KEY_REF, KEY_SERVER = "TimerStart", "TimerComponentId", "TimerComponentRef", "TimerServer"


@dataclass
class Running:
    component_id: int
    component_ref: str
    server: str
    started: float
    seconds: int


def minutes_for(seconds: int) -> int:
    """Whole minutes to log: rounded to the nearest minute, at least one for anything over half a minute, else zero."""
    if seconds < 30:
        return 0
    return max(1, int(seconds / 60 + 0.5))


class CadTimer:
    def __init__(self, store: ParamStore, clock: Callable[[], float] = time.time):
        self.store = store
        self.clock = clock

    def running(self) -> Running | None:
        try:
            started = float(self.store.get_string(KEY_START, "") or 0)
            cid = int(self.store.get_string(KEY_ID, "") or 0)
        except ValueError:
            return None
        if started <= 0 or cid <= 0:
            return None
        return Running(cid, self.store.get_string(KEY_REF, ""), self.store.get_string(KEY_SERVER, ""), started,
                       max(0, int(self.clock() - started)))

    def start(self, component_id: int, component_ref: str, server: str) -> None:
        self.store.set_string(KEY_START, repr(self.clock()))
        self.store.set_string(KEY_ID, str(int(component_id)))
        self.store.set_string(KEY_REF, component_ref)
        self.store.set_string(KEY_SERVER, server)

    def clear(self) -> None:
        for key in (KEY_START, KEY_ID, KEY_REF, KEY_SERVER):
            self.store.remove(key)
