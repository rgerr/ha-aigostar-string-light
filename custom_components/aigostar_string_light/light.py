"""Light entity for the Aigostar string light."""

from __future__ import annotations

import logging
from typing import Any

from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import AigostarConfigEntry
from .const import DOMAIN, EFFECT_PALETTE
from .device import AigostarStringLight, CharacteristicMissingError
from .protocol import EFFECTS

_LOGGER = logging.getLogger(__name__)

DEFAULT_RGB = (255, 160, 64)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AigostarConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the light entity."""
    async_add_entities([AigostarLight(entry.runtime_data, entry.title)])


class AigostarLight(LightEntity, RestoreEntity):
    """The whole string as one RGB light.

    The string can also be switched with the remote or the app, which Home
    Assistant does not see, so the state is assumed. It is corrected whenever
    the string answers a status request.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "string_light"
    _attr_assumed_state = True
    _attr_should_poll = False
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_color_mode = ColorMode.RGB
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = [EFFECT_OFF, *EFFECTS]

    def __init__(self, device: AigostarStringLight, title: str) -> None:
        """Initialise the entity."""
        self._device = device
        self._attr_unique_id = device.address
        adv = device.advertisement
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, device.address)},
            name=title,
            manufacturer="Aigostar",
            model="Bluetooth string light (1314)",
            model_id=adv.serial if adv else None,
        )
        self._attr_is_on = None
        self._attr_brightness = 255
        self._attr_rgb_color = DEFAULT_RGB
        self._attr_effect = EFFECT_OFF
        self._effect_colors: list[tuple[int, int, int]] = list(EFFECT_PALETTE)
        self._busy = False

    async def async_added_to_hass(self) -> None:
        """Restore the last known state; the string is not contacted here."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._attr_is_on = last.state == STATE_ON
            if (brightness := last.attributes.get(ATTR_BRIGHTNESS)) is not None:
                self._attr_brightness = int(brightness)
            if (rgb := last.attributes.get(ATTR_RGB_COLOR)) is not None:
                self._attr_rgb_color = tuple(int(c) for c in rgb)  # type: ignore[assignment]
            effect = last.attributes.get(ATTR_EFFECT)
            if effect in EFFECTS:
                self._attr_effect = effect
        self.async_on_remove(self._device.register_callback(self._handle_info))

    @callback
    def _handle_info(self) -> None:
        info = self._device.info
        # The status asked for while connecting describes the state before the
        # command that is being sent; the command result wins.
        if info is None or self._busy:
            return
        self._attr_is_on = info.is_on
        if info.version and self.registry_entry and self.registry_entry.device_id:
            dr.async_get(self.hass).async_update_device(
                self.registry_entry.device_id, sw_version=info.version
            )
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch on, optionally with a colour, brightness or effect."""
        rgb = kwargs.get(ATTR_RGB_COLOR)
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        effect = kwargs.get(ATTR_EFFECT)

        if brightness is not None:
            self._attr_brightness = max(1, int(brightness))
        if rgb is not None:
            self._attr_rgb_color = tuple(rgb)  # type: ignore[assignment]
            if effect is None:
                self._attr_effect = EFFECT_OFF
        if effect is not None:
            self._attr_effect = effect if effect in EFFECTS else EFFECT_OFF

        current_rgb = self._attr_rgb_color or DEFAULT_RGB
        brightness_pct = max(1, round((self._attr_brightness or 255) * 100 / 255))

        self._busy = True
        try:
            if self._attr_effect in EFFECTS and (
                effect is not None or brightness is not None or rgb is not None
            ):
                # A brightness change keeps the colours the effect runs with.
                if rgb is not None:
                    self._effect_colors = [tuple(rgb)]  # type: ignore[list-item]
                elif effect is not None:
                    self._effect_colors = list(EFFECT_PALETTE)
                await self._device.set_effect(
                    EFFECTS[self._attr_effect],
                    self._effect_colors,
                    brightness_pct=brightness_pct,
                )
            elif rgb is not None or brightness is not None or effect is not None:
                await self._device.set_static_color(current_rgb, brightness_pct)
            else:
                await self._device.turn_on()
        except (*BLEAK_RETRY_EXCEPTIONS, CharacteristicMissingError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            self._busy = False

        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch off."""
        self._busy = True
        try:
            await self._device.turn_off()
        except (*BLEAK_RETRY_EXCEPTIONS, CharacteristicMissingError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            self._busy = False
        self._attr_is_on = False
        self.async_write_ha_state()
