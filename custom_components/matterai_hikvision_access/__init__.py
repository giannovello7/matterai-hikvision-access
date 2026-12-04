"""MatterAI Hikvision Access: terminales de acceso Hikvision por ISAPI local."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any

from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .api import HikAuthError, HikClient, HikError, classify
from .const import (
    ATTR_CONFIG_ENTRY,
    ATTR_FROM,
    ATTR_TO,
    BRAND_URL,
    DOMAIN,
    FRONTEND_URL,
    SERVICE_SEARCH,
    VERSION,
)
from .coordinator import HikCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type HikConfigEntry = ConfigEntry[HikCoordinator]

SEARCH_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Required(ATTR_FROM): cv.datetime,
        vol.Required(ATTR_TO): cv.datetime,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Servicio, comando websocket y card de registro (se carga sola, sin recursos a mano)."""
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                FRONTEND_URL,
                str(Path(__file__).parent / "frontend" / "matterai-hik-cards.js"),
                cache_headers=False,
            ),
            # logo de MatterAI para el encabezado de la card
            StaticPathConfig(BRAND_URL, str(Path(__file__).parent / "brand"), cache_headers=True),
        ]
    )
    frontend.add_extra_js_url(hass, f"{FRONTEND_URL}?v={VERSION}")

    async def search(call: ServiceCall) -> ServiceResponse:
        return await _async_search(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEARCH,
        search,
        schema=SEARCH_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    websocket_api.async_register_command(hass, ws_terminals)
    return True


def _loaded_entries(hass: HomeAssistant) -> list[HikConfigEntry]:
    return [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt_util.get_default_time_zone())
    return value


async def _async_search(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    entries = _loaded_entries(hass)
    entry_id = call.data.get(ATTR_CONFIG_ENTRY)
    if entry_id:
        entry = next((e for e in entries if e.entry_id == entry_id), None)
        if entry is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="terminal_desconocido",
            )
    elif len(entries) == 1:
        entry = entries[0]
    else:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="elegir_terminal",
        )

    start = _aware(call.data[ATTR_FROM])
    end = _aware(call.data[ATTR_TO])
    if end <= start:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="rango_invalido",
        )

    coordinator: HikCoordinator = entry.runtime_data
    try:
        raw, truncated = await coordinator.client.events(start, end)
    except HikError as err:
        raise HomeAssistantError(f"El terminal no respondió: {err}") from err

    events = [classify(r) for r in raw]
    events.sort(key=lambda e: (e.get("hora") or "", e.get("serie") or 0), reverse=True)
    return {
        "terminal": entry.title,
        "config_entry": entry.entry_id,
        "desde": start.isoformat(),
        "hasta": end.isoformat(),
        "total": len(events),
        "truncado": truncated,
        "eventos": events,
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/terminales"})
@callback
def ws_terminals(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Lista de terminales cargados, para el selector de la card."""
    connection.send_result(
        msg["id"],
        [
            {
                "config_entry": e.entry_id,
                "titulo": e.title,
                "modelo": e.runtime_data.info.get("model"),
                "serie": e.runtime_data.serial,
            }
            for e in _loaded_entries(hass)
        ],
    )


async def async_setup_entry(hass: HomeAssistant, entry: HikConfigEntry) -> bool:
    """Conecta con el terminal y arma las entidades."""
    client = HikClient(
        get_async_client(hass, verify_ssl=False),
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    try:
        info = await client.device_info()
    except HikAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except HikError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = HikCoordinator(hass, entry, client, info)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: HikConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HikConfigEntry) -> bool:
    """Descarga el terminal."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
