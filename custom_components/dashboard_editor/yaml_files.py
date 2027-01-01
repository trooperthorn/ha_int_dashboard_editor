"""Round-trip access to dashboard YAML files with include tags kept as tags.

Every file is loaded once per session with ruamel.yaml in round-trip mode, so
comments, key order, quoting, and anchors survive a write. `!include` nodes stay
IncludeTag objects and `!include_dir_*` nodes stay IncludeDirTag objects in the
tree; they are followed only when a resolved copy is requested. Path rules, the
directory rules, the refusal list, and the YAML 1.1 rule are in docs/design.md.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Any

import yaml as pyyaml
from homeassistant.exceptions import HomeAssistantError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq, TaggedScalar
from ruamel.yaml.constructor import RoundTripConstructor
from ruamel.yaml.representer import RoundTripRepresenter
from ruamel.yaml.scalarstring import LiteralScalarString, PlainScalarString


class DashboardFileError(HomeAssistantError):
    """A dashboard file could not be used; the message says why."""


class IncludeTag:
    """A `!include <relative path>` scalar kept verbatim in the tree."""

    yaml_tag = "!include"

    def __init__(self, path: str) -> None:
        self.path = path

    def __repr__(self) -> str:
        return f"IncludeTag({self.path!r})"

    @classmethod
    def from_yaml(cls, constructor: Any, node: Any) -> IncludeTag:
        return cls(str(constructor.construct_scalar(node)).strip())

    @classmethod
    def to_yaml(cls, representer: Any, data: IncludeTag) -> Any:
        return representer.represent_scalar(cls.yaml_tag, data.path)


class IncludeDirTag:
    """A `!include_dir_* <relative directory>` scalar kept verbatim in the tree."""

    yaml_tag: str
    named: bool
    merge: bool

    def __init__(self, path: str) -> None:
        self.path = path

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.path!r})"

    @classmethod
    def from_yaml(cls, constructor: Any, node: Any) -> IncludeDirTag:
        return cls(str(constructor.construct_scalar(node)).strip())

    @classmethod
    def to_yaml(cls, representer: Any, data: IncludeDirTag) -> Any:
        return representer.represent_scalar(cls.yaml_tag, data.path)


class IncludeDirList(IncludeDirTag):
    yaml_tag = "!include_dir_list"
    named = False
    merge = False


class IncludeDirMergeList(IncludeDirTag):
    yaml_tag = "!include_dir_merge_list"
    named = False
    merge = True


class IncludeDirNamed(IncludeDirTag):
    yaml_tag = "!include_dir_named"
    named = True
    merge = False


class IncludeDirMergeNamed(IncludeDirTag):
    yaml_tag = "!include_dir_merge_named"
    named = True
    merge = True


INCLUDE_DIR_TAGS: tuple[type[IncludeDirTag], ...] = (
    IncludeDirList,
    IncludeDirMergeList,
    IncludeDirNamed,
    IncludeDirMergeNamed,
)

SECRETS_FILE = "secrets.yaml"
YAML_SUFFIXES = (".yaml", ".yml")

STR_TAG = "tag:yaml.org,2002:str"
# PyYAML, which Home Assistant loads files with, leaves y and n alone; other YAML 1.1
# readers take them for booleans.
SWITCH_WORDS = frozenset({"y", "n", "yes", "no", "on", "off"})
_YAML_1_1 = pyyaml.resolver.Resolver()


def _is_ambiguous(value: str) -> bool:
    """True when YAML 1.1 reads this text, written without quotes, as something else."""
    if value.lower() in SWITCH_WORDS:
        return True
    return bool(_YAML_1_1.resolve(pyyaml.ScalarNode, value, (True, False)) != STR_TAG)


class AmbiguousScalar(str):
    """Unquoted text from a file that ruamel (YAML 1.2) and Home Assistant (1.1) read differently.

    It is written back as it was found and resolves to the value Home Assistant reads.
    Not a ruamel ScalarString: assigning over one of those gives the new text its type.
    With an anchor the text stays ruamel's PlainScalarString, which is also written as found.
    """

    __slots__ = ()


class _Constructor(RoundTripConstructor):
    def construct_scalar(self, node: Any) -> Any:
        value = super().construct_scalar(node)
        if type(value) is str and node.tag == STR_TAG and _is_ambiguous(value):
            return AmbiguousScalar(value)
        return value


class _Representer(RoundTripRepresenter):
    """A subclass, because representers are registered per class and other integrations use ruamel too."""


def _represent_str(representer: Any, data: str) -> Any:
    return representer.represent_scalar(STR_TAG, data, style="'" if _is_ambiguous(data) else None)


_Representer.add_representer(str, _represent_str)
_Representer.add_representer(AmbiguousScalar, RoundTripRepresenter.represent_str)


def make_yaml() -> YAML:
    """A round-trip loader and dumper in the style Home Assistant files use."""
    yaml = YAML()
    yaml.Constructor = _Constructor
    yaml.Representer = _Representer
    yaml.preserve_quotes = True
    yaml.width = 4096
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.register_class(IncludeTag)
    for tag in INCLUDE_DIR_TAGS:
        yaml.register_class(tag)
    yaml.representer.add_representer(type(None), _represent_null)
    return yaml


def _represent_null(representer: Any, _data: Any) -> Any:
    """Keep `null` spelled out; ruamel's default writes an empty value."""
    return representer.represent_scalar("tag:yaml.org,2002:null", "null")


