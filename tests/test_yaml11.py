"""Text the editor writes means the same to Home Assistant, whose loader reads YAML 1.1."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from typing import Any

import pytest
import yaml
from homeassistant.util.yaml import load_yaml

from custom_components.dashboard_editor.reconcile import Reconciler
from custom_components.dashboard_editor.yaml_files import DashboardFiles, make_yaml

ROOT = "dashboards/conditions.yaml"

SWITCH_WORDS = [
    spelling
    for word in ("on", "off", "yes", "no", "y", "n")
    for spelling in dict.fromkeys((word, word.capitalize(), word.upper()))
]
# ruamel already quotes most of the second row; it is here so an update cannot lose it.
OTHER_WORDS = [
    *("12:30", "-1:30", "190:20:30", "1:30.5"),
    *("true", "False", "null", "~", "", "1_000", "010", "0b11", "0x1F", "1.5", ".inf", "2026-12-27", "=", "<<"),
]


def _dump(value: Any) -> str:
    out = StringIO()
    make_yaml().dump(value, out)
    return out.getvalue()


def _open(config_dir: Path, text: str) -> tuple[DashboardFiles, Path, Any]:
    (config_dir / ROOT).write_text(text, encoding="utf-8", newline="\n")
    files = DashboardFiles(config_dir)
    root = files.path_for(ROOT)
    return files, root, files.resolve(files.load(root), root)


def _save(files: DashboardFiles, root: Path, config: Any) -> str:
    """Write the edit back and return the file, checked against Home Assistant's loader."""
    plan = Reconciler(files).apply(root, config)
    assert plan.blocked == [] and plan.warnings == []
    for path, text in files.changed_files(set(plan.files)).items():
        files.write(path, text)
    assert load_yaml(str(root)) == config
    return root.read_text(encoding="utf-8")


@pytest.mark.parametrize("word", SWITCH_WORDS + OTHER_WORDS)
def test_string_is_still_a_string_in_yaml_1_1(word: str) -> None:
    data = {"state": word, "state_not": [word], word: "key"}
    assert yaml.safe_load(_dump(data)) == data


@pytest.mark.parametrize("word", [*SWITCH_WORDS, "12:30"])
def test_ambiguous_string_is_quoted(word: str) -> None:
    assert _dump({"state": word}) == f"state: '{word}'\n"


@pytest.mark.parametrize("word", ["tile", "only", "north", "00:11:22:33:44:55", "mdi:lamp", "light.on", "on off"])
def test_ordinary_string_stays_plain(word: str) -> None:
    assert _dump({"state": word}) == f"state: {word}\n"


def test_real_booleans_and_numbers_stay_plain() -> None:
    assert _dump({"a": True, "b": False, "c": 750}) == "a: true\nb: false\nc: 750\n"


def test_added_condition_reaches_home_assistant_as_text(config_dir: Path) -> None:
    files, root, config = _open(config_dir, "title: T\nviews:\n  - path: a\n    cards: []\n")
    card = {
        "type": "tile",
        "entity": "light.hall",
        "visibility": [{"condition": "state", "entity": "light.hall", "state": "on", "state_not": ["off"]}],
    }
    config["views"][0]["cards"].append(card)
    text = _save(files, root, config)
    assert "state: 'on'\n" in text and "- 'off'\n" in text


EXISTING = (
    "title: T\n"
    "views:\n"
    "  - path: a\n"
    "    cards:\n"
    "      - type: glance\n"
    "        show_name: off  # plain\n"
    "        show_state: &shown Yes\n"
    "        axis: y\n"
    "        time: 12:30\n"
    '        double: "on"\n'
    "        single: 'off'\n"
    "        on: key\n"
    "      - type: tile\n"
    "        entity: light.hall\n"
)


def test_existing_text_keeps_its_formatting(config_dir: Path) -> None:
    files, root, config = _open(config_dir, EXISTING)
    config["views"][0]["cards"][1]["entity"] = "light.porch"
    plan = Reconciler(files).apply(root, config)
    assert list(files.changed_files(set(plan.files)).values()) == [EXISTING.replace("light.hall", "light.porch")]


def test_plain_scalars_resolve_to_what_home_assistant_reads(config_dir: Path) -> None:
    """A plain `off` is false to Home Assistant, so the draft must show false.

    Resolving it to the text "off" would also turn it into text for good once the
    card is written in another place.
    """
    text = EXISTING.replace("        on: key\n", "")
    files, root, config = _open(config_dir, text)
    assert config == load_yaml(str(root))
    glance = config["views"][0]["cards"][0]
    assert (glance["show_name"], glance["show_state"], glance["axis"], glance["time"]) == (False, True, "y", 750)
    assert (glance["double"], glance["single"]) == ("on", "off")
    assert Reconciler(files).apply(root, config).changes == []


def test_card_with_plain_scalars_keeps_its_meaning_when_moved(config_dir: Path) -> None:
    files, root, config = _open(
        config_dir,
        "title: T\n"
        "views:\n"
        "  - path: a\n"
        "    cards:\n"
        "      - type: glance\n"
        "        show_name: off\n"
        '        state: "off"\n'
        "  - path: b\n"
        "    cards: []\n",
    )
    views = config["views"]
    views[1]["cards"].append(views[0]["cards"].pop())
    text = _save(files, root, config)
    assert "show_name: false\n" in text and "state: 'off'\n" in text


def test_text_lost_by_an_earlier_save_can_be_put_back(config_dir: Path) -> None:
    files, root, config = _open(config_dir, "title: T\nviews:\n  - path: a\n    state: on\n")
    assert config["views"][0]["state"] is True
    config["views"][0]["state"] = "on"
    assert "state: 'on'\n" in _save(files, root, config)
