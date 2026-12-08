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
  relative, end in `.yaml` or `.yml`, stay inside the configuration directory, and
  pass the file rule below.
- Backups under `.storage/dashboard_editor/backups/<timestamp>/`, the last 20 sets.

Writes are atomic replaces of whole files. No file outside this list is written.

## Which files the backend opens

Every file the editor reads as YAML must pass one rule: its name is not
`secrets.yaml` (in any letter case), no part of its path below the configuration
directory starts with a dot, and it ends in `.yaml` or `.yml`. The rule is checked
on the path as written and again after `..` and symlinks are followed, because a
`secrets.yaml` that links to another file is still the file Home Assistant reads
secrets from, and an ordinary name can link into `.storage`. It covers every
`!include` target, every file found under an `!include_dir_*` directory, the
dashboard file names Home Assistant registered, and the file name given to
`config/set`; the loader checks it once more before any read, and only files it
has read are ever written back.

Home Assistant's own loader follows an include to any file. The editor does not,
because it copies what it resolves into the scratch dashboard, which any
administrator's browser can download, and writes edits back as YAML. Without the
rule `!include secrets.yaml` would put every secret in that dashboard, and
`!include .storage/auth` would expose the credential store and let a commit
rewrite that JSON file in YAML syntax. A dashboard that breaks the rule is listed
as unsupported with the reason, and `config/set` refuses such a file name before
it changes anything.

Under an `!include_dir_*` directory, files named `secrets.yaml` and hidden files and
folders are skipped, as Home Assistant's loader skips them. The walk does not skip
the directory the tag names, so a `.yaml` file under a hidden directory named by the
tag makes the dashboard unsupported, and so does a file that links to a refused
file. `!secret` makes a dashboard unsupported instead of being resolved, so
the value of a secret never reaches the editor either.

## What the scratch copy exposes

The scratch dashboard is a storage dashboard visible to administrators only
(`require_admin: true`, hidden from the sidebar). It holds the resolved dashboard
while editing and is deleted on commit or discard. A dashboard left open survives a
restart as an ordinary hidden storage dashboard until it is committed or discarded,
and a Repairs issue names it for as long as it exists.

## Not defended against

A hostile administrator, or a hostile process with write access to the
configuration directory. The integration does not sign or verify files.
