"""Config flow tests."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.aigostar_string_light.const import DOMAIN

from .conftest import ADDRESS, make_service_info

pytestmark = pytest.mark.usefixtures("mock_ble")

SETUP = "custom_components.aigostar_string_light.async_setup_entry"


async def test_discovery_needs_confirmation(hass: HomeAssistant) -> None:
    """A discovered string is only added after the user confirms."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    assert hass.config_entries.async_entries(DOMAIN) == []

    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Aigostar AS7040090 EE:FF"
    assert result["data"] == {CONF_ADDRESS: ADDRESS}
    assert result["result"].unique_id == ADDRESS


async def test_discovery_other_type_aborts(hass: HomeAssistant) -> None:
    """The old 9-byte Christmas type speaks a different dialect."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(manufacturer_data=b"AS1234567"),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_already_configured(hass: HomeAssistant) -> None:
    """A configured string is not offered again."""
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}).add_to_hass(
        hass
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=make_service_info(),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_step_picks_discovered(hass: HomeAssistant) -> None:
    """The manual flow lists strings Home Assistant has seen."""
    other = make_service_info(address="11:22:33:44:55:66", service_data=False)
    with patch(
        "custom_components.aigostar_string_light.config_flow.async_discovered_service_info",
        return_value=[make_service_info(), other],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: ADDRESS}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS}


async def test_user_step_nothing_found(hass: HomeAssistant) -> None:
    """Abort when nothing is in range."""
    with patch(
        "custom_components.aigostar_string_light.config_flow.async_discovered_service_info",
        return_value=[],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"
