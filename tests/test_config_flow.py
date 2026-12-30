"""Signing in and mapping sensors."""

from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mitsubishi_melview.const import DOMAIN

from .fake_melview import EMAIL, PASSWORD


async def test_sign_in(hass, cloud) -> None:
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": EMAIL, "password": "chago"}
    )
    assert flow["errors"] == {"base": "invalid_auth"}
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"email": f" {EMAIL} ", "password": PASSWORD}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert flow["data"] == {"email": EMAIL, "password": PASSWORD}
    await hass.async_block_till_done()


async def test_reauth(hass, unit, cloud) -> None:
    cloud.password = "keep-silent"
    flow = await unit.start_reauth_flow(hass)
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "keep-silent"}
    )
    assert flow["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert unit.data["password"] == "keep-silent"


async def test_mapping_sensors(hass, unit) -> None:
    flow = await hass.config_entries.options.async_init(unit.entry_id)
    # With one unit there is nothing to choose, so this goes straight to its sensors.
    assert flow["step_id"] == "sensors"
    assert flow["description_placeholders"]["zone_2"] == "Orm"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"zone_3": "sensor.tofu_room"}
    )
    await hass.async_block_till_done()
    assert unit.options == {"units": {"7": {"zones": {"3": "sensor.tofu_room"}}}}
    assert hass.states.get("number.kwong_pastry_tofu_threshold")
    assert not hass.states.get("number.kwong_pastry_orm_threshold")
    assert not hass.states.get("sensor.kwong_pastry_power")
