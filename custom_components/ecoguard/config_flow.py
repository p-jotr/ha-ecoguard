"""Config, reauth and options flows for EcoGuard Curves."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .api import EcoGuardApi, EcoGuardAuthError, EcoGuardError
from .const import (
    CONF_DOMAIN_CODE,
    CONF_METER_INFO,
    CONF_METERS,
    CONF_NODE_ID,
    CONF_OCCUPATION,
    CONF_PRICES,
    DOMAIN,
    UTILITY_LABELS,
)
from .prices import parse_prices

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema({
    vol.Required(CONF_USERNAME): str,
    vol.Required(CONF_PASSWORD): str,
    vol.Required(CONF_DOMAIN_CODE): str,
})


class DomainNotFound(Exception):
    """Login worked but the account lists several domains and none matches."""


def _label(m: dict[str, Any], missing: bool = False) -> str:
    parts = [m["name"], UTILITY_LABELS.get(m["utility"], m["utility"])]
    if m.get("serial"):
        parts.append(str(m["serial"]))
    return " · ".join(parts) + (" (no longer reported)" if missing else "")


def _meter_schema(meters: list[dict], missing: list[dict]) -> vol.Schema:
    opts = [SelectOptionDict(value=m["key"], label=_label(m)) for m in meters]
    opts += [SelectOptionDict(value=m["key"], label=_label(m, True)) for m in missing]
    return vol.Schema({
        vol.Required(CONF_METERS): SelectSelector(
            SelectSelectorConfig(options=opts, multiple=True, mode=SelectSelectorMode.LIST)),
        vol.Optional(CONF_PRICES): TextSelector(),
    })


def _validate_meters(user_input: dict[str, Any]) -> dict[str, str]:
    if not user_input.get(CONF_METERS):
        return {CONF_METERS: "no_meter_selected"}
    try:
        parse_prices(user_input.get(CONF_PRICES))
    except ValueError:
        return {CONF_PRICES: "bad_prices"}
    return {}


async def _login(hass, username: str, password: str, domain: str, *, new: bool) -> tuple[dict, list[dict]]:
    """Log in, resolve the canonical domain code and list meters."""
    api = EcoGuardApi(async_get_clientsession(hass), username, password, domain, unproven_domain=new)
    user = await api.user()
    codes = [d.get("Code") for d in user.get("Domains") or [] if d.get("Code")]
    match = [c for c in codes if c.lower() == domain.lower()]
    if match:
        code = match[0]
    elif len(codes) <= 1:
        code = codes[0] if codes else domain
    else:
        raise DomainNotFound
    meters = await api.meters(code)
    data = {
        CONF_USERNAME: username,
        CONF_PASSWORD: password,
        CONF_DOMAIN_CODE: code,
        CONF_NODE_ID: int(user["NodeID"]),
        CONF_OCCUPATION: user.get("OccupationDate"),
        "object_number": user.get("ObjectNumber"),
    }
    return data, meters


def _error(err: Exception) -> str:
    if isinstance(err, EcoGuardAuthError):
        return "invalid_auth"
    if isinstance(err, DomainNotFound):
        return "domain_not_found"
    if isinstance(err, EcoGuardError):
        return "cannot_connect"
    _LOGGER.exception("Unexpected error talking to EcoGuard")
    return "unknown"


class EcoGuardConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 3

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._meters: list[dict] = []

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> EcoGuardOptionsFlow:
        return EcoGuardOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            domain = user_input[CONF_DOMAIN_CODE].replace(" ", "")
            try:
                self._data, self._meters = await _login(
                    self.hass, user_input[CONF_USERNAME].strip(), user_input[CONF_PASSWORD], domain, new=True)
            except Exception as err:  # noqa: BLE001 - mapped to a form error
                errors["base"] = _error(err)
            else:
                await self.async_set_unique_id(f"{self._data[CONF_DOMAIN_CODE].lower()}_{self._data[CONF_NODE_ID]}")
                self._abort_if_unique_id_configured()
                if not self._meters:
                    return self.async_abort(reason="no_meters")
                return await self.async_step_meters()
            shown = {k: v for k, v in user_input.items() if k != CONF_PASSWORD}
        else:
            shown = {}
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, shown))

    async def async_step_meters(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_meters(user_input)
            if not errors:
                return self.async_create_entry(
                    title=f"EcoGuard {self._data['object_number'] or self._data[CONF_DOMAIN_CODE]}",
                    data=self._data,
                    options={CONF_METERS: user_input[CONF_METERS],
                             CONF_PRICES: user_input.get(CONF_PRICES, ""),
                             CONF_METER_INFO: {m["key"]: m for m in self._meters}})
        suggested = user_input or {CONF_METERS: [m["key"] for m in self._meters]}
        return self.async_show_form(
            step_id="meters", errors=errors,
            data_schema=self.add_suggested_values_to_schema(_meter_schema(self._meters, []), suggested))

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            d = entry.data
            try:
                await _login(self.hass, d[CONF_USERNAME], user_input[CONF_PASSWORD], d[CONF_DOMAIN_CODE], new=False)
            except Exception as err:  # noqa: BLE001
                errors["base"] = _error(err)
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]})
        return self.async_show_form(
            step_id="reauth_confirm", errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"username": entry.data[CONF_USERNAME]})


class EcoGuardOptionsFlow(OptionsFlowWithReload):
    """Meter selection and electricity price."""

    def __init__(self) -> None:
        self._meters: list[dict] | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        stored: dict[str, dict] = entry.options.get(CONF_METER_INFO, {})
        if self._meters is None:  # fetch once per flow, reuse on submit
            d = entry.data
            api = EcoGuardApi(async_get_clientsession(self.hass), d[CONF_USERNAME], d[CONF_PASSWORD], d[CONF_DOMAIN_CODE])
            try:
                self._meters = await api.meters(d[CONF_DOMAIN_CODE])
            except EcoGuardError as err:
                _LOGGER.info("Could not refresh the meter list, using the stored one: %s", err)
                self._meters = list(stored.values())
        current = {m["key"] for m in self._meters}
        selected = entry.options.get(CONF_METERS, [])
        missing = [stored[k] for k in selected if k not in current and k in stored]

        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_meters(user_input)
            if not errors:
                info = {**stored, **{m["key"]: m for m in self._meters}}
                return self.async_create_entry(data={
                    CONF_METERS: [k for k in user_input[CONF_METERS] if k in info],
                    CONF_PRICES: user_input.get(CONF_PRICES, ""),
                    CONF_METER_INFO: info})
        suggested = user_input or {CONF_METERS: selected, CONF_PRICES: entry.options.get(CONF_PRICES, "")}
        return self.async_show_form(
            step_id="init", errors=errors,
            data_schema=self.add_suggested_values_to_schema(_meter_schema(self._meters, missing), suggested))
