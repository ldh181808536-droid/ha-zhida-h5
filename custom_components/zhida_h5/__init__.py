"""Home Assistant integration for 桩到家 H5 personal site, sharing the Zhida token."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_CORP_NO, CONF_PHONE, CONF_PILE_CODE, CONF_SOURCE_ENTRY_ID, DOMAIN, PLATFORMS, SOURCE_DOMAIN
from .coordinator import ZhidaH5Coordinator

SERVICE_SET_SHARE_SETTING = "set_share_setting"

SET_SHARE_SETTING_SCHEMA = vol.Schema(
    {
        vol.Required("contact_name"): str,
        vol.Required("contact_phone"): str,
        vol.Required("electricity_price"): vol.Coerce(float),
        vol.Optional("open_all_day", default=True): bool,
        vol.Optional("open_section", default="00:00~23:59"): str,
        vol.Optional("cyclic_way", default="01"): str,
        vol.Optional("park_tactic", default="01"): str,
        vol.Optional("community_tactic", default="01"): str,
        vol.Optional("enable", default=False): bool,
    }
)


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

    if not hass.services.has_service(DOMAIN, "probe_share"):
        async def _async_probe_share(call: ServiceCall) -> dict:
            out: dict = {}
            candidates = [coordinator.pile_code, "PT20240927110040uDjT", "VKIM56oUERFTPDVISPNoFUXQDI"]
            for code in candidates:
                try:
                    d = await coordinator._post(
                        "/api/d1/aliMiniPro/pileShare/getSharePile",
                        {"corpNo": coordinator.corp_no, "pileCode": code},
                    )
                    out[code] = {
                        k: d.get(k)
                        for k in (
                            "pileCode", "pileNo", "shareStatus", "shareStatusName",
                            "contactName", "contactPhone", "elecSet", "openAllDay",
                            "openSection", "cyclicWay", "parkTactic", "communityTactic",
                            "masterPhone", "userPhone", "pileCustShareEntity",
                        )
                    } if isinstance(d, dict) else d
                except Exception as err:  # noqa: BLE001
                    out[code] = f"ERR {err}"
            return out

        hass.services.async_register(
            DOMAIN,
            "probe_share",
            _async_probe_share,
            schema=vol.Schema({}),
            supports_response=SupportsResponse.ONLY,
        )
    if not hass.services.has_service(DOMAIN, SERVICE_SET_SHARE_SETTING):
        async def _async_set_share_setting(call: ServiceCall) -> None:
            try:
                await coordinator.async_set_share_setting(
                    contact_name=call.data["contact_name"],
                    contact_phone=call.data["contact_phone"],
                    electricity_price=call.data["electricity_price"],
                    open_all_day=call.data["open_all_day"],
                    open_section=call.data["open_section"],
                    cyclic_way=call.data["cyclic_way"],
                    park_tactic=call.data["park_tactic"],
                    community_tactic=call.data["community_tactic"],
                    enable=call.data["enable"],
                )
            except HomeAssistantError:
                raise
            except Exception as err:  # noqa: BLE001
                raise HomeAssistantError(f"保存共享设置失败: {err}") from err

        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_SHARE_SETTING,
            _async_set_share_setting,
            schema=SET_SHARE_SETTING_SCHEMA,
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok
