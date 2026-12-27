"""Write an edited dashboard back into the YAML files it was assembled from.

The edited configuration comes from Home Assistant's storage copy as plain JSON.
The original is the round-trip tree with the include tags still in place. The
reconciler walks both together and mutates the round-trip tree in the file that
owns each node, so a change inside a shared fragment lands in the fragment file
and a change beside the include lands in the parent. The matching rules for
lists, the directory include rules, the null rule, and the anchor refusal are
explained in docs/design.md.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml.comments import CommentedMap, CommentedSeq, TaggedScalar

from .yaml_files import (
    DashboardFiles,
    IncludeDirTag,
    IncludeTag,
    is_anchored,
    plain_scalar,
    yaml_string,
)


@dataclass
class Change:
    file: str
    path: str
    kind: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"file": self.file, "path": self.path, "kind": self.kind, "detail": self.detail}


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    @property
    def files(self) -> list[str]:
        return sorted({c.file for c in self.changes})

    def as_dict(self) -> dict[str, Any]:
        return {
            "changes": [c.as_dict() for c in self.changes],
            "files": self.files,
            "warnings": self.warnings,
            "blocked": self.blocked,
        }


def _join(path: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


def _kind(value: Any) -> str:
    if isinstance(value, dict):
        return "map"
    if isinstance(value, list):
        return "list"
    return "scalar"


def _card_identity(value: Any) -> tuple[Any, Any] | None:
    """The pair a card is recognised by when its content changed: type plus a name-like key."""
    if not isinstance(value, dict):
        return None
    for key in ("path", "entity", "name", "title", "template"):
        if key in value:
            return (value.get("type"), value.get(key))
    return (value.get("type"), None)


class Reconciler:
    """Applies one edited dashboard to the round-trip documents behind it."""

    def __init__(self, files: DashboardFiles) -> None:
        self.files = files
        self.plan = Plan()
        # A file can be included at several places. Each place is compared with the file
        # as it was read, not with what an edit at an earlier place made of it.
        self._before = files
        self._edited: dict[Path, Any] = {}
        self._conflicts: set[Path] = set()

    def apply(self, root_file: Path, new_config: dict[str, Any]) -> Plan:
        doc = self.files.load(root_file)
        if not isinstance(doc, CommentedMap):
            raise ValueError(f"{self.files.relative(root_file)} is not a mapping at the top level")
        if not isinstance(new_config, dict):
            raise ValueError("the edited dashboard is not a mapping")
        self.files.resolve(doc, root_file)
        self._before = self.files.originals()
        self._map(doc, new_config, root_file, "")
        if self._conflicts:
            # The first of two conflicting edits is already in the documents, so start over
            # without it. Writing it would let the next commit of the kept draft, where only
            # the second still differs, replace it.
            self.files.reset()
            self.plan = Plan()
            self._edited = {}
            self._map(self.files.load(root_file), new_config, root_file, "")
        return self.plan

    def _rel(self, file: Path) -> str:
        return self.files.relative(file)

    def _record(self, file: Path, path: str, kind: str, detail: str = "") -> None:
        self.plan.changes.append(Change(self._rel(file), path or "(root)", kind, detail))

    def _blocked(self, file: Path, path: str, why: str) -> None:
        line = f"{self._rel(file)} {path or '(root)'}: {why}"
        if line not in self.plan.blocked:
            self.plan.blocked.append(line)

    def _fresh(self, value: Any) -> Any:
        """A new subtree for the file, with multi-line strings as literal blocks."""
        if isinstance(value, dict):
            out = CommentedMap()
            for k, v in value.items():
                out[k] = self._fresh(v)
            return out
        if isinstance(value, list):
            seq = CommentedSeq()
            for v in value:
                seq.append(self._fresh(v))
            return seq
        if isinstance(value, str):
            return yaml_string(value)
        return value

    def _resolved(self, node: Any, file: Path) -> Any:
        """The value a node had before any edit; the node's own file must not be edited yet."""
        return self._before.resolve(node, file)

    def _conflicting(self, file: Path, new: Any) -> bool:
        """True when this place wants another change to a file than an earlier place did."""
        if _unedited(self._before.load(file), new):
            return False
        earlier = self._edited.get(file, new)
        if not (_unedited(earlier, new) or _unedited(new, earlier)):
            self._conflicts.add(file)
        return file in self._conflicts

    def _claim(self, file: Path, new: Any) -> bool:
        """True when a file's top-level value has to be reconciled for this place.

        False when this place did not change it, or an earlier place already made the
        same change.
        """
        if self._conflicting(file, new):
            why = "included at several places that were edited differently; make the same edit at each"
            self._blocked(file, "", why)
            return False
        if file in self._edited or _unedited(self._before.load(file), new):
            return False
        self._edited[file] = new
        return True

    def _directory_conflict(self, parts: list[tuple[Path, Any]], file: Path, path: str) -> bool:
        """Block a merged directory at this place when any of its files is in conflict.

        An item can move between its files, so writing only some of them could lose it.
        """
        found = [self._rel(target) for target, new in parts if self._conflicting(target, new)]
        if found:
            self._blocked(
                file,
                path,
                f"{', '.join(found)} is included at several places that were edited differently; "
                "make the same edit at each",
            )
        return bool(found)

    def _node(self, node: Any, new: Any, file: Path, path: str) -> tuple[bool, Any]:
        """Reconcile one node; returns (replace_in_parent, value)."""
        if isinstance(node, IncludeTag):
            return self._include(node, new, file, path)
        if isinstance(node, IncludeDirTag):
            return self._include_dir(node, new, file, path)
        if isinstance(node, TaggedScalar):
            if self._resolved(node, file) != new:
                self._blocked(file, path, "tagged value changed; edit the file directly")
            return False, node
        if is_anchored(node) and self._resolved(node, file) != new:
            self._blocked(file, path, "anchored or aliased node changed; edit the file directly")
            return False, node
        if isinstance(node, CommentedMap) and isinstance(new, dict):
            self._map(node, new, file, path)
            return False, node
        if isinstance(node, CommentedSeq) and isinstance(new, list):
            self._list(node, new, file, path)
            return False, node
        if isinstance(node, (CommentedMap, CommentedSeq)) or isinstance(new, (dict, list)):
            self._record(file, path, "replace", f"{_kind(node)} became {_kind(new)}")
            return True, self._fresh(new)
        if plain_scalar(node) != new:
            self._record(file, path, "set", _preview(new))
            return True, self._fresh(new)
        return False, node

    def _include(self, tag: IncludeTag, new: Any, file: Path, path: str) -> tuple[bool, Any]:
        target, included = self._follow(file, tag)
        if isinstance(included, IncludeDirTag) and isinstance(new, dict if included.named else list):
            self._include_dir(included, new, target, "")
            return False, tag
        if isinstance(included, CommentedMap) and isinstance(new, dict):
            self._map(included, new, target, "")
            return False, tag
        if isinstance(included, CommentedSeq) and isinstance(new, list):
            self._list(included, new, target, "")
            return False, tag
        if self._resolved(tag, file) == new:
            return False, tag
        self.plan.warnings.append(
            f"{self._rel(file)} {path}: the include of {tag.path} was replaced by an inline value"
        )
        self._record(file, path, "include_dropped", tag.path)
        return True, self._fresh(new)

    def _include_dir(
        self, tag: IncludeDirTag, new: Any, file: Path, path: str
    ) -> tuple[bool, Any]:
        if self._resolved(tag, file) == new:
            return False, tag
        docs = [(target, self.files.load(target)) for target in self.files.include_dir_files(tag, file)]
        if tag.named and isinstance(new, dict):
            if tag.merge:
                self._dir_merge_named(docs, new, file, path)
            else:
                self._dir_named(docs, new, file, path)
            return False, tag
        if not tag.named and isinstance(new, list):
            if tag.merge:
                self._dir_merge_list(docs, new, file, path)
            else:
                self._dir_list(docs, new, file, path)
            return False, tag
        self.plan.warnings.append(
            f"{self._rel(file)} {path}: the {tag.yaml_tag} of {tag.path} was replaced by an inline value"
        )
        self._record(file, path, "include_dropped", tag.path)
        return True, self._fresh(new)

    def _follow(self, target: Path, doc: Any) -> tuple[Path, Any]:
        """The file that holds a value, following an `!include` and any top-level chain of them.

        A file whose whole content is `!include other.yaml` contributes the value of
        other.yaml, so that is the file an edit belongs in. Cycles were already
        refused when the value was resolved.
        """
        while isinstance(doc, IncludeTag):
            target = self.files.include_target(doc, target)
            doc = self.files.load(target)
        return target, doc

    def _owners(
        self, docs: list[tuple[Path, Any]], kind: type, file: Path, path: str
    ) -> list[tuple[Path, Any]] | None:
        """The files that can hold the items of a merged directory, or None when blocked.

        A file that yields a value of the merged kind but cannot be written back
        (another tag at its top level), or two files that lead to the same file,
        would let items be reassigned to a different file and so appear twice once
        Home Assistant merges the directory again; both are refused instead.
        """
        owners: list[tuple[Path, Any]] = []
        seen: dict[Path, Path] = {}
        plain = dict if kind is CommentedMap else list
        for target, doc in docs:
            owner, value = self._follow(target, doc)
            if isinstance(value, kind):
                if owner in seen:
                    self._blocked(
                        file,
                        path,
                        f"{self._rel(seen[owner])} and {self._rel(target)} both lead to "
                        f"{self._rel(owner)}; edit the files directly",
                    )
                    return None
                seen[owner] = target
                owners.append((owner, value))
            elif value is not None and isinstance(self._resolved(value, owner), plain):
                self._blocked(
                    file,
                    path,
                    f"{self._rel(target)} yields its items through a tag the editor cannot "
                    "write back; edit the files directly",
                )
                return None
        return owners

    def _file_root(self, doc: Any, new: Any, target: Path) -> None:
        """Reconcile the top-level value of one file of a directory include."""
        target, doc = self._follow(target, doc)
        if isinstance(doc, CommentedMap) and isinstance(new, dict):
            self._map(doc, new, target, "")
        elif isinstance(doc, CommentedSeq) and isinstance(new, list):
            self._list(doc, new, target, "")
        elif self._resolved(doc, target) != new:
            self._blocked(target, "", "the top-level value changed kind; edit the file directly")

    def _dir_merge_list(
        self, docs: list[tuple[Path, Any]], new: list[Any], file: Path, path: str
    ) -> None:
        lists = self._owners(docs, CommentedSeq, file, path)
        if lists is None:
            return
        if not lists:
            self._blocked(file, path, "the directory has no list file to hold the items; add one")
            return
        originals: list[Any] = []
        owners: list[int] = []
        for index, (target, _doc) in enumerate(lists):
            for item in self._before.load(target):
                originals.append(item)
                owners.append(index)
        pairing = _pair_in_place(originals, new)
        assigned = _monotonic_owners([None if match is None else owners[match] for match in pairing])
        segments = [
            [value for value, owner in zip(new, assigned, strict=True) if owner == index]
            for index in range(len(lists))
        ]
        targets = [target for target, _doc in lists]
        if self._directory_conflict(list(zip(targets, segments, strict=True)), file, path):
            return
        for (target, doc), segment in zip(lists, segments, strict=True):
            self._list(doc, segment, target, "")

    def _dir_list(
        self, docs: list[tuple[Path, Any]], new: list[Any], file: Path, path: str
    ) -> None:
        entries = [(target, doc) for target, doc in docs if doc is not None]
        originals = [self._before.load(target) for target, _doc in entries]
        if len(entries) != len(new) or _pair(originals, new) != list(range(len(new))):
            self._blocked(file, path, "each item is a file; add, remove, or rename the file directly")
            return
        for (target, doc), value in zip(entries, new, strict=True):
            self._file_root(doc, value, target)

    def _dir_named(
        self, docs: list[tuple[Path, Any]], new: dict[str, Any], file: Path, path: str
    ) -> None:
        entries = {target.stem: (target, doc) for target, doc in docs}
        if set(entries) != set(new):
            self._blocked(file, path, "each key is a file; add, remove, or rename the file directly")
        for key, (target, doc) in entries.items():
            if key not in new:
                continue
            if doc is None:
                if new[key]:
                    self._blocked(target, "", "the file is empty; add the content directly")
                continue
            self._file_root(doc, new[key], target)

    def _dir_merge_named(
        self, docs: list[tuple[Path, Any]], new: dict[str, Any], file: Path, path: str
    ) -> None:
        maps = self._owners(docs, CommentedMap, file, path)
        if maps is None:
            return
        originals = [self._before.load(target) for target, _doc in maps]
        owner = {key: index for index, original in enumerate(originals) for key in original}
        # Each file as it should be. The last file with a key owns it. A removed key goes
        # from every file, because an earlier file's value would otherwise take over.
        wanted: list[dict[str, Any]] = [
            {
                key: new[key] if key in new and owner[key] == index else value
                for key, value in original.items()
                if key in new or originals[owner[key]][key] is None
            }
            for index, original in enumerate(originals)
        ]
        for key, value in new.items():
            if key in owner:
                continue
            if maps:
                wanted[-1][key] = value
            else:
                self._blocked(file, _join(path, key), "the directory has no mapping file to hold the key; add one")
        targets = [target for target, _doc in maps]
        if self._directory_conflict(list(zip(targets, wanted, strict=True)), file, path):
            return
        for (target, doc), value in zip(maps, wanted, strict=True):
            self._map(doc, value, target, "")

    def _map(self, node: CommentedMap, new: dict[str, Any], file: Path, path: str) -> None:
        if not path and not self._claim(file, new):
            return
        for key in list(node.keys()):
            if key in new:
                continue
            # Home Assistant's editor drops keys whose value is null; that is not a removal.
            if node[key] is None:
                continue
            if is_anchored(node[key]):
                self._blocked(file, _join(path, key), "anchored node removed; edit the file directly")
                continue
            del node[key]
            self._record(file, _join(path, key), "delete")
        for key, value in new.items():
            child_path = _join(path, key)
            if key not in node:
                node[key] = self._fresh(value)
                self._record(file, child_path, "add", _preview(value))
                continue
            replace, replacement = self._node(node[key], value, file, child_path)
            if replace:
                node[key] = replacement

    def _list(self, node: CommentedSeq, new: list[Any], file: Path, path: str) -> None:
        if not path and not self._claim(file, new):
            return
        resolved = [self._resolved(item, file) for item in node]
        pairing = _pair_in_place(resolved, new)
        if len(node) == len(new) and pairing == list(range(len(new))):
            for index, (item, value) in enumerate(zip(list(node), new, strict=True)):
                replace, replacement = self._node(item, value, file, _join(path, index))
                if replace:
                    node[index] = replacement
            return

        used = [i in pairing for i in range(len(node))]

        for i, item in enumerate(node):
            if not used[i]:
                if is_anchored(item):
                    self._blocked(file, _join(path, i), "anchored item removed; edit the file directly")
                    continue
                self._record(file, _join(path, i), "remove", _preview(resolved[i]))

        rebuilt: list[Any] = []
        for j, value in enumerate(new):
            match = pairing[j]
            if match is None:
                rebuilt.append(self._fresh(value))
                self._record(file, _join(path, j), "insert", _preview(value))
                continue
            replace, replacement = self._node(node[match], value, file, _join(path, match))
            rebuilt.append(replacement if replace else node[match])
        for index, item in enumerate(node):
            if not used[index] and is_anchored(item):
                rebuilt.insert(min(index, len(rebuilt)), item)

        if [id(x) for x in rebuilt] != [id(x) for x in node]:
            self._record(file, path, "reorder" if len(new) == len(node) else "resize")
            del node[:]
            node.extend(rebuilt)


