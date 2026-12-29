"""Coordinator for Zhida H5 Share."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import aiohttp
import json
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    API_TIMEOUT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    H5_API_BASE_URL,
    SHARE_STATUS_NAMES,
)

_LOGGER = logging.getLogger(__name__)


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
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self.source_api = source_api
        self._session = session
        self.pile_code = pile_code
        self.corp_no = corp_no
        self.phone = phone
        self.pile_name = name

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

    async def _async_update_data(self) -> dict[str, Any]:
        page = await self._post(
            "/api/d1/aliMiniPro/custpile/page",
            {"corpNo": self.corp_no, "pageSize": "100", "pageNum": "0"},
        )
        content = page.get("content") if isinstance(page, dict) else page
        pile: dict[str, Any] = {}
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and str(item.get("pileCode")) == str(self.pile_code):
                    pile = item
                    break

        month = dt_util.now().strftime("%Y-%m")
        stats = await self._post(
            "/api/d1/aliMiniPro/pileShare/stats",
            {"masterPhone": self.phone, "chargeMonth": month, "pileCode": self.pile_code},
        )
        if not isinstance(stats, list):
            stats = []
        stats = [x for x in stats if isinstance(x, dict)]

        return {
            "pile": pile,
            "stats": stats,
            "month": month,
            "updated_at": dt_util.now().isoformat(timespec="seconds"),
        }

    @property
    def pile(self) -> dict[str, Any]:
        return (self.data or {}).get("pile", {}) or {}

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
    def share_status_code(self) -> str:
        return str(self.pile.get("shareStatus") or "")

    @property
    def share_status_name(self) -> str:
        code = self.share_status_code
        if code:
            return SHARE_STATUS_NAMES.get(code, code)
        return "未知"

    @property
    def share_enabled(self) -> bool:
        return bool(self.pile.get("isSharePile"))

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


def _as_float(value: Any) -> float | None:
    if value in (None, "", "--"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None