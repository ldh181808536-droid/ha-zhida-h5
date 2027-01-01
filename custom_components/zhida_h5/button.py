"""Manual refresh button for Zhida H5 share."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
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
    async_add_entities([ZhidaH5RefreshButton(coordinator, entry)])


class ZhidaH5RefreshButton(CoordinatorEntity[ZhidaH5Coordinator], ButtonEntity):
    """Trigger an immediate poll of the 桩到家 H5 endpoints."""

    _attr_has_entity_name = True
    _attr_name = "立即刷新（桩到家共享）"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: ZhidaH5Coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_manual_refresh"
        self._attr_device_info = DeviceInfo(
            identifiers={(SOURCE_DOMAIN, coordinator.pile_code or entry.entry_id)},
            manufacturer="Zhida",
            model="Home EV Charger",
            name=coordinator.pile_name,
        )

    async def async_press(self) -> None:
        await self.coordinator.async_manual_refresh()
