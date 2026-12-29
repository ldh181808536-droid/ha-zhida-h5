"""Sensor platform for Zhida H5 Share."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SOURCE_DOMAIN
from .coordinator import ZhidaH5Coordinator


@dataclass(frozen=True, kw_only=True)
class ZhidaH5SensorDescription(SensorEntityDescription):
    value_fn: Callable[[ZhidaH5Coordinator], Any]


SENSORS: tuple[ZhidaH5SensorDescription, ...] = (
    ZhidaH5SensorDescription(
        key="share_status",
        translation_key="share_status",
        icon="mdi:share-variant",
        value_fn=lambda c: c.share_status_name,
    ),
    ZhidaH5SensorDescription(
        key="shared_month_energy",
        translation_key="shared_month_energy",
        icon="mdi:flash",
        native_unit_of_measurement="kWh",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.shared_month_energy,
    ),
    ZhidaH5SensorDescription(
        key="shared_month_fee",
        translation_key="shared_month_fee",
        icon="mdi:currency-cny",
        native_unit_of_measurement="CNY",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.shared_month_fee,
    ),
    ZhidaH5SensorDescription(
        key="shared_month_count",
        translation_key="shared_month_count",
        icon="mdi:counter",
        native_unit_of_measurement="次",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.shared_month_count,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: ZhidaH5Coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(ZhidaH5Sensor(coordinator, entry, d) for d in SENSORS)


class ZhidaH5Sensor(CoordinatorEntity[ZhidaH5Coordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: ZhidaH5SensorDescription

    def __init__(
        self,
        coordinator: ZhidaH5Coordinator,
        entry: ConfigEntry,
        description: ZhidaH5SensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(SOURCE_DOMAIN, coordinator.pile_code or entry.entry_id)},
            manufacturer="Zhida",
            model="Home EV Charger",
            name=coordinator.pile_name,
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        attrs = {
            "share_status": c.share_status_code,
            "share_enabled": c.share_enabled,
            "share_month": c.month,
            "shared_month_duration_min": c.shared_month_duration_min,
            "shared_month_last_day": c.shared_month_last_day,
            "h5_updated_at": c.updated_at,
        }
        return attrs