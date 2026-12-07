"""Dashboard Editor: Home Assistant's own editor for YAML-mode dashboards, written back to their files."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .drafts import async_clear_draft_issues, async_sync_draft_issues
from .editor import DashboardEditor
from .panel import async_register_panel, async_unregister_panel
from .websocket_api import async_register

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hass.data[DOMAIN] = DashboardEditor(hass)
    async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await async_register_panel(hass)
    async_sync_draft_issues(hass, hass.data[DOMAIN])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await async_unregister_panel(hass)
    async_clear_draft_issues(hass)
    return True
