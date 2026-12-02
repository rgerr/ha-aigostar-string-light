"""Fixtures: a fake string light behind a fake BLE connection."""

from __future__ import annotations

from collections.abc import Generator
import sys
import types
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

if sys.platform == "win32":
    # The USB component (imported by bluetooth) needs Linux-only packages.
    # It is not used in these tests, so a stand-in is enough on Windows.
    _usb = types.ModuleType("homeassistant.components.usb")
    _usb.__getattr__ = lambda name: MagicMock(name=f"usb.{name}")  # type: ignore[attr-defined]
    sys.modules.setdefault("homeassistant.components.usb", _usb)

    # The Windows event loop needs a local TCP socket pair, which the socket
    # guard of the HA test plugin blocks. These tests use no network.
    import pytest_socket

    pytest_socket.disable_socket = lambda *_a, **_k: None
    pytest_socket.socket_allow_hosts = lambda *_a, **_k: None

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.core import HomeAssistant
import pytest

from custom_components.aigostar_string_light import protocol
from custom_components.aigostar_string_light.const import (
    MANUFACTURER_ID,
    NOTIFY_CHAR_UUID,
    SERVICE_DATA_UUID,
    WRITE_CHAR_UUID,
)

ADDRESS = "AA:BB:CC:DD:EE:FF"
MANUFACTURER_DATA = bytes.fromhex("415337303430303930aabbccddeeff00")


def make_service_info(
    *,
    address: str = ADDRESS,
    manufacturer_data: bytes | None = MANUFACTURER_DATA,
    service_data: bool = True,
) -> BluetoothServiceInfoBleak:
    """Advertisement as Home Assistant would see it."""
    mfr = {MANUFACTURER_ID: manufacturer_data} if manufacturer_data is not None else {}
    svc = {SERVICE_DATA_UUID: b"\x01\x01\x01"} if service_data else {}
    adv = AdvertisementData(
        local_name=None,
        manufacturer_data=mfr,
        service_data=svc,
        service_uuids=[],
        tx_power=None,
        rssi=-70,
        platform_data=(),
    )
    return BluetoothServiceInfoBleak(
        name=address,
        address=address,
        rssi=-70,
        manufacturer_data=mfr,
        service_data=svc,
        service_uuids=[],
        source="proxy",
        device=BLEDevice(address, None, {}),
        advertisement=adv,
        connectable=True,
        time=0,
        tx_power=None,
    )


class FakeChar:
    """GATT characteristic stand-in."""

    def __init__(self, uuid: str, properties: list[str]) -> None:
        self.uuid = uuid
        self.properties = properties


class FakeString:
    """The device side: records writes and answers status requests."""

    def __init__(self) -> None:
        self.is_on = False
        self.writes: list[bytes] = []
        self.connects = 0
        self.disconnects = 0
        self.fail_next_writes = 0
        self.answer_little_endian = True  # as the real string does

    def plain_writes(self) -> list[tuple[int, bytes]]:
        out = []
        for raw in self.writes:
            frame = protocol.decode_frame(raw)
            assert frame is not None and not frame.little_endian
            out.append((frame.opcode, frame.payload))
        return out

    def commands(self) -> list[tuple[int, bytes]]:
        """Everything that was sent except status requests."""
        return [w for w in self.plain_writes() if w[0] != protocol.OP_GET_INFO]

    def opcodes(self) -> list[int]:
        return [op for op, _ in self.plain_writes()]


class FakeClient:
    """Minimal BleakClientWithServiceCache stand-in."""

    def __init__(self, string: FakeString, mtu: int = 23) -> None:
        self.string = string
        self.is_connected = True
        self.mtu_size = mtu
        self._notify = None
        write = FakeChar(WRITE_CHAR_UUID, ["write"])
        notify = FakeChar(NOTIFY_CHAR_UUID, ["notify"])
        service = MagicMock()
        service.get_characteristic = {
            WRITE_CHAR_UUID: write,
            NOTIFY_CHAR_UUID: notify,
        }.get
        self.services = MagicMock()
        self.services.get_service = lambda _uuid: service
        self.clear_cache = AsyncMock(return_value=True)

    async def start_notify(self, _char: Any, callback: Any) -> None:
        self._notify = callback

    async def disconnect(self) -> bool:
        self.is_connected = False
        self.string.disconnects += 1
        return True

    async def write_gatt_char(self, _char: Any, data: bytes, response: bool) -> None:
        from bleak.exc import BleakError  # noqa: PLC0415

        assert response is True  # the real string only has "write"
        if self.string.fail_next_writes:
            self.string.fail_next_writes -= 1
            self.is_connected = False
            raise BleakError("simulated drop")
        self.string.writes.append(bytes(data))
        frame = protocol.decode_frame(bytes(data))
        assert frame is not None
        if frame.opcode == protocol.OP_POWER:
            self.string.is_on = frame.payload == b"\x01"
        elif frame.opcode == protocol.OP_GET_INFO and self._notify:
            payload = (
                bytes((int(self.string.is_on), 90, 1))
                + bytes.fromhex("AABBCCDDEEFF")
                + bytes((0, 1, 2, 3))
            )
            key = 9
            if self.string.answer_little_endian:
                plain = bytearray((0x12, 0x00, key, len(payload), 0)) + payload
            else:
                plain = bytearray((0x00, 0x12, key, 0, len(payload))) + payload
            for i in range(len(plain)):
                plain[i] ^= protocol.XOR_TABLE[(key + i) % 32]
            plain[2] = key
            if self.string.answer_little_endian:
                plain += bytes(38)  # the real string pads with zeros
            self._notify(_char, bytearray(plain))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading custom integrations."""


@pytest.fixture
def string() -> FakeString:
    """The simulated string light."""
    return FakeString()


@pytest.fixture
def mock_ble(hass: HomeAssistant, string: FakeString) -> Generator[MagicMock]:
    """Replace Home Assistant's Bluetooth stack and the BLE connection."""
    hass.config.components.add("bluetooth_adapters")
    info = make_service_info()

    async def _connect(*_args: Any, **_kwargs: Any) -> FakeClient:
        string.connects += 1
        return FakeClient(string)

    base = "custom_components.aigostar_string_light"
    with (
        patch(f"{base}.bluetooth.async_ble_device_from_address", return_value=info.device),
        patch(f"{base}.bluetooth.async_last_service_info", return_value=info),
        patch(f"{base}.bluetooth.async_register_callback", return_value=lambda: None),
        patch(f"{base}.device.establish_connection", side_effect=_connect) as connect,
        patch(f"{base}.device.INTER_FRAME_DELAY", 0),
    ):
        yield connect
