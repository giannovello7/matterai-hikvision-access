"""Botón «Abrir puerta», uno por puerta."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikConfigEntry
from .api import HikError
from .const import CONF_DOORS, DEFAULT_DOORS
from .coordinator import HikCoordinator
from .entity import HikEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: HikConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Un botón por puerta."""
    coordinator = entry.runtime_data
    doors = int(entry.options.get(CONF_DOORS, DEFAULT_DOORS))
    async_add_entities(HikOpenDoor(coordinator, n, doors) for n in range(1, doors + 1))


class HikOpenDoor(HikEntity, ButtonEntity):
    """Abre la puerta."""

    def __init__(self, coordinator: HikCoordinator, door: int, total: int) -> None:
        """Arma el botón."""
        super().__init__(coordinator, f"abrir_{door}")
        self._door = door
        if total == 1:
            self._attr_translation_key = "abrir"
        else:
            self._attr_translation_key = "abrir_n"
            self._attr_translation_placeholders = {"puerta": str(door)}

    @property
    def available(self) -> bool:
        """Siempre se puede intentar abrir, aunque la última consulta de eventos haya fallado."""
        return True

    async def async_press(self) -> None:
        """Pulso al relé."""
        try:
            await self.coordinator.client.open_door(self._door)
        except HikError as err:
            raise HomeAssistantError(f"No se pudo abrir la puerta: {err}") from err