def yaml_string(value: str) -> Any:
    """Multi-line text is written as a literal block, single lines as they are."""
    if "\n" in value:
        return LiteralScalarString(value)
    return value


def is_anchored(node: Any) -> bool:
    """True when the node carries a YAML anchor (and so may be aliased elsewhere)."""
    anchor = getattr(node, "anchor", None)
    return bool(anchor is not None and getattr(anchor, "value", None))


class DashboardFiles:
    """Loads, resolves, and writes the YAML files under one configuration directory."""

    def __init__(self, config_dir: str | Path) -> None:
        self.config_dir = Path(config_dir).resolve()
        self._yaml = make_yaml()
        self._docs: dict[Path, Any] = {}
        self._texts: dict[Path, str] = {}

    def _written(self, relative: str, base: Path | None) -> Path:
        """The absolute path as written, before `..` and symlinks are followed."""
        candidate = Path(relative)
        if not candidate.is_absolute():
            root = base.parent if base is not None else self.config_dir
            candidate = root / candidate
        return candidate

    def path_for(self, relative: str, base: Path | None = None) -> Path:
        """Resolve a path from the configuration directory or from another file's folder.

        The result must stay inside the configuration directory; `..` escapes,
        absolute paths outside it, and symlinks that leave it are refused.
        """
        resolved = self._written(relative, base).resolve()
        try:
            resolved.relative_to(self.config_dir)
        except ValueError as err:
            raise DashboardFileError(
                f"{relative} points outside the configuration directory"
            ) from err
        return resolved

    def yaml_path_for(self, relative: str, base: Path | None = None) -> Path:
        """path_for for a file the editor will open as YAML.

        Home Assistant's loader follows an include to any file, but the editor
        copies what it resolves into a storage dashboard that any administrator's
        browser can download, and writes edits back as YAML. The target therefore
        has to pass check_yaml_file twice: as written, because a secrets.yaml that
        links elsewhere is still the file Home Assistant reads secrets from, and
        after `..` and symlinks are followed, because an ordinary name can link
        into .storage.
        """
        resolved = self.path_for(relative, base)
        self.check_yaml_file(Path(os.path.normpath(self._written(relative, base))))
        self.check_yaml_file(resolved)
        return resolved

    def check_yaml_file(self, path: Path) -> None:
        """Refuse the secrets file, anything hidden, and anything that is not YAML.

        Only the part of the path below the configuration directory counts, so a
        configuration directory such as ~/.homeassistant is not itself hidden. The
        name is compared without case because on a case-insensitive file system
        SECRETS.YAML opens the same file.
        """
        try:
            parts = path.relative_to(self.config_dir).parts
        except ValueError:
            parts = (path.name,)
        shown = "/".join(parts)
        if path.name.lower() == SECRETS_FILE:
            raise DashboardFileError(f"{shown} is the secrets file, which the editor never opens")
        if any(part.startswith(".") for part in parts):
            raise DashboardFileError(
                f"{shown} is hidden or inside a hidden folder, which the editor does not open"
            )
        if path.suffix.lower() not in YAML_SUFFIXES:
            raise DashboardFileError(
                f"{shown} is not a .yaml or .yml file, which the editor does not open"
            )

    def relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.config_dir).as_posix()

    def load(self, path: Path) -> Any:
        """The round-trip document for a file, loaded once and cached."""
        if path in self._docs:
            return self._docs[path]
        # Every read passes here and only files read here are ever written back, so
        # this check holds even for a caller that skipped yaml_path_for.
        self.check_yaml_file(path)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as err:
            raise DashboardFileError(f"{self.relative(path)} does not exist") from err
        except OSError as err:
            raise DashboardFileError(f"{self.relative(path)} could not be read: {err}") from err
        try:
            doc = self._yaml.load(text)
        except Exception as err:
            raise DashboardFileError(f"{self.relative(path)} is not valid YAML: {err}") from err
        self._docs[path] = doc
        self._texts[path] = text
        return doc

    def originals(self) -> DashboardFiles:
        """The loaded files as plain data, which edits to the documents do not reach."""
        copy = DashboardFiles(self.config_dir)
        copy._docs = {path: self.resolve(doc, path) for path, doc in list(self._docs.items())}
        return copy

    def reset(self) -> None:
        """Drop every edit made to the documents since their files were read or written."""
        self._docs = {path: self._yaml.load(text) for path, text in self._texts.items()}

    def loaded_files(self) -> list[str]:
        return sorted(self.relative(p) for p in self._docs)

    def include_target(self, tag: IncludeTag, base: Path) -> Path:
        return self.yaml_path_for(tag.path, base)

    def include_dir_files(self, tag: IncludeDirTag, base: Path) -> list[Path]:
        """The files a directory include reads, in the order Home Assistant reads them.

        A missing directory yields no files, as it does in Home Assistant. The walk
        skips what the loader skips; every file it keeps must still pass the YAML
        file rule, which refuses a hidden directory named by the tag itself and a
        file that links to a refused file.
        """
        if not tag.path:
            raise DashboardFileError(f"{self.relative(base)} uses {tag.yaml_tag} without a directory")
        directory = self.path_for(tag.path, base)
        found: list[Path] = []
        for root, dirs, names in os.walk(directory, topdown=True):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in sorted(names):
                if name.startswith(".") or name == SECRETS_FILE:
                    continue
                if fnmatch.fnmatch(name, "*.yaml"):
                    found.append(self.yaml_path_for(os.path.join(root, name)))
        return found

    def _resolve_dir(self, tag: IncludeDirTag, base: Path, seen: tuple[Path, ...]) -> Any:
        loaded: list[tuple[Path, Any]] = []
        for target in self.include_dir_files(tag, base):
            if target in seen:
                raise DashboardFileError(f"{self.relative(target)} includes itself")
            loaded.append((target, self.resolve(self.load(target), target, (*seen, target))))
        if tag.named:
            named: dict[str, Any] = {}
            for target, value in loaded:
                if not tag.merge:
                    named[target.stem] = {} if value is None else value
                elif isinstance(value, dict):
                    named.update(value)
            return named
        items: list[Any] = []
        for _target, value in loaded:
            if not tag.merge:
                if value is not None:
                    items.append(value)
            elif isinstance(value, list):
                items.extend(value)
        return items

    def resolve(self, node: Any, base: Path, seen: tuple[Path, ...] = ()) -> Any:
        """Plain Python data with every include expanded, as Home Assistant would load it."""
        if isinstance(node, IncludeDirTag):
            return self._resolve_dir(node, base, seen)
        if isinstance(node, IncludeTag):
            target = self.include_target(node, base)
            if target in seen:
                raise DashboardFileError(f"{self.relative(target)} includes itself")
            return self.resolve(self.load(target), target, (*seen, target))
        if isinstance(node, TaggedScalar):
            tag = getattr(node.tag, "value", node.tag)
            raise DashboardFileError(
                f"{self.relative(base)} uses {tag}, which the editor does not resolve"
            )
        if isinstance(node, CommentedMap):
            if getattr(node, "merge", None):
                raise DashboardFileError(
                    f"{self.relative(base)} uses a merge key (<<), which the editor does not support"
                )
            return {str(k): self.resolve(v, base, seen) for k, v in node.items()}
        if isinstance(node, CommentedSeq):
            return [self.resolve(v, base, seen) for v in node]
        if isinstance(node, dict):
            return {str(k): self.resolve(v, base, seen) for k, v in node.items()}
        if isinstance(node, list):
            return [self.resolve(v, base, seen) for v in node]
        return plain_scalar(node)

    def dump(self, doc: Any) -> str:
        from io import StringIO

        out = StringIO()
        self._yaml.dump(doc, out)
        text = out.getvalue()
        # A file whose root is a list (a cards fragment) is written with the
        # dashes in column 0, the way Home Assistant users write them; the
        # dumper's sequence offset otherwise indents the whole file by two.
        if isinstance(doc, CommentedSeq):
            text = "\n".join(
                line[2:] if line.startswith("  ") else line for line in text.split("\n")
            )
        return text

    def changed_files(self, only: set[str] | None = None) -> dict[Path, str]:
        """Files whose in-memory document no longer matches the text on disk.

        `only` limits the answer to files a reconcile touched, so a file that
        merely round-trips with different formatting is never rewritten.
        """
        changed: dict[Path, str] = {}
        for path, doc in self._docs.items():
            if only is not None and self.relative(path) not in only:
                continue
            text = self.dump(doc)
            if text != self._texts[path]:
                changed[path] = text
        return changed

    def write(self, path: Path, text: str) -> None:
        """Atomic replace so a crash never leaves a half-written dashboard."""
        tmp = path.with_name(f".{path.name}.dashboard_editor.tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
        self._texts[path] = text


def plain_scalar(value: Any) -> Any:
    """Strip ruamel scalar wrappers so equality against JSON from the frontend holds."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, (AmbiguousScalar, PlainScalarString)) and _is_ambiguous(value):
        return pyyaml.safe_load(value)
    if isinstance(value, str):
        return str(value)
    return value