def _pair(resolved: list[Any], new: list[Any]) -> list[int | None]:
    """For each edited item, the index of the original it continues, or None for a new item."""
    used = [False] * len(resolved)
    pairing: list[int | None] = [None] * len(new)
    for j, value in enumerate(new):
        for i, original in enumerate(resolved):
            if not used[i] and original == value:
                used[i] = True
                pairing[j] = i
                break
    # Sections and many cards have no name, so several originals can carry the same
    # identity. The most alike pair is settled first: going item by item would let a
    # new section take the include files of the edited one next to it.
    old_values = {i: _values(original) for i, original in enumerate(resolved) if not used[i]}
    candidates: list[tuple[float, int, int, int]] = []
    for j, value in enumerate(new):
        if pairing[j] is not None:
            continue
        identity = _card_identity(value)
        new_values = _values(value)
        for i, values in old_values.items():
            if not _compatible(resolved[i], value) or _card_identity(resolved[i]) != identity:
                continue
            shared = values & new_values
            if identity is not None and identity[1] is None and all(key == "type" for key, _value in shared):
                continue
            alike = 2 * shared.total() / ((values.total() + new_values.total()) or 1)
            candidates.append((-alike, abs(i - j), j, i))
    for _alike, _distance, j, i in sorted(candidates):
        if pairing[j] is None and not used[i]:
            used[i] = True
            pairing[j] = i
    return pairing


