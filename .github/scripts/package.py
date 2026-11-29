# SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
"""Build the release package <outdir>/designtrace-freecad-<version>.zip for FreeCAD's Mod folder.

    python .github/scripts/package.py <x.y.z> [outdir] [release-notes.md]
    python .github/scripts/package.py --bump <x.y.z>     (edit package.xml and __version__ in the working tree)

The zip holds one folder, DesignTrace/, to unzip into FreeCAD's Mod folder; its package.xml and __version__ carry <version> and
today's date. The repository gets them only when the release may commit to main (see .releaserc.js), else it keeps 0.0.1.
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
    re.compile(r"^\.releaserc\.js$"),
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


def bump(version: str, root: Path = ROOT) -> None:
    """Write the version (and today's date) into package.xml and __version__ in the working tree; semantic-release commits them when asked."""
    today = datetime.date.today().isoformat()
    pkg = root / "package.xml"
    text = replace_once(pkg.read_text(encoding="utf-8"), r"(<version>)[^<]*(</version>)", version, "<version>")
    pkg.write_text(replace_once(text, r"(<date>)[^<]*(</date>)", today, "<date>"), encoding="utf-8")
    init = root / "designtrace_fc" / "__init__.py"
    init.write_text(replace_once(init.read_text(encoding="utf-8"), r"""(__version__\s*=\s*")[^"]*(")""", version, "__version__"), encoding="utf-8")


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
    if len(argv) == 2 and argv[0] == "--bump":
        if not VERSION.match(argv[1]):
            sys.stderr.write("Usage: python package.py --bump <x.y.z>\n")
            return 1
        bump(argv[1])
        return 0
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
