"""The diagnostics download: enough for a bug report, and nothing that identifies the bottle, its owner or the home.

Needs a real Home Assistant installed, as tests/check_imports.py does.

    python tests/test_diagnostics.py
"""

import asyncio
import json
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.hidrate_spark import coordinator as coordinator_module  # noqa: E402
from custom_components.hidrate_spark import diagnostics  # noqa: E402

# Every one of these is made up, and each must be missing from the download in every spelling.
ADDRESS = "12:34:56:78:9A:BC"
SERIAL = "FAKESERIAL0042"
TITLE = "Pat Example's water bottle"
WEBHOOK_ID = "fake0webhook0secret0id"
ADVERT_NAME = "h2o9a8b7c6d"
PROXY_ADDRESS = "AA:BB:CC:DD:EE:FF"
PROXY_NAME = "example-proxy-seven"
DEVICE_NAME = "HidrateSpark Pat"
DEVICE_NAME_BY_USER = "Grandma Example's water"
ERROR = f"Couldn't connect to {ADDRESS} through {PROXY_NAME}: le-connection-abort ({PROXY_ADDRESS.lower()})"


def spellings(address):
    octets = address.split(":")
    joined = "".join(octets)
    return {address, address.lower(), address.replace(":", "-"), joined, joined.lower(),
            "".join(reversed(octets)), "".join(reversed(octets)).lower()}


SECRETS = (
    spellings(ADDRESS) | spellings(PROXY_ADDRESS)
    | {SERIAL, SERIAL.lower(), SERIAL.encode().hex(), TITLE, WEBHOOK_ID, ADVERT_NAME, ADVERT_NAME[3:],
       PROXY_NAME, DEVICE_NAME, DEVICE_NAME_BY_USER}
)


class DiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.entry = SimpleNamespace(
            entry_id="entry-id",
            title=TITLE,
            data={"address": ADDRESS, "webhook_id": WEBHOOK_ID},
            options={"size_ml": 621, "phone_relay": True, "goal_ml": 2500},
        )
        with mock.patch.object(coordinator_module, "Store"):
            self.coordinator = coordinator_module.HidrateCoordinator(mock.Mock(), self.entry)
        self.entry.runtime_data = self.coordinator
        now = datetime.now(timezone.utc)
        c = self.coordinator
        c.firmware, c.serial, c.battery, c.charge = "90.11", SERIAL, 77, "charging"
        c.last_sync = c.last_charged = now - timedelta(minutes=5)
        c.weight, c.weight_at, c.mark_empty, c.mark_full = 812, now, 400, 900
        c.last_error = ERROR
        c._last_attempt = time.monotonic() - 60
        c.log.load({
            "sips": [[(now - timedelta(hours=1)).isoformat(), 42.5, 10, 20, 30, 40]],
            "daily": {now.date().isoformat(): 42.5},
            "raw_records": [[now.isoformat(), "0102030405"]],
        })
        info = SimpleNamespace(name=ADVERT_NAME, source=PROXY_ADDRESS, rssi=-71, time=time.monotonic() - 3)
        scanner = SimpleNamespace(name=f"{PROXY_NAME} ({PROXY_ADDRESS})")
        for name, value in (
            ("async_last_service_info", info),
            ("async_scanner_by_source", scanner),
            ("async_scanner_count", 2),
            ("async_current_scanners", []),
        ):
            # Created where it's missing: Home Assistant can only list its scanners from 2025.10.
            patcher = mock.patch.object(diagnostics.bluetooth, name, return_value=value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            diagnostics, "async_get_integration", mock.AsyncMock(return_value=SimpleNamespace(version="9.9.9"))
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def entry_diagnostics(self):
        return asyncio.run(diagnostics.async_get_config_entry_diagnostics(mock.Mock(), self.entry))

    def device_diagnostics(self):
        device = SimpleNamespace(
            name=DEVICE_NAME, name_by_user=DEVICE_NAME_BY_USER, manufacturer="HidrateSpark", model="Pro",
            sw_version="90.11", hw_version=None, serial_number=SERIAL,
            identifiers={("hidrate_spark", ADDRESS)}, disabled_by=None,
        )
        return asyncio.run(diagnostics.async_get_device_diagnostics(mock.Mock(), self.entry, device))

    def assert_nothing_private(self, diag):
        text = json.dumps(diag)
        found = [secret for secret in SECRETS if secret.lower() in text.lower()]
        self.assertEqual(found, [], text)

    def test_the_entry_download_holds_nothing_private(self):
        self.assert_nothing_private(self.entry_diagnostics())

    def test_the_device_download_holds_nothing_private(self):
        self.assert_nothing_private(self.device_diagnostics())

    def test_an_error_keeps_its_meaning_without_the_addresses_or_proxy(self):
        error = self.entry_diagnostics()["bottle"]["last_error"]
        self.assertIn("le-connection-abort", error)
        self.assertIn("<redacted>", error)

    def test_what_a_bug_report_needs(self):
        diag = self.entry_diagnostics()
        json.dumps(diag)  # it has to be written out as JSON
        self.assertEqual(diag["integration_version"], "9.9.9")
        self.assertEqual(diag["entry"]["title"], "**REDACTED**")
        self.assertEqual(diag["entry"]["data"], {"address": "**REDACTED**", "webhook_id": "**REDACTED**"})
        self.assertEqual(diag["entry"]["options"]["goal_ml"], 2500)
        self.assertTrue(diag["entry"]["phone_relay_address_made"])
        self.assertEqual(
            diag["bluetooth"],
            {"connectable_scanners": 2, "heard": True, "seconds_since_heard": diag["bluetooth"]["seconds_since_heard"],
             "rssi": -71, "advertised_name": "h2o****"},
        )
        bottle = diag["bottle"]
        self.assertEqual((bottle["firmware"], bottle["battery"], bottle["charge"]), ("90.11", 77, "charging"))
        self.assertTrue(bottle["has_serial"])
        self.assertEqual((bottle["weight"], bottle["mark_empty"], bottle["mark_full"]), (812, 400, 900))
        self.assertIsNotNone(bottle["last_sync"])
        self.assertFalse(bottle["connected_now"])
        sips = diag["sips"]
        self.assertEqual((sips["held"], sips["raw_records_held"]), (1, 1))
        self.assertEqual(sips["newest"]["ml"], 42.5)
        self.assertEqual(sips["newest"]["raw"], [10, 20, 30, 40])
        self.assertEqual(sips["raw_records_newest"][0][1], "0102030405")
        self.assertEqual(set(diag), {"integration_version", "entry", "bluetooth", "bottle", "sips"})

    def test_the_device_part(self):
        device = self.device_diagnostics()["device"]
        self.assertEqual((device["model"], device["sw_version"]), ("Pro", "90.11"))
        for key in ("name", "name_by_user", "serial_number", "identifiers"):
            self.assertEqual(device[key], "**REDACTED**", key)

    def test_a_proxy_named_in_an_error_is_hidden_when_it_no_longer_hears_the_bottle(self):
        known = [SimpleNamespace(name=f"{PROXY_NAME} ({PROXY_ADDRESS})", source=PROXY_ADDRESS)]
        with (
            mock.patch.object(diagnostics.bluetooth, "async_last_service_info", return_value=None),
            mock.patch.object(diagnostics.bluetooth, "async_current_scanners", return_value=known),
        ):
            diag = self.entry_diagnostics()
        self.assert_nothing_private(diag)
        self.assertIn("le-connection-abort", diag["bottle"]["last_error"])

    def test_a_bottle_never_heard_or_synced(self):
        c = self.coordinator
        c.firmware = c.serial = c.battery = c.last_sync = c.last_error = c._last_attempt = None
        c.log.load({})
        with mock.patch.object(diagnostics.bluetooth, "async_last_service_info", return_value=None):
            diag = self.entry_diagnostics()
        self.assertFalse(diag["bluetooth"]["heard"])
        self.assertIsNone(diag["sips"]["newest"])
        self.assertFalse(diag["bottle"]["has_serial"])
        self.assertTrue(diag["bottle"]["sync_due"])
        self.assertIsNone(diag["bottle"]["last_sync_worked"])  # none has been tried, which isn't one that failed
        json.dumps(diag)

    def test_an_error_is_held_back_where_the_proxies_cant_be_listed(self):
        """Home Assistant before 2025.10 has no async_current_scanners, so a proxy's name couldn't be hidden."""
        fakes = {
            name: getattr(diagnostics.bluetooth, name)
            for name in ("async_last_service_info", "async_scanner_by_source", "async_scanner_count")
        }
        with (
            mock.patch.object(diagnostics, "bluetooth", SimpleNamespace(**fakes)),
            mock.patch.object(diagnostics.bluetooth, "async_last_service_info", return_value=None),
        ):
            diag = self.entry_diagnostics()
        self.assert_nothing_private(diag)
        self.assertNotIn("le-connection-abort", json.dumps(diag))
        self.assertIn("2025.10", diag["bottle"]["last_error"])

    def test_no_error_is_still_no_error_there(self):
        self.coordinator.last_error = None
        fakes = {
            name: getattr(diagnostics.bluetooth, name)
            for name in ("async_last_service_info", "async_scanner_by_source", "async_scanner_count")
        }
        with mock.patch.object(diagnostics, "bluetooth", SimpleNamespace(**fakes)):
            self.assertIsNone(self.entry_diagnostics()["bottle"]["last_error"])


if __name__ == "__main__":
    unittest.main()
