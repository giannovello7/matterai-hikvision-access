"""Entidad de evento «Acceso»: dispara en cada evento nuevo del terminal."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikConfigEntry
from .const import EVENT_TYPES
from .entity import HikEntity

PARALLEL_UPDATES = 0

ATTRS = (
    "nombre",
    "legajo",
    "tarjeta",
    "metodo",
    "asistencia",
    "estado_asistencia",
    "etiqueta_asistencia",
    "hora",
    "evento",
    "puerta",
    "minor",
    "serie",
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HikConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Evento de acceso."""
    async_add_entities([HikAccessEvent(entry.runtime_data, "acceso")])


class HikAccessEvent(HikEntity, EventEntity):
    """Tipos: permitido, rechazado y puerta."""

    _attr_translation_key = "acceso"
    _attr_event_types = EVENT_TYPES
    _last_batch = 0

    async def async_added_to_hass(self) -> None:
        """No dispara lo que ya pasó antes de crear la entidad."""
        await super().async_added_to_hass()
        if self.coordinator.data:
            self._last_batch = self.coordinator.data["batch"]

    @callback
    def _handle_coordinator_update(self) -> None:
        data = self.coordinator.data
        # si la consulta falla HA avisa igual a las entidades, con los datos anteriores: no repetir
        if not data or data["batch"] == self._last_batch:
            super()._handle_coordinator_update()
            return
        self._last_batch = data["batch"]
        fired = False
        for ev in data["new"]:
            if ev["tipo"] not in EVENT_TYPES:
                continue
            self._trigger_event(ev["tipo"], {k: ev.get(k) for k in ATTRS})
            self.async_write_ha_state()
            fired = True
        if not fired:
            super()._handle_coordinator_update()
