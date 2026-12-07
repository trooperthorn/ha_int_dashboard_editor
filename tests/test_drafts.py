"""Scratch copies: the default dashboard id, and the repair issue for a draft left open."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.dashboard import LovelaceYAML
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.dashboard_editor.const import DOMAIN


async def _call(client, payload: dict):
    await client.send_json_auto_id(payload)
    return await client.receive_json()


async def _create_draft(client, url_path: str) -> str:
    created = await _call(
        client,
        {
            "type": "lovelace/dashboards/create",
            "url_path": url_path,
            "title": "Draft of Mobile",
            "show_in_sidebar": False,
            "require_admin": True,
        },
    )
    assert created["success"], created
    return created["result"]["id"]


async def test_dashboard_at_lovelace_wins_over_the_default(
    hass: HomeAssistant, hass_ws_client, setup_entry, config_dir: Path
) -> None:
    """The default (None) and a dashboard registered at "lovelace" share the id; core serves the latter.

    Core 2026.12 always makes the default a storage dashboard, so a YAML-mode default is
    put in by hand, last, where it would overwrite the real entry without the rule.
    """
    (config_dir / "ui-lovelace.yaml").write_text("title: Old default\nviews: []\n", encoding="utf-8")
    dashboards = hass.data[LOVELACE_DATA].dashboards
    dashboards.pop(None)
    dashboards[None] = LovelaceYAML(hass, None, None)

    client = await hass_ws_client(hass)
    listing = await _call(client, {"type": "dashboard_editor/list"})
    by_id = {d["id"]: d for d in listing["result"]["dashboards"]}
    assert by_id["lovelace"]["file"] == "dashboards/overview.yaml"
    assert [d["id"] for d in listing["result"]["dashboards"]].count("lovelace") == 1


async def test_open_draft_raises_and_clears_an_issue(hass: HomeAssistant, hass_ws_client, setup_entry) -> None:
    registry = ir.async_get(hass)
    client = await hass_ws_client(hass)
    assert registry.async_get_issue(DOMAIN, "draft_mobile-dashboard") is None

    draft_id = await _create_draft(client, "edit-mobile-dashboard")
    assert (await _call(client, {"type": "dashboard_editor/list"}))["success"]
    issue = registry.async_get_issue(DOMAIN, "draft_mobile-dashboard")
    assert issue is not None
    assert issue.translation_key == "open_draft"
    assert issue.translation_placeholders["scratch_url_path"] == "edit-mobile-dashboard"
    assert issue.translation_placeholders["panel"] == "/dashboard_editor"

    assert (await _call(client, {"type": "lovelace/dashboards/delete", "dashboard_id": draft_id}))["success"]
    assert (await _call(client, {"type": "dashboard_editor/list"}))["success"]
    assert registry.async_get_issue(DOMAIN, "draft_mobile-dashboard") is None


async def test_draft_left_from_before_a_restart_is_reported_at_setup(
    hass: HomeAssistant, hass_ws_client, setup_lovelace, config_entry: MockConfigEntry, monkeypatch
) -> None:
    from custom_components.dashboard_editor import panel

    monkeypatch.setattr(panel, "bundle_token_sync", lambda _path: "0123456789abcdef")
    client = await hass_ws_client(hass)
    await _create_draft(client, "edit-lovelace")
    # A storage dashboard that is not a scratch copy of a YAML dashboard raises nothing.
    await _create_draft(client, "edit-unknown")

    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    registry = ir.async_get(hass)
    ours = sorted(issue_id for domain, issue_id in registry.issues if domain == DOMAIN)
    assert ours == ["draft_lovelace"]
    assert registry.async_get_issue(DOMAIN, "draft_lovelace").translation_placeholders["title"] == "Overview"

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert not [issue_id for domain, issue_id in registry.issues if domain == DOMAIN]
