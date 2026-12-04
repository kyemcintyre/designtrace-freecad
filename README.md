# DesignTrace for FreeCAD

A FreeCAD workbench that talks to [DesignTrace](https://github.com/kyemcintyre/designtrace), the
Dolibarr module for design revisions and dependencies. Planned: browse designs, pull and push
files, create designs, parts and assemblies, keep links between files in step, and submit
revisions for review.

> **Status:** early development. So far: the workbench, settings, a connection test, a design
> browser and pull (download and open).

## Requirements

- FreeCAD 1.1 or later, including 26.3 (built-in Assembly workbench)
- DesignTrace **0.16 or newer**, which adds the staff write endpoints and the `flag` / revision `links` fields of the design overview.
  Browsing, release and compare also work on 0.14.0, but pulling stops with a message there, because without the links an
  assembly's parts would be missed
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
which are in DesignTrace 0.16 and newer.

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

## Creating and pushing

All three need DesignTrace 0.16 or newer (the write endpoints) and a staff API key with
the design, component and revision write rights.

- **New design...** asks for a name, description and ownership and creates it on the server (customer and project are set in DesignTrace afterwards).
- **Add document to DesignTrace...** turns the open document into a component: pick the design (the dialog lists up to 200 active designs; type in the search box and press Enter to find others), the type (guessed
  from the document: a TechDraw page is a drawing, an Assembly object an assembly, anything else a part) and a name. The plugin
  creates the component, saves the document in your work folder as `<DSN>/<PRT-0001>-<name>.FCStd`, records which component it is in
  the document's own metadata (`DesignTrace.*` in File > Project information), and pushes it.
- **Push to DesignTrace...** saves the document if it changed and uploads it as the source file of the component's
  Draft revision (a new Draft revision is created, with your change notes, when there is none). Pushing overwrites the Draft's
  file; there is no conflict check. A revision that is In review is refused until it is back in Draft.
  Nothing is sent when the server already has exactly this file.

### Assemblies and drawings

Push also looks at the files an assembly or drawing links to (the built-in Assembly workbench's links, and the
sources of TechDraw views) and keeps DesignTrace's links in step with them, `Uses` with a quantity from an assembly, `Depicts` from a drawing,
`References` for anything else:

- Every file it links to must be a DesignTrace component in your work folder (added, or pulled). Otherwise the push stops and names the file.
- A linked file that changed since it was pulled or pushed is pushed first, so parts go before the assemblies that use them,
  and the assembly's links pin the revisions just pushed. Open documents that were changed are saved first.
- The links of the Draft are replaced by what FreeCAD says, and the dialog lists what is added, changed or removed.
  A part's links are never touched, and no revision is created just to change links.
- DesignTrace decides what is allowed (a revision cannot be sent for review while a child is still a Draft, and so on);
  its message is shown as it is.

One FreeCAD file is one component. Uploads are base64 in JSON, so the server's PHP upload limits apply (about a third more is sent than the file's size). The plugin sends them from a temporary file in pieces, so it does not hold the whole file in memory; the server does.

**Show links...** (toolbar and menu) previews this without pushing: every link the open assembly or drawing has, against the Draft on DesignTrace (or the latest release when there is no Draft), marked *to add*, *to change*, *to remove*, *in step*, or *not in DesignTrace* for a linked file that is not a component yet. Nothing is sent.

An assembly or drawing has to be **open in FreeCAD** for its links to be read. If a changed assembly that is linked from the one you push is not open, the Push dialog warns that its links were not read (a new revision of it would start without links); open it and push again.

## Revision workflow

Select a component in the browser:

- **Local** column: *in sync*, *local changes* (you edited the file), *newer on server* (someone pushed or released a different file) or *changed in both*, compared with the file as you last pulled or pushed it. *not pulled* means nothing of it is in your work folder.
- **Submit for review** sends the Draft revision for review; **Release...** releases the revision in review. DesignTrace's refusal reason is shown as it is (for example a child that is not released yet). Sending a revision back to Draft is done in Dolibarr.
- **Compare** lists the files of the selected revision against the one before it (no revision selected: the latest two).
- **Needs update**: when a child is released, the assemblies and drawings that pin an older revision of it are flagged. Pull the new child, open the parent, and **Push**: the file is unchanged but its links now point at newer revisions, so the plugin makes a new Draft revision with the same file and re-pins the links. If the old pin is fine, **No change needed...** acknowledges the link with a note. That needs the DesignTrace right to acknowledge flags (`componentrevision acknowledgeflag`) on top of write access.

## Presentation files

**Revision details and visibility.** When a push creates a revision, the Push dialog also takes *material*, *process*, *machine* and an open *change order* (listed from DesignTrace), applied to every new revision of that push. The API only accepts these when a revision is created, so they cannot be edited afterwards from here. A *Customer can see these files* choice (Hidden, Visible now, Visible on completion; remembered) is set on each uploaded presentation file; it needs the manage-visibility right, and if it is refused the file is still uploaded and the message says so.

**Files...** (browser) lists the files of the selected revision: upload with a role (automatic, source, presentation or production, which is never shown to customers), replace a file in place (same name, role and visibility), delete, change visibility, download, and preview (images, and the thumbnail stored inside a FreeCAD document). Uploading, replacing and deleting only work on a Draft revision; visibility can change on any.

**Push changes...** (browser, with a design selected) pushes every component of that design whose local file changed, in one Push dialog (open documents are saved first; a component that cannot be pushed is left out with a note). **Insert into assembly** pulls the selected part or assembly and adds an App::Link to it in the open assembly; push the assembly to pin that revision.

In the Push dialog, tick **STEP**, **STL** or **3MF** (parts and assemblies) or **PDF** (drawings) to upload an export
next to the source file, as a *presentation* file of the same revision, named like the source (`PRT-0001-bracket.step`).
Your choice is remembered. The export is made from the document as it is open in FreeCAD (its visible top-level objects, or the first
TechDraw page for a PDF). A **3MF** is written by the plugin itself with one named object per part: assemblies, App::Part and
groups are opened up, each part keeps its label (a trailing `_Link` dropped) and its assembled position, and parts linked from a
file in another folder (magnets, screws: hardware) are left out of STEP, STL and 3MF alike (these are made from the parts found, so a STEP keeps part names but not colours) unless you tick *Include hardware* in Settings, and hidden objects inside an assembly are not exported. A part has one source file but may have several STEP, STL or 3MF files: tick *One file per part* in the Push dialog (remembered) and an assembly uploads `<source>-<part>.<fmt>` for each part instead of a single file; a file that is not open is not exported. A drawing's PDF has one page for each TechDraw page of the document: the Push dialog lists them in tree order, and you tick the ones to include and drag them (or use Move up / Move down) into the order you want before pushing. The pages are joined by a small built-in PDF joiner (pypdf is used instead when FreeCAD's Python has it). When a part or assembly has more than one body, ticking **STEP**, **STL** or **3MF** in the Push dialog lists its bodies (all ticked) so you choose which go into that file: the STEP and STL lists are tick boxes, and the 3MF list works like the pages of a PDF (tick, drag or use Move up/down to choose and order them). An export that fails is reported, and the push itself still stands. When everything is already on the server, Push still offers to upload presentation files (STEP, STL, 3MF, PDF) to the Draft revision that has the source, replacing files of the same name; a released revision is locked, so for that the dialog explains there is nothing to add files to.
Visibility to customers is set in DesignTrace as for any file. STEP, STL and 3MF exports have been tried in a real FreeCAD on small test documents; PDF export has not.

## CAD time

**Start CAD timer** on a document that is a component, **Stop CAD timer and log time...** when done: the time (editable, in whole
minutes) and a note are logged on the component's project through DesignTrace, so they roll up to the design. The
timer survives a FreeCAD restart, and stays running if the server refuses the entry, so nothing is lost. You need the project-time right in DesignTrace.

In the browser, **Open in Dolibarr** (button, or right-click a design, component or revision) opens its page in your web browser, and **Download presentation files...** saves the STEP, STL, 3MF and PDF files of the selected revision (the open or current one when you select the component) to a folder you choose. A file already in that folder with the same content is skipped, and a different file with the same name is never overwritten. The Dolibarr pages are assumed to be at `<server>/custom/designtrace/`.

## Settings and the API key

The browser checks the server for changes on its own every 30 minutes (Settings: never, 15, 30, 60 or 120 minutes). It keeps your selection, skips the check while the panel is hidden or a dialog is open, and leaves the list as it was if the server cannot be reached.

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

Dual licensed, by Kye McIntyre (Kye's Workshop):

- **GPL-3.0-or-later** (`LICENSE`): free to use, change and share under the GPL's terms, including that anything you distribute
  that is based on it must be GPL too.
- **Commercial licence** (`COMMERCIAL-LICENSE.md`): for using it without the GPL's conditions, for example inside a product or
  service you do not want to open-source. Contact info@kyemcintyre.net.

You may choose either. Contributions need the agreement described in `CONTRIBUTING.md`.

## Releases (maintainers)

Pushes to `main` run semantic-release from the Conventional Commit messages: it tags `vX.Y.Z` and attaches `designtrace-freecad-X.Y.Z.zip` (unzip into FreeCAD's `Mod` folder) to a GitHub release. The version and date in that zip's `package.xml` are always set.

To also commit them to `main` (`chore(release): X.Y.Z [skip ci]`, so FreeCAD's Addon Manager, which reads `package.xml` from `main`, shows the real version), the release has to push past `main`'s pull-request rule. Use a GitHub App:

1. Create a GitHub App (Settings → Developer settings → GitHub Apps) with repository permission **Contents: Read and write**, no webhook, installable by you only. Install it on this repository only.
2. Generate a private key for the App. Add the App's **Client ID** as the Actions variable `RELEASE_APP_CLIENT_ID` and the key's whole `.pem` text as the Actions secret `RELEASE_APP_PRIVATE_KEY`.
3. Add the App under **Settings → Rules → Rulesets → main → Bypass list** (mode: always).

(A fine-grained personal access token with Contents: Read and write, saved as the secret `RELEASE_TOKEN` from someone who can bypass the ruleset, also works.)

Without either, the release still works and the repository keeps `0.0.1`.
