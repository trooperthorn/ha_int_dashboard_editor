# Operations

## Test gate

The Home Assistant harness imports `fcntl`, so the suite runs in WSL Ubuntu with
Python 3.14.2 or later, never on the Windows host:

```bash
wsl -e bash -lc 'cd /mnt/c/Users/<you>/repos/ha_int_dashboard_editor && ~/socvenv/bin/python -m pytest tests -q'
```

Venv: `python3.14 -m venv ~/socvenv && ~/socvenv/bin/pip install -r requirements_test.txt`.
The harness is `pytest-homeassistant`, which core publishes from its own
`packages/pytest-homeassistant` with the version number of the core release, and
each release pins `homeassistant` to that version. The pin 2026.12.0 therefore
installs core 2026.12.0, and CI asserts that version and Python 3.14.2 or later, the
floor core 2026.12 requires. Install no other harness next to it: the community
`pytest-homeassistant-custom-component` supplies overlapping fixtures and stopped at
core 2026.10.4. `pytest.ini` carries the settings the harness README asks for,
including `-p no:respx`, which keeps the respx pytest plugin from importing httpx
before core installs its alias. The frontend package is pinned by hand because the
panel tests set up the real `frontend` and `panel_custom` components and the harness
does not install it. Move the pin together with the harness, to the
`home-assistant-frontend` version in `homeassistant/package_constraints.txt` of the
core release that harness installs (20261125.4 for core 2026.12.0). Dependabot is
told to ignore the package so the pin does not drift ahead of the core under test,
and it groups `pytest-homeassistant` with `homeassistant`, which the harness pins
exactly. The full gate is `ruff check`,
`mypy --python-version 3.14 custom_components/dashboard_editor/`, `pytest tests`, the
frontend bundle drift check, and `python scripts/build_release_artifacts.py --validate-only`.

## Frontend

`custom_components/dashboard_editor/frontend` is a Lit panel built with rollup:

```bash
cd custom_components/dashboard_editor/frontend && npm ci && npm run build
```

`dist/dashboard-editor-panel.js` is committed; CI rebuilds it and fails on drift.
The integration serves it at `/api/panel_custom/dashboard_editor` with a content
hash as the cache token and registers the sidebar entry "Dashboard editor" for
administrators.

## Release path

A merge to `main` is the release. `release.yml` reruns the test and validate
workflows, validates the manifest version, builds the deterministic
`dashboard_editor.zip`, generates the SPDX SBOM and checksums, attests both, and
publishes an immutable tag and release. `prepare-release.yml` runs after every
Release run on `main` and opens the CalVer bump PR when the component changed since
the last release; it needs the repository variable `RELEASE_AUTOMATION_CLIENT_ID`
and the secret `RELEASE_AUTOMATION_PRIVATE_KEY` of the release GitHub App.

Verification of a release:

```bash
gh release download vYYYY.MM.DD.N -R trooperthorn/ha_int_dashboard_editor -p dashboard_editor.zip -p SHA256SUMS
sha256sum --check SHA256SUMS --ignore-missing
gh attestation verify dashboard_editor.zip -R trooperthorn/ha_int_dashboard_editor
```

## Branch protection

`main` requires, with strict status checks: `pytest (Python 3.14)`, `Frontend bundle
matches source`, `HACS validation`, `hassfest (manifest sanity)`, `CodeQL (python)`,
`CodeQL (javascript-typescript)`, `Python static security checks`, `Frontend
dependency audit`; conversation resolution; admins included; no force pushes.

## Runtime knobs

None. Backups keep the last 20 commit sets under
`.storage/dashboard_editor/backups/`; older sets are removed on the next commit.

## Troubleshooting

- "is not a YAML dashboard": the id is not registered in `lovelace: dashboards:`
  with `mode: yaml`, or Home Assistant was not restarted after adding it.
- "uses !include_dir_merge_list, which the editor does not resolve": the installed
  version is older than the one that resolves directory includes; update the
  integration.
- "each item is a file" or "each key is a file": the edit added, removed, or
  reordered items of an `!include_dir_list` or `!include_dir_named`. Add, remove, or
  rename the file itself; edits inside existing items were still written.
- "the directory has no list file to hold the items": an `!include_dir_merge_list`
  directory is empty or missing. Create one `.yaml` file containing `[]` in it.
- "uses !secret, which the editor does not resolve": the dashboard cannot be opened.
  Replace the secret with a literal in the dashboard, or leave that dashboard to the
  file editor.
- "is the secrets file", "is hidden or inside a hidden folder", or "is not a .yaml or
  .yml file": an `!include`, a file under an `!include_dir_*` directory, or a
  dashboard file name reaches a file the editor never opens, because its content
  would be copied into the browser. Move the shared YAML into an ordinary `.yaml`
  file outside hidden folders and include that. A dashboard that needs a value from
  `secrets.yaml` should use `!secret` and stay with the file editor.
- "anchored or aliased node changed": the commit wrote everything else; make that one
  edit in the file. Anchors are left alone so an alias elsewhere keeps its meaning.
- "included at several places that were edited differently": the dashboard shows one file
  more than once and the draft changes it in different ways. Nothing was written to that
  file. Make the same edit at each place, or undo it at all but one, and commit again.
- The live dashboard still shows the old version after a commit: choose Refresh from
  its three-dot menu. The file is re-read when its modification time moves; a
  network file system with coarse timestamps can lag.
- A draft dashboard `edit-<id>` (for example "Draft of Overview") remains after
  leaving the editor or a browser crash, and Repairs shows "Unfinished edit of the
  Overview dashboard": open the panel and choose Discard, or Continue editing and
  then Commit.
- The panel does not appear in the sidebar: the bundle is missing (Marketplace
  download incomplete); the Core log says "Frontend bundle missing".
