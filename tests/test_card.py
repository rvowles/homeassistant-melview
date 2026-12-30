"""The dashboard card is served and loaded."""

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

from custom_components.mitsubishi_melview.const import CARD_URL


async def test_card_is_served(hass, unit, hass_client_no_auth) -> None:
    urls = [u for u in hass.data[DATA_EXTRA_MODULE_URL].urls if CARD_URL in u]
    assert len(urls) == 1
    response = await (await hass_client_no_auth()).get(urls[0])
    assert response.status == 200
    assert "melview-power-card" in await response.text()
