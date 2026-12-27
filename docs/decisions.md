# Decisions

## 2026-09-12, round-trip through a storage dashboard instead of an own editor

Alternatives: rebuild Home Assistant's dashboard editor in a custom panel (rejected;
only the per-card `getConfigElement()` is public, the rest is internal and moves
every release), or go back to storage mode with flattened files (rejected; the three
dashboards would grow from 4,014 to 9,167 lines and every shared block would exist
three times). The scratch storage dashboard uses only public lovelace commands and
gives the unchanged Home Assistant editor.

## 2026-09-12, ruamel.yaml round-trip, not the core loader

Home Assistant's loader (annotatedyaml) resolves `!include` while loading and keeps
only file and line on nodes; it has no dumper that preserves comments. ruamel.yaml
in round-trip mode keeps comments, quotes, key order, anchors and unknown tags, and
the `!include` tag is registered as a class so it survives a dump verbatim. Pinned
exactly because core does not constrain it.

## 2026-09-12, anchors are read but never written

`tablet.yaml` uses anchors for shared user lists and card rows. Writing through an
alias would change every site at once, and writing one site only would need to
break the alias. Both are surprises, so a change to an anchored node is reported as
blocked and left to the file editor; everything else in the commit still lands.

## 2026-09-12, `!secret` makes a dashboard unsupported

Resolving a secret would copy its value into the scratch storage dashboard, where
any administrator's browser would download it. Refusing is cheaper than a leak.

## 2026-09-12, a separate integration, not a view in HA SOC

The editor writes files under the configuration directory, which is outside HA
SOC's security scope, and needs no Supervisor or app. HA SOC can record commits
through its audit ingest later.

## 2026-09-12, one service object in hass.data, not entry.runtime_data

The editor has no per-entry state: the single config entry exists so the panel can
be added and removed from the UI, and the websocket commands must answer whether or
not that entry is loaded. `hass.data[DOMAIN]` holds the one stateless service for the
whole Home Assistant run, which is the cross-entry singleton case the runtime-data
rule allows; the scanner's three `hass-data-domain` findings are that choice.

## 2026-12-03, the Installation steps are hidden from the Marketplace page

From Home Assistant 2026.12 the built-in Marketplace shows the README below its own
install button and leaves out anything between the `ha-marketplace:exclude-start`
and `ha-marketplace:exclude-end` comments. The HACS steps are wrapped in them so
that page does not tell the reader to add a custom repository; the Requirements
line stays visible. Older versions show the whole README. Superseded on 2026-12-07:
the wrapped section now gives the Marketplace path (see the entry of that date).

## 2026-12-03, directory includes are resolved and written back per file

Until this date every `!include_dir_*` tag made a dashboard unsupported. The live
Overview dashboard started using `!include_dir_merge_list`, and the editor refused
to open it. Alternatives: keep refusing
(rejected; the tag is the documented way to split a long list of views or cards,
and refusing it pushes the user back to one large file), or resolve the tag for
editing but report every change under it as blocked (rejected; the dashboard would
open and then refuse most edits). The four tags are instead registered as classes,
like `!include`, resolved with the rules of annotatedyaml 1.0.2, and written back
into the existing files. The editor never creates, deletes, or renames a file for a
directory include: file names decide the order and the keys, and choosing them is
the user's call. That is why additions and removals under `!include_dir_list` and
`!include_dir_named` are blocked and not guessed. The walk order was copied from the
loader and not improved: subfolders are visited in the order the operating system
lists them, so two subfolders at the same level have no guaranteed relative order in
Home Assistant either.

## 2026-12-07, minimum Home Assistant is 2026.12.0 and the tests run on pytest-homeassistant

The community `pytest-homeassistant-custom-component` harness stopped at 0.13.375,
which pins core 2026.10.4, so it cannot test any later core; `test_init.py` and
`test_websocket.py` had not run against core 2026.12.0. Core now publishes its own
harness, `pytest-homeassistant`, from `packages/pytest-homeassistant` with the version
number of the core release, and each release pins `homeassistant` to that version. The
suite runs on `pytest-homeassistant` 2026.12.0, so core 2026.12.0 is the only version
the tests prove, and `hacs.json` and the README now name it as the minimum. The
Marketplace does not install a release that needs a newer Home Assistant than the
user runs and offers older versions instead, so an installation below 2026.12.0 stops
receiving new releases. CI fails unless the installed `homeassistant` equals the pin
and Python is 3.14.2 or later, the floor core 2026.12 requires.

Rejected: keeping the community harness, which cannot test current core, and
installing both packages, which the harness README forbids because they supply
overlapping fixtures.

## 2026-12-07, the README installs from the Marketplace

