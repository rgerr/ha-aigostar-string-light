"""Config flow: the string light shows up under Discovered and is added after confirmation."""

from __future__ import annotations

from typing import Any

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import DOMAIN, MANUFACTURER_ID, SERVICE_DATA_UUID
from .protocol import parse_advertisement

try:
    import probatio as vol
except ImportError:  # older Home Assistant
    import voluptuous as vol  # type: ignore[no-redef]


def _serial(info: BluetoothServiceInfoBleak) -> str | None:
    """Return the product code if this is a supported (type 1314) string light."""
    if SERVICE_DATA_UUID not in info.service_data:
        return None
    data = info.manufacturer_data.get(MANUFACTURER_ID)
    if data is None:
        return None
    adv = parse_advertisement(bytes(data))
    return adv.serial if adv else None


def _title(info: BluetoothServiceInfoBleak, serial: str) -> str:
    return f"Aigostar {serial} {info.address[-5:]}"


class AigostarStringLightConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, tuple[BluetoothServiceInfoBleak, str]] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a device found by the Bluetooth integration."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        serial = _serial(discovery_info)
        if serial is None:
            return self.async_abort(reason="not_supported")
        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info, serial)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to confirm before adding."""
        assert self._discovery_info is not None
        info = self._discovery_info
        serial = _serial(info) or "?"
        title = _title(info, serial)
        if user_input is not None:
            return self.async_create_entry(title=title, data={CONF_ADDRESS: info.address})
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": title},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user pick a string light that Home Assistant has seen."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            info, serial = self._discovered[address]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=_title(info, serial), data={CONF_ADDRESS: address})

        current = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=True):
            if info.address in current or info.address in self._discovered:
                continue
            if (serial := _serial(info)) is not None:
                self._discovered[info.address] = (info, serial)

        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {
                            address: f"{_title(info, serial)} ({address})"
                            for address, (info, serial) in self._discovered.items()
                        }
                    )
                }
            ),
        )
