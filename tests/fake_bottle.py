"""A pretend bottle for tests/test_homeassistant.py. Nothing here touches a radio.

It answers reads from a table and hands over the sips it holds when it's asked, then says there are none left, as
firmware 90.11 was seen to. `silent` is the fault worth testing: it still connects and answers everything else.
"""
from __future__ import annotations

import inspect
import struct
import time

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from custom_components.hidrate_spark import protocol

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "h2o9a8b7c6d"
SERIAL = "FAKESERIAL0042"
PROXY = "example-proxy-seven"
NOTHING_LEFT = bytes(16)


def sip(seconds: int = 60, start: int = 400, stop: int = 300) -> bytes:
    """A quarter of the bottle, unless told otherwise. The first byte counts this record too."""
    return struct.pack("<BxHiHHHH", 1, 1, seconds, 100, 500, start, stop)


def advert() -> BluetoothServiceInfoBleak:
    """How Home Assistant hears it. A bottle pads its name with zeros."""
    name = NAME + "\0" * 4
    adv = AdvertisementData(local_name=name, manufacturer_data={}, service_data={},
                            service_uuids=[protocol.SERVICE], tx_power=None, rssi=-60, platform_data=())
    # The bleak that Home Assistant used until 2025 also wants the signal strength here.
    older = {"rssi": -60} if "rssi" in inspect.signature(BLEDevice).parameters else {}
    return BluetoothServiceInfoBleak(name=name, address=ADDRESS, rssi=-60, manufacturer_data={}, service_data={},
                                     service_uuids=[protocol.SERVICE], source="local",
                                     device=BLEDevice(ADDRESS, name, None, **older), advertisement=adv, connectable=True,
                                     time=time.monotonic(), tx_power=None)


class FakeBottle:
    def __init__(self) -> None:
        self.in_range = True
        self.silent = False
        self.sips: list[bytes] = []
        self.connects = 0
        self.writes: list[tuple[str, bytes]] = []
        self.reads = {
            protocol.FIRMWARE_REVISION: b"90.11\0",
            protocol.SERIAL_NUMBER: SERIAL.encode() + b"\0",
            protocol.BATTERY_LEVEL: bytes((77,)),
            protocol.COMMANDS: bytes.fromhex("80000000"),
        }
        self.services: list = []
        self._notify = None

    async def connect(self) -> FakeBottle:
        if not self.in_range:
            raise BleakError(f"{PROXY}: failed to connect to {ADDRESS}")
        self.connects += 1
        return self

    async def disconnect(self) -> None:
        self._notify = None

    async def clear_cache(self) -> None:
        pass

    async def read_gatt_char(self, uuid: str) -> bytearray:
        if uuid not in self.reads:
            raise BleakError(f"{uuid} can't be read")
        return bytearray(self.reads[uuid])

    async def write_gatt_char(self, uuid: str, data: bytes) -> None:
        self.writes.append((uuid, bytes(data)))
        if uuid != protocol.SIPS or self.silent:
            return
        for packet in (*self.sips, NOTHING_LEFT):
            self._notify(uuid, bytearray(packet))
        self.sips = []

    async def start_notify(self, uuid: str, callback) -> None:
        self._notify = callback

    async def stop_notify(self, uuid: str) -> None:
        self._notify = None
