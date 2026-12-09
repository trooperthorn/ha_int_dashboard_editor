"""Directory includes: resolved the way Home Assistant loads them, written back per file."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from homeassistant.util.yaml import Secrets, load_yaml

from custom_components.dashboard_editor.reconcile import Reconciler, _monotonic_owners
from custom_components.dashboard_editor.yaml_files import DashboardFileError, DashboardFiles

ROOT = "dashboards/overview_dir.yaml"

TREE: dict[str, str] = {
    ROOT: (
        "title: Overview\n"
        "decluttering_templates: !include_dir_merge_named templates\n"
        "views: !include_dir_merge_list views\n"
    ),
    "dashboards/views/10_home.yaml": (
        "# Landing views.\n"
        "- title: Home\n"
        "  path: home\n"
        "  cards:\n"
        "    - !include ../shared/garage_status.yaml\n"
        "    - type: tile\n"
        "      entity: light.hall  # hallway\n"
        "- title: Weather\n"
        "  path: weather\n"
        "  cards: []\n"
    ),
    "dashboards/views/20_rooms.yaml": (
        "- title: Kitchen\n  path: kitchen\n  cards: []\n- title: Office\n  path: office\n  cards: []\n"
    ),
    "dashboards/views/nested/30_extra.yaml": "- title: Extra\n  path: extra\n  cards: []\n",
    "dashboards/views/40_not_a_list.yaml": "title: ignored\n",
    "dashboards/views/50_empty.yaml": "",
    "dashboards/views/.hidden.yaml": "- title: Hidden\n",
    "dashboards/views/.git/skipped.yaml": "- title: Skipped\n",
    "dashboards/views/secrets.yaml": "dash_title: never read\n",
    "dashboards/views/notes.txt": "not yaml\n",
    "dashboards/templates/a.yaml": "room_card:\n  card:\n    type: tile\nshared:\n  card:\n    type: old\n",
    "dashboards/templates/b.yaml": "shared:\n  card:\n    type: new\n",
}


@pytest.fixture
def tree(config_dir: Path) -> Path:
    for name, text in TREE.items():
        path = config_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return config_dir


def _load(config_dir: Path, rel: str = ROOT) -> tuple[DashboardFiles, Path, Any]:
    files = DashboardFiles(config_dir)
    root = files.path_for(rel)
    return files, root, files.resolve(files.load(root), root)


def _apply(files: DashboardFiles, root: Path, new: Any):
    plan = Reconciler(files).apply(root, new)
    changed = {files.relative(p): text for p, text in files.changed_files(set(plan.files)).items()}
    return plan, changed


def _core(config_dir: Path, rel: str) -> Any:
    return load_yaml(str(config_dir / rel), Secrets(config_dir))


def _write(config_dir: Path, rel: str, text: str) -> None:
    path = config_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def test_merge_list_and_merge_named_match_home_assistant(tree: Path) -> None:
    files, _root, config = _load(tree)
    assert config == _core(tree, ROOT)
    assert [v["title"] for v in config["views"]] == ["Home", "Weather", "Kitchen", "Office", "Extra"]
    assert config["decluttering_templates"]["shared"]["card"]["type"] == "new"
    loaded = set(files.loaded_files())
    assert "dashboards/views/secrets.yaml" not in loaded
    assert "dashboards/views/.hidden.yaml" not in loaded
    assert "dashboards/views/.git/skipped.yaml" not in loaded
    assert "dashboards/views/nested/30_extra.yaml" in loaded


def test_list_and_named_match_home_assistant(tree: Path) -> None:
    _write(tree, "dashboards/by_file.yaml", "views: !include_dir_list one\nnamed: !include_dir_named one\n")
    _write(tree, "dashboards/one/a.yaml", "title: A\npath: a\n")
    _write(tree, "dashboards/one/b.yaml", "")
    _write(tree, "dashboards/one/c.yaml", "title: C\npath: c\n")
    _files, _root, config = _load(tree, "dashboards/by_file.yaml")
    assert config == _core(tree, "dashboards/by_file.yaml")
    assert config["views"] == [{"title": "A", "path": "a"}, {"title": "C", "path": "c"}]
    assert config["named"]["b"] == {}


def test_missing_directory_is_empty_and_no_directory_is_refused(tree: Path) -> None:
    _write(tree, "dashboards/none.yaml", "views: !include_dir_merge_list nowhere\n")
    _files, _root, config = _load(tree, "dashboards/none.yaml")
    assert config == {"views": []} == _core(tree, "dashboards/none.yaml")
    _write(tree, "dashboards/bare.yaml", "views: !include_dir_merge_list\n")
    with pytest.raises(DashboardFileError, match="without a directory"):
        _load(tree, "dashboards/bare.yaml")


def test_directory_outside_config_dir_and_cycles_are_refused(tree: Path) -> None:
    _write(tree, "dashboards/escape.yaml", "views: !include_dir_merge_list ../../outside\n")
    with pytest.raises(DashboardFileError, match="outside the configuration directory"):
        _load(tree, "dashboards/escape.yaml")
    _write(tree, "dashboards/loop/a.yaml", "- !include_dir_merge_list .\n")
    _write(tree, "dashboards/loop.yaml", "views: !include_dir_merge_list loop\n")
    with pytest.raises(DashboardFileError, match="includes itself"):
        _load(tree, "dashboards/loop.yaml")


def test_hidden_directory_is_refused(tree: Path) -> None:
    """The walk skips hidden entries below the directory, and the directory itself
    must not be hidden either, so `.storage` and its backups stay out of reach."""
    _write(tree, "dashboards/.private/views.yaml", "- title: Private\n  path: private\n")
    _write(tree, "dashboards/hidden_dir.yaml", "views: !include_dir_merge_list .private\n")
    with pytest.raises(DashboardFileError, match=r"dashboards/\.private/views\.yaml is hidden"):
        _load(tree, "dashboards/hidden_dir.yaml")


def test_link_in_a_directory_to_the_secrets_file_is_refused(tree: Path) -> None:
    """The walk skips a file named secrets.yaml; a link under another name must not
    bring the same content in through the merge."""
    _write(tree, "secrets.yaml", "dash_title: never read\n")
    _write(tree, "dashboards/named/a.yaml", "room_card:\n  card:\n    type: tile\n")
    try:
        (tree / "dashboards" / "named" / "b.yaml").symlink_to(tree / "secrets.yaml")
    except OSError:
        pytest.skip("this file system does not allow symlinks")
    _write(tree, "dashboards/linked_dir.yaml", "templates: !include_dir_merge_named named\n")
    with pytest.raises(DashboardFileError, match=r"^secrets\.yaml is the secrets file"):
        _load(tree, "dashboards/linked_dir.yaml")


def test_secret_inside_a_directory_file_is_refused(tree: Path) -> None:
    _write(tree, "dashboards/views/60_secret.yaml", "- title: !secret dash_title\n")
    with pytest.raises(DashboardFileError, match=r"60_secret\.yaml uses !secret"):
        _load(tree)


def test_no_change_is_a_no_op(tree: Path) -> None:
    files, root, config = _load(tree)
    plan, changed = _apply(files, root, copy.deepcopy(config))
    assert plan.changes == [] and plan.warnings == [] and plan.blocked == []
    assert changed == {}


def test_edit_lands_in_the_file_that_owns_the_view(tree: Path) -> None:
    files, root, config = _load(tree)
    config["views"][2]["title"] = "Kitchen and Pantry"
    config["views"][0]["cards"][1]["entity"] = "light.entry"
    plan, changed = _apply(files, root, config)
    assert plan.files == ["dashboards/views/10_home.yaml", "dashboards/views/20_rooms.yaml"]
    assert plan.blocked == [] and plan.warnings == []
    home = changed["dashboards/views/10_home.yaml"]
    assert home.startswith("# Landing views.\n- title: Home\n")
    assert "    - !include ../shared/garage_status.yaml\n" in home
    assert "entity: light.entry" in home and "# hallway" in home
    assert changed["dashboards/views/20_rooms.yaml"].startswith("- title: Kitchen and Pantry\n")
    assert ROOT not in changed


def test_new_and_removed_views_stay_with_their_neighbours(tree: Path) -> None:
    files, root, config = _load(tree)
    config["views"].insert(3, {"title": "Pantry", "path": "pantry", "cards": []})
    del config["views"][1]
    plan, changed = _apply(files, root, config)
    assert plan.blocked == []
    assert "Weather" not in changed["dashboards/views/10_home.yaml"]
    rooms = changed["dashboards/views/20_rooms.yaml"]
    assert rooms.index("Kitchen") < rooms.index("Pantry") < rooms.index("Office")
    assert "dashboards/views/nested/30_extra.yaml" not in changed
    _write_changed(tree, changed)
    assert _load(tree)[2] == config == _core(tree, ROOT)


def test_view_moved_across_files_is_reinserted_where_it_was_dropped(tree: Path) -> None:
    files, root, config = _load(tree)
    config["views"].insert(0, config["views"].pop(4))
    plan, changed = _apply(files, root, config)
    assert plan.blocked == []
    assert changed["dashboards/views/10_home.yaml"].index("Extra") < changed[
        "dashboards/views/10_home.yaml"
    ].index("Home")
    assert "Extra" not in changed["dashboards/views/nested/30_extra.yaml"]
    _write_changed(tree, changed)
    assert _load(tree)[2] == config == _core(tree, ROOT)


def test_merge_named_edit_add_and_delete(tree: Path) -> None:
    files, root, config = _load(tree)
    templates = config["decluttering_templates"]
    templates["room_card"]["card"]["type"] = "button"
    templates["fresh"] = {"card": {"type": "markdown"}}
    del templates["shared"]
    plan, changed = _apply(files, root, config)
    assert plan.blocked == []
    assert "type: button" in changed["dashboards/templates/a.yaml"]
    assert "shared" not in changed["dashboards/templates/a.yaml"]
    assert "shared" not in changed["dashboards/templates/b.yaml"]
    assert "fresh:" in changed["dashboards/templates/b.yaml"]
    _write_changed(tree, changed)
    assert _load(tree)[2] == config == _core(tree, ROOT)


def test_list_and_named_recurse_into_files_and_block_file_level_changes(tree: Path) -> None:
    rel = "dashboards/by_file.yaml"
    _write(tree, rel, "views: !include_dir_list one\nnamed: !include_dir_named one\n")
    _write(tree, "dashboards/one/a.yaml", "title: A\npath: a\n")
    _write(tree, "dashboards/one/b.yaml", "")
    _write(tree, "dashboards/one/c.yaml", "title: C\npath: c\n")
    files, root, config = _load(tree, rel)
    config["views"][1]["title"] = "See"
    config["named"]["c"]["title"] = "See"
    plan, changed = _apply(files, root, config)
    assert plan.blocked == []
    assert set(changed) == {"dashboards/one/c.yaml"}
    assert changed["dashboards/one/c.yaml"] == "title: See\npath: c\n"

    files, root, config = _load(tree, rel)
    config["views"].append({"title": "D", "path": "d"})
    del config["named"]["a"]
    config["named"]["b"] = {"title": "B"}
    plan, changed = _apply(files, root, config)
    assert changed == {}
    assert len(plan.blocked) == 3
    assert any("each item is a file" in line for line in plan.blocked)
    assert any("each key is a file" in line for line in plan.blocked)
    assert any("the file is empty" in line for line in plan.blocked)

    files, root, config = _load(tree, rel)
    config["views"].reverse()
    plan, changed = _apply(files, root, config)
    assert changed == {} and len(plan.blocked) == 1


def test_kind_change_replaces_the_tag_with_a_warning(tree: Path) -> None:
    files, root, config = _load(tree)
    config["views"] = {"not": "a list"}
    plan, changed = _apply(files, root, config)
    assert any(c.kind == "include_dropped" for c in plan.changes)
    assert plan.warnings and "!include_dir_merge_list" in plan.warnings[0]
    assert "!include_dir_merge_list" not in changed[ROOT]
    assert "decluttering_templates: !include_dir_merge_named templates\n" in changed[ROOT]


def test_directory_without_a_usable_file_blocks_additions(tree: Path) -> None:
    _write(tree, "dashboards/none.yaml", "views: !include_dir_merge_list nowhere\nt: !include_dir_merge_named nowhere\n")
    files, root, config = _load(tree, "dashboards/none.yaml")
    config["views"].append({"title": "New"})
    config["t"]["k"] = {"card": {}}
    plan, changed = _apply(files, root, config)
    assert changed == {}
    assert len(plan.blocked) == 2


def test_parent_edit_keeps_directory_tags_verbatim(tree: Path) -> None:
    files, root, config = _load(tree)
    config["title"] = "Main"
    _plan, changed = _apply(files, root, config)
    assert changed == {
        ROOT: "title: Main\ndecluttering_templates: !include_dir_merge_named templates\nviews: !include_dir_merge_list views\n"
    }


def test_monotonic_owners() -> None:
    assert _monotonic_owners([]) == []
    assert _monotonic_owners([None, None]) == [0, 0]
    assert _monotonic_owners([0, None, 1, 1, None, 2]) == [0, 0, 1, 1, 1, 2]
    assert _monotonic_owners([2, 0, 0, 1]) == [0, 0, 0, 1]
    assert _monotonic_owners([None, 1, 0, 1]) == [1, 1, 1, 1]


def _write_changed(config_dir: Path, changed: dict[str, str]) -> None:
    for rel, text in changed.items():
        _write(config_dir, rel, text)


def test_tag_path_quotes_are_written_plain(tree: Path) -> None:
    _write(tree, "dashboards/quoted.yaml", 'title: Q\nviews: !include_dir_merge_list "views/"\n')
    files, root, config = _load(tree, "dashboards/quoted.yaml")
    config["title"] = "R"
    _plan, changed = _apply(files, root, config)
    assert changed["dashboards/quoted.yaml"] == "title: R\nviews: !include_dir_merge_list views/\n"


SHARED = "dashboards/column.yaml"
SHARED_TREE: dict[str, str] = {
    SHARED: "views:\n  - title: Home\n    cards: !include_dir_merge_list column\n",
    "dashboards/column/10_shared.yaml": "# Shared with another dashboard.\n!include ../weather.yaml\n",
    "dashboards/weather.yaml": "- type: clock\n- type: heading\n  heading: Weather\n",
    "dashboards/column/20_local.yaml": "- type: heading\n  heading: House\n- type: tile\n  entity: lock.front\n",
}


def _shared(config_dir: Path, extra: dict[str, str] | None = None) -> tuple[DashboardFiles, Path, Any]:
    for rel, text in {**SHARED_TREE, **(extra or {})}.items():
        _write(config_dir, rel, text)
    return _load(config_dir, SHARED)


def test_merge_list_file_that_is_one_include_owns_its_items(config_dir: Path) -> None:
    """An edit next to cards that come from a one-line `!include` file must not copy them.

    The editor used to skip such a file as "not a list", give every card to the
    next list file, and so write the included cards a second time.
    """
    files, root, config = _shared(config_dir)
    cards = config["views"][0]["cards"]
    assert [c.get("heading") for c in cards] == [None, "Weather", "House", None]
    cards[3]["entity"] = "lock.back"
    plan, changed = _apply(files, root, config)
    assert plan.blocked == [] and plan.warnings == []
    assert plan.files == ["dashboards/column/20_local.yaml"]
    assert "clock" not in changed["dashboards/column/20_local.yaml"]
    _write_changed(config_dir, changed)
    assert _load(config_dir, SHARED)[2] == config == _core(config_dir, SHARED)


def test_edit_to_an_included_item_lands_in_the_included_file(config_dir: Path) -> None:
    files, root, config = _shared(config_dir)
    config["views"][0]["cards"][1]["heading"] = "Local weather"
    plan, changed = _apply(files, root, config)
    assert plan.files == ["dashboards/weather.yaml"]
    assert changed["dashboards/weather.yaml"].endswith(
        "heading: Local weather\n"
    )
    assert "dashboards/column/10_shared.yaml" not in changed
    _write_changed(config_dir, changed)
    assert _load(config_dir, SHARED)[2] == config == _core(config_dir, SHARED)


def test_removing_a_duplicated_copy_is_written(config_dir: Path) -> None:
    """The state the old bug left behind can now be repaired from the editor."""
    duplicated = SHARED_TREE["dashboards/weather.yaml"] + SHARED_TREE["dashboards/column/20_local.yaml"]
    files, root, config = _shared(config_dir, {"dashboards/column/20_local.yaml": duplicated})
    cards = config["views"][0]["cards"]
    assert len(cards) == 6
    del cards[2:4]
    plan, changed = _apply(files, root, config)
    assert plan.blocked == []
    assert plan.files == ["dashboards/column/20_local.yaml"]
    assert changed["dashboards/column/20_local.yaml"] == SHARED_TREE["dashboards/column/20_local.yaml"]
    _write_changed(config_dir, changed)
    assert _load(config_dir, SHARED)[2] == config == _core(config_dir, SHARED)


def test_two_directory_files_leading_to_one_file_are_refused(config_dir: Path) -> None:
    files, root, config = _shared(config_dir, {"dashboards/column/15_again.yaml": "!include ../weather.yaml\n"})
    config["views"][0]["cards"][-1]["entity"] = "lock.back"
    plan, changed = _apply(files, root, config)
    assert changed == {}
    assert plan.blocked and "both lead to dashboards/weather.yaml" in plan.blocked[0]


def test_directory_file_with_an_unfollowable_list_tag_is_refused(config_dir: Path) -> None:
    files, root, config = _shared(
        config_dir,
        {
            "dashboards/column/10_shared.yaml": "!include_dir_merge_list ../more\n",
            "dashboards/more/a.yaml": "- type: clock\n",
        },
    )
    config["views"][0]["cards"][-1]["entity"] = "lock.back"
    plan, changed = _apply(files, root, config)
    assert changed == {}
    assert plan.blocked and "cannot write back" in plan.blocked[0]


def test_merge_named_file_that_is_one_include_owns_its_keys(config_dir: Path) -> None:
    _write(config_dir, "dashboards/t.yaml", "t: !include_dir_merge_named tpl\n")
    _write(config_dir, "dashboards/tpl/a.yaml", "!include ../shared_tpl.yaml\n")
    _write(config_dir, "dashboards/shared_tpl.yaml", "room:\n  card:\n    type: tile\n")
    files, root, config = _load(config_dir, "dashboards/t.yaml")
    config["t"]["room"]["card"]["type"] = "button"
    plan, changed = _apply(files, root, config)
    assert plan.blocked == [] and plan.files == ["dashboards/shared_tpl.yaml"]
    _write_changed(config_dir, changed)
    assert _load(config_dir, "dashboards/t.yaml")[2] == config == _core(config_dir, "dashboards/t.yaml")
