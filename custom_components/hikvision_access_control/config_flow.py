"""Config flow."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME

from .api import AccessClient, ApiError, AuthError
from .const import (
    CONF_EVENT_SOURCE, CONF_HTTPS, CONF_SDK_PORT, CONF_SHOW_CARD_DESCRIPTION,
    DEFAULT_PORT, DEFAULT_SDK_PORT, DEFAULT_SHOW_CARD_DESCRIPTION, DOMAIN,
)
from .sdk_stream import SDK_DIR, sdk_supported


class HikAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HikAccessOptionsFlow()

    async def _check(self, data: dict[str, Any]) -> tuple[dict | None, str | None]:
        client = AccessClient(data[CONF_HOST], data[CONF_PORT], data[CONF_USERNAME],
                              data[CONF_PASSWORD], data.get(CONF_HTTPS, False))
        try:
            info = await client.device_info()
            await client.load_capabilities()
            if not client.supports_users:  # not an access-control capable device
                return None, "cannot_connect"
            return info, None
        except AuthError:
            return None, "invalid_auth"
        except ApiError:
            return None, "cannot_connect"
        finally:
            await client.close()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            info, err = await self._check(user_input)
            if info:
                await self.async_set_unique_id(info.get("serialNumber") or user_input[CONF_HOST])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=info.get("deviceName") or user_input[CONF_HOST], data=user_input)
            errors["base"] = err or "cannot_connect"
        schema = vol.Schema({
            vol.Required(CONF_HOST): str,
            vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
            vol.Required(CONF_USERNAME, default="admin"): str,
            vol.Required(CONF_PASSWORD): str,
            vol.Required(CONF_HTTPS, default=False): bool,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            info, err = await self._check({**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]})
            if info:
                return self.async_update_reload_and_abort(
                    entry, data={**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]})
            errors["base"] = err or "cannot_connect"
        return self.async_show_form(
            step_id="reauth_confirm", errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}))


class HikAccessOptionsFlow(OptionsFlow):
    """Event catalog: choose which events are forwarded and rename them."""

    def __init__(self) -> None:
        self._code: str | None = None

    @property
    def _catalog(self):
        return self.hass.data[DOMAIN][self.config_entry.entry_id].catalog

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["source", "sensors", "forward", "rename"])

    async def async_step_sensors(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        return self.async_show_form(step_id="sensors", data_schema=vol.Schema({
            vol.Required(CONF_SHOW_CARD_DESCRIPTION, default=self.config_entry.options.get(
                CONF_SHOW_CARD_DESCRIPTION, DEFAULT_SHOW_CARD_DESCRIPTION)): bool,
        }))

    async def async_step_source(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_EVENT_SOURCE] == "sdk" and not sdk_supported():
                errors["base"] = "sdk_unsupported"
            elif user_input[CONF_EVENT_SOURCE] == "sdk" and not (SDK_DIR / "libhcnetsdk.so").is_file():
                errors["base"] = "sdk_missing"
            else:
                return self.async_create_entry(data={**self.config_entry.options, **user_input})
        options = self.config_entry.options
        values = user_input or options
        return self.async_show_form(step_id="source", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_EVENT_SOURCE, default=values.get(CONF_EVENT_SOURCE, "isapi")):
                vol.In({"isapi": "ISAPI", "sdk": "SDK"}),
            vol.Required(CONF_SDK_PORT, default=values.get(CONF_SDK_PORT, DEFAULT_SDK_PORT)):
                vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        }))

    def _labels(self) -> dict[str, str]:
        cat = self._catalog
        return {c: cat.label(c) for c in sorted(cat.entries, key=lambda c: -cat.entries[c]["seen"])}

    async def async_step_forward(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._catalog.set_forwarded(set(user_input["events"]))
            return self.async_create_entry(data=self.config_entry.options)
        cat = self._catalog
        if not cat.entries:
            return self.async_abort(reason="no_events")
        default = [c for c, e in cat.entries.items() if e["forward"]]
        return self.async_show_form(step_id="forward", data_schema=vol.Schema(
            {vol.Required("events", default=default): cv.multi_select(self._labels())}))

    async def async_step_rename(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._code = user_input["event"]
            return await self.async_step_rename_edit()
        if not self._catalog.entries:
            return self.async_abort(reason="no_events")
        return self.async_show_form(step_id="rename", data_schema=vol.Schema(
            {vol.Required("event"): vol.In(self._labels())}))

    async def async_step_rename_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._catalog.entries[self._code]
        if user_input is not None:
            self._catalog.update(self._code, user_input["name"], user_input["forward"])
            return self.async_create_entry(data=self.config_entry.options)
        return self.async_show_form(
            step_id="rename_edit", description_placeholders={"code": self._code, "original": entry["default_name"]},
            data_schema=vol.Schema({
                vol.Required("name", default=entry["name"]): str,
                vol.Required("forward", default=entry["forward"]): bool,
            }))