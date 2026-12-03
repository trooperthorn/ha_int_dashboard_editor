# Operations

## Test gate

The Home Assistant harness imports `fcntl`, so the suite runs in WSL Ubuntu with
Python 3.14, never on the Windows host:

```bash
wsl -e bash -lc 'cd /mnt/c/Users/<you>/repos/ha_int_dashboard_editor && ~/socvenv/bin/python -m pytest tests -q'
```

Venv: `python3.14 -m venv ~/socvenv && ~/socvenv/bin/pip install -r requirements_test.txt`.
The harness pin 0.13.375 installs core 2026.10.4; CI asserts that version. That
harness cannot be imported next to core 2026.12.0 (it imports
`_clear_logger_overwrites` from the logger component, which 2026.12.0 no longer
has), so until a newer harness is published only the tests that do not need the
`hass` fixture can be run against 2026.12.0. The procedure is in "Checking against a
core newer than the harness" below. The
frontend package is pinned by hand because the panel tests set up the real
`frontend` and `panel_custom` components and the harness does not install it. Move
the pin together with the harness, to the `home-assistant-frontend` version in
`homeassistant/package_constraints.txt` of the core release that harness installs
(20261125.4 for core 2026.12.0). Dependabot is told to ignore the package so the pin
does not drift ahead of the core under test. The full
gate is `ruff check`, `mypy --python-version 3.14 custom_components/dashboard_editor/`,
`pytest tests`, the frontend bundle drift check, and
`python scripts/build_release_artifacts.py --validate-only`.

## Checking against a core newer than the harness

`test_yaml_files.py`, `test_reconcile.py`, `test_include_dir.py`, and
`test_dashboards_config.py` use only the `config_dir` fixture. To run them against a
core the harness does not support yet: make a separate venv, install
`requirements_test.txt`, then install the newer `homeassistant` over it. Copy those
four files to a scratch folder with a `conftest.py` that keeps only `FILES`,
`write_tree`, and `config_dir`, link `custom_components` beside it, and start pytest
with core imported first and the harness plugin off:

```bash
python -c "import homeassistant, sys, pytest; sys.exit(pytest.main(['tests', '-q', '-p', 'no:homeassistant']))"
```

Core 2026.12.0 must be imported before anything imports `httpx`, which is why
pytest is started from Python. Verified on 2026-12-03 with core 2026.12.0: 41
passed. `test_init.py` and `test_websocket.py` (9 tests) need the harness and were
not run against 2026.12.0.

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
- "anchored or aliased node changed": the commit wrote everything else; make that one
  edit in the file. Anchors are left alone so an alias elsewhere keeps its meaning.
- The live dashboard still shows the old version after a commit: choose Refresh from
  its three-dot menu. The file is re-read when its modification time moves; a
  network file system with coarse timestamps can lag.
- A scratch dashboard `edit-<id>` remains after a browser crash: open the panel and
  choose Discard, or Continue editing and then Commit.
- The panel does not appear in the sidebar: the bundle is missing (HACS download
  incomplete); the Core log says "Frontend bundle missing".
