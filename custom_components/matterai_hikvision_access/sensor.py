"""Sensores «Último acceso» y «Hora del último acceso»."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HikConfigEntry
from .entity import HikEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: HikConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Sensores del terminal."""
    coordinator = entry.runtime_data
    async_add_entities(
        [HikLastAccess(coordinator, "ultimo_acceso"), HikLastAccessTime(coordinator, "hora_ultimo_acceso")]
    )


class _Base(HikEntity, SensorEntity):
    @property
    def available(self) -> bool:
        # el último acceso conocido se sigue mostrando aunque el terminal no responda
        return True

    @property
    def _last(self) -> dict[str, Any] | None:
        return self.coordinator.last_access


class HikLastAccess(_Base):
    """Nombre de la última persona que pasó (o intentó)."""

    _attr_translation_key = "ultimo_acceso"

    @property
    def native_value(self) -> str | None:
        """Nombre, o el legajo si el terminal no manda nombre."""
        last = self._last
        if not last:
            return None
        return last.get("nombre") or last.get("legajo")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Hora, método, permitido, legajo y tarjeta."""
        last = self._last
        if not last:
            return None
        return {
            "hora": last.get("hora"),
            "metodo": last.get("metodo"),
            "permitido": last.get("permitido"),
            "legajo": last.get("legajo"),
            "tarjeta": last.get("tarjeta"),
            "asistencia": last.get("asistencia"),
            "estado_asistencia": last.get("estado_asistencia"),
            "etiqueta_asistencia": last.get("etiqueta_asistencia"),
            "evento": last.get("evento"),
            "puerta": last.get("puerta"),
        }


class HikLastAccessTime(_Base):
    """Hora del último acceso."""

    _attr_translation_key = "hora_ultimo_acceso"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Hora del evento."""
        last = self._last
        if not last or not last.get("hora"):
            return None
        try:
            return dt_util.parse_datetime(last["hora"])
        except ValueError:
            return None
