"""Coordinator for 桩到家 H5 (companion to zhida_charger)."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import timedelta
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    API_TIMEOUT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FAST_POLL_DURATION_SECONDS,
    FAST_POLL_INTERVAL_SECONDS,
    H5_API_BASE_URL,
    IDLE_SCAN_RANGE_MINUTES,
    SETTLE_HOLD_SECONDS,
    SETTLE_MISMATCHES,
    SETTLE_TTL_SECONDS,
    SHARE_STATUS_NAMES,
)
from .poll_guard import PollGuard, is_poll_blocked

_LOGGER = logging.getLogger(__name__)


def _as_float(value: Any) -> float | None:
    if value in (None, "", "--"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _content_list(data: Any) -> list[dict[str, Any]]:
    """Extract a list from common H5 response shapes."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("content", "list", "records", "data"):
            value = data.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
    return []


def _scalar_dict(data: Any, *, limit: int = 60) -> dict[str, Any]:
    """Keep scalar fields only, avoiding giant nested attributes."""
    if not isinstance(data, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in data.items():
        if len(out) >= limit:
            break
        if value is None or isinstance(value, (str, int, float, bool)):
            out[key] = value
    return out


def _format_price(value: Any) -> str:
    price = _as_float(value)
    if price is None:
        return ""
    return f"{price:g}"


def _weekday_label(days: list[int]) -> str:
    names = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
    days = sorted({d for d in days if d in names})
    if not days:
        return ""
    if days == [1, 2, 3, 4, 5, 6, 7]:
        return "每天"
    segments: list[tuple[int, int]] = []
    start = prev = days[0]
    for day in days[1:]:
        if day == prev + 1:
            prev = day
            continue
        segments.append((start, prev))
        start = prev = day
    segments.append((start, prev))
    parts: list[str] = []
    for a, b in segments:
        if a == b:
            parts.append(names[a])
        elif b == a + 1:
            parts.append(f"{names[a]}、{names[b]}")
        else:
            parts.append(f"{names[a]}至{names[b]}")
    return "、".join(parts)


def _new_platform_share_settings(dev: dict[str, Any]) -> dict[str, Any]:
    """Normalize the new 桩到家 deviceShareApp record into legacy field names."""
    if not isinstance(dev, dict) or not dev:
        return {}
    out: dict[str, Any] = {}
    cust = dev.get("cust") if isinstance(dev.get("cust"), dict) else {}
    contact_name = str(cust.get("trueName") or cust.get("custName") or cust.get("name") or "").strip()
    contact_phone = str(
        dev.get("custMobile")
        or cust.get("mobile")
        or cust.get("userPhone")
        or cust.get("phone")
        or ""
    ).strip()
    if contact_name:
        out["contactName"] = contact_name
    if contact_phone:
        out["contactPhone"] = contact_phone

    price = dev.get("currentPrice")
    if price in (None, ""):
        detail = dev.get("currentPriceDetail") if isinstance(dev.get("currentPriceDetail"), dict) else {}
        charge = _as_float(detail.get("chargeVal"))
        service = _as_float(detail.get("serviceTotalVal"))
        if charge is not None and service is not None:
            price = round(charge + service, 4)
    price_text = _format_price(price)
    if price_text:
        out["elecSet"] = price_text
    if dev.get("priceType"):
        out["priceType"] = str(dev.get("priceType"))
    if isinstance(dev.get("customizeList"), list):
        out["customizeList"] = dev.get("customizeList")

    rows = dev.get("deviceShareTimeSlotList")
    if isinstance(rows, list) and rows:
        schedule: list[dict[str, Any]] = []
        desc_days: dict[str, list[int]] = {}
        order: list[str] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            week_day = int(_as_float(item.get("weekDay")) or 0)
            if week_day not in range(1, 8):
                continue
            share_type = str(item.get("shareTimeType") or "").upper()
            slots_raw = item.get("timeSlotList")
            slots: list[str] = []
            if isinstance(slots_raw, list):
                for slot in slots_raw:
                    if not isinstance(slot, dict):
                        continue
                    start = str(slot.get("startTime") or "").strip()
                    end = str(slot.get("endTime") or "").strip()
                    if start and end:
                        slots.append(f"{start}~{end}")
            if share_type == "ALL_DAY":
                desc = "全天"
            elif share_type == "NOT_SHARE" or not slots:
                desc = "不开放"
            else:
                desc = "、".join(slots)
            schedule.append({
                "weekDay": week_day,
                "shareTimeType": share_type or ("NOT_SHARE" if not slots else "CUSTOM"),
                "slots": slots,
                "display": desc,
            })
            if desc not in desc_days:
                desc_days[desc] = []
                order.append(desc)
            desc_days[desc].append(week_day)
        schedule.sort(key=lambda x: x["weekDay"])
        if schedule:
            out["weeklySchedule"] = schedule
            all_days = [x["weekDay"] for x in schedule]
            all_desc = {x["display"] for x in schedule}
            if len(all_days) == 7 and all_desc == {"全天"}:
                out["openAllDay"] = "Y"
                out["openSection"] = "00:00~23:59"
            else:
                out["openAllDay"] = "N"
                segments: list[str] = []
                for desc in order:
                    days = desc_days[desc]
                    label = "全天开放" if desc == "全天" else desc
                    segments.append(f"{_weekday_label(days)} {label}")
                out["openSection"] = "；".join(segments)
            out["cyclicWay"] = "每日循环" if len(all_desc) == 1 else "每周循环"

    if dev.get("parkTactic") not in (None, ""):
        out["parkTactic"] = str(dev.get("parkTactic"))
    if dev.get("parkTracticDesc"):
        out["parkTracticDesc"] = str(dev.get("parkTracticDesc"))
    if dev.get("communityTactic") not in (None, ""):
        out["communityTactic"] = str(dev.get("communityTactic"))
    if dev.get("communityName"):
        out["communityName"] = str(dev.get("communityName"))
    if dev.get("stationAddress"):
        out["addressDetail"] = str(dev.get("stationAddress"))
    if dev.get("parkSpace"):
        out["parkSpace"] = str(dev.get("parkSpace"))
    if dev.get("shareMode") == "SHARE" or str(dev.get("shareActive") or "") in ("1", "true", "Y"):
        out["eleclShareProtocol"] = "Y"
    return out


class ZhidaH5Coordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll 桩到家 H5 endpoints using the token owned by zhida_charger."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        source_api: Any,
        session: aiohttp.ClientSession,
        pile_code: str,
        corp_no: str,
        phone: str,
        name: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{name}",
            update_interval=self._idle_interval(),
        )
        self.source_api = source_api
        self._session = session
        self.pile_code = pile_code
        self.corp_no = corp_no
        self.phone = phone
        self.pile_name = name
        self._fast_until = 0.0
        self._poll_guard = PollGuard(hass, f"{DOMAIN}_{name}", name or "桩到家 H5")
        # (期望 shareMode, hold 截止, TTL 截止, 连续不符次数)
        self._expected_share: tuple[str, float, float, int] | None = None

    @staticmethod
    def _idle_interval() -> timedelta:
        """空闲约 1 小时随机（45~75 分钟）。"""
        low, high = IDLE_SCAN_RANGE_MINUTES
        return timedelta(minutes=random.randint(low, high))

    def _start_fast_poll(self) -> None:
        """控制后短时 2 秒快轮，随后回到约 1 小时随机。"""
        if self._poll_guard.paused:
            return
        self._fast_until = time.monotonic() + FAST_POLL_DURATION_SECONDS
        self.update_interval = timedelta(seconds=FAST_POLL_INTERVAL_SECONDS)
        # update_interval 的 setter 不会重排已经注册的定时器，
        # 必须显式重排，否则快轮要等旧的长轮询定时器到期才生效。
        self._schedule_refresh()

    def _apply_expected_share(self, result: dict[str, Any]) -> dict[str, Any]:
        """Keep the optimistic shareMode until the H5 platform confirms it."""
        expected = self._expected_share
        if expected is None:
            return result
        wanted, hold_until, expiry, mismatches = expected
        now = time.monotonic()
        share_dev = dict(result.get("share_dev") or {})
        actual = str(share_dev.get("shareMode") or "")
        if actual == wanted or now >= expiry:
            self._expected_share = None
        elif now < hold_until:
            share_dev["shareMode"] = wanted
            result = dict(result)
            result["share_dev"] = share_dev
        else:
            mismatches += 1
            if mismatches < SETTLE_MISMATCHES:
                share_dev["shareMode"] = wanted
                result = dict(result)
                result["share_dev"] = share_dev
                self._expected_share = (wanted, hold_until, expiry, mismatches)
            else:
                self._expected_share = None
        if self._expected_share is None and self._fast_until:
            # 已确认后不再继续 2 秒快轮，下一次回到约 1 小时随机。
            self._fast_until = 0.0
        return result

    def _apply_share_optimistic(self, enabled: bool) -> dict[str, Any] | None:
        previous = self.data
        wanted = "SHARE" if enabled else "SELF"
        now = time.monotonic()
        self._expected_share = (
            wanted,
            now + SETTLE_HOLD_SECONDS,
            now + SETTLE_TTL_SECONDS,
            0,
        )
        if previous is None:
            return None
        updated = dict(previous)
        share_dev = dict(updated.get("share_dev") or {})
        share_dev["shareMode"] = wanted
        updated["share_dev"] = share_dev
        self.async_set_updated_data(updated)
        return previous

    def _restore_share_optimistic(self, previous: dict[str, Any] | None) -> None:
        self._expected_share = None
        if previous is not None:
            self.async_set_updated_data(previous)

    async def _async_pause_poll(self, reason: Any) -> None:
        """拒绝/黑名单时停止自动轮询并推送告警。"""
        self._fast_until = 0.0
        self.update_interval = None
        await self._poll_guard.async_pause(reason)

    async def async_manual_refresh(self) -> None:
        """手动刷新：恢复轮询后再拉取一次。"""
        self._fast_until = 0.0
        self._poll_guard.reset()
        self.update_interval = self._idle_interval()
        await self.async_refresh()

    def _apply_next_interval(self) -> None:
        if self._poll_guard.paused:
            self.update_interval = None
        elif time.monotonic() < self._fast_until:
            self.update_interval = timedelta(seconds=FAST_POLL_INTERVAL_SECONDS)
        else:
            self.update_interval = self._idle_interval()

    def _headers(self) -> dict[str, str]:
        token = str(getattr(self.source_api, "token", "") or "").strip()
        if token.upper().startswith("ZD "):
            token = token[3:].strip()
        return {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "okhttp/4.8.1",
            "Accept-Encoding": "identity",
            "Authorization": f"ZD {token}",
        }

    async def _post(self, path: str, body: dict[str, Any], *, retry: bool = True) -> Any:
        token_getter = getattr(self.source_api, "token", "")
        if not token_getter:
            await self.source_api.async_login()
        try:
            async with self._session.post(
                f"{H5_API_BASE_URL}{path}",
                json=body,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            ) as response:
                raw = await response.text()
                try:
                    payload = json.loads(raw)
                except Exception as err:  # noqa: BLE001
                    if retry and response.status in (401, 403):
                        await self.source_api.async_login()
                        return await self._post(path, body, retry=False)
                    raise UpdateFailed(f"桩到家 H5 返回非 JSON (HTTP {response.status})") from err

                status = int(payload.get("status") or response.status)
                message = str(
                    payload.get("msg")
                    or payload.get("message")
                    or payload.get("error")
                    or f"HTTP {response.status}"
                )
                if response.status in (401, 403) and retry:
                    # Re-login through the original integration's single API client,
                    # which also persists the refreshed token to the same config entry.
                    await self.source_api.async_login()
                    return await self._post(path, body, retry=False)
                if response.status >= 400 or (status != 200 and payload.get("success") is not True):
                    raise UpdateFailed(f"桩到家 H5 请求失败: {message}")
                return payload.get("data")
        except UpdateFailed:
            raise
        except aiohttp.ClientError as err:
            raise UpdateFailed(f"无法连接桩到家 H5: {err}") from err
        except TimeoutError as err:
            raise UpdateFailed("桩到家 H5 请求超时") from err

    async def _safe_post(self, path: str, body: dict[str, Any], errors: dict[str, str], label: str) -> Any:
        try:
            return await self._post(path, body)
        except UpdateFailed as err:
            msg = str(err)
            if is_poll_blocked(msg):
                await self._async_pause_poll(msg)
                raise UpdateFailed(f"桩到家 H5 轮询已暂停: {msg}") from err
            # The H5 API answers "No message available" when a list query simply has no rows.
            if "No message available" in msg:
                return None
            errors[label] = msg
            _LOGGER.warning("桩到家 H5 接口 %s 拉取失败: %s", path, msg)
            return None

    @staticmethod
    def missing_share_setting_fields(detail: dict[str, Any]) -> list[str]:
        """Return human-readable missing fields that H5 requires before enabling sharing."""
        missing: list[str] = []
        if not str(detail.get("contactName") or "").strip():
            missing.append("联系人姓名")
        if not str(detail.get("contactPhone") or "").strip():
            missing.append("联系人电话")
        if not str(detail.get("elecSet") or "").strip():
            missing.append("电价")
        open_all_day = str(detail.get("openAllDay") or "")
        if not open_all_day:
            missing.append("开放时段")
        elif open_all_day != "Y":
            if not str(detail.get("openSection") or "").strip():
                missing.append("开放时段")
            if not str(detail.get("cyclicWay") or "").strip():
                missing.append("循环方式")
        if not str(detail.get("parkTactic") or "").strip():
            missing.append("停车策略")
        if not str(detail.get("communityTactic") or "").strip():
            missing.append("小区对外策略")
        return missing

    async def async_set_sharing(self, enabled: bool) -> None:
        """Turn pile sharing on/off via the new deviceShareApp endpoint.

        Piles migrated to the new 桩到家 platform keep their sharing config in a
        new table that only ``deviceShareApp`` reads/writes (verified by packet
        capture of the Alipay mini-program).  ``shareMode`` is ``SHARE`` when
        shared and ``SELF`` when self-use only.  The server rate-limits rapid
        toggles with "操作频繁,请稍后再试"; retry once after a short wait.
        """
        if self.share_enabled == enabled:
            return
        payload = {
            "deviceCode": self.pile_code,
            "shareMode": "SHARE" if enabled else "SELF",
            "deviceType": "CHARGE_POINT",
            "selfUseType": "LONG_TERM",
        }
        path = "/api/d1/deviceShareApp/deviceShareBasicInfo/updateShareMode"
        # 点击后立即切换卡片，再发请求；失败回滚，成功后的旧快照由
        # expected 窗口挡住，不等待控制接口和完整刷新返回。
        previous = self._apply_share_optimistic(enabled)
        try:
            try:
                await self._post(path, payload)
            except UpdateFailed as err:
                if "频繁" not in str(err):
                    raise
                _LOGGER.warning("切换共享被限流，20 秒后重试一次")
                await asyncio.sleep(20)
                await self._post(path, payload)
        except UpdateFailed as err:
            self._restore_share_optimistic(previous)
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
                raise HomeAssistantError(
                    f"桩到家拒绝访问，已暂停自动轮询: {err}"
                ) from err
            if "频繁" in str(err):
                raise HomeAssistantError(
                    "桩到家服务端限流（操作频繁），请一分钟后再试一次"
                ) from err
            raise HomeAssistantError(str(err)) from err
        self._start_fast_poll()

    async def async_set_share_setting(
        self,
        *,
        contact_name: str,
        contact_phone: str,
        electricity_price: float,
        open_all_day: bool = True,
        open_section: str = "00:00~23:59",
        cyclic_way: str = "01",
        park_tactic: str = "01",
        community_tactic: str = "01",
        enable: bool = False,
    ) -> None:
        """Save H5 share settings, optionally enabling sharing afterwards."""
        detail = await self._post(
            "/api/d1/aliMiniPro/pileShare/getSharePile",
            {"corpNo": self.corp_no, "pileCode": self.pile_code},
        )
        if not isinstance(detail, dict) or not detail:
            raise HomeAssistantError("桩到家未返回共享设置，无法保存")
        payload = dict(detail)
        payload["contactName"] = contact_name
        payload["contactPhone"] = contact_phone
        payload["elecSet"] = f"{electricity_price:g}"
        payload["openAllDay"] = "Y" if open_all_day else "N"
        payload["openSection"] = "00:00~23:59" if open_all_day else open_section
        payload["cyclicWay"] = cyclic_way
        payload["parkTactic"] = park_tactic
        payload["communityTactic"] = community_tactic
        try:
            await self._post("/api/d1/aliMiniPro/pileShare/updateSharePile", payload)
            if enable:
                payload["shareStatus"] = "02"
                payload["eleclShareProtocol"] = "Y"
                await self._post("/api/d1/aliMiniPro/pileShare/updateShareStatus", payload)
        except UpdateFailed as err:
            if is_poll_blocked(err):
                await self._async_pause_poll(err)
            raise HomeAssistantError(str(err)) from err
        self._start_fast_poll()

    async def _async_update_data(self) -> dict[str, Any]:
        if time.monotonic() >= self._fast_until and not self._poll_guard.paused:
            self.update_interval = self._idle_interval()
        errors: dict[str, str] = {}
        month = dt_util.now().strftime("%Y-%m")

        # --- Core data: pile + sharing setting ---
        page = await self._safe_post(
            "/api/d1/aliMiniPro/custpile/page",
            {"corpNo": self.corp_no, "pageSize": "100", "pageNum": "0"},
            errors,
            "pile",
        )
        pile: dict[str, Any] = {}
        for item in _content_list(page):
            if str(item.get("pileCode")) == str(self.pile_code):
                pile = item
                break

        share_setting = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/getSharePile",
            {"corpNo": self.corp_no, "pileCode": self.pile_code},
            errors,
            "share_setting",
        )
        if not isinstance(share_setting, dict):
            share_setting = {}

        # New platform sharing config (authoritative for migrated piles).
        share_dev = await self._safe_post(
            "/api/d1/deviceShareApp/deviceShareBasicInfo/findShareDevByCode",
            {"deviceCode": self.pile_code, "deviceType": "CHARGE_POINT"},
            errors,
            "share_dev",
        )
        if not isinstance(share_dev, dict):
            share_dev = {}

        if not pile and not share_setting:
            raise UpdateFailed("桩到家 H5 基础数据拉取失败: " + "; ".join(errors.values()))

        # --- Sharing stats ---
        stats = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/stats",
            {"masterPhone": self.phone, "chargeMonth": month, "pileCode": self.pile_code},
            errors,
            "share_stats",
        )
        stats = _content_list(stats)

        overall = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/stats",
            {
                "masterPhone": self.phone,
                "sharePhone": "",
                "pileCode": "",
                "chargeMonth": month,
                "isEveryDay": "N",
            },
            errors,
            "share_overall",
        )
        month_overall = _content_list(overall)[0] if _content_list(overall) else {}

        daily = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/stats",
            {
                "masterPhone": self.phone,
                "sharePhone": "",
                "pileCode": "",
                "chargeMonth": month,
                "isEveryDay": "Y",
            },
            errors,
            "share_daily",
        )
        month_daily = _content_list(daily)

        # --- Charging statistics / curve / peak-valley ---
        stat_body = {"userPhone": self.phone, "pileCodes": [self.pile_code]}
        charging_stats = await self._safe_post(
            "/api/d1/aliMiniPro/stats/pileOrderAppStats", stat_body, errors, "charging_stats"
        )
        if not isinstance(charging_stats, dict):
            charging_stats = {}
        curve = await self._safe_post(
            "/api/d1/aliMiniPro/stats/pileOrderAppCurve", stat_body, errors, "charging_curve"
        )
        if not isinstance(curve, dict):
            curve = {}
        peak_valley = await self._safe_post(
            "/api/d1/aliMiniPro/stats/peakValleyPre", stat_body, errors, "peak_valley"
        )
        if not isinstance(peak_valley, dict):
            peak_valley = {}

        # --- Messages ---
        notices = await self._safe_post(
            "/api/d1/aliMiniPro/warnmsg/page",
            {
                "corpNo": self.corp_no,
                "pileCode": "",
                "userPhone": self.phone,
                "warnTypeList": [],
                "status": "",
                "selectTime": "",
                "pageSize": 20,
                "pageNum": 0,
            },
            errors,
            "notices",
        )
        notice_list = _content_list(notices)
        notice_counts = await self._safe_post(
            "/api/d1/aliMiniPro/warnMsg/getCountInfo",
            {"corpNo": self.corp_no, "userPhone": self.phone, "pileCode": ""},
            errors,
            "notice_counts",
        )
        if not isinstance(notice_counts, dict):
            notice_counts = {}

        # --- Orders ---
        shared_records = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/findShareRecord",
            {
                "pageNum": 0,
                "pageSize": 20,
                "pileCode": self.pile_code,
                "chargeMonth": month,
                "orderStatus": "",
                "custPhone": "",
                "isShare": "Y",
            },
            errors,
            "shared_records",
        )
        shared_orders = _content_list(shared_records)
        # 接口按 pileCode 过滤后仍做一次本地兜底，只保留本桩订单
        if self.pile_code:
            shared_orders = [
                x for x in shared_orders
                if not x.get("pileCode") or str(x.get("pileCode")) == str(self.pile_code)
            ]

        month_records = await self._safe_post(
            "/api/d1/aliMiniPro/pileorder/monthRecord",
            {
                "pageNum": 0,
                "pageSize": 10,
                "custPhone": self.phone,
                "pileCode": self.pile_code,
                "chargeMonth": month,
                "pileType": "01",
                "custType": "",
                "selectFlag": "01",
            },
            errors,
            "month_records",
        )
        record_orders: list[dict[str, Any]] = []
        if isinstance(month_records, list):
            for block in month_records:
                if isinstance(block, dict):
                    orders = block.get("orders")
                    if isinstance(orders, list):
                        record_orders.extend(x for x in orders if isinstance(x, dict))
                    elif any(k in block for k in ("chargeVal", "orderNo", "pileName")):
                        record_orders.append(block)
        elif isinstance(month_records, dict):
            orders = month_records.get("orders")
            if isinstance(orders, list):
                record_orders.extend(x for x in orders if isinstance(x, dict))

        current_order = await self._safe_post(
            "/api/d1/aliMiniPro/pileorder/currentOrder",
            {
                "corpNo": self.corp_no,
                "pileCode": self.pile_code,
                "userPhone": self.phone,
                "gunPort": 1,
                "pileType": "01",
                "orderNo": "",
            },
            errors,
            "current_order",
        )
        if not isinstance(current_order, dict):
            current_order = {}

        # --- Shared users: whitelist + pending applications + master applications ---
        white = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/findWhitePage",
            {"corpNo": self.corp_no, "pileCode": self.pile_code, "pageNum": 0, "pageSize": 100},
            errors,
            "white_list",
        )
        white_list = _content_list(white)
        applications = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/findApplyPage",
            {
                "corpNo": self.corp_no,
                "pileCode": self.pile_code,
                "pageNum": 0,
                "pageSize": 100,
                "applicationStatus": "02",
                "isDel": "",
            },
            errors,
            "applications",
        )
        application_list = _content_list(applications)
        applications_approved = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/findApplyPage",
            {
                "corpNo": self.corp_no,
                "pileCode": self.pile_code,
                "pageNum": 0,
                "pageSize": 100,
                "applicationStatus": "03",
            },
            errors,
            "applications_approved",
        )
        approved_list = _content_list(applications_approved)
        applications_expired = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/findApplyPage",
            {
                "corpNo": self.corp_no,
                "pileCode": self.pile_code,
                "pageNum": 0,
                "pageSize": 100,
                "applicationStatus": "02",
                "isDel": "Y",
            },
            errors,
            "applications_expired",
        )
        expired_list = _content_list(applications_expired)
        applicants = await self._safe_post(
            "/api/d1/aliMiniPro/pileShare/findApplyByMaster",
            {"masterPhone": self.phone},
            errors,
            "applicants",
        )
        applicant_list = _content_list(applicants)

        # --- Green energy (optional personal-page stat) ---
        green = await self._safe_post(
            "/api/d1/aliMiniPro/greenenergy/stats",
            {"mobile": self.phone},
            errors,
            "green",
        )
        green_stats = _content_list(green)
        green_first = green_stats[0] if green_stats else (green if isinstance(green, dict) else {})

        result = {
            "pile": pile,
            "share_setting": share_setting,
            "share_dev": share_dev,
            "stats": stats,
            "month_overall": month_overall,
            "month_daily": month_daily,
            "charging_stats": charging_stats,
            "curve": curve,
            "peak_valley": peak_valley,
            "notices": notice_list,
            "notice_counts": notice_counts,
            "shared_orders": shared_orders,
            "month_record_orders": record_orders,
            "current_order": current_order,
            "white_list": white_list,
            "applications": application_list,
            "applications_approved": approved_list,
            "applications_expired": expired_list,
            "applicants": applicant_list,
            "green_stats": green_first,
            "month": month,
            "errors": errors,
            "updated_at": dt_util.now().isoformat(timespec="seconds"),
        }
        # 占位：在 return 前恢复状态与计算下一次间隔
        result = self._apply_expected_share(result)
        if self._poll_guard.paused:
            self._poll_guard.reset()
        self._apply_next_interval()
        return result

    # ---- Basic wrappers ----
    @property
    def pile(self) -> dict[str, Any]:
        return (self.data or {}).get("pile", {}) or {}

    @property
    def share_setting(self) -> dict[str, Any]:
        return (self.data or {}).get("share_setting", {}) or {}

    @property
    def share_dev(self) -> dict[str, Any]:
        return (self.data or {}).get("share_dev", {}) or {}

    @property
    def stats(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("stats", []) or []

    @property
    def month(self) -> str:
        return str((self.data or {}).get("month") or "")

    @property
    def updated_at(self) -> str | None:
        return (self.data or {}).get("updated_at")

    @property
    def errors(self) -> dict[str, str]:
        return (self.data or {}).get("errors", {}) or {}

    # ---- Sharing status ----
    @property
    def share_status_code(self) -> str:
        # The new deviceShareApp endpoint is authoritative for piles migrated to
        # the new platform: shareMode "SHARE" = shared, "SELF" = self-use only.
        # Fall back to the legacy custpile/getSharePile fields when unavailable.
        mode = str(self.share_dev.get("shareMode") or "")
        if mode:
            return "02" if mode == "SHARE" else "01"
        # custpile/page reflects the real shared state shown in the personal site
        # (and is updated by the App / mini-program).  getSharePile may return an
        # empty template with a default "01" even when sharing is enabled.
        code = str(self.pile.get("shareStatus") or "")
        if code:
            return code
        return str(self.share_setting.get("shareStatus") or "")

    @property
    def share_status_name(self) -> str:
        code = self.share_status_code
        if code:
            # getSharePile may be an empty template whose shareStatusName is a
            # stale "未共享"; when we are reading custpile/page, map locally.
            if self.pile.get("shareStatus"):
                return SHARE_STATUS_NAMES.get(code, code)
            name = self.share_setting.get("shareStatusName")
            if name:
                return str(name)
            return SHARE_STATUS_NAMES.get(code, code)
        return "未知"

    @property
    def share_enabled(self) -> bool:
        return self.share_status_code == "02"

    @property
    def share_status_source(self) -> str:
        if self.share_dev.get("shareMode"):
            return "deviceShareApp/findShareDevByCode"
        return "custpile/page" if self.pile.get("shareStatus") else "getSharePile"

    # ---- Sharing monthly stats ----
    @property
    def shared_month_energy(self) -> float:
        return round(sum(_as_float(x.get("chargeVal")) or 0.0 for x in self.stats), 3)

    @property
    def shared_month_fee(self) -> float:
        return round(sum(_as_float(x.get("actPayFee")) or 0.0 for x in self.stats), 2)

    @property
    def shared_month_count(self) -> int:
        return sum(int(_as_float(x.get("count")) or 0) for x in self.stats)

    @property
    def shared_month_duration_min(self) -> int:
        return sum(int(_as_float(x.get("chargelong")) or 0) for x in self.stats)

    @property
    def shared_month_last_day(self) -> str | None:
        days = sorted(str(x.get("chargeDay")) for x in self.stats if x.get("chargeDay"))
        return days[-1] if days else None

    @property
    def effective_share_setting(self) -> dict[str, Any]:
        """Merge new-platform deviceShareApp fields over the legacy template."""
        merged = dict(self.share_setting or {})
        normalized = _new_platform_share_settings(self.share_dev)
        for key, value in normalized.items():
            if value not in (None, "", [], {}):
                merged[key] = value
        if not merged.get("communityTactic") and self.share_dev.get("communityTactic"):
            merged["communityTactic"] = self.share_dev.get("communityTactic")
        return merged

    @property
    def share_detail_available(self) -> bool:
        dev = self.share_dev
        if dev and any(
            dev.get(k) not in (None, "", [], {})
            for k in (
                "shareMode", "shareStationName", "currentPrice",
                "communityTactic", "parkTactic", "deviceShareTimeSlotList",
            )
        ):
            return True
        legacy = self.share_setting or {}
        return any(
            str(legacy.get(k) or "").strip()
            for k in ("contactName", "contactPhone", "elecSet", "parkTactic", "communityTactic")
        )

    @property
    def raw_share_dev(self) -> dict[str, Any]:
        """Sanitized new-platform sharing config (never expose cust tokens)."""
        dev = self.share_dev or {}
        keys = (
            "deviceCode", "deviceType", "shareMode", "shareActive", "shareStationName",
            "communityName", "communityTactic", "province", "city", "county",
            "stationAddress", "parkSpace", "parkTactic", "parkTracticDesc",
            "currentPrice", "priceType", "currentPriceDetail", "customizeList",
            "alwaysPowerOnEnable", "scanShareModeEnable", "reserveShareModeEnable",
            "lastModifiedWhen",
        )
        return {k: dev.get(k) for k in keys if k in dev}

    # ---- Sharing setting summary ----
    @property
    def share_setting_summary(self) -> str:
        setting = self.effective_share_setting
        # Some accounts receive an empty template from getSharePile even though
        # sharing is configured and enabled.  Prefer the actual pile state then.
        if not setting or not any(
            str(setting.get(k) or "").strip()
            for k in ("contactName", "contactPhone", "elecSet", "parkTactic", "communityTactic")
        ):
            dev = self.share_dev
            if dev.get("shareStationName"):
                return "已配置（新平台）"
            if self.share_enabled:
                return "共享中"
            if not setting:
                return "未获取"
            return "未配置"
        if self.missing_share_setting_fields(setting):
            return "未配置"
        if str(setting.get("openAllDay") or "") == "Y":
            return "全天开放"
        return str(setting.get("openSection") or "时段未设置")

    # ---- Messages ----
    @property
    def notices(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("notices", []) or []

    @property
    def notice_counts(self) -> dict[str, Any]:
        return (self.data or {}).get("notice_counts", {}) or {}

    @property
    def unread_count(self) -> int | None:
        counts = self.notice_counts
        for key in ("total", "unReadCount", "unreadCount", "noReadCount"):
            value = _as_float(counts.get(key))
            if value is not None:
                return int(value)
        unread = sum(1 for n in self.notices if str(n.get("status")) == "01")
        return unread if self.notices else None

    @property
    def latest_notice(self) -> dict[str, Any]:
        notices = self.notices
        return notices[0] if notices else {}

    # ---- Charging stats ----
    @property
    def charging_stats(self) -> dict[str, Any]:
        return (self.data or {}).get("charging_stats", {}) or {}

    @property
    def charging_total_energy(self) -> float | None:
        value = _as_float(self.charging_stats.get("allChargeVal"))
        return round(value, 3) if value is not None else None

    # ---- Orders ----
    @property
    def shared_orders(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("shared_orders", []) or []

    @property
    def month_record_orders(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("month_record_orders", []) or []

    @property
    def current_order(self) -> dict[str, Any]:
        return (self.data or {}).get("current_order", {}) or {}

    # ---- Users ----
    @property
    def white_list(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("white_list", []) or []

    @property
    def applications(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("applications", []) or []

    @property
    def applications_approved(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("applications_approved", []) or []

    @property
    def applications_expired(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("applications_expired", []) or []

    @property
    def applicants(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("applicants", []) or []

    # ---- Green energy ----
    @property
    def green_stats(self) -> dict[str, Any]:
        return (self.data or {}).get("green_stats", {}) or {}
