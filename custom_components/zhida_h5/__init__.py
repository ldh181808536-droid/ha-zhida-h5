"""Home Assistant integration for 桩到家 H5 personal site, sharing the Zhida token."""

from __future__ import annotations

import json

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
            interesting = (
                "pileCode", "pileNo", "shareStatus", "shareStatusName",
                "contactName", "contactPhone", "elecSet", "openAllDay",
                "openSection", "cyclicWay", "parkTactic", "communityTactic",
                "masterPhone", "userPhone", "pileCustShareEntity", "isSharePile",
            )
            native_paths = [
                "/api/d1/app/custpile/pileInfo",
                "/api/d1/app/pileShare/getSharePile",
                "/api/d1/app/custpile/getSharePile",
                "/api/d1/app/custpile/shareInfo",
                "/api/d1/app/pileShare/shareInfo",
                "/api/d1/app/custpile/sharePileInfo",
                "/api/d1/app/custpile/pileShareInfo",
                "/api/d1/app/pileShare/getSharePileDetail",
                "/api/d1/aliMiniPro/pileShare/getSharePile",
            ]
            body = {"corpNo": coordinator.corp_no, "pileCode": coordinator.pile_code}
            for path in native_paths:
                try:
                    _, payload = await coordinator.source_api._raw_request(path, body)
                    data = payload.get("data")
                    if isinstance(data, dict):
                        out["app:" + path] = {k: data.get(k) for k in interesting if k in data}
                        if path.endswith("pileInfo"):
                            out["app:" + path]["_share_keys"] = {
                                k: v for k, v in data.items()
                                if any(x in k.lower() for x in ("share", "contact", "elecset", "openall", "opensec", "park", "community"))
                            }
                    else:
                        out["app:" + path] = data
                except Exception as err:  # noqa: BLE001
                    out["app:" + path] = "ERR " + str(err)[:120]
            for extra in (
                {"userPhone": coordinator.phone},
                {"masterPhone": coordinator.phone},
                {"sharePhone": coordinator.phone},
                {"userPhone": coordinator.phone, "masterPhone": coordinator.phone, "sharePhone": coordinator.phone},
            ):
                try:
                    d = await coordinator._post(
                        "/api/d1/aliMiniPro/pileShare/getSharePile",
                        {"corpNo": coordinator.corp_no, "pileCode": coordinator.pile_code, **extra},
                    )
                    out["h5+" + ",".join(extra.keys())] = {
                        k: d.get(k) for k in interesting if k in d
                    } if isinstance(d, dict) else d
                except Exception as err:  # noqa: BLE001
                    out["h5+" + ",".join(extra.keys())] = "ERR " + str(err)[:120]
            extra_reads = (
                ("custInfo", "/api/d1/aliMiniPro/cust/custInfo", {"userPhone": coordinator.phone}),
                ("pileInfo", "/api/d1/aliMiniPro/pile/info", {"pileCode": coordinator.pile_code}),
                (
                    "shareBasicInfo",
                    "/api/d1/webRequest/device/getSharePileBasicInfo",
                    {"deviceCode": coordinator.pile_code, "deviceType": "CHARGE_POINT"},
                ),
                (
                    "sharePriceTime",
                    "/api/d1/webRequest/device/getSharePriceTime",
                    {"deviceCode": coordinator.pile_code, "deviceType": "CHARGE_POINT"},
                ),
                (
                    "shareTimeSlot",
                    "/api/d1/webRequest/device/findTimeSlotByDeviceCode",
                    {"deviceCode": coordinator.pile_code, "deviceType": "CHARGE_POINT"},
                ),
            )
            for label, path, body in extra_reads:
                try:
                    out["read:" + label] = await coordinator._post(path, body)
                except Exception as err:  # noqa: BLE001
                    out["read:" + label] = "ERR " + str(err)[:200]
            return out

        hass.services.async_register(
            DOMAIN,
            "probe_share",
            _async_probe_share,
            schema=vol.Schema({}),
            supports_response=SupportsResponse.ONLY,
        )
    if not hass.services.has_service(DOMAIN, "debug_post"):
        async def _async_debug_post(call: ServiceCall) -> dict:
            path = str(call.data.get("path") or "")
            body = dict(call.data.get("body") or {})
            target = str(call.data.get("target") or "h5")
            try:
                if target == "hc":
                    import aiohttp
                    from .const import API_TIMEOUT
                    async with coordinator._session.post(
                        f"https://homecharge.shzhida.com{path}",
                        json=body,
                        headers=coordinator._headers(),
                        timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                    ) as resp:
                        txt = await resp.text()
                        try:
                            return {"ok": True, "status": resp.status, "data": json.loads(txt)}
                        except Exception:
                            return {"ok": True, "status": resp.status, "text": txt[:200]}
                if target == "login07":
                    import aiohttp
                    from .const import API_TIMEOUT, H5_API_BASE_URL
                    from custom_components.zhida_charger.api import _encrypt_password
                    out = []
                    for i, extra in enumerate([
                        {"userPhone": coordinator.source_api.phone, "userPassword": _encrypt_password(coordinator.source_api._password)},
                        {"userPhone": coordinator.source_api.phone, "userPassword": _encrypt_password(coordinator.source_api._password), "authCode": "", "encryptedData": "", "deviceNo": "01"},
                    ], 1):
                        body_login = {"corpNo": coordinator.corp_no, "loginType": "07"}
                        body_login.update(extra)
                        async with coordinator._session.post(f"{H5_API_BASE_URL}/api/login", json=body_login, headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "okhttp/4.8.1"}, timeout=aiohttp.ClientTimeout(total=API_TIMEOUT)) as resp:
                            try:
                                po = await resp.json(content_type=None)
                            except Exception:
                                po = {"raw": (await resp.text())[:150]}
                        d = (po or {}).get("data") if isinstance(po, dict) else None
                        meta = {"status": (po or {}).get("status"), "msg": (po or {}).get("msg") or (po or {}).get("message")}
                        if isinstance(d, dict):
                            token = str(d.get("aliAccessToken") or "")
                            if token:
                                import base64 as _b64
                                try:
                                    seg = token.strip().split(" ")[-1].split(".")[1]; seg += "=" * (-len(seg) % 4)
                                    claims = json.loads(_b64.urlsafe_b64decode(seg))
                                    meta["claims"] = claims.get("sub")
                                    meta["len"] = len(token)
                                except Exception as exc:
                                    meta["decode_err"] = str(exc)[:60]
                        out.append(meta)
                    return {"ok": True, "meta": out}
                if target == "getdoc":
                    import aiohttp
                    from .const import API_TIMEOUT, H5_API_BASE_URL
                    async with coordinator._session.get(
                        f"{H5_API_BASE_URL}{path}",
                        headers={**coordinator._headers(), "Accept": "*/*"},
                        timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                    ) as resp:
                        text = await resp.text()
                        status = resp.status
                    hits = []
                    try:
                        doc = json.loads(text)
                        paths = doc.get("paths") or {}
                        hits = [k for k in paths if any(w in k.lower() for w in ("share", "pile", "cust"))]
                        return {"ok": True, "status": status, "count": len(paths), "hits": hits, "title": doc.get("info")}
                    except Exception:
                        return {"ok": True, "status": status, "text": text[:500]}
                if target == "inspect":
                    import base64 as _b64
                    tok = str(getattr(coordinator.source_api, "token", "") or "")
                    seg = tok.strip().split(" ")[-1].split(".")[1]
                    seg += "=" * (-len(seg) % 4)
                    claims = json.loads(_b64.urlsafe_b64decode(seg))
                    return {"ok": True, "meta": {"len": len(tok), "keys": sorted(claims), "claims": claims}}
                if target == "app":
                    _, payload = await coordinator.source_api._raw_request(path, body)
                    return {"ok": True, "data": payload}
                if target == "ali":
                    import aiohttp
                    from .const import API_TIMEOUT, H5_API_BASE_URL
                    from custom_components.zhida_charger.api import _encrypt_password
                    login_body = {
                        "corpNo": coordinator.corp_no,
                        "userPhone": coordinator.source_api.phone,
                        "userPassword": _encrypt_password(coordinator.source_api._password),
                        "loginType": "SZAPP",
                    }
                    async with coordinator._session.post(
                        f"{H5_API_BASE_URL}/api/login",
                        json=login_body,
                        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "okhttp/4.8.1"},
                        timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                    ) as resp:
                        login_payload = await resp.json(content_type=None)
                    login_data = (login_payload or {}).get("data") or {}
                    ali_token = str(login_data.get("aliAccessToken") or "")
                    if not ali_token:
                        return {"ok": False, "error": "login has no aliAccessToken", "keys": sorted(login_data)}
                    def _jwt_claims(tok: str) -> dict:
                        try:
                            import base64 as _b64
                            seg = tok.strip().split(" ")[-1].split(".")[1]
                            seg += "=" * (-len(seg) % 4)
                            obj = json.loads(_b64.urlsafe_b64decode(seg))
                            return {k: v for k, v in obj.items() if k in ("exp", "phone", "userPhone", "loginType", "sub", "userId", "custNo", "aliUserId")}
                        except Exception as exc:  # noqa: BLE001
                            return {"err": str(exc)[:80]}
                    return {"ok": True, "meta": {
                        "access_len": len(str(login_data.get("accessToken") or "")),
                        "ali_len": len(ali_token),
                        "same": str(login_data.get("accessToken") or "") == ali_token,
                        "access_claims": _jwt_claims(str(login_data.get("accessToken") or "")),
                        "ali_claims": _jwt_claims(ali_token),
                    }, "data": {"status": login_payload.get("status"), "msg": login_payload.get("msg")}}
                    async with coordinator._session.post(
                        f"{H5_API_BASE_URL}{path}",
                        json=body,
                        headers={
                            "Content-Type": "application/json; charset=utf-8",
                            "User-Agent": "okhttp/4.8.1",
                            "Accept-Encoding": "identity",
                            "Authorization": ali_token,
                        },
                        timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                    ) as resp:
                        payload = await resp.json(content_type=None)
                    return {"ok": True, "data": payload}
                data = await coordinator._post(path, body)
                return {"ok": True, "data": data}
            except Exception as err:  # noqa: BLE001
                return {"ok": False, "error": str(err)}

        hass.services.async_register(
            DOMAIN,
            "debug_post",
            _async_debug_post,
            schema=vol.Schema(
                {
                    vol.Required("path"): str,
                    vol.Optional("body", default={}): dict,
                    vol.Optional("target", default="h5"): str,
                }
            ),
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
