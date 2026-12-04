"""Base de las entidades: todas cuelgan del dispositivo del terminal."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import HikCoordinator


def device_info(coordinator: HikCoordinator) -> DeviceInfo:
    """Dispositivo con modelo, serie y firmware."""
    info = coordinator.info
    firmware = info.get("firmwareVersion")
    if firmware and info.get("firmwareReleasedDate"):
        firmware = f"{firmware} {info['firmwareReleasedDate']}"
    dev = DeviceInfo(
        identifiers={(DOMAIN, coordinator.serial)},
        manufacturer=MANUFACTURER,
        model=info.get("model"),
        serial_number=coordinator.serial,
        sw_version=firmware,
        hw_version=info.get("hardwareVersion") or None,
        name=coordinator.config_entry.title,
        configuration_url=f"http://{coordinator.client.host}",
    )
    if info.get("macAddress"):
        dev["connections"] = {(CONNECTION_NETWORK_MAC, info["macAddress"].lower())}
    return dev


class HikEntity(CoordinatorEntity[HikCoordinator]):
    """Entidad de un terminal."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HikCoordinator, key: str) -> None:
        """Arma la entidad."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.serial}_{key}"
        self._attr_device_info = device_info(coordinator)