With the minimum at Home Assistant 2026.12.0, HACS cannot run: from 2026.11 the
built-in Marketplace takes over a HACS installation, and Home Assistant blocks the HACS
custom integration. The Installation section therefore gives the Marketplace path,
with the `marketplace_repository` My link, and no HACS steps. It stays between the
`ha-marketplace:exclude` markers, because the Marketplace page has its own install
button. The steps after the install, adding the integration and finding the sidebar
entry, moved out of the markers into Setup, because a reader of the Marketplace page
needs them too. The badges at the top are for GitHub only, so they sit between
markers as well.

Rejected: keeping the HACS steps for older versions, which the 2026.12.0 minimum no
longer serves.

## 2026-12-07, manifest categories and no connectivity

`categories` is `computers_network.cloud_developer_tools`. The editor is an
administrator's tool inside Home Assistant, and core files its own tools of that kind
there: the Debug console, the Profiler, and the Remote Python Debugger. It creates no
entities and controls no device, so no device category or Helpers fits.
`connectivity` is left out, because the editor reaches no device or service: it reads
and writes Home Assistant's own configuration files and dashboards. The connectivity
docs leave the key out for an integration that only calculates its result, and an
empty list is invalid. The `host` value, whose description names the machine's CPU,
disks, and files, is not used that way in core: only `sql`, `cmus`, `hdmi_cec`, and
`pulseaudio_loopback` list it, each next to `network`, while `file`, `folder`,
`filesize`, `systemmonitor`, and `debug_console` carry no `connectivity`.

Rejected: `diy_makers`, whose description names firmware, message brokers, and generic
connectors, none of which the editor is.

## 2026-12-07, the HACS action still ignores `brands`

The Marketplace catalog wants the HACS action to pass with no `ignore`. Its `brands`
check passes when the integration ships `custom_components/dashboard_editor/brand/icon.png`
or when the domain is listed in `home-assistant/brands`. Neither is true yet, and the
icon is artwork for the owner to supply: the docs forbid Home Assistant branded images
in a custom integration. The ignore stays until a 256 by 256 pixel `brand/icon.png`
lands (`backlog.md`). The `license` ignore on branches other than `main` is gone:
that check reads the repository's license from the GitHub API, which gives the same
answer on every branch.

Rejected: drawing a placeholder icon, which the Marketplace would show as the face of
the integration.

## 2026-12-07, includes cannot reach secrets.yaml, hidden paths, or non-YAML files

Home Assistant's loader follows an `!include` to any file inside or outside the
configuration directory, and the editor followed it to any file inside. So
`!include secrets.yaml` copied every secret into the scratch storage dashboard that
any administrator's browser can download, and `!include .storage/auth` did the same
with the credential store, after which a commit could write an edit back into that
JSON file in YAML syntax. The dashboards form accepted `secrets.yaml` as a dashboard
file name for the same reason. The editor now refuses any target named
`secrets.yaml` in any letter case, any target with a part below the configuration
directory that starts with a dot, and any target that does not end in `.yaml` or
`.yml`. The rule is checked on the path as written and again after `..` and
symlinks are followed: a `secrets.yaml` that links to another file is still the file
Home Assistant reads secrets from, and an ordinary name can link into `.storage`. It
applies to `!include`, to the files found under an `!include_dir_*` directory, to the
dashboard file names Home Assistant registered, and to the file name in the
dashboards form, and the loader checks it once more before any read so a new caller
cannot skip it. A dashboard that breaks the rule is listed as unsupported with the
reason, as one that uses `!secret` already is. A dashboard kept in a hidden folder
can no longer be opened in the editor; moving it to an ordinary folder is the fix.

Rejected: following Home Assistant exactly, which is the leak above, and refusing
only `secrets.yaml`, which leaves `.storage` and its JSON files open to the same
copy and rewrite.

## 2026-12-27, the editor writes text for YAML 1.1 and reads plain scalars as Home Assistant does

A save wrote the condition `state: "on"` as `state: on`, which Home Assistant loads as
`true`, so the condition never matched again. Alternatives: switch ruamel to YAML 1.1
(rejected; it writes a `%YAML 1.1` directive into every file and changes how the rest of
the file is read), or quote every string (rejected; it rewrites the style of every card
the editor adds). Only text that YAML 1.1 would read as another type is quoted.

Quoting alone was not enough. ruamel loads an existing plain `off` as text, so moving
that card would have written `'off'` where Home Assistant had read `false`. Such scalars
are now marked when loaded, written back unchanged, and resolved to Home Assistant's
value. A draft opened by an earlier version still holds the text, and committing it
writes that text; discard such a draft and open the dashboard again.
