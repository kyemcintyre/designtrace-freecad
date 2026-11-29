# DesignTrace for FreeCAD

A FreeCAD workbench that talks to [DesignTrace](https://github.com/kyemcintyre/designtrace), the
Dolibarr module for design revisions and dependencies. Planned: browse designs, pull and push
files, create designs, parts and assemblies, keep links between files in step, and submit
revisions for review.

> **Status:** early development. So far: the workbench, settings, a connection test, a design
> browser and pull (download and open).

## Requirements

- FreeCAD 1.1 or later (built-in Assembly workbench)
- A DesignTrace server with the staff write endpoints (branch `feat/cad-plugin-write-api` of
  DesignTrace until it is merged)
- A Dolibarr user with an API key and the DesignTrace rights for what you do (design, component
  and revision read/write; project time for CAD time)

## Install (development)

Copy or symlink this folder into FreeCAD's `Mod` folder (**Help → About FreeCAD →
Open user config folder**, then `Mod/`), restart FreeCAD and pick the **DesignTrace** workbench.

## Browsing designs

**DesignTrace → Browse designs** opens a dock with the server's designs (search by DSN, name,
customer or part number). Pick one to see its component tree: assemblies and drawings with the
parts they use or depict, each with its revisions and files. Badges show the open or current
revision and its status, **Needs update** flags, and components that belong to another design
(*external*, in italics). It needs the `flag` field and the revision `links` on the design overview,
which are in DesignTrace branch `feat/cad-plugin-write-api`.

## Pulling and opening

Select a component (or one of its revisions) in the browser and press **Pull & open**. It downloads the
source file of that revision (by default the open Draft, else the latest released one) and of
everything it pins: an assembly's parts, a drawing's model, at the exact revisions the links name.
Every file is checked against its SHA-256, then the top file opens in FreeCAD.

Files go to `<work folder>/<DSN>/<file name>`, one flat folder per design, so FreeCAD's relative links
between files keep working. A part that belongs to another design sits in that design's folder next to
yours. The work folder is set in Settings (default `~/DesignTrace`); it remembers what it pulled in
`.designtrace/manifest.json`.

If a file here differs from the server's it is shown as a conflict: you can replace it (your copy is kept
as `<name>.local-<time>`) or skip it. Documents that are open in FreeCAD are never overwritten: close them
first.

## Settings and the API key

**DesignTrace → Settings...** takes the server address and your own Dolibarr API key, and
**Test connection** checks the server, the key and the DesignTrace rights step by step.

The address must be `https://` (plain `http://` only for localhost). The key is kept, in order of
preference, in:

1. the `DESIGNTRACE_API_KEY` environment variable (nothing is saved),
2. the OS keyring, if the `keyring` Python package is available to FreeCAD,
3. FreeCAD's settings file in plain text, only if you tick the option for it.

FreeCAD's bundled Python usually has no `keyring`. To add it, install it for that Python, e.g.
`<FreeCAD python> -m pip install keyring`, or use the environment variable.

## Development

The client and settings code (`designtrace_fc/api.py`, `config.py`) does not import FreeCAD, so the
tests run anywhere:

```sh
python -m unittest discover -s tests -t . -v
```

`commands.py`, `ui_settings.py` and `ui_browser.py` need FreeCAD and are only compiled in CI. The
panels were also run headless with PySide6 against a stub server (`QT_QPA_PLATFORM=offscreen`).

## Licence

GPL-3.0-or-later, as DesignTrace.
