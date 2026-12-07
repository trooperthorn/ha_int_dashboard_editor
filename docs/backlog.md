# Backlog

- 2026-09-12 Brand icon: ship a 256 by 256 pixel `brand/icon.png`, and optionally a
  512 by 512 `icon@2x.png`, for the integrations page and the Marketplace, then drop
  the `brands` ignore from `validate.yml`; the Marketplace catalog accepts no ignored
  checks (`decisions.md`, 2026-12-07).
- 2026-09-12 Repair issue when a registered YAML dashboard cannot be opened
  (missing file, `!secret`), instead of only the listing's problem column.
- 2026-09-12 Detect each file's existing sequence indentation style instead of
  re-indenting to the documented style on first commit.
- 2026-09-12 Send commit records to HA SOC's `ha_soc.ingest_audit` so dashboard
  edits appear in its audit chain.
- 2026-09-12 Card identity for the list matcher is a fixed key list; a
  `custom:decluttering-card` with only `template` and `variables` matches on
  `template`, which merges two cards of the same template edited at once into one
  modification plus one insert. Harmless, but a `variables` comparison would be
  tighter.
- 2026-09-12 Exception translations (quality scale `exception-translations`).
- 2026-12-03 Core 2026.12.0 ignores the top-level `lovelace: mode:` key
  (`cv.removed`, logged, not fatal). The dashboards form still shows "Top-level
  mode"; drop that line and offer to remove the key from the file.
- 2026-12-03 Quoting on an include tag's path (`!include_dir_merge_list "views/"`)
  is not kept when the parent file is rewritten; the path is written plain.
