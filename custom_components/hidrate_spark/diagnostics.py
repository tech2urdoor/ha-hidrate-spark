"""What to attach to a bug report.

Left out: the bottle's address, serial and advertised name, the entry's and device's names, the phone relay's
webhook, the proxy that heard it and the room it was last in. Sips are summarised (counts, the newest one, today's
total), not listed. Anything shaped like an address or a bottle's name is masked inside free text too, such as an
error message that quotes a proxy.
"""
from __future__ import annotations

import time
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.loader import async_get_integration

from . import session
from .const import CONF_WEBHOOK_ID, DOMAIN
from .coordinator import HidrateCoordinator

# Keys whose values never leave, wherever they turn up in the download.
TO_REDACT = {
    CONF_ADDRESS,
    CONF_WEBHOOK_ID,
    "serial",
    "serial_number",
    "name",
    "name_by_user",
    "title",
    "unique_id",
    "identifiers",
    "connections",
    "source",
    "scanner",
    "area",
    "room",
}
# Whole records kept from bottles no one has tried yet, newest first. Enough to redo a decode, not a sip history.
RAW_RECORDS_SHOWN = 10


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _scrub(value: Any, private: set[str]) -> Any:
    """Masks address-shaped strings, bottle names and each private value inside every string."""
    if isinstance(value, str):
        return session.redact_text(value, private)
    if isinstance(value, dict):
        return {key: _scrub(item, private) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(item, private) for item in value]
    return value


def _heard(hass: HomeAssistant, address: str) -> tuple[dict[str, Any], list[str | None]]:
    """How Home Assistant last heard the bottle, and the texts from that which must not appear."""
    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    heard: dict[str, Any] = {"connectable_scanners": bluetooth.async_scanner_count(hass, connectable=True)}
    if info is None:
        return {**heard, "heard": False}, []
    scanner = bluetooth.async_scanner_by_source(hass, info.source)
    # A scanner's name is "<proxy name> (<address>)", and connection errors quote the proxy name.
    proxy = scanner.name.partition(" (")[0] if scanner else None
    return (
        {
            **heard,
            "heard": True,
            "seconds_since_heard": round(time.monotonic() - info.time, 1),
            "rssi": info.rssi,
            "advertised_name": session.mask_name(info.name),
        },
        [info.name, info.source, proxy],
    )


def _proxies(hass: HomeAssistant) -> list[str] | None:
    """Every proxy's address and name. None before Home Assistant 2025.10, which can't list them."""
    if not hasattr(bluetooth, "async_current_scanners"):
        return None
    return [
        text
        for scanner in bluetooth.async_current_scanners(hass)
        for text in (scanner.source, scanner.name, scanner.name.partition(" (")[0])
    ]


def _sips(coordinator: HidrateCoordinator) -> dict[str, Any]:
    log = coordinator.log
    last = log.last
    level = coordinator.water_level()
    return {
        "held": len(log.sips),
        "days_with_totals": len(log.daily),
        "total_today_ml": round(coordinator.total_today()),
        "newest": {"at": _iso(last.at), "ml": round(last.ml, 1), "raw": list(last.raw)} if last else None,
        "level": {"share": round(level[0], 3), "at": _iso(level[1]), "from": level[2]} if level else None,
        "refills_seen": len(log.refills()),
        "raw_records_held": len(log.raw_records),
        "raw_records_newest": [[_iso(at), data] for at, data in reversed(log.raw_records[-RAW_RECORDS_SHOWN:])],
    }


def _bottle(coordinator: HidrateCoordinator) -> dict[str, Any]:
    since_attempt = (
        round(time.monotonic() - coordinator._last_attempt, 1) if coordinator._last_attempt is not None else None
    )
    return {
        "firmware": coordinator.firmware,
        "has_serial": coordinator.serial is not None,
        "battery": coordinator.battery,
        "charge": coordinator.charge,
        "last_charged": _iso(coordinator.last_charged),
        "colour": coordinator.colour,
        "weight": coordinator.weight,
        "weight_at": _iso(coordinator.weight_at),
        "mark_empty": coordinator.mark_empty,
        "mark_full": coordinator.mark_full,
        "last_sync": _iso(coordinator.last_sync),
        "last_error": coordinator.last_error,
        "last_sync_worked": coordinator._succeeded,
        "says_when_empty": coordinator.says_when_empty is not None
        and coordinator.says_when_empty == coordinator.firmware,
        "unsupported_firmware": coordinator._unsupported,
        "seconds_since_last_attempt": since_attempt,
        "sync_due": coordinator._due(),
        "connected_now": coordinator._lock.locked(),
        "unloading": coordinator._closed,
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    coordinator: HidrateCoordinator = entry.runtime_data
    integration = await async_get_integration(hass, DOMAIN)
    heard, heard_texts = _heard(hass, coordinator.address)
    bottle = _bottle(coordinator)
    # An error can quote a proxy that isn't the one hearing the bottle now, and a proxy's name is whatever its
    # owner called it, so no pattern finds it: every proxy Home Assistant knows is hidden.
    proxies = _proxies(hass)
    if proxies is None and bottle["last_error"] is not None:
        bottle["last_error"] = "Left out, because before Home Assistant 2025.10 a proxy's name in it can't be hidden"
    private = session.private_values(
        coordinator.serial, entry.title, *heard_texts, *(proxies or ()), address=coordinator.address
    )
    diag = {
        "integration_version": str(integration.version) if integration.version else None,
        "entry": {
            "title": entry.title,
            "data": dict(entry.data),
            "options": dict(entry.options),
            "phone_relay_address_made": bool(entry.data.get(CONF_WEBHOOK_ID)),
        },
        "bluetooth": heard,
        "bottle": bottle,
        "sips": _sips(coordinator),
    }
    return _scrub(async_redact_data(diag, TO_REDACT), private)


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> dict[str, Any]:
    """The same as the entry's, since each entry is one bottle, plus what the device registry holds for it."""
    diag = await async_get_config_entry_diagnostics(hass, entry)
    coordinator: HidrateCoordinator = entry.runtime_data
    private = session.private_values(
        coordinator.serial, entry.title, device.name, device.name_by_user, address=coordinator.address
    )
    diag["device"] = _scrub(
        async_redact_data(
            {
                "name": device.name,
                "name_by_user": device.name_by_user,
                "manufacturer": device.manufacturer,
                "model": device.model,
                "sw_version": device.sw_version,
                "hw_version": device.hw_version,
                "serial_number": device.serial_number,
                "identifiers": [list(item) for item in device.identifiers],
                "disabled": device.disabled_by is not None,
            },
            TO_REDACT,
        ),
        private,
    )
    return diag
