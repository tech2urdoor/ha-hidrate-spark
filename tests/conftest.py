"""Fixtures for tests/test_homeassistant.py, which runs inside a real Home Assistant with the pretend bottle.

They need `pytest-homeassistant-custom-component`, which brings Home Assistant with it. The integration's connect is
pointed at tests/fake_bottle.py, and Home Assistant's Bluetooth runs with no adapter.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import homeassistant  # noqa: F401 - first, because from 2026.12 it puts its own voluptuous in place
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

DOMAIN = "hidrate_spark"
ISSUES = json.loads((HERE.parent / "custom_components" / DOMAIN / "manifest.json").read_text())["issue_tracker"]


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations, enable_bluetooth, hass_storage) -> None:
    """Lets Home Assistant load this integration and its Bluetooth stack, and keeps what's saved in memory."""


@pytest.fixture(autouse=True)
def _home_assistant_has_no_complaints(caplog: pytest.LogCaptureFixture):
    """Home Assistant logs what an integration does wrong, and the release it stops working in, and passes anyway.

    Each complaint ends with where to report it, which is this integration's issue tracker.
    """
    yield
    said = [record.getMessage() for when in ("setup", "call") for record in caplog.get_records(when)]
    assert [text for text in said if ISSUES in text or (DOMAIN in text and "deprecat" in text.lower())] == []


@pytest.fixture
def bottle():
    """The pretend bottle, in range, with the integration's Bluetooth calls pointed at it."""
    from custom_components.hidrate_spark import coordinator, session
    from fake_bottle import ADDRESS, FakeBottle, advert

    fake = FakeBottle()

    async def establish_connection(_client_class, device, _name, **_kwargs):
        assert device.address == ADDRESS
        return await fake.connect()

    def device_from_address(_hass, address, connectable=True):
        return advert().device if address == ADDRESS else None

    def last_service_info(_hass, address, connectable=True):
        return advert() if address == ADDRESS and fake.in_range else None

    with (
        patch.object(coordinator, "establish_connection", establish_connection),
        patch.object(coordinator.bluetooth, "async_ble_device_from_address", device_from_address),
        patch.object(coordinator.bluetooth, "async_last_service_info", last_service_info),
        # A bottle that goes quiet is given up on in 50 ms rather than ten seconds.
        patch.dict(session.sync.__kwdefaults__, idle_seconds=0.05),
    ):
        yield fake
