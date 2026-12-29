"""Switch platform: turn 桩到家 sharing on/off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SOURCE_DOMAIN
from .coordinator import ZhidaH5Coordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: ZhidaH5Coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([ZhidaSharingSwitch(coordinator, entry)])


class ZhidaSharingSwitch(CoordinatorEntity[ZhidaH5Coordinator], SwitchEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: ZhidaH5Coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_sharing_switch"
        self._attr_translation_key = "sharing_switch"
        self._attr_icon = "mdi:share-variant"
        self._attr_device_info = DeviceInfo(
            identifiers={(SOURCE_DOMAIN, coordinator.pile_code or entry.entry_id)},
            manufacturer="Zhida",
            model="Home EV Charger",
            name=coordinator.pile_name,
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.share_enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        return {
            "share_status": c.share_status_code,
            "share_status_name": c.share_status_name,
            "status_source": c.share_status_source,
            "h5_updated_at": c.updated_at,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, enabled: bool) -> None:
        try:
            await self.coordinator.async_set_sharing(enabled)
        except HomeAssistantError:
            raise
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(f"切换共享状态失败: {err}") from err
