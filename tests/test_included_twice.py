"""One file included at several places of a dashboard: an edit at any of them is written."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from homeassistant.util.yaml import load_yaml

from custom_components.dashboard_editor.reconcile import Plan, Reconciler
from custom_components.dashboard_editor.yaml_files import DashboardFiles

ROOT = "dashboards/twice.yaml"
LIGHTS = "dashboards/cards/10_lights.yaml"
DOORS = "dashboards/cards/20_doors.yaml"
NAMED_A = "dashboards/named/a.yaml"
NAMED_B = "dashboards/named/b.yaml"

FILES: dict[str, str] = {
    LIGHTS: "# Lights\n- type: tile\n  entity: light.hall\n  icon: null\n- type: tile\n  entity: light.attic\n",
    DOORS: "- type: tile\n  entity: lock.front\n  color: red\n",
    NAMED_A: "room:\n  type: tile\nshared:\n  type: old\n",
    NAMED_B: "shared:\n  type: new\n",
    "dashboards/outer.yaml": "- !include inner.yaml\n- type: clock\n",
    "dashboards/inner.yaml": "type: tile\nentity: light.inner\n",
}


def _open(config_dir: Path, *tags: str) -> tuple[DashboardFiles, Path, Any]:
    """A dashboard whose view n holds the include tag n under `data`."""
    views = "".join(f"  - path: view{i}\n    data: {tag}\n" for i, tag in enumerate(tags))
    for name, text in {**FILES, ROOT: f"title: Twice\nviews:\n{views}"}.items():
        path = config_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return _reopen(config_dir)


def _reopen(config_dir: Path) -> tuple[DashboardFiles, Path, Any]:
    files = DashboardFiles(config_dir)
    root = files.path_for(ROOT)
    return files, root, files.resolve(files.load(root), root)


def _save(files: DashboardFiles, root: Path, config: Any) -> tuple[Plan, dict[str, str]]:
    plan = Reconciler(files).apply(root, config)
    changed = {files.relative(p): text for p, text in files.changed_files(set(plan.files)).items()}
    for rel, text in changed.items():
        files.write(files.path_for(rel), text)
    return plan, changed


def _data(root: Path) -> list[Any]:
    """What Home Assistant now loads at each place."""
    return [view["data"] for view in load_yaml(str(root))["views"]]


@pytest.mark.parametrize("places", [(0,), (1,), (2,), (0, 1, 2)])
@pytest.mark.parametrize(
    ("tag", "keys", "owner"),
    [
        ("!include cards/10_lights.yaml", (0, "entity"), LIGHTS),
        ("!include inner.yaml", ("entity",), "dashboards/inner.yaml"),
        ("!include_dir_merge_list cards", (2, "color"), DOORS),
        ("!include_dir_list cards", (1, 0, "entity"), DOORS),
        ("!include_dir_merge_named named", ("room", "type"), NAMED_A),
        ("!include_dir_named named", ("a", "room", "type"), NAMED_A),
    ],
)
def test_same_edit_at_any_of_the_places_is_written(
    config_dir: Path, tag: str, keys: tuple[Any, ...], owner: str, places: tuple[int, ...]
) -> None:
    files, root, config = _open(config_dir, tag, tag, tag)
    for place in places:
        node = config["views"][place]["data"]
        for key in keys[:-1]:
            node = node[key]
        old, node[keys[-1]] = node[keys[-1]], "edited"
    plan, changed = _save(files, root, config)
    assert plan.blocked == [] and plan.warnings == []
    assert [c.kind for c in plan.changes] == ["set"]
    assert changed == {owner: FILES[owner].replace(old, "edited", 1)}
    assert _data(root) == [config["views"][places[0]]["data"]] * 3


@pytest.mark.parametrize("place", [0, 1])
def test_items_added_and_removed_at_one_place_are_written(config_dir: Path, place: int) -> None:
    tag = "!include_dir_merge_list cards"
    files, root, config = _open(config_dir, tag, tag)
    cards = config["views"][place]["data"]
    del cards[0]
    cards.append({"type": "clock"})
    plan, changed = _save(files, root, config)
    assert plan.blocked == [] and set(changed) == {LIGHTS, DOORS}
    assert _data(root) == [cards, cards]


@pytest.mark.parametrize("place", [0, 1])
def test_keys_added_and_removed_at_one_place_are_written(config_dir: Path, place: int) -> None:
    tag = "!include_dir_merge_named named"
    files, root, config = _open(config_dir, tag, tag)
    named = config["views"][place]["data"]
    del named["shared"]
    named["door"] = {"type": "button"}
    plan, changed = _save(files, root, config)
    assert plan.blocked == [] and set(changed) == {NAMED_A, NAMED_B}
    assert _data(root) == [named, named]


def test_null_dropped_at_the_other_place_is_not_an_edit(config_dir: Path) -> None:
    tag = "!include cards/10_lights.yaml"
    files, root, config = _open(config_dir, tag, tag)
    config["views"][0]["data"][1]["entity"] = "light.cellar"
    del config["views"][1]["data"][0]["icon"]
    plan, changed = _save(files, root, config)
    assert plan.blocked == []
    assert changed == {LIGHTS: FILES[LIGHTS].replace("light.attic", "light.cellar")}


@pytest.mark.parametrize("tags", [("!include outer.yaml", "!include inner.yaml"), ("!include inner.yaml", "!include outer.yaml")])
@pytest.mark.parametrize("through_outer", [True, False])
def test_file_included_directly_and_through_another_file(
    config_dir: Path, tags: tuple[str, str], through_outer: bool
) -> None:
    files, root, config = _open(config_dir, *tags)
    outer = config["views"][tags.index("!include outer.yaml")]["data"]
    inner = config["views"][tags.index("!include inner.yaml")]["data"]
    (outer[0] if through_outer else inner)["entity"] = "light.edited"
    outer[1]["type"] = "markdown"
    plan, changed = _save(files, root, config)
    assert plan.blocked == []
    assert changed == {
        "dashboards/inner.yaml": "type: tile\nentity: light.edited\n",
        "dashboards/outer.yaml": "- !include inner.yaml\n- type: markdown\n",
    }


@pytest.mark.parametrize("tag", ["!include cards/10_lights.yaml", "!include_dir_merge_list cards"])
def test_different_edits_to_one_file_are_blocked_and_neither_is_written(config_dir: Path, tag: str) -> None:
    """Writing one of them would let the next commit of the kept draft replace it with the other."""
    files, root, config = _open(config_dir, tag, tag)
    config["title"] = "Renamed"
    config["views"][0]["data"][0]["entity"] = "light.one"
    config["views"][1]["data"][0]["entity"] = "light.two"
    plan, changed = _save(files, root, copy.deepcopy(config))
    assert set(changed) == set(plan.files) == {ROOT}
    assert plan.blocked and all(LIGHTS in line for line in plan.blocked)
    assert len(set(plan.blocked)) == len(plan.blocked)

    files, root, _config = _reopen(config_dir)
    plan, changed = _save(files, root, config)
    assert plan.blocked and changed == {}


def test_edits_to_different_files_of_a_directory_are_both_written(config_dir: Path) -> None:
    tag = "!include_dir_merge_list cards"
    files, root, config = _open(config_dir, tag, tag)
    config["views"][0]["data"][0]["entity"] = "light.one"
    config["views"][1]["data"][2]["color"] = "blue"
    plan, changed = _save(files, root, config)
    assert plan.blocked == [] and set(changed) == {LIGHTS, DOORS}


def test_move_between_files_is_not_half_written(config_dir: Path) -> None:
    """The other place blocks one of the two files the moved card touches."""
    tag = "!include_dir_merge_list cards"
    files, root, config = _open(config_dir, tag, tag)
    cards = config["views"][0]["data"]
    cards.append(cards.pop(0))
    config["views"][1]["data"][1]["entity"] = "light.other"
    plan, changed = _save(files, root, config)
    assert plan.blocked and changed == {}
