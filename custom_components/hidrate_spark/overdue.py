"""The card under Settings > System > Repairs for a bottle that has stopped syncing.

Its sensors keep their last readings while it's out of reach, so a bottle with a flat battery looks like one that's fine.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN, OVERDUE_AFTER_DAYS, OVERDUE_CHECK_SECONDS


def _issue_id(entry: ConfigEntry) -> str:
    """Never the bottle's address: Home Assistant copies this into a diagnostics download as it is."""
    return f"not_synced_{entry.entry_id}"


def _since(entry: ConfigEntry) -> datetime:
    """The last sync, or when the bottle was added if there hasn't been one."""
    return entry.runtime_data.last_sync or entry.created_at


def _overdue(entry: ConfigEntry) -> bool:
    return dt_util.utcnow() - _since(entry) >= timedelta(days=OVERDUE_AFTER_DAYS)


@callback
def _show(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Safe to repeat: a card that's already there keeps whether it was ignored."""
    device = next(iter(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)), None)
    since = dt_util.as_local(_since(entry))
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry),
        is_fixable=False,
        # A persistent card would put the bottle's name in a diagnostics download, and a restart makes this one again.
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="not_synced",
        translation_placeholders={
            # Someone with two bottles needs the name they gave this one.
            "name": (device.name_by_user if device else None) or entry.title,
            "since": f"{since.day} {since:%B %Y}",
        },
    )


@callback
def async_clear(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Also forgets that the card was ignored, so only for a bottle that has synced or been given up on."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))


@callback
def async_start(hass: HomeAssistant, entry: ConfigEntry) -> CALLBACK_TYPE:
    """Shows the card once it's due and clears it after a sync. Returns what stops that."""

    @callback
    def _on_check(_now: datetime) -> None:
        if _overdue(entry):
            _show(hass, entry)

    @callback
    def _on_update() -> None:
        if not _overdue(entry):
            async_clear(hass, entry)

    # The first check is one interval in, not now: Home Assistant may have been off for weeks beside a bottle that's
    # fine, and by then that one has synced.
    cancel_check = async_track_time_interval(hass, _on_check, timedelta(seconds=OVERDUE_CHECK_SECONDS))
    cancel_updates = entry.runtime_data.async_add_listener(_on_update)

    @callback
    def _stop() -> None:
        cancel_check()
        cancel_updates()
        # A reload keeps the card, ignored or not. Nothing syncs a disabled bottle, so its card would never go.
        if entry.disabled_by:
            async_clear(hass, entry)

    return _stop
