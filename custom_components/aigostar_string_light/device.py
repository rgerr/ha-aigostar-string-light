"""BLE connection handling for one Aigostar string light."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
import logging

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    establish_connection,
)

from . import protocol
from .const import (
    GATT_SERVICE_UUID,
    IDLE_DISCONNECT_SECONDS,
    INFO_TIMEOUT_SECONDS,
    INTER_FRAME_DELAY,
    MANUFACTURER_ID,
    NOTIFY_CHAR_UUID,
    STATUS_WAIT_SECONDS,
    WRITE_CHAR_UUID,
)

_LOGGER = logging.getLogger(__name__)

# Gets the MTU and whether the string is on; returns the frames to write.
FrameBuilder = Callable[[int, bool], Sequence[bytes]]


class CharacteristicMissingError(Exception):
    """The device does not expose the expected GATT characteristics."""


class AigostarStringLight:
    """Talks to one string light; connects on demand and lets go when idle."""

    def __init__(
        self, ble_device: BLEDevice, advertisement_data: AdvertisementData | None = None
    ) -> None:
        """Initialise with the BLE device found by Home Assistant."""
        self._ble_device = ble_device
        self._client: BleakClientWithServiceCache | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._write_response = False
        self._mtu = 23
        self._connect_lock = asyncio.Lock()
        self._op_lock = asyncio.Lock()
        self._idle_handle: asyncio.TimerHandle | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._expected_disconnect = False
        self._callbacks: list[Callable[[], None]] = []
        self._info_event = asyncio.Event()
        self.info: protocol.LightInfo | None = None
        self.advertisement: protocol.Advertisement | None = None
        if advertisement_data is not None:
            self._parse_advertisement(advertisement_data)

    @property
    def address(self) -> str:
        """Bluetooth address."""
        return self._ble_device.address

    @property
    def name(self) -> str:
        """Name for logging."""
        return self._ble_device.name or self._ble_device.address

    @property
    def is_connected(self) -> bool:
        """Whether a connection is open right now."""
        return self._client is not None and self._client.is_connected

    def set_ble_device_and_advertisement_data(
        self, ble_device: BLEDevice, advertisement_data: AdvertisementData
    ) -> None:
        """Take the latest BLE device (it may now be behind another proxy)."""
        self._ble_device = ble_device
        self._parse_advertisement(advertisement_data)

    def _parse_advertisement(self, advertisement_data: AdvertisementData) -> None:
        data = advertisement_data.manufacturer_data.get(MANUFACTURER_ID)
        if data is None:
            return
        adv = protocol.parse_advertisement(bytes(data))
        if adv is None:
            return
        if self.advertisement is None or adv.status != self.advertisement.status:
            # Not known yet what this byte means; logged to find out in testing.
            _LOGGER.debug("%s: advertisement status byte now 0x%02X", self.name, adv.status)
        self.advertisement = adv

    def register_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Register a callback for new status information."""
        self._callbacks.append(callback)

        def _unregister() -> None:
            self._callbacks.remove(callback)

        return _unregister

    def _fire_callbacks(self) -> None:
        for callback in list(self._callbacks):
            callback()

    # ----------------------------------------------------------------- commands

    async def turn_on(self) -> None:
        """Switch on with whatever the string showed last."""
        await self._send(lambda _mtu, _on: [protocol.power(True)])

    async def turn_off(self) -> None:
        """Switch off."""
        await self._send(lambda _mtu, _on: [protocol.power(False)])

    async def set_static_color(self, rgb: tuple[int, int, int], brightness_pct: int) -> None:
        """Show one colour on the whole string and make sure it is on."""

        def _build(_mtu: int, is_on: bool) -> list[bytes]:
            frames = [
                protocol.static_colors([rgb]),
                protocol.brightness(brightness_pct),
            ]
            return frames if is_on else [*frames, protocol.power(True)]

        await self._send(_build, ask_status=True)

    async def set_effect(
        self,
        number: int,
        colors: Sequence[tuple[int, int, int]],
        brightness_pct: int,
        speed: int = protocol.DEFAULT_EFFECT_SPEED,
    ) -> None:
        """Start a built-in effect and make sure the string is on."""

        def _build(mtu: int, is_on: bool) -> list[bytes]:
            fitting = list(colors)[: protocol.max_effect_colors(mtu)]
            frames = [
                protocol.effect(number, fitting, speed=speed, brightness_pct=brightness_pct),
                protocol.brightness(brightness_pct),
            ]
            return frames if is_on else [*frames, protocol.power(True)]

        await self._send(_build, ask_status=True)

    async def update_info(self) -> protocol.LightInfo | None:
        """Ask for the status and wait shortly for the answer."""
        self._info_event.clear()
        await self._send(lambda _mtu, _on: [protocol.get_info()])
        try:
            async with asyncio.timeout(INFO_TIMEOUT_SECONDS):
                await self._info_event.wait()
        except TimeoutError:
            _LOGGER.debug("%s: no status answer within %ss", self.name, INFO_TIMEOUT_SECONDS)
            return None
        return self.info

    async def stop(self) -> None:
        """Close the connection (unload or shutdown)."""
        self._cancel_idle_timer()
        async with self._connect_lock:
            await self._disconnect()

    # --------------------------------------------------------------- internals

    async def _async_is_on(self, client: BleakClientWithServiceCache, fresh: bool) -> bool:
        """Read the on/off state; a new connection has already asked for it.

        The app only sends "on" when the string is off, so this does the same.
        """
        if not fresh:
            self._info_event.clear()
            await client.write_gatt_char(
                self._write_char, protocol.get_info(), response=self._write_response
            )
        try:
            async with asyncio.timeout(STATUS_WAIT_SECONDS):
                await self._info_event.wait()
        except TimeoutError:
            _LOGGER.debug("%s: no status answer, sending power on as well", self.name)
            return False
        return self.info is not None and self.info.is_on

    async def _send(self, build: FrameBuilder, ask_status: bool = False) -> None:
        async with self._op_lock:
            for attempt in (1, 2):
                try:
                    fresh = not self.is_connected
                    client = await self._ensure_connected()
                    write_char = self._write_char
                    if write_char is None:
                        raise CharacteristicMissingError("not connected")
                    is_on = ask_status and await self._async_is_on(client, fresh)
                    frames = build(self._mtu, is_on)
                    for index, frame in enumerate(frames):
                        if index:
                            await asyncio.sleep(INTER_FRAME_DELAY)
                        _LOGGER.debug(
                            "%s: tx %s (plain %s)",
                            self.name,
                            frame.hex(" "),
                            protocol.deobfuscate(frame).hex(" "),
                        )
                        await client.write_gatt_char(
                            write_char, frame, response=self._write_response
                        )
                    break
                except BLEAK_RETRY_EXCEPTIONS as err:
                    _LOGGER.debug("%s: write failed (attempt %s): %s", self.name, attempt, err)
                    async with self._connect_lock:
                        await self._disconnect()
                    if attempt == 2:
                        raise
            self._schedule_idle_disconnect()

    async def _ensure_connected(self) -> BleakClientWithServiceCache:
        if self._client is not None and self._client.is_connected:
            return self._client
        async with self._connect_lock:
            if self._client is not None and self._client.is_connected:
                return self._client
            _LOGGER.debug("%s: connecting", self.name)
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._ble_device,
                self.name,
                self._on_disconnected,
                use_services_cache=True,
                ble_device_callback=lambda: self._ble_device,
            )
            try:
                write_char, notify_char = self._find_characteristics(client)
            except CharacteristicMissingError:
                await client.clear_cache()
                await client.disconnect()
                raise
            self._write_response = "write-without-response" not in write_char.properties
            await client.start_notify(notify_char, self._on_notification)
            self._mtu = client.mtu_size or 23
            _LOGGER.debug(
                "%s: connected, MTU %s, write %s response",
                self.name,
                self._mtu,
                "with" if self._write_response else "without",
            )
            self._client = client
            self._write_char = write_char
            self._expected_disconnect = False
            # Like the app: ask for the status right after connecting, so the
            # on/off state is corrected without any polling.
            self._info_event.clear()
            info_frame = protocol.get_info()
            _LOGGER.debug("%s: tx %s (status request)", self.name, info_frame.hex(" "))
            await client.write_gatt_char(write_char, info_frame, response=self._write_response)
            await asyncio.sleep(INTER_FRAME_DELAY)
            return client

    @staticmethod
    def _find_characteristics(
        client: BleakClientWithServiceCache,
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
        service = client.services.get_service(GATT_SERVICE_UUID)
        if service is not None:
            write_char = service.get_characteristic(WRITE_CHAR_UUID)
            notify_char = service.get_characteristic(NOTIFY_CHAR_UUID)
        else:
            write_char = client.services.get_characteristic(WRITE_CHAR_UUID)
            notify_char = client.services.get_characteristic(NOTIFY_CHAR_UUID)
        if write_char is None or notify_char is None:
            raise CharacteristicMissingError("write or notify characteristic not found")
        return write_char, notify_char

    def _on_notification(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        raw = bytes(data)
        frame = protocol.decode_frame(raw)
        _LOGGER.debug(
            "%s: rx %s (plain %s) -> %s",
            self.name,
            raw.hex(" "),
            protocol.deobfuscate(raw).hex(" "),
            frame,
        )
        if frame is None or frame.opcode != protocol.OP_INFO:
            return
        info = protocol.parse_info(frame.payload)
        if info is None:
            return
        self.info = info
        self._info_event.set()
        self._fire_callbacks()

    def _on_disconnected(self, _client: BleakClientWithServiceCache) -> None:
        if self._expected_disconnect:
            _LOGGER.debug("%s: disconnected (idle)", self.name)
        else:
            _LOGGER.debug("%s: connection lost", self.name)
        self._client = None
        self._write_char = None

    def _schedule_idle_disconnect(self) -> None:
        self._cancel_idle_timer()
        loop = asyncio.get_running_loop()
        self._idle_handle = loop.call_later(IDLE_DISCONNECT_SECONDS, self._start_idle_disconnect)

    def _cancel_idle_timer(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    def _start_idle_disconnect(self) -> None:
        self._idle_handle = None
        self._idle_task = asyncio.get_running_loop().create_task(self._idle_disconnect())

    async def _idle_disconnect(self) -> None:
        async with self._op_lock, self._connect_lock:
            # A command may have come in while waiting for the locks.
            if self._idle_handle is not None:
                return
            await self._disconnect()

    async def _disconnect(self) -> None:
        client = self._client
        self._client = None
        self._write_char = None
        if client is None:
            return
        self._expected_disconnect = True
        try:
            if client.is_connected:
                await client.disconnect()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("%s: error while disconnecting: %s", self.name, err)
