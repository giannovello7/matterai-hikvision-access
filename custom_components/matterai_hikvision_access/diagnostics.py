"""Diagnóstico descargable (Ajustes → Dispositivos → MatterAI Hikvision Access → ⋮ → Descargar diagnóstico)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import HikConfigEntry

REDACT = {CONF_PASSWORD, CONF_USERNAME, "serialNumber", "macAddress"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: HikConfigEntry) -> dict[str, Any]:
    """Equipo, opciones, estado del coordinador y últimos errores."""
    coordinator = entry.runtime_data
    return {
        "entrada": {"data": async_redact_data(dict(entry.data), REDACT), "options": dict(entry.options)},
        "equipo": async_redact_data(dict(coordinator.info), REDACT),
        "ultima_actualizacion_ok": coordinator.last_update_success,
        "intervalo_s": coordinator.update_interval.total_seconds() if coordinator.update_interval else None,
        "fallas_seguidas": coordinator.fails,
        "diagnostico": coordinator.diag,
        "ultimo_acceso": coordinator.last_access,
    }