def _pair_in_place(resolved: list[Any], new: list[Any]) -> list[int | None]:
    """_pair, where an item it could not match continues the original at its position.

    Only when the list kept its length and nothing moved: then a card with another
    type is that card edited, and stays in the file it came from.
    """
    pairing = _pair(resolved, new)
    if len(resolved) != len(new) or any(i not in (None, j) for j, i in enumerate(pairing)):
        return pairing
    return [j if _compatible(resolved[j], value) else None for j, value in enumerate(new)]


def _values(value: Any, key: Any = None) -> Counter[tuple[Any, Any]]:
    """Every scalar inside a value with the key it is under, to measure how alike two items are."""
    if not isinstance(value, (dict, list)):
        return Counter([(key, value)])
    found: Counter[tuple[Any, Any]] = Counter()
    for child_key, child in value.items() if isinstance(value, dict) else ((key, v) for v in value):
        found.update(_values(child, child_key))
    return found


def _monotonic_owners(owners: list[int | None]) -> list[int]:
    """Assign every edited item of a merged list to a file so the files stay in order.

    `owners` holds the file each item came from, None for a new item. The longest
    run of items whose files are still in order keeps its files; every other item
    joins the file of the kept item before it, or of the first kept item.
    """
    known = [j for j, owner in enumerate(owners) if owner is not None]
    length: dict[int, int] = {}
    previous: dict[int, int | None] = {}
    for a in known:
        length[a], previous[a] = 1, None
        for b in known:
            if b >= a:
                break
            if (owners[b] or 0) <= (owners[a] or 0) and length[b] + 1 > length[a]:
                length[a], previous[a] = length[b] + 1, b
    kept: set[int] = set()
    cursor = max(known, key=lambda j: length[j]) if known else None
    while cursor is not None:
        kept.add(cursor)
        cursor = previous[cursor]
    current = (owners[min(kept)] or 0) if kept else 0
    assigned: list[int] = []
    for j, owner in enumerate(owners):
        if j in kept and owner is not None:
            current = owner
        assigned.append(current)
    return assigned


def _unedited(original: Any, new: Any) -> bool:
    """True when the values are equal, apart from null keys that Home Assistant's editor dropped."""
    if isinstance(original, dict) and isinstance(new, dict):
        return all(key in original for key in new) and all(
            _unedited(value, new[key]) if key in new else value is None for key, value in original.items()
        )
    if isinstance(original, list) and isinstance(new, list):
        return len(original) == len(new) and all(_unedited(a, b) for a, b in zip(original, new, strict=True))
    return bool(original == new)


def _compatible(original: Any, new: Any) -> bool:
    return _kind(original) == _kind(new)


def _preview(value: Any) -> str:
    if isinstance(value, dict):
        kind = value.get("type")
        label = value.get("title") or value.get("name") or value.get("entity") or value.get("path")
        return f"{kind or 'map'}{f' {label}' if label else ''}"
    if isinstance(value, list):
        return f"list of {len(value)}"
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "..."
