# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Small client for DesignTrace's REST API (Dolibarr: /api/index.php/designtrace/...).

Uses only the standard library so it runs inside FreeCAD's bundled Python. TLS is always
verified; plain http is only accepted for localhost, because the API key travels in a header.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import socket
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import __version__

API_PATH = "/api/index.php"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_TIMEOUT = 30
VISIBILITIES = ("hidden", "now", "on_completion")   # what a customer may see of a file: never, now, once the order is delivered


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: Python would resend the DOLAPIKEY header to wherever it points (another host, or plain http)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)

# A failed name lookup never reached the server, so it is safe to try again whatever the method. Windows reports these now and then
# (Errno 11001 getaddrinfo failed) on a VPN, Wi-Fi roaming or a busy resolver, and the next lookup a moment later works.
RETRY_DELAYS = (0.5, 1.5)
_sleep = time.sleep
_MAYBE_SENT = (TimeoutError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError, http.client.HTTPException)


class ApiError(Exception):
    """The server answered with an error, or could not be reached (code 0)."""

    def __init__(self, code: int, message: str, uncertain: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        # True when the request may have reached the server before the connection failed (a timeout or a reset), so a POST
        # may have been carried out. A refused connection, a DNS failure or a bad certificate never got that far.
        self.uncertain = uncertain

    def __str__(self) -> str:
        return f"{self.code}: {self.message}" if self.code else self.message


def normalise_url(url: str) -> str:
    """Return the Dolibarr base URL: no trailing slash, no /api/index.php, https unless localhost."""
    url = (url or "").strip()
    if not url:
        raise ValueError("Enter the address of your Dolibarr server")
    if "://" not in url:
        url = "https://" + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("The address must start with https:// and name a host")
    if parts.scheme == "http" and parts.hostname.lower() not in LOCAL_HOSTS:
        raise ValueError("Use https:// (plain http is only accepted for localhost)")
    path = parts.path.rstrip("/")
    for suffix in ("/api/index.php", "/api"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", "")).rstrip("/")


@dataclass
class ConnectionReport:
    ok: bool = False
    login: str = ""
    dolibarr_version: str = ""
    steps: list[tuple[str, bool, str]] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.steps.append((name, ok, detail))

    def summary(self) -> str:
        lines = [f"{'OK  ' if ok else 'FAIL'} {name}" + (f": {detail}" if detail else "") for name, ok, detail in self.steps]
        return "\n".join(lines)


class Client:
    def __init__(self, base_url: str, api_key: str, timeout: int = DEFAULT_TIMEOUT):
        self.base_url = normalise_url(base_url)
        self.api_key = (api_key or "").strip()
        if not self.api_key:
            raise ValueError("Enter your Dolibarr API key")
        self.timeout = timeout

    # -- low level ---------------------------------------------------------------------------

    def _url(self, path: str, query: dict[str, Any] | None = None) -> str:
        url = f"{self.base_url}{API_PATH}/{path.lstrip('/')}"
        if query:
            clean = {k: v for k, v in query.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        return url

    def _open(self, req: urllib.request.Request, stream: tuple[Any, int] | None = None):
        """`_OPENER.open(req)`, trying again (see RETRY_DELAYS) when the server's name could not be looked up."""
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                return _OPENER.open(req, timeout=self.timeout)
            except urllib.error.URLError as exc:
                if not isinstance(exc.reason, socket.gaierror) or attempt >= len(RETRY_DELAYS):
                    raise
                _sleep(RETRY_DELAYS[attempt])
                if stream is not None:
                    stream[0].seek(0)

    def request(self, method: str, path: str, body: Any = None, query: dict[str, Any] | None = None,
                stream: tuple[Any, int] | None = None) -> Any:
        """`stream` = (open binary file holding a JSON body, its length): sent from disk, so a big upload is never held in memory."""
        data: Any = None
        headers = {
            "DOLAPIKEY": self.api_key,
            "Accept": "application/json",
            "User-Agent": f"designtrace-freecad/{__version__}",
        }
        if stream is not None:
            data = stream[0]
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(int(stream[1]))
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self._url(path, query), data=data, headers=headers, method=method)
        try:
            with self._open(req, stream) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise self._error_from_http(exc) from None
        except urllib.error.URLError as exc:
            raise ApiError(0, f"Cannot reach the server: {exc.reason}", uncertain=isinstance(exc.reason, _MAYBE_SENT)) from None
        except (http.client.HTTPException, OSError) as exc:  # TimeoutError is an OSError; HTTPException is not
            raise ApiError(0, f"Cannot reach the server: {exc}", uncertain=isinstance(exc, _MAYBE_SENT)) from None
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ApiError(0, "The server answered with something that is not JSON (is the address right?)") from None

    @staticmethod
    def _error_from_http(exc: urllib.error.HTTPError) -> ApiError:
        try:
            return Client._describe_http_error(exc)
        finally:
            exc.close()

    @staticmethod
    def _describe_http_error(exc: urllib.error.HTTPError) -> ApiError:
        if exc.code in (301, 302, 303, 307, 308):
            where = exc.headers.get("Location", "") if exc.headers else ""
            return ApiError(exc.code, "The server redirected the request" + (f" to {where}" if where else "") +
                            ". Redirects are not followed because they would carry your API key along; "
                            "enter the address it redirects to in Settings.")
        message = exc.reason or "Error"
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            error = payload.get("error", {}) if isinstance(payload, dict) else {}
            message = error.get("message") or message
        except (ValueError, OSError):
            pass
        return ApiError(exc.code, str(message))

    def get(self, path: str, query: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, query=query)

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body=body if body is not None else {})

    def put(self, path: str, body: Any = None) -> Any:
        return self.request("PUT", path, body=body if body is not None else {})

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def _storage_request(self, location: str) -> urllib.request.Request:
        """The request for the presigned link DesignTrace redirects a file in S3 to. It never carries the API key: the link itself
        is the credential (signed and short-lived), and the bucket is another host."""
        parts = urllib.parse.urlsplit(location)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ApiError(0, f"The server sent the download to an address this plugin will not use: {location[:80]}")
        return urllib.request.Request(location, headers={"Accept": "*/*", "User-Agent": f"designtrace-freecad/{__version__}"}, method="GET")

    def _open_download(self, req: urllib.request.Request) -> tuple[Any, str]:
        """Open the download and return (response, announced SHA-256). A file kept in S3 is answered with a 307 to a presigned link
        (header X-DesignTrace-Storage: s3), which is followed once, without the API key. Any other redirect is refused."""
        try:
            resp = self._open(req)
            return resp, (resp.headers.get("X-Content-SHA256") or "").strip().lower()
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location", "") if exc.headers else ""
            stored = exc.code == 307 and (exc.headers.get("X-DesignTrace-Storage", "") if exc.headers else "").lower() == "s3" and location
            announced = (exc.headers.get("X-Content-SHA256") or "").strip().lower() if exc.headers else ""
            if not stored:
                raise
            exc.close()
        try:
            return self._open(self._storage_request(location)), announced
        except urllib.error.HTTPError as exc:
            try:
                raise ApiError(exc.code, f"The file store refused the download ({exc.code} {exc.reason}); the link may have expired, so try again.") from None
            finally:
                exc.close()

    def download_file(self, file_id: int, dest: str | Path, expected_sha256: str = "") -> str:
        """Stream GET staff/files/{id}/content to `dest` and return its SHA-256.

        The file is written to `<dest>.part` and only moved into place when its SHA-256 matches both the
        server's header and `expected_sha256` (when given); otherwise nothing is left behind.
        """
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        headers = {"DOLAPIKEY": self.api_key, "Accept": "*/*", "User-Agent": f"designtrace-freecad/{__version__}"}
        req = urllib.request.Request(self._url(f"designtrace/staff/files/{int(file_id)}/content"), headers=headers, method="GET")
        try:
            digest = hashlib.sha256()
            resp, announced = self._open_download(req)
            with resp:
                with open(part, "wb") as out:
                    for chunk in iter(lambda: resp.read(1 << 16), b""):
                        digest.update(chunk)
                        out.write(chunk)
            sha = digest.hexdigest()
            if announced and sha != announced:
                raise ApiError(0, f"The download was corrupted (SHA-256 does not match the server's header): {dest.name}")
            if expected_sha256 and sha != expected_sha256.strip().lower():
                raise ApiError(0, f"The file differs from the server's record (SHA-256 mismatch): {dest.name}")
            os.replace(part, dest)
            return sha
        except urllib.error.HTTPError as exc:
            raise self._error_from_http(exc) from None
        except urllib.error.URLError as exc:
            raise ApiError(0, f"Cannot reach the server: {exc.reason}") from None
        except (http.client.HTTPException, OSError) as exc:
            raise ApiError(0, f"Download failed: {exc}") from None
        finally:
            try:
                os.unlink(part)
            except OSError:
                pass

    # -- designs (staff endpoints) ----------------------------------------------------------

    def staff_designs(self, q: str = "", page: int = 0, limit: int = 50, **filters: Any) -> Any:
        """GET staff/designs: `filters` are the endpoint's own (status, needs, socid, ownership, sort...)."""
        query = {"q": q or None, "page": page, "limit": limit}
        query.update(filters)
        return self.get("designtrace/staff/designs", query)

    def staff_design_overview(self, design_id: int) -> Any:
        """GET staff/designs/{id}/overview: every component with every revision and file."""
        return self.get(f"designtrace/staff/designs/{int(design_id)}/overview")

    # -- writing (staff endpoints; needs the DesignTrace write endpoints) ---------------------

    @staticmethod
    def _need(reply: Any, *keys: str) -> dict[str, Any]:
        """The reply, checked to be an object holding `keys`; a reply from another DesignTrace version may not."""
        if not isinstance(reply, dict) or any(k not in reply for k in keys):
            missing = ", ".join(k for k in keys if not isinstance(reply, dict) or k not in reply)
            raise ApiError(0, f"The server's reply has no {missing} (a different DesignTrace version?)")
        return reply

    def _create(self, path: str, body: dict[str, Any], what: str) -> dict[str, Any]:
        """POST that makes a new object. A lost connection leaves it unknown whether the server made it, and a second
        try would make a duplicate (design and component numbers are never reused), so the message says to check first."""
        try:
            reply = self.post(path, body)
        except ApiError as exc:
            if exc.code == 0 and exc.uncertain:
                raise ApiError(0, f"{exc.message} The server may already have created the {what}; check for it before trying again.", uncertain=True) from exc
            raise
        return self._need(reply, "id", "ref")

    def create_design(self, label: str, description: str = "", ownership: str = "workshop") -> dict[str, Any]:
        return self._create("designtrace/staff/designs", {"label": label, "description": description, "ownership": ownership}, "design")

    def create_component(self, design_id: int, type: str, label: str = "", drawing_type: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"type": type, "label": label}
        if drawing_type:
            body["drawing_type"] = drawing_type
        return self._create(f"designtrace/staff/designs/{int(design_id)}/components", body, "component")

    def create_revision(self, component_id: int, eco_id: int | None = None, description: str = "",
                        material: str = "", process: str = "", machine: str = "") -> dict[str, Any]:
        """Start the next Draft revision. Material, process and machine can only be given here (the API does not edit them later)."""
        body: dict[str, Any] = {"description": description}
        if eco_id:
            body["eco_id"] = int(eco_id)
        for key, value in (("material", material), ("process", process), ("machine", machine)):
            if str(value).strip():
                body[key] = str(value).strip()
        return self._create(f"designtrace/staff/components/{int(component_id)}/revisions", body, "revision")

    def upload_revision_file(self, revision_id: int, path: str | Path, role: str = "") -> dict[str, Any]:
        """POST staff/revisions/{id}/files: the file goes up base64 in a JSON body. The body is written to a temporary file in pieces
        and sent from there, so the plugin never holds the whole file (or its base64 text) in memory; the server does decode it whole."""
        path = Path(path)
        route = f"designtrace/staff/revisions/{int(revision_id)}/files"
        with tempfile.TemporaryFile() as body:
            body.write(f'{{"filename": {json.dumps(path.name)}, "role": {json.dumps(role)}, "filecontent": "'.encode("utf-8"))
            with open(path, "rb") as src:
                for chunk in iter(lambda: src.read(3 << 20), b""):  # a multiple of 3 bytes, so the pieces join into one valid base64 text
                    body.write(base64.b64encode(chunk))
            body.write(b'"}')
            length = body.tell()
            body.seek(0)
            reply = self.request("POST", route, stream=(body, length))
        return self._need(reply, "file_id", "filename", "sha256")

    def set_file_visibility(self, file_id: int, visibility: str) -> Any:
        """POST staff/files/{id}/visibility: 'hidden', 'now' or 'on_completion' (production files always stay hidden)."""
        if visibility not in VISIBILITIES:
            raise ValueError(f"Visibility must be one of {', '.join(VISIBILITIES)}")
        return self.post(f"designtrace/staff/files/{int(file_id)}/visibility", {"visibility": visibility})

    def staff_open_ecos(self) -> list[dict[str, Any]]:
        """The open change orders (Draft, Approved or Implemented) as staff triage lists them: id, ref, summary, status."""
        reply = self.get("designtrace/staff/triage")
        rows = reply.get("ecos") if isinstance(reply, dict) else None
        return [r for r in (rows or []) if isinstance(r, dict) and r.get("id")]

    def delete_revision_file(self, file_id: int) -> Any:
        return self.delete(f"designtrace/staff/files/{int(file_id)}")

    def submit_revision(self, revision_id: int) -> dict[str, Any]:
        return self.post(f"designtrace/staff/revisions/{int(revision_id)}/submit")

    def sync_children(self, revision_id: int, children: list[dict[str, Any]]) -> dict[str, Any]:
        return self.put(f"designtrace/staff/revisions/{int(revision_id)}/children", {"children": children})

    def release_revision(self, revision_id: int) -> dict[str, Any]:
        return self.post(f"designtrace/staff/revisions/{int(revision_id)}/release")

    def acknowledge_link(self, link_id: int, note: str) -> dict[str, Any]:
        return self.post(f"designtrace/staff/links/{int(link_id)}/acknowledge", {"note": note})

    def compare_component(self, component_id: int, from_revision: int = 0, to_revision: int = 0) -> dict[str, Any]:
        return self.get(f"designtrace/staff/components/{int(component_id)}/compare", {"from": from_revision or None, "to": to_revision or None})

    def log_time(self, component_id: int, seconds: int, note: str = "", date: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"seconds": int(seconds), "note": note}
        if date:
            body["date"] = date
        return self.post(f"designtrace/staff/components/{int(component_id)}/time", body)

    # -- connection test ---------------------------------------------------------------------

    def check_connection(self) -> ConnectionReport:
        """Check the server, the key and the DesignTrace rights, stopping at the first failure."""
        report = ConnectionReport()
        try:
            status = self.get("status")
            version = (status or {}).get("success", {}).get("dolibarr_version", "") if isinstance(status, dict) else ""
            report.dolibarr_version = str(version)
            report.add("Server answers", True, f"Dolibarr {version}" if version else "")
        except ApiError as exc:
            report.add("Server answers", False, str(exc))
            return report

        try:
            info = self.get("users/info")
            report.login = str((info or {}).get("login", "")) if isinstance(info, dict) else ""
            report.add("API key accepted", True, f"user {report.login}" if report.login else "")
        except ApiError as exc:
            hint = " (check the key, and that the user can use the API)" if exc.code in (401, 403) else ""
            report.add("API key accepted", False, f"{exc}{hint}")
            return report

        try:
            self.get("designtrace/staff/triage")
            report.add("DesignTrace rights", True, "can read designs")
        except ApiError as exc:
            if exc.code == 404:
                hint = "the DesignTrace module is not enabled or its API is not available"
            elif exc.code == 403:
                hint = f"{exc.message} (give this user the DesignTrace design rights)"
            else:
                hint = str(exc)
            report.add("DesignTrace rights", False, hint)
            return report

        report.ok = True
        return report
