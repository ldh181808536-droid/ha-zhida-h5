"""Config flow for Zhida H5 Share."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_CORP_NO,
    CONF_PHONE,
    CONF_PILE_CODE,
    CONF_PILE_NAME,
    CONF_SOURCE_ENTRY_ID,
    DEFAULT_CORP_NO,
    DOMAIN,
    SOURCE_DOMAIN,
)


class ZhidaH5ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create a companion entry bound to an existing zhida_charger entry."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entries = self.hass.config_entries.async_entries(SOURCE_DOMAIN)
        if not entries:
            return self.async_abort(reason="no_zhida_charger")

        entry = entries[0]
        unique_id = f"{DOMAIN}_{entry.data.get(CONF_PILE_CODE, entry.entry_id)}"
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(
                title=f"桩到家 · {entry.data.get(CONF_PILE_NAME) or entry.data.get(CONF_PILE_CODE)}",
                data={
                    CONF_SOURCE_ENTRY_ID: entry.entry_id,
                    CONF_PILE_CODE: entry.data.get(CONF_PILE_CODE, ""),
                    CONF_CORP_NO: entry.data.get(CONF_CORP_NO, DEFAULT_CORP_NO),
                    CONF_PHONE: entry.data.get(CONF_PHONE, ""),
                    CONF_PILE_NAME: entry.data.get(CONF_PILE_NAME, ""),
                },
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({}),
            description_placeholders={
                "pile": str(entry.data.get(CONF_PILE_NAME) or entry.data.get(CONF_PILE_CODE))
            },
        )