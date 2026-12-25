"""Config + options flow for EcoGuard."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict, SelectSelector, SelectSelectorConfig, SelectSelectorMode, TextSelector,
)

from .api import EcoGuardApi, EcoGuardAuthError, EcoGuardError
from .const import CONF_DOMAIN_CODE, CONF_METERS, CONF_NODE_ID, CONF_OCCUPATION, CONF_PRICES, DOMAIN, UTILITY_NAMES
from .prices import parse_prices

SCHEMA = vol.Schema({
    vol.Required(CONF_USERNAME): str,
    vol.Required(CONF_PASSWORD): str,
    vol.Required(CONF_DOMAIN_CODE): str,
})


def _meter_schema(meters: list[dict], selected: list[str], prices: str) -> vol.Schema:
    opts = [SelectOptionDict(value=str(m["id"]),
                             label=f"{m['name']} ({UTILITY_NAMES.get(m['utility'], m['utility'])}, mätare {m['serial']})")
            for m in meters]
    return vol.Schema({
        vol.Required(CONF_METERS, default=selected): SelectSelector(
            SelectSelectorConfig(options=opts, multiple=True, mode=SelectSelectorMode.LIST)),
        vol.Optional(CONF_PRICES, description={"suggested_value": prices}): TextSelector(),
    })


def _check_prices(text: str | None) -> bool:
    try:
        parse_prices(text)
    except ValueError:
        return False
    return True


class EcoGuardConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._meters: list[dict] = []

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> EcoGuardOptionsFlow:
        return EcoGuardOptionsFlow()

    async def _validate(self, data: dict[str, Any]) -> dict[str, Any]:
        domain = data[CONF_DOMAIN_CODE].replace(" ", "")
        api = EcoGuardApi(async_get_clientsession(self.hass), data[CONF_USERNAME], data[CONF_PASSWORD], domain)
        u = await api.user()
        codes = [d["Code"] for d in u.get("Domains") or []]
        code = codes[0] if codes else domain
        self._meters = await api.meters(code)
        return {
            CONF_USERNAME: data[CONF_USERNAME],
            CONF_PASSWORD: data[CONF_PASSWORD],
            CONF_DOMAIN_CODE: code,
            CONF_NODE_ID: int(u["NodeID"]),
            CONF_OCCUPATION: u.get("OccupationDate"),
            "object_number": u.get("ObjectNumber"),
        }

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._data = await self._validate(user_input)
            except EcoGuardAuthError:
                errors["base"] = "invalid_auth"
            except (EcoGuardError, KeyError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{self._data[CONF_DOMAIN_CODE].lower()}_{self._data[CONF_NODE_ID]}")
                self._abort_if_unique_id_configured()
                if not self._meters:
                    return self.async_abort(reason="no_meters")
                return await self.async_step_meters()
        return self.async_show_form(step_id="user", data_schema=SCHEMA, errors=errors)

    async def async_step_meters(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_METERS):
                errors[CONF_METERS] = "no_meter_selected"
            elif not _check_prices(user_input.get(CONF_PRICES)):
                errors[CONF_PRICES] = "bad_prices"
            else:
                return self.async_create_entry(
                    title=f"EcoGuard {self._data['object_number']}", data=self._data,
                    options={CONF_METERS: user_input[CONF_METERS], CONF_PRICES: user_input.get(CONF_PRICES, ""),
                             "meter_info": {str(m["id"]): m for m in self._meters}})
        return self.async_show_form(step_id="meters", errors=errors, data_schema=_meter_schema(
            self._meters, [str(m["id"]) for m in self._meters], ""))

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            try:
                await self._validate({**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]})
            except EcoGuardAuthError:
                errors["base"] = "invalid_auth"
            except (EcoGuardError, KeyError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]})
        return self.async_show_form(step_id="reauth_confirm",
                                    data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}), errors=errors)


class EcoGuardOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        d = entry.data
        api = EcoGuardApi(async_get_clientsession(self.hass), d[CONF_USERNAME], d[CONF_PASSWORD], d[CONF_DOMAIN_CODE])
        try:
            meters = await api.meters(d[CONF_DOMAIN_CODE])  # pick up new meters
        except (EcoGuardError, EcoGuardAuthError):
            meters = list(entry.options.get("meter_info", {}).values())
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_METERS):
                errors[CONF_METERS] = "no_meter_selected"
            elif not _check_prices(user_input.get(CONF_PRICES)):
                errors[CONF_PRICES] = "bad_prices"
            else:
                return self.async_create_entry(data={
                    CONF_METERS: user_input[CONF_METERS], CONF_PRICES: user_input.get(CONF_PRICES, ""),
                    "meter_info": {str(m["id"]): m for m in meters}})
        return self.async_show_form(step_id="init", errors=errors, data_schema=_meter_schema(
            meters, entry.options.get(CONF_METERS, []), entry.options.get(CONF_PRICES, "")))
