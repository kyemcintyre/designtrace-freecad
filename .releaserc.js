// SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-DesignTrace-Commercial
// semantic-release: tag vX.Y.Z, GitHub release with designtrace-freecad-X.Y.Z.zip. Not part of the workbench.
//
// With DESIGNTRACE_COMMIT_VERSION=true (set by the workflow when the RELEASE_TOKEN secret exists) the release also commits the new version
// and date in package.xml and __version__ to main ("chore(release): X.Y.Z [skip ci]"), and the tag points at that commit, so FreeCAD's
// Addon Manager (which reads package.xml from main) shows the real version. Without it the version only exists inside the zip.
const commitVersion = process.env.DESIGNTRACE_COMMIT_VERSION === "true";

const plugins = [
  ["@semantic-release/commit-analyzer", { preset: "conventionalcommits" }],
  ["@semantic-release/release-notes-generator", { preset: "conventionalcommits" }],
  ["@semantic-release/exec", {
    prepareCmd:
      "python3 .github/scripts/package.py --bump ${nextRelease.version}\n" +
      "mkdir -p dist && cat > dist/release-notes.md <<'DESIGNTRACE_NOTES_END'\n${nextRelease.notes}\nDESIGNTRACE_NOTES_END\n" +
      "python3 .github/scripts/package.py ${nextRelease.version} dist dist/release-notes.md",
  }],
];

if (commitVersion) {
  plugins.push(["@semantic-release/git", {
    assets: ["package.xml", "designtrace_fc/__init__.py"],
    message: "chore(release): ${nextRelease.version} [skip ci]",
  }]);
}

plugins.push(["@semantic-release/github", {
  assets: [{ path: "dist/designtrace-freecad-*.zip", label: "FreeCAD package (designtrace-freecad-${nextRelease.version}.zip, unzip into FreeCAD's Mod folder)" }],
  successComment: false,
  failComment: false,
  releasedLabels: false,
}]);

module.exports = { branches: ["main"], tagFormat: "v${version}", plugins };
