"""Loading, resolving, and the refusal list."""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.dashboard_editor.reconcile import Reconciler
from custom_components.dashboard_editor.yaml_files import DashboardFileError, DashboardFiles


def test_resolve_expands_nested_includes(config_dir: Path) -> None:
    files = DashboardFiles(config_dir)
    root = files.path_for("dashboards/mobile.yaml")
    config = files.resolve(files.load(root), root)
    assert config["decluttering_templates"]["room_card"]["card"]["type"] == "custom:bubble-card"
    assert config["views"][0]["header"]["card"]["type"] == "weather-forecast"
    assert config["views"][0]["cards"][0]["type"] == "custom:mushroom-chips-card"
    assert config["views"][0]["cards"][2]["content"] == "Two\nlines\n"
    assert config["views"][1]["cards"][0] == {"type": "entity", "entity": "binary_sensor.garage"}
    assert config["views"][0]["layout"] is None
    assert set(files.loaded_files()) == {
        "dashboards/mobile.yaml",
        "dashboards/shared/templates.yaml",
        "dashboards/shared/weather_summary.yaml",
        "dashboards/shared/security_chips.yaml",
        "dashboards/shared/rooms/garage.yaml",
        "dashboards/shared/garage_status.yaml",
    }


def test_aliases_resolve_to_copies(config_dir: Path) -> None:
    files = DashboardFiles(config_dir)
    root = files.path_for("dashboards/tablet.yaml")
    config = files.resolve(files.load(root), root)
    assert config["views"][0]["visible"] == config["views"][1]["visible"]


def test_secret_tag_is_refused(config_dir: Path) -> None:
    files = DashboardFiles(config_dir)
    root = files.path_for("dashboards/secret.yaml")
    with pytest.raises(DashboardFileError, match="!secret"):
        files.resolve(files.load(root), root)


def test_include_outside_config_dir_is_refused(config_dir: Path) -> None:
    (config_dir / "dashboards" / "escape.yaml").write_text(
        "title: x\nviews: !include ../../outside.yaml\n", encoding="utf-8"
    )
    files = DashboardFiles(config_dir)
    root = files.path_for("dashboards/escape.yaml")
    with pytest.raises(DashboardFileError, match="outside the configuration directory"):
        files.resolve(files.load(root), root)
    with pytest.raises(DashboardFileError):
        files.path_for("/etc/passwd")


@pytest.fixture
def private_files(config_dir: Path) -> Path:
    """Files inside the configuration directory that no dashboard may pull in.

    Home Assistant's loader would follow an include of any of them, but the editor
    copies what it resolves into a storage dashboard any administrator's browser
    can download, and writes changes back as YAML.
    """
    (config_dir / "secrets.yaml").write_text("dash_title: not for the browser\n", encoding="utf-8")
    (config_dir / ".storage").mkdir(exist_ok=True)
    (config_dir / ".storage" / "auth").write_text('{"version": 1, "data": {}}\n', encoding="utf-8")
    (config_dir / ".storage" / "cards.yaml").write_text("- type: tile\n", encoding="utf-8")
    (config_dir / "dashboards" / "cards.json").write_text('[{"type": "tile"}]\n', encoding="utf-8")
    return config_dir


@pytest.mark.parametrize(
    ("dashboard", "include", "reason"),
    [
        ("leak.yaml", "secrets.yaml", r"^secrets\.yaml is the secrets file"),
        ("dashboards/leak.yaml", "../secrets.yaml", r"^secrets\.yaml is the secrets file"),
        # On a case-insensitive file system this spelling opens secrets.yaml.
        ("leak.yaml", "Secrets.YAML", r"^Secrets\.YAML is the secrets file"),
        ("leak.yaml", ".storage/auth", r"\.storage/auth is hidden or inside a hidden folder"),
        ("dashboards/leak.yaml", "../.storage/cards.yaml", "is hidden or inside a hidden folder"),
        ("dashboards/leak.yaml", "cards.json", r"dashboards/cards\.json is not a \.yaml or \.yml file"),
    ],
)
def test_include_of_a_private_or_non_yaml_file_is_refused(
    private_files: Path, dashboard: str, include: str, reason: str
) -> None:
    (private_files / dashboard).write_text(f"title: x\nviews: !include {include}\n", encoding="utf-8")
    files = DashboardFiles(private_files)
    root = files.path_for(dashboard)
    with pytest.raises(DashboardFileError, match=reason):
        files.resolve(files.load(root), root)
    assert files.loaded_files() == [dashboard]


