"""Home Assistant integration that reads 桩到家 H5 sharing data via the existing Zhida token."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_CORP_NO, CONF_PHONE, CONF_PILE_CODE, CONF_SOURCE_ENTRY_ID, DOMAIN, PLATFORMS, SOURCE_DOMAIN
from .coordinator import ZhidaH5Coordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the companion integration from an existing zhida_charger entry."""
    source_id = entry.data.get(CONF_SOURCE_ENTRY_ID)
    source = hass.data.get(SOURCE_DOMAIN, {}).get(source_id)
    if not source or "api" not in source:
        return False

    coordinator = ZhidaH5Coordinator(
        hass,
        source_api=source["api"],
        session=async_get_clientsession(hass),
        pile_code=entry.data.get(CONF_PILE_CODE, ""),
        corp_no=entry.data.get(CONF_CORP_NO) or source["api"].corp_no,
        phone=entry.data.get(CONF_PHONE, "") or source["api"].phone,
        name=entry.data.get("pile_name") or entry.title,
    )
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"coordinator": coordinator}
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok