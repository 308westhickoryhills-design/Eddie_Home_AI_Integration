import re

from aiohttp import ClientTimeout
from homeassistant.const import Platform
from homeassistant.helpers.aiohttp_client import async_get_clientsession

DOMAIN = "eddie_home_ai"


async def call(hass, config, op, **data):
    host = config["host"]
    if not re.fullmatch(r"(?:local|[a-f0-9]{8})-eddie-home-ai", host):
        raise ValueError()
    async with async_get_clientsession(hass).post(
        f"http://{host}:8099/v1/{op}",
        json=data,
        headers={"Authorization": "Bearer " + config["token"]},
        timeout=ClientTimeout(total=50 if op == "conversation" else 8),
        allow_redirects=False,
    ) as r:
        result = await r.json()
        if r.status != 200 and op != "conversation":
            raise ValueError()
        return result


async def async_setup_entry(hass, entry):
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.CONVERSATION])
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(
        entry, [Platform.CONVERSATION]
    )
