"""Repair issues for scratch copies left open, so a forgotten draft does not pass for a second dashboard."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .editor import DashboardEditor

ISSUE_PREFIX = "draft_"


@callback
def async_sync_draft_issues(hass: HomeAssistant, editor: DashboardEditor) -> None:
    """Raise one issue per open scratch copy and delete the issues of copies that are gone."""
    drafts = editor.drafts()
    for dashboard_id, item in drafts.items():
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{ISSUE_PREFIX}{dashboard_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="open_draft",
            translation_placeholders={
                "title": str(item["title"]),
                "scratch_url_path": str(item["scratch_url_path"]),
                "panel": f"/{DOMAIN}",
            },
        )
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and issue_id.startswith(ISSUE_PREFIX) and issue_id[len(ISSUE_PREFIX) :] not in drafts:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


@callback
def async_clear_draft_issues(hass: HomeAssistant) -> None:
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and issue_id.startswith(ISSUE_PREFIX):
            ir.async_delete_issue(hass, DOMAIN, issue_id)
