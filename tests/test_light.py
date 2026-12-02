"""Light entity tests against the simulated string."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_RGB_COLOR,
    DOMAIN as LIGHT_DOMAIN,
    EFFECT_OFF,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_ADDRESS,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.aigostar_string_light import protocol
from custom_components.aigostar_string_light.const import DOMAIN, IDLE_DISCONNECT_SECONDS

from .conftest import ADDRESS, FakeString

ENTITY = "light.aigostar_as7040090_ee_ff"


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Aigostar AS7040090 EE:FF",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _call(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(
        LIGHT_DOMAIN, service, {ATTR_ENTITY_ID: ENTITY, **data}, blocking=True
    )


async def test_setup_does_not_connect(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """Nothing is sent to the string until it is used."""
    await _setup(hass)
    state = hass.states.get(ENTITY)
    assert state is not None
    assert state.attributes["assumed_state"] is True
    assert EFFECT_OFF in state.attributes[ATTR_EFFECT_LIST]
    assert "sync_breathe" in state.attributes[ATTR_EFFECT_LIST]
    assert string.connects == 0
    assert string.writes == []


async def test_turn_on_off(hass: HomeAssistant, mock_ble: MagicMock, string: FakeString) -> None:
    """Plain on and off; the status is asked for once after connecting."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON)
    assert string.plain_writes() == [
        (protocol.OP_GET_INFO, b""),
        (protocol.OP_POWER, b"\x01"),
    ]
    assert hass.states.get(ENTITY).state == STATE_ON

    await _call(hass, SERVICE_TURN_OFF)
    assert string.plain_writes()[-1] == (protocol.OP_POWER, b"\x00")
    assert string.connects == 1  # connection reused
    assert hass.states.get(ENTITY).state == STATE_OFF


async def test_color_and_brightness(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """Colour and brightness; "on" is only sent when the string is off."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON, **{ATTR_RGB_COLOR: (255, 0, 0)})
    assert string.commands() == [
        (protocol.OP_STATIC_COLORS, b"\xff\x00\x00"),
        (protocol.OP_BRIGHTNESS, bytes((100,))),
        (protocol.OP_POWER, b"\x01"),
    ]
    await _call(hass, SERVICE_TURN_ON, **{ATTR_BRIGHTNESS: 128})
    assert string.commands()[3:] == [
        (protocol.OP_STATIC_COLORS, b"\xff\x00\x00"),
        (protocol.OP_BRIGHTNESS, bytes((50,))),
    ]
    state = hass.states.get(ENTITY)
    assert state.attributes[ATTR_RGB_COLOR] == (255, 0, 0)
    assert state.attributes[ATTR_BRIGHTNESS] == 128


async def test_effect(hass: HomeAssistant, mock_ble: MagicMock, string: FakeString) -> None:
    """Effects carry their own brightness byte and fit in one write."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON, **{ATTR_EFFECT: "meteor", ATTR_BRIGHTNESS: 128})
    opcode, payload = string.commands()[0]
    assert opcode == protocol.OP_EFFECT
    assert payload[0] == protocol.EFFECTS["meteor"]
    assert payload[6] == 50  # 128/255 -> 50 %
    assert len(string.writes[1]) <= 20  # default MTU 23
    assert hass.states.get(ENTITY).attributes[ATTR_EFFECT] == "meteor"

    # Brightness while an effect runs resends the effect.
    await _call(hass, SERVICE_TURN_ON, **{ATTR_BRIGHTNESS: 255})
    opcode, payload = string.commands()[-2]
    assert opcode == protocol.OP_EFFECT and payload[6] == 100
    assert string.commands()[-1] == (protocol.OP_BRIGHTNESS, bytes((100,)))

    # A colour ends the effect.
    await _call(hass, SERVICE_TURN_ON, **{ATTR_RGB_COLOR: (0, 0, 255)})
    assert string.commands()[-2] == (protocol.OP_STATIC_COLORS, b"\x00\x00\xff")
    assert [op for op, _ in string.commands()].count(protocol.OP_POWER) == 1
    assert hass.states.get(ENTITY).attributes[ATTR_EFFECT] == EFFECT_OFF


async def test_power_on_again_after_remote_off(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """Switched off with the remote while connected: a colour switches it on."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON)
    string.is_on = False
    await _call(hass, SERVICE_TURN_ON, **{ATTR_RGB_COLOR: (0, 255, 0)})
    assert string.commands()[-1] == (protocol.OP_POWER, b"\x01")
    assert string.is_on is True


async def test_effect_keeps_own_color(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """Changing only the brightness keeps the colour of a one-colour effect."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON, **{ATTR_EFFECT: "sync_breathe", ATTR_RGB_COLOR: (255, 0, 0)})
    await _call(hass, SERVICE_TURN_ON, **{ATTR_BRIGHTNESS: 64})
    opcode, payload = string.commands()[-2]
    assert opcode == protocol.OP_EFFECT
    assert payload[7:] == b"\xff\x00\x00"


async def test_idle_disconnect(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """The connection is released after the idle time."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON)
    assert string.disconnects == 0
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=IDLE_DISCONNECT_SECONDS + 1))
    await hass.async_block_till_done()
    # call_later runs on the loop clock, not HA time; give it a nudge.
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    device = entry.runtime_data
    if device._idle_handle is not None:
        device._idle_handle.cancel()
        device._start_idle_disconnect()
        await hass.async_block_till_done()
    assert string.disconnects == 1
    assert not device.is_connected

    await _call(hass, SERVICE_TURN_OFF)
    assert string.connects == 2


async def test_reconnect_after_drop(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """A dropped connection is set up again once."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON)
    string.fail_next_writes = 1
    await _call(hass, SERVICE_TURN_OFF)
    assert string.connects == 2
    assert string.is_on is False


async def test_gives_up_after_two_failures(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """A clear error when the string cannot be reached."""
    await _setup(hass)
    await _call(hass, SERVICE_TURN_ON)
    string.fail_next_writes = 5
    with pytest.raises(HomeAssistantError):
        await _call(hass, SERVICE_TURN_OFF)


@pytest.mark.parametrize("little_endian", [True, False])
async def test_status_answer_byte_order(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString, little_endian: bool
) -> None:
    """The status answer is understood in both byte orders."""
    string.answer_little_endian = little_endian
    entry = await _setup(hass)
    string.is_on = True
    info = await entry.runtime_data.update_info()
    assert info is not None and info.is_on and info.lamp_count == 90
    assert hass.states.get(ENTITY).state == STATE_ON


async def test_unload_disconnects(
    hass: HomeAssistant, mock_ble: MagicMock, string: FakeString
) -> None:
    """Unloading releases the connection."""
    entry = await _setup(hass)
    await _call(hass, SERVICE_TURN_ON)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert string.disconnects == 1
