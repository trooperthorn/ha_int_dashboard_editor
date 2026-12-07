# Security

## Trust boundary

Every command needs an administrator session; Home Assistant's `require_admin`
decorator enforces it before the handler runs. An administrator can already edit
any file through the File editor or Terminal apps, so the integration adds no
capability, only a safer path to one.

## What the backend writes

- Dashboard files that the registered YAML dashboards name, and the files they
  include. Included paths are resolved relative to the including file and refused
  when they resolve outside the configuration directory, including through `..`
  and symlinks. The same check applies to an `!include_dir_*` directory and to
  every file found under it, so a symlink inside the directory that points outside
  the configuration directory makes the dashboard unsupported. Existing files are
  rewritten; none is created or deleted on behalf of a directory include.
- The `lovelace: dashboards:` block in `configuration.yaml` or the file it includes,
  and a new dashboard file from a fixed template when asked. File names must be
  relative, end in `.yaml`, and stay inside the configuration directory.
- Backups under `.storage/dashboard_editor/backups/<timestamp>/`, the last 20 sets.

Writes are atomic replaces of whole files. No other file is read or written; in
particular `secrets.yaml` is never opened: `!secret` makes a dashboard unsupported
instead of being resolved, and a file named `secrets.yaml` under an `!include_dir_*`
directory is skipped, as Home Assistant's loader skips it.

## What the scratch copy exposes

The scratch dashboard is a storage dashboard visible to administrators only
(`require_admin: true`, hidden from the sidebar). It holds the resolved dashboard
while editing and is deleted on commit or discard. A dashboard left open survives a
restart as an ordinary hidden storage dashboard until it is committed or discarded,
and a Repairs issue names it for as long as it exists.

## Not defended against

A hostile administrator, or a hostile process with write access to the
configuration directory. The integration does not sign or verify files.
