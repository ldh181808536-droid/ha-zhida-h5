"""Sensor platform for 桩到家 H5 companion."""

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
from .coordinator import ZhidaH5Coordinator, _as_float, _scalar_dict


def _trim(value: Any, limit: int = 250) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _notices_display(c: ZhidaH5Coordinator) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in c.notices[:10]:
        out.append({
            "time": item.get("createdWhen") or item.get("createdTime") or "",
            "type": item.get("warnTypeName") or item.get("warnType") or "",
            "status": item.get("status") or "",
            "pile_status": item.get("pileStatusName") or "",
            "content": item.get("content") or item.get("warnContent") or item.get("title") or "",
            "warnNo": item.get("warnNo") or "",
        })
    return out


def _shared_orders_display(c: ZhidaH5Coordinator) -> list[dict[str, Any]]:
    out = []
    for item in c.shared_orders[:20]:
        out.append({
            "orderNo": item.get("orderNo") or item.get("orderNumber") or "",
            "time": item.get("beginTime") or item.get("createdWhen") or item.get("startTime") or item.get("chargeTime") or "",
            "status": item.get("orderStatusName") or item.get("orderStatus") or "",
            "energy": item.get("chargeVal") or item.get("totalEnergyVal") or "",
            "fee": item.get("actPayFee") or "",
            "duration": item.get("chargeHourMinute") or item.get("chargelong") or item.get("chargeLong") or "",
            "pileName": item.get("pileName") or "",
            "custPhone": item.get("custPhone") or item.get("sharePhone") or "",
        })
    return out


def _record_orders_display(c: ZhidaH5Coordinator) -> list[dict[str, Any]]:
    out = []
    for item in c.month_record_orders[:20]:
        out.append({
            "orderNo": item.get("orderNo") or item.get("orderNumber") or "",
            "time": item.get("beginTime") or item.get("beginTimeDate") or item.get("createdWhen") or item.get("chargeTime") or "",
            "status": item.get("orderStatusName") or item.get("orderStatus") or "",
            "energy": item.get("chargeVal") or item.get("totalEnergyVal") or "",
            "fee": item.get("actPayFee") or item.get("totalFee") or "",
            "duration": item.get("chargeHourMinute") or item.get("chargelong") or item.get("chargeLong") or "",
            "pileName": item.get("pileName") or "",
        })
    return out


