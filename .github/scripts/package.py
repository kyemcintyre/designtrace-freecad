# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Build the release package <outdir>/designtrace-freecad-<version>.zip for FreeCAD's Mod folder.

    python .github/scripts/package.py <x.y.z> [outdir] [release-notes.md]

The zip holds one folder, DesignTrace/, to unzip into FreeCAD's Mod folder. The version is never committed: the repository
says 0.0.1, and only the copies inside the zip get <version>/<date> in package.xml and __version__ in designtrace_fc/__init__.py.
With release notes, the zip also holds CHANGELOG.md with them. Only files tracked by git are packaged, minus development
files (tests, CI, release tooling). Run by semantic-release, which attaches the zip to the GitHub release of tag v<x.y.z>.
"""

from __future__ import annotations

import datetime
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = "DesignTrace"
EXCLUDE = (
    re.compile(r"^\.github/"),
    re.compile(r"^tests/"),
    re.compile(r"^\.gitignore$"),
    re.compile(r"^\.releaserc\.json$"),
    re.compile(r"^package(-lock)?\.json$"),
    re.compile(r"(^|/)__pycache__/"),
)
VERSION = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return sorted(f for f in out.split("\0") if f and not any(p.search(f) for p in EXCLUDE) and (ROOT / f).is_file())


def replace_once(text: str, pattern: str, replacement: str, name: str) -> str:
    new, count = re.subn(pattern, lambda m: m.group(1) + replacement + m.group(2), text)
    if count != 1:
        raise SystemExit(f"Expected exactly one {name} to replace, found {count}")
    return new


def build(version: str, outdir: Path, notes: str = "") -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    target = outdir / f"designtrace-freecad-{version}.zip"
    today = datetime.date.today().isoformat()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in tracked_files():
            data = (ROOT / name).read_bytes()
            if name == "package.xml":
                text = data.decode("utf-8")
                text = replace_once(text, r"(<version>)[^<]*(</version>)", version, "<version>")
                text = replace_once(text, r"(<date>)[^<]*(</date>)", today, "<date>")
                data = text.encode("utf-8")
            elif name == "designtrace_fc/__init__.py":
                text = replace_once(data.decode("utf-8"), r"""(__version__\s*=\s*")[^"]*(")""", version, "__version__")
                data = text.encode("utf-8")
            zf.writestr(f"{FOLDER}/{name}", data)
        if notes.strip():
            zf.writestr(f"{FOLDER}/CHANGELOG.md", notes.strip() + "\n")
    return target


def main(argv: list[str]) -> int:
    if not argv or not VERSION.match(argv[0]):
        sys.stderr.write("Usage: python package.py <x.y.z> [outdir] [release-notes.md]\n")
        return 1
    outdir = Path(argv[1] if len(argv) > 1 else "dist")
    if not outdir.is_absolute():
        outdir = ROOT / outdir
    notes = Path(argv[2]).read_text(encoding="utf-8") if len(argv) > 2 and Path(argv[2]).is_file() else ""
    print(build(argv[0], outdir, notes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
