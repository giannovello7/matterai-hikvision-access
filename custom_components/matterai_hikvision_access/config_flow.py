"""Alta de terminales desde la interfaz."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, selector
import voluptuous as vol

from . import api
from .api import HikAuthError, HikClient, HikError, clean_host, host_only
from .const import (
    CONF_CAMERA,
    CONF_CHANNEL,
    CONF_DOORS,
    CONF_RTSP_PORT,
    CONF_SCAN_INTERVAL,
    DEFAULT_CHANNEL,
    DEFAULT_DOORS,
    DEFAULT_RTSP_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


async def _validate(hass: HomeAssistant, host: str, user: str, password: str) -> dict[str, str]:
    http = api.create_client(hass)
    try:
        return await HikClient(http, host, user, password).device_info()
    finally:
        await http.aclose()


def _user_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            vol.Required(CONF_USERNAME, default=defaults.get(CONF_USERNAME, "admin")): str,
            vol.Required(CONF_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
        }
    )


class HikAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow: host, usuario y clave. Se valida con deviceInfo; unique id = serie."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Primer paso."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = clean_host(user_input[CONF_HOST])
            try:
                info = await _validate(self.hass, host, user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
            except HikAuthError:
                errors["base"] = "invalid_auth"
            except HikError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info["serialNumber"])
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                title = info.get("deviceName") or info.get("model") or host
                if title.lower() in ("access control terminal", ""):
                    title = f"{info.get('model', 'Terminal')} {host}"
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_HOST: host,
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )
        return self.async_show_form(step_id="user", data_schema=_user_schema(user_input or {}), errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """La clave cambió en el terminal."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pide usuario y clave de nuevo."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = await _validate(
                    self.hass, entry.data[CONF_HOST], user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
            except HikAuthError:
                errors["base"] = "invalid_auth"
            except HikError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info["serialNumber"])
                self._abort_if_unique_id_mismatch(reason="otro_terminal")
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=entry.data.get(CONF_USERNAME, "admin")): str,
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"host": entry.data[CONF_HOST]},
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Cambiar la IP (o el usuario y la clave) de un terminal ya agregado."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = clean_host(user_input[CONF_HOST])
            user = user_input[CONF_USERNAME]
            # clave vacía = se deja la que estaba
            password = user_input.get(CONF_PASSWORD) or entry.data[CONF_PASSWORD]
            try:
                info = await _validate(self.hass, host, user, password)
            except HikAuthError:
                errors["base"] = "invalid_auth"
            except HikError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info["serialNumber"])
                self._abort_if_unique_id_mismatch(reason="otro_terminal")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_USERNAME: user, CONF_PASSWORD: password}
                )
        defaults = user_input or entry.data
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
                    vol.Required(CONF_USERNAME, default=defaults.get(CONF_USERNAME, "admin")): str,
                    vol.Optional(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"host": entry.data[CONF_HOST]},
        )

    async def async_step_dhcp(self, discovery_info: Any) -> ConfigFlowResult:
        """El router le dio otra IP a un terminal ya agregado: se actualiza sola (se reconoce por la MAC)."""
        mac = dr.format_mac(discovery_info.macaddress)
        ip = discovery_info.ip
        registry = dr.async_get(self.hass)
        for entry in self._async_current_entries(include_ignore=False):
            devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
            if not any((dr.CONNECTION_NETWORK_MAC, mac) in d.connections for d in devices):
                continue
            current = clean_host(entry.data[CONF_HOST])
            if host_only(current) == ip:
                return self.async_abort(reason="already_configured")
            # si el terminal usaba otro puerto HTTP se conserva
            port = current[len(host_only(current)) :]
            new_host = f"{ip}{port}" if port.startswith(":") else ip
            _LOGGER.info("Terminal %s: la IP cambió de %s a %s", entry.title, current, new_host)
            self.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_HOST: new_host})
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason="ip_actualizada")
        return self.async_abort(reason="no_es_terminal")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Opciones."""
        return HikAccessOptionsFlow()


class HikAccessOptionsFlow(OptionsFlow):
    """Intervalo de consulta, puertas y cámara."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Único paso."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL, default=o.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=2, max=300, step=1, unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX
                        )
                    ),
                    vol.Required(CONF_DOORS, default=o.get(CONF_DOORS, DEFAULT_DOORS)): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=1, max=4, step=1, mode=selector.NumberSelectorMode.BOX)
                    ),
                    vol.Required(CONF_CAMERA, default=o.get(CONF_CAMERA, True)): bool,
                    vol.Required(
                        CONF_RTSP_PORT, default=o.get(CONF_RTSP_PORT, DEFAULT_RTSP_PORT)
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=1, max=65535, step=1, mode=selector.NumberSelectorMode.BOX)
                    ),
                    vol.Required(CONF_CHANNEL, default=o.get(CONF_CHANNEL, DEFAULT_CHANNEL)): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=101, max=9999, step=1, mode=selector.NumberSelectorMode.BOX)
                    ),
                }
            ),
        )