def _users_display(c: ZhidaH5Coordinator) -> dict[str, Any]:
    white = []
    for item in c.white_list[:50]:
        white.append({
            "name": item.get("accountAply") or item.get("sharePhone") or item.get("custName") or item.get("nickName") or "",
            "phone": item.get("contactOnline") or item.get("sharePhone") or item.get("custPhone") or "",
            "vehicle": item.get("vehicleModelName") or "",
            "shareWhiteId": item.get("shareWhiteId") or "",
        })
    def _apps(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for item in items[:50]:
            out.append({
                "name": item.get("accountAply") or item.get("sharePhone") or item.get("custName") or "",
                "phone": item.get("contactOnline") or item.get("sharePhone") or item.get("custPhone") or "",
                "status": item.get("applicationStatusName") or item.get("applicationStatus") or "",
                "pileCustShareId": item.get("pileCustShareId") or "",
            })
        return out
    masters = []
    for item in c.applicants[:50]:
        masters.append({
            "name": item.get("accountAply") or item.get("masterName") or "",
            "phone": item.get("contactOnline") or item.get("sharePhone") or item.get("masterPhone") or "",
            "raw_key": list(item.keys())[:10],
        })
    return {
        "white_list": white,
        "pending_applications": _apps(c.applications),
        "approved_applications": _apps(c.applications_approved),
        "expired_applications": _apps(c.applications_expired),
        "master_applications": masters,
    }


@dataclass(frozen=True, kw_only=True)
class ZhidaH5SensorDescription(SensorEntityDescription):
    value_fn: Callable[[ZhidaH5Coordinator], Any]
    attrs_fn: Callable[[ZhidaH5Coordinator], dict[str, Any]] | None = None


def _base_attrs(c: ZhidaH5Coordinator) -> dict[str, Any]:
    return {"h5_updated_at": c.updated_at, "h5_errors": c.errors}


def _share_setting_attrs(c: ZhidaH5Coordinator) -> dict[str, Any]:
    setting = c.effective_share_setting
    park_tactic = str(setting.get("parkTactic") or "")
    community_tactic = str(setting.get("communityTactic") or "")
    park_names = {"01": "免费停车", "02": "限时免费", "03": "停车收费"}
    community_names = {
        "01": "对外开放",
        "OPEN": "对外开放",
        "02": "对外不开放",
        "CLOSE": "对外不开放",
        "CLOSED": "对外不开放",
        "NOT_OPEN": "对外不开放",
        "NO": "对外不开放",
    }
    price_type = str(setting.get("priceType") or "")
    price_type_names = {"USER_DEF": "自定义分时电价", "PLATFORM": "平台电价"}
    missing = []
    if c.share_detail_available:
        missing = c.missing_share_setting_fields(setting) if setting else ["共享设置"]
    return {
        **_base_attrs(c),
        "share_status": c.share_status_code,
        "share_status_name": c.share_status_name,
        "rated_power_kw": setting.get("ratedPower"),
        "electricity_price_setting": setting.get("elecSet") or "",
        "price_type": price_type,
        "price_type_name": price_type_names.get(price_type, price_type or "未配置"),
        "customize_price_list": setting.get("customizeList") or [],
        "open_all_day": setting.get("openAllDay") or "",
        "open_section": setting.get("openSection") or "",
        "cyclic_way": setting.get("cyclicWay") or "",
        "weekly_schedule": setting.get("weeklySchedule") or [],
        "park_tactic": park_tactic,
        "park_tactic_name": park_names.get(park_tactic, park_tactic or "未配置"),
        "park_tactic_desc": setting.get("parkTracticDesc") or "",
        "community_tactic": community_tactic,
        "community_tactic_name": community_names.get(community_tactic, community_tactic or "未配置"),
        "contact_name": setting.get("contactName") or "未配置",
        "contact_phone": setting.get("contactPhone") or "未配置",
        "community_name": setting.get("communityName") or "",
        "address": setting.get("addressDetail") or "",
        "park_space": setting.get("parkSpace") or "",
        "pile_status_name": setting.get("pileStatusName") or c.pile.get("pileStatusDetailName"),
        "share_protocol": setting.get("eleclShareProtocol") or ("Y" if c.share_enabled else "未配置"),
        "share_detail_available": c.share_detail_available,
        "missing_fields": missing,
        "pile_cust_share_entity": setting.get("pileCustShareEntity"),
        "raw_share_setting": c.share_setting,
        "raw_share_dev": c.raw_share_dev,
    }


SENSORS: tuple[ZhidaH5SensorDescription, ...] = (
    ZhidaH5SensorDescription(
        key="share_status",
        translation_key="share_status",
        icon="mdi:share-variant",
        value_fn=lambda c: c.share_status_name,
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "share_status": c.share_status_code,
            "share_enabled": c.share_enabled,
            "status_source": c.share_status_source,
            "page_share_status": c.pile.get("shareStatus"),
            "page_is_share_pile": c.pile.get("isSharePile"),
            "share_month": c.month,
            "shared_month_duration_min": c.shared_month_duration_min,
            "shared_month_last_day": c.shared_month_last_day,
            "shared_daily": c.data.get("month_daily", [])[:31] if c.data else [],
        },
    ),
    ZhidaH5SensorDescription(
        key="shared_month_energy",
        translation_key="shared_month_energy",
        icon="mdi:flash",
        native_unit_of_measurement="kWh",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.shared_month_energy,
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "month": c.month,
            "month_overall": _scalar_dict(c.data.get("month_overall") if c.data else {}),
        },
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
    ZhidaH5SensorDescription(
        key="share_setting",
        translation_key="share_setting",
        icon="mdi:tune-variant",
        value_fn=lambda c: c.share_setting_summary,
        attrs_fn=_share_setting_attrs,
    ),
    ZhidaH5SensorDescription(
        key="unread_messages",
        translation_key="unread_messages",
        icon="mdi:bell-badge-outline",
        value_fn=lambda c: c.unread_count,
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "counts": c.notice_counts,
            "notices": _notices_display(c),
        },
    ),
    ZhidaH5SensorDescription(
        key="latest_message",
        translation_key="latest_message",
        icon="mdi:message-text-outline",
        value_fn=lambda c: _trim(c.latest_notice.get("content") or c.latest_notice.get("warnContent") or c.latest_notice.get("title") or "暂无消息"),
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "created_when": c.latest_notice.get("createdWhen"),
            "warn_type": c.latest_notice.get("warnType"),
            "status": c.latest_notice.get("status"),
            "pile_status": c.latest_notice.get("pileStatusName"),
            "raw_keys": list(c.latest_notice.keys())[:30],
        },
    ),
    ZhidaH5SensorDescription(
        key="charging_stats",
        translation_key="charging_stats",
        icon="mdi:counter",
        native_unit_of_measurement="kWh",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.charging_total_energy,
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "stats": _scalar_dict(c.charging_stats),
            "curve": c.data.get("curve", {}) if c.data else {},
            "peak_valley": c.data.get("peak_valley", {}) if c.data else {},
            "current_order": _scalar_dict(c.current_order),
            "green_energy": _scalar_dict(c.green_stats),
        },
    ),
    ZhidaH5SensorDescription(
        key="shared_orders",
        translation_key="shared_orders",
        icon="mdi:receipt-text-outline",
        native_unit_of_measurement="笔",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.shared_orders),
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "month": c.month,
            "orders": _shared_orders_display(c),
            "raw_keys": list(c.shared_orders[0].keys())[:20] if c.shared_orders else [],
        },
    ),
    ZhidaH5SensorDescription(
        key="charging_records",
        translation_key="charging_records",
        icon="mdi:list-box-outline",
        native_unit_of_measurement="笔",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.month_record_orders),
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "month": c.month,
            "orders": _record_orders_display(c),
            "raw_keys": list(c.month_record_orders[0].keys())[:20] if c.month_record_orders else [],
        },
    ),
    ZhidaH5SensorDescription(
        key="shared_users",
        translation_key="shared_users",
        icon="mdi:account-group-outline",
        native_unit_of_measurement="人",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.white_list),
        attrs_fn=lambda c: {
            **_base_attrs(c),
            "white_count": len(c.white_list),
            "pending_application_count": len(c.applications),
            "approved_application_count": len(c.applications_approved),
            "expired_application_count": len(c.applications_expired),
            "master_application_count": len(c.applicants),
            **_users_display(c),
        },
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
        fn = self.entity_description.attrs_fn
        return fn(self.coordinator) if fn else {}
