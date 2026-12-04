"""Sensor «Online» (si el terminal responde)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikConfigEntry
from .entity import HikEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: HikConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Sensor de conexión."""
    async_add_entities([HikOnline(entry.runtime_data, "online")])


class HikOnline(HikEntity, BinarySensorEntity):
    """Encendido mientras la última consulta al terminal anduvo."""

    _attr_translation_key = "online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Siempre disponible: justamente informa si el terminal responde."""
        return True

    @property
    def is_on(self) -> bool:
        """Responde o no."""
        return self.coordinator.last_update_success
