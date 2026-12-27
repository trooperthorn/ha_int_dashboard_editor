"""A save keeps the include layout: no file is expanded into its parent or filled with another's items."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from homeassistant.util.yaml import load_yaml

from custom_components.dashboard_editor.reconcile import Plan, Reconciler, _pair
from custom_components.dashboard_editor.yaml_files import DashboardFiles

ROOT = "dashboards/house.yaml"
SHARED = "dashboards/weather.yaml"
LOCAL = "dashboards/left/20_local.yaml"
RIGHT = "dashboards/right/10_lights.yaml"

TREE: dict[str, str] = {
    ROOT: (
        "decluttering_templates: !include templates.yaml\n"
        "title: House\n"
        "views:\n"
        "  - title: Home\n"
        "    path: home\n"
        "    type: sections\n"
        "    sections:\n"
        "      - type: grid\n"
        "        cards: !include_dir_merge_list left\n"
        "      - type: grid\n"
        "        cards: !include_dir_merge_list right\n"
    ),
    "dashboards/templates.yaml": "!include_dir_merge_named templates\n",
    "dashboards/templates/a.yaml": "room:\n  card:\n    type: tile\n    entity: light.[[room]]\n",
    "dashboards/templates/b.yaml": "door:\n  card:\n    type: button\n",
    "dashboards/left/10_shared.yaml": "!include ../weather.yaml\n",
    SHARED: "- type: clock\n- type: heading\n  heading: Weather\n- type: weather-forecast\n  entity: weather.home\n",
    LOCAL: "- type: heading\n  heading: Doors\n- type: tile\n  entity: lock.front\n",
    RIGHT: "- type: heading\n  heading: Lights\n- type: tile\n  entity: light.hall\n",
}


@pytest.fixture
def house(config_dir: Path) -> Path:
    for name, text in TREE.items():
        path = config_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return config_dir


def _open(config_dir: Path) -> tuple[DashboardFiles, Path, Any]:
    files = DashboardFiles(config_dir)
    root = files.path_for(ROOT)
    return files, root, files.resolve(files.load(root), root)


def _save(files: DashboardFiles, root: Path, config: Any) -> tuple[Plan, dict[str, str]]:
    plan = Reconciler(files).apply(root, config)
    changed = {files.relative(p): text for p, text in files.changed_files(set(plan.files)).items()}
    for rel, text in changed.items():
        files.write(files.path_for(rel), text)
    assert load_yaml(str(root)) == config
    return plan, changed


NEW_SECTION = {"type": "grid", "cards": [{"type": "heading", "heading": "New"}]}


def test_new_section_beside_an_edited_one_keeps_every_include(house: Path) -> None:
    """Sections have no name, so the new one used to be taken for its edited neighbour.

    Its cards then replaced the neighbour's in the included files, the next file of the
    directory was left as `[]`, and the neighbour was written out in full in the parent.
    """
    files, root, config = _open(house)
    sections = config["views"][0]["sections"]
    sections[0]["cards"][4]["entity"] = "lock.back"
    sections.insert(0, NEW_SECTION)
    plan, changed = _save(files, root, config)
    assert plan.blocked == [] and plan.warnings == []
    assert set(changed) == {ROOT, LOCAL}
    assert changed[LOCAL] == TREE[LOCAL].replace("lock.front", "lock.back")
    assert changed[ROOT].count("!include") == TREE[ROOT].count("!include")


def test_two_edited_sections_that_swap_places_keep_their_files(house: Path) -> None:
    files, root, config = _open(house)
    sections = config["views"][0]["sections"]
    sections[0]["cards"][4]["entity"] = "lock.back"
    sections[1]["cards"][1]["entity"] = "light.attic"
    sections.reverse()
    _plan, changed = _save(files, root, config)
    assert set(changed) == {ROOT, LOCAL, RIGHT}
    assert changed[LOCAL] == TREE[LOCAL].replace("lock.front", "lock.back")
    assert changed[RIGHT] == TREE[RIGHT].replace("light.hall", "light.attic")
    assert changed[ROOT].index("merge_list right") < changed[ROOT].index("merge_list left")


def test_section_added_as_another_is_removed_does_not_fill_its_files(house: Path) -> None:
    files, root, config = _open(house)
    sections = config["views"][0]["sections"]
    del sections[0]
    sections.append(NEW_SECTION)
    _plan, changed = _save(files, root, config)
    assert set(changed) == {ROOT}


def test_card_that_changes_type_stays_in_its_file(house: Path) -> None:
    files, root, config = _open(house)
    config["views"][0]["sections"][0]["cards"][3] = {"type": "markdown", "content": "Doors"}
    _plan, changed = _save(files, root, config)
    assert set(changed) == {LOCAL}


@pytest.mark.parametrize("tag", ["!include_dir_merge_named templates", "!include more.yaml"])
def test_edit_behind_an_include_of_an_include_keeps_the_tag(house: Path, tag: str) -> None:
    """The included file holds only another include tag; the edit belongs behind both."""
    (house / "dashboards/templates.yaml").write_text(f"{tag}\n", encoding="utf-8")
    (house / "dashboards/more.yaml").write_text("!include_dir_merge_named templates\n", encoding="utf-8")
    files, root, config = _open(house)
    config["decluttering_templates"]["room"]["card"]["type"] = "button"
    plan, changed = _save(files, root, config)
    assert plan.warnings == [] and plan.blocked == []
    assert set(changed) == {"dashboards/templates/a.yaml"}


def test_kind_change_behind_an_include_of_an_include_still_warns(house: Path) -> None:
    files, root, config = _open(house)
    config["decluttering_templates"] = [{"room": {}}]
    plan, changed = _save(files, root, config)
    assert plan.warnings and "templates.yaml" in plan.warnings[0]
    assert set(changed) == {ROOT}


def test_pairing_prefers_the_most_similar_item() -> None:
    def card(**variables: str) -> dict[str, Any]:
        return {"type": "custom:decluttering-card", "template": "room", "variables": [variables]}

    old = [card(id="hall", icon="a", size="s"), card(id="attic", icon="b", size="m")]
    new = [card(id="cellar", icon="c", size="l"), card(id="attic", icon="b", size="l"), card(id="hall", icon="a", size="l")]
    assert _pair(old, new) == [None, 1, 0]