def test_write_back_through_a_refused_include_is_refused(private_files: Path) -> None:
    """A plan or commit sent straight from the panel never opens the hidden JSON file.

    Without the rule the reconciler loads .storage/auth as YAML, applies the edit,
    and the commit rewrites that JSON file in YAML syntax.
    """
    (private_files / "leak.yaml").write_text("title: x\nviews: !include .storage/auth\n", encoding="utf-8")
    files = DashboardFiles(private_files)
    root = files.path_for("leak.yaml")
    with pytest.raises(DashboardFileError, match="hidden"):
        Reconciler(files).apply(root, {"title": "x", "views": {"version": 2, "data": {}}})
    assert files.loaded_files() == ["leak.yaml"]
    assert files.changed_files() == {}


def test_private_and_hidden_files_are_never_loaded(private_files: Path) -> None:
    files = DashboardFiles(private_files)
    for rel, reason in (
        ("secrets.yaml", "secrets file"),
        (".storage/cards.yaml", "hidden"),
        ("dashboards/cards.json", r"not a \.yaml or \.yml file"),
    ):
        with pytest.raises(DashboardFileError, match=reason):
            files.load(files.path_for(rel))
    assert files.loaded_files() == []


def test_symlinks_cannot_disguise_a_refused_file(private_files: Path) -> None:
    """Both the name as written and the file the link leads to must pass the rule.

    A secrets.yaml that links to an ordinary-looking file is still the file Home
    Assistant reads secrets from, and an ordinary name that links into .storage
    still reaches a hidden file.
    """
    (private_files / "private").mkdir()
    (private_files / "private" / "values.yaml").write_text("dash_title: real\n", encoding="utf-8")
    (private_files / "secrets.yaml").unlink()
    try:
        (private_files / "secrets.yaml").symlink_to(private_files / "private" / "values.yaml")
        (private_files / "dashboards" / "alias.yaml").symlink_to(private_files / ".storage" / "cards.yaml")
    except OSError:
        pytest.skip("this file system does not allow symlinks")
    for name, include, reason in (
        ("linked_secrets.yaml", "../secrets.yaml", "secrets file"),
        ("linked_hidden.yaml", "alias.yaml", "hidden"),
    ):
        (private_files / "dashboards" / name).write_text(
            f"title: x\nviews: !include {include}\n", encoding="utf-8"
        )
        files = DashboardFiles(private_files)
        root = files.path_for(f"dashboards/{name}")
        with pytest.raises(DashboardFileError, match=reason):
            files.resolve(files.load(root), root)
        assert files.loaded_files() == [f"dashboards/{name}"]


def test_ordinary_include_spellings_still_resolve(config_dir: Path) -> None:
    """The rule looks at the file reached, so `./`, `..` and `.yml` keep working."""
    (config_dir / "dashboards" / "shared" / "extra.yml").write_text("type: tile\n", encoding="utf-8")
    (config_dir / "dashboards" / "spellings.yaml").write_text(
        "title: x\n"
        "views:\n"
        "  - cards:\n"
        "      - !include ./shared/weather_summary.yaml\n"
        "      - !include shared/../shared/extra.yml\n"
        "      - !include ../dashboards/shared/garage_status.yaml\n",
        encoding="utf-8",
    )
    files = DashboardFiles(config_dir)
    root = files.path_for("dashboards/spellings.yaml")
    config = files.resolve(files.load(root), root)
    assert [card["type"] for card in config["views"][0]["cards"]] == ["weather-forecast", "tile", "entity"]


def test_self_include_is_refused(config_dir: Path) -> None:
    (config_dir / "dashboards" / "loop.yaml").write_text(
        "title: x\nviews: !include loop.yaml\n", encoding="utf-8"
    )
    files = DashboardFiles(config_dir)
    root = files.path_for("dashboards/loop.yaml")
    with pytest.raises(DashboardFileError, match="includes itself"):
        files.resolve(files.load(root), root)


def test_missing_and_invalid_files(config_dir: Path) -> None:
    files = DashboardFiles(config_dir)
    with pytest.raises(DashboardFileError, match="does not exist"):
        files.load(files.path_for("dashboards/nope.yaml"))
    (config_dir / "dashboards" / "bad.yaml").write_text("views: [\n", encoding="utf-8")
    with pytest.raises(DashboardFileError, match="not valid YAML"):
        files.load(files.path_for("dashboards/bad.yaml"))


def test_dump_round_trips_untouched_files(config_dir: Path) -> None:
    files = DashboardFiles(config_dir)
    for rel in ("dashboards/mobile.yaml", "dashboards/shared/rooms/garage.yaml", "dashboards/tablet.yaml"):
        files.load(files.path_for(rel))
    assert files.changed_files() == {}
    assert files.changed_files({"dashboards/mobile.yaml"}) == {}
