# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Settings: server address in FreeCAD's parameters, API key in the OS keyring.

The API key is read from, in order: the DESIGNTRACE_API_KEY environment variable, the OS keyring
(the `keyring` Python package), and, only when the user switched it on, FreeCAD's parameter file in
plain text. Without a keyring and without that switch the key cannot be saved.
"""

from __future__ import annotations

import os
from typing import Protocol

from .api import normalise_url

PARAM_PATH = "User parameter:BaseApp/Preferences/Mod/DesignTrace"
KEYRING_SERVICE = "designtrace-freecad"
ENV_API_KEY = "DESIGNTRACE_API_KEY"


class ParamStore(Protocol):
    def get_string(self, name: str, default: str = "") -> str: ...
    def set_string(self, name: str, value: str) -> None: ...
    def remove(self, name: str) -> None: ...
    def get_bool(self, name: str, default: bool = False) -> bool: ...
    def set_bool(self, name: str, value: bool) -> None: ...


class MemoryStore:
    """Used by tests and when FreeCAD is not running."""

    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_string(self, name: str, default: str = "") -> str:
        return str(self.values.get(name, default))

    def set_string(self, name: str, value: str) -> None:
        self.values[name] = value

    def remove(self, name: str) -> None:
        self.values.pop(name, None)

    def get_bool(self, name: str, default: bool = False) -> bool:
        return bool(self.values.get(name, default))

    def set_bool(self, name: str, value: bool) -> None:
        self.values[name] = bool(value)


class FreeCADStore:
    def __init__(self) -> None:
        import FreeCAD  # only available inside FreeCAD

        self._group = FreeCAD.ParamGet(PARAM_PATH)

    def get_string(self, name: str, default: str = "") -> str:
        return self._group.GetString(name, default)

    def set_string(self, name: str, value: str) -> None:
        self._group.SetString(name, value)

    def remove(self, name: str) -> None:
        self._group.RemString(name)

    def get_bool(self, name: str, default: bool = False) -> bool:
        return self._group.GetBool(name, default)

    def set_bool(self, name: str, value: bool) -> None:
        self._group.SetBool(name, value)


def default_store() -> ParamStore:
    try:
        return FreeCADStore()
    except ImportError:
        return MemoryStore()


def _load_keyring():
    try:
        import keyring  # type: ignore

        return keyring
    except Exception:  # not installed, or a broken backend
        return None


class KeyUnavailable(Exception):
    """No safe place to keep the API key."""


class Settings:
    def __init__(self, store: ParamStore | None = None, keyring_module=None, environ=None):
        self.store = store if store is not None else default_store()
        self._keyring = keyring_module if keyring_module is not None else _load_keyring()
        self._environ = environ if environ is not None else os.environ

    # -- server address ----------------------------------------------------------------------

    @property
    def url(self) -> str:
        return self.store.get_string("ServerUrl", "")

    @url.setter
    def url(self, value: str) -> None:
        self.store.set_string("ServerUrl", normalise_url(value) if value.strip() else "")

    # -- work folder -------------------------------------------------------------------------

    @property
    def work_folder(self) -> str:
        """Where designs are pulled to: one folder per design, DSN-0001/..., under this."""
        return self.store.get_string("WorkFolder", "") or os.path.join(os.path.expanduser("~"), "DesignTrace")

    @work_folder.setter
    def work_folder(self, value: str) -> None:
        value = value.strip()
        self.store.set_string("WorkFolder", os.path.abspath(os.path.expanduser(value)) if value else "")

    # -- presentation exports ----------------------------------------------------------------

    @property
    def split_exports(self) -> bool:
        """Whether STEP, STL and 3MF exports are one file per part (a part may have several) instead of one file."""
        return self.store.get_bool("SplitExports", False)

    @split_exports.setter
    def split_exports(self, value: bool) -> None:
        self.store.set_bool("SplitExports", bool(value))

    @property
    def include_hardware(self) -> bool:
        """Whether pushed STEP, STL and 3MF files include parts linked from a file in another folder (magnets, screws...); off by default."""
        return self.store.get_bool("ThreeMFIncludeHardware", False)

    @include_hardware.setter
    def include_hardware(self, value: bool) -> None:
        self.store.set_bool("ThreeMFIncludeHardware", bool(value))

    @property
    def export_formats(self) -> list[str]:
        """Formats uploaded next to the source file on push (step, stl, 3mf, pdf); none by default."""
        from .exports import parse_formats

        return parse_formats(self.store.get_string("ExportFormats", ""))

    @export_formats.setter
    def export_formats(self, value: list[str]) -> None:
        from .exports import parse_formats

        self.store.set_string("ExportFormats", ",".join(parse_formats(",".join(value))))

    # -- API key -----------------------------------------------------------------------------

    @property
    def plaintext_allowed(self) -> bool:
        return self.store.get_bool("AllowPlaintextKey", False)

    @plaintext_allowed.setter
    def plaintext_allowed(self, value: bool) -> None:
        self.store.set_bool("AllowPlaintextKey", value)
        if not value:
            self.store.remove("ApiKeyPlaintext")

    @property
    def keyring_available(self) -> bool:
        return self._keyring is not None

    def key_source(self) -> str:
        """Where the key comes from now: 'environment', 'keyring', 'plaintext' or '' for none."""
        if self._environ.get(ENV_API_KEY, "").strip():
            return "environment"
        if self._keyring is not None and self.url:
            try:
                if self._keyring.get_password(KEYRING_SERVICE, self.url):
                    return "keyring"
            except Exception:
                pass
        if self.plaintext_allowed and self.store.get_string("ApiKeyPlaintext", ""):
            return "plaintext"
        return ""

    def get_api_key(self) -> str:
        env = self._environ.get(ENV_API_KEY, "").strip()
        if env:
            return env
        if self._keyring is not None and self.url:
            try:
                value = self._keyring.get_password(KEYRING_SERVICE, self.url)
                if value:
                    return value
            except Exception:
                pass
        if self.plaintext_allowed:
            return self.store.get_string("ApiKeyPlaintext", "")
        return ""

    def set_api_key(self, key: str) -> str:
        """Save the key for the current server address and return where it went."""
        key = key.strip()
        if not self.url:
            raise KeyUnavailable("Save the server address first")
        if not key:
            raise ValueError("The API key is empty")
        if self._keyring is not None:
            try:
                self._keyring.set_password(KEYRING_SERVICE, self.url, key)
                self.store.remove("ApiKeyPlaintext")
                return "keyring"
            except Exception as exc:
                if not self.plaintext_allowed:
                    raise KeyUnavailable(f"The OS keyring refused the key: {exc}") from None
        if self.plaintext_allowed:
            self.store.set_string("ApiKeyPlaintext", key)
            return "plaintext"
        raise KeyUnavailable(
            "No OS keyring is available in FreeCAD's Python. Install the 'keyring' package for it, "
            "set the DESIGNTRACE_API_KEY environment variable, or tick the option to store the key "
            "in plain text in FreeCAD's settings."
        )

    def clear_api_key(self) -> None:
        if self._keyring is not None and self.url:
            try:
                self._keyring.delete_password(KEYRING_SERVICE, self.url)
            except Exception:
                pass
        self.store.remove("ApiKeyPlaintext")
