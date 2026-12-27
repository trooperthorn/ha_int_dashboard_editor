# Design

## The problem

Home Assistant refuses to save a dashboard that is configured in YAML mode:
`LovelaceConfig.async_save` raises "Not supported" for every `lovelace/config/save`
call on it, and the frontend blocks edit mode with the `yaml_unsupported` alert (the
old `?edit=1` hole was closed in 2023.12 by frontend PR 18879). YAML mode is what
makes shared `!include` fragments possible, so an install that uses them loses the
graphical editor. Reproducing Home Assistant's editor is not an option: only the
per-card `getConfigElement()` editor is a public contract, and the view, section,
badge and dashboard editors are internal chunks of the Lovelace panel that move with
every release.

## The round-trip

1. Open. The panel asks the backend to resolve the dashboard: the root file, every
   `!include`, and every file under an `!include_dir_*` directory are loaded with
   ruamel.yaml in round-trip mode and flattened to plain JSON. The panel then creates an ordinary storage dashboard `edit-<id>` (hidden from
   the sidebar, admin only) through Home Assistant's own `lovelace/dashboards/create`
   and `lovelace/config/save`, and navigates to it in edit mode. The editing experience
   is Home Assistant's, unchanged. The copy is titled `Draft of <title> (finish in
   Dashboard editor)` with a fixed draft icon, never the source's, so it cannot pass
   for the real dashboard. Open checks the live dashboard list first and never
   overwrites a draft that already exists.
2. Edit. Card picker, visual card editors, sections, drag and drop, view visibility.
3. Preview and commit. The panel reads the scratch copy back with `lovelace/config`
   and sends it to the backend. The reconciler walks the edited JSON and the
   round-trip tree together and mutates the tree in the file that owns each node:
   a change beside an include lands in the parent file, a change inside an included
   fragment lands in the fragment file. Only files with a recorded change are
   dumped, every rewritten file is backed up first, and the write is an atomic
   replace. The panel then forces `lovelace/config` on the live dashboard, which
   re-reads the file by modification time, and deletes the scratch copy.

The backend never touches Lovelace internals beyond reading the registered YAML
dashboards from `hass.data[LOVELACE_DATA]` (mode, file, title, icon). The default
dashboard (`None`) and a dashboard registered at `lovelace` share the id `lovelace`;
core serves `/lovelace` from the latter when it exists, so the editor skips the default
in that case. Since core 2026.12 the default is always a storage dashboard, which the
YAML-only filter skips anyway; the explicit rule keeps that from resting on dict order.

## Drafts left open

A draft is only deleted by Commit or Discard in the panel, so one left behind looks
like a second copy of its dashboard. The backend raises a Repairs issue
`draft_<id>` (warning, not fixable) for every YAML dashboard with a storage dashboard
at its `edit-<id>` path. Issues are synced when the entry sets up (a draft left from
before a restart) and on every `dashboard_editor/list`, which the panel calls after
open, commit and discard; unloading the entry deletes them. A draft deleted under
Settings, Dashboards clears its issue at the next panel load or restart. Deleting
untouched drafts automatically was rejected: the backend would have to reach into
the dashboards collection, which core does not expose.

## Reconcile rules

- Mapping keys present in both sides recurse. Keys added by the editor are appended
  in the owning file. Keys missing from the edited copy are deleted, except keys
  whose original value is `null`: Home Assistant's editor drops null keys, and that
  is not a removal.
- Lists of the same length with pairwise-compatible kinds (map with map, list with
  list, scalar with scalar) reconcile position by position, so a card edited in place
  keeps its `!include` neighbours and their comments.
- Otherwise items are matched in two passes: first an unused original that is deep
  equal (so moved cards keep their `!include` tag), then an unused original of the
  same kind whose identity (card `type` plus the first of `path`, `entity`, `name`,
  `title`, `template`) matches, nearest index first. Unmatched edited items are
  inserted as plain YAML; unmatched originals are removed. The list is rebuilt in
  the owning file in the edited order.
- An `!include` whose target kind matches the edited value recurses into the target
  file. When the kinds differ (a list fragment replaced by one card) the include is
  replaced by the inline value in the parent and the plan carries a warning.
- A file can be included at several places of one dashboard, by `!include` or through a
  directory. Each place is compared with the file as it was read, so an edit at one of
  them is written once, and it shows at every place because they share the file. A place
  left alone does not undo it. When two places change the same file differently, neither
  change is written: both are reported under "blocked" and the draft is kept. Writing the
  first would let the next commit of that draft replace it with the second. For a merged
  directory this covers every file the place changes, because an item can move between them.
- Anchored or aliased nodes and tagged scalars other than the include tags are never
  modified: a change to one is reported under "blocked" and the rest of the commit
  proceeds. `!secret`, `!env_var`, `!input` and merge keys make a dashboard
  unsupported for opening at all; the listing says why.
- Multi-line strings are written as literal blocks. Quotes and comments on untouched
  scalars survive because the round-trip objects are reused.
- Every included path is resolved relative to the including file, as Home Assistant
  does, and must stay inside the configuration directory. Unlike Home Assistant, the
  editor also refuses a target named `secrets.yaml`, a target with a part below the
  configuration directory that starts with a dot (such as `.storage/auth`), and a
  target that is not a `.yaml` or `.yml` file, because what it resolves is copied
  into the browser and written back as YAML. The rule and its reasons are in
  `security.md`.

## Directory includes

The four `!include_dir_*` tags are resolved the way Home Assistant's loader
(annotatedyaml 1.0.2, the version core 2026.12.0 constrains) resolves them, and the
test suite compares the result with `homeassistant.util.yaml.load_yaml` on the same
tree. The directory is walked recursively. Files are taken in name order within each
folder, the folder's own files before its subfolders. Only `*.yaml` files count;
files and folders whose name starts with a dot are skipped, and so is any file
named `secrets.yaml`. A directory that does not exist yields an empty result. A tag
with no directory is refused.

| Tag | Resolved value | Files that do not fit |
| --- | --- | --- |
| `!include_dir_merge_list` | One list: the lists of all files, concatenated. | A file whose top level is not a list is ignored. A file whose whole content is `!include other.yaml` counts as the list in other.yaml. |
| `!include_dir_list` | One list with one item per file. | An empty file is left out. |
| `!include_dir_merge_named` | One mapping: the mappings of all files merged, a later file winning on a repeated key. | A file whose top level is not a mapping is ignored. |
| `!include_dir_named` | One mapping keyed by file name without the extension. | An empty file becomes an empty mapping. |

Write-back never renames, creates, or deletes a file, and the tag itself stays
verbatim in the parent.

- `!include_dir_merge_list`: every edited item is assigned to one of the list files
  and each file is then reconciled as an ordinary list. An unchanged or edited item
  stays in the file it came from. A new item joins the file of the item before it,
  or the first list file when it is first. Home Assistant concatenates the files in
  a fixed order, so an item dragged across a file boundary cannot stay in its old
  file: the longest run of items whose files are still in order keeps its files, and
  each other item is removed from its old file and inserted, as plain YAML, in the
  file of its new neighbour. A directory with no list file cannot take items; the
  addition is reported under "blocked".
- A directory file whose whole content is an `!include` (or a chain of them) is
  written through to the file it includes, the same way Home Assistant reads it, so
  that file owns the items. Skipping it would hand its items to the next list file,
  which then holds a second copy. A file that yields items through another tag at
  its top level, or two directory files that lead to the same file, cannot be
  written back safely and the save is reported under "blocked".
- `!include_dir_merge_named`: a changed key is written in the last file that defines
  it, the one whose value Home Assistant uses. A removed key is deleted from every
  file that defines it, because an earlier file's value would otherwise take over. A
  new key is added to the last mapping file.
- `!include_dir_list` and `!include_dir_named`: each item or key is a file, so a
  change inside one is written into that file. Adding, removing, or reordering items
  would mean adding, removing, or renaming files and is reported under "blocked".
- An edited value of the other kind (a list where the tag yields a mapping, or the
  reverse) replaces the tag with the inline value in the parent, with a warning, as
  for `!include`.

## Formatting

The dumper writes mappings at two spaces and sequences with the dash indented two
spaces under the key, the style Home Assistant's documentation uses. A file whose
root is a list is written with the dashes in column 0. A file written in another
style is re-indented on its first commit; nothing else changes.

## The dashboards block

Home Assistant registers YAML dashboards once at startup from `lovelace:
dashboards:`, and the UI's Add dashboard creates storage dashboards only. The
panel edits that block in place, in `configuration.yaml` or in the file it includes
(`lovelace: !include lovelace.yaml`), creates the dashboard file from a template
when asked, and says that a restart is required. Resources are untouched: with
`resource_mode: storage` they stay under Settings, Dashboards, Resources.
