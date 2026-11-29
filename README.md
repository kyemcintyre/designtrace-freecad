# DesignTrace for FreeCAD

A FreeCAD workbench that talks to [DesignTrace](https://github.com/kyemcintyre/designtrace), the
Dolibarr module for design revisions and dependencies. Planned: browse designs, pull and push
files, create designs, parts and assemblies, keep links between files in step, and submit
revisions for review.

> **Status:** early development. So far: the workbench, settings and a connection test.

## Requirements

- FreeCAD 1.1 or later (built-in Assembly workbench)
- A DesignTrace server with the staff write endpoints (branch `feat/cad-plugin-write-api` of
  DesignTrace until it is merged)
- A Dolibarr user with an API key and the DesignTrace rights for what you do (design, component
  and revision read/write; project time for CAD time)

## Install (development)

Copy or symlink this folder into FreeCAD's `Mod` folder (`Std_DlgParameter`: **Help → About FreeCAD →
Open user config folder**, then `Mod/`), restart FreeCAD and pick the **DesignTrace** workbench.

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

`commands.py` and `ui_settings.py` need FreeCAD's Qt and are only compiled in CI.

## Licence

GPL-3.0-or-later, as DesignTrace.
