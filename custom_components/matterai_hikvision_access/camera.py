"""Cámara del terminal (stream RTSP)."""

from __future__ import annotations

from urllib.parse import quote

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.ffmpeg import async_get_image
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HikConfigEntry
from .api import HikError, host_only
from .const import (
    CONF_CAMERA,
    CONF_CHANNEL,
    CONF_RTSP_PORT,
    DEFAULT_CHANNEL,
    DEFAULT_RTSP_PORT,
)
from .coordinator import HikCoordinator
from .entity import device_info

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: HikConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Cámara, si está activada en las opciones."""
    if not entry.options.get(CONF_CAMERA, True):
        return
    async_add_entities([HikCamera(entry.runtime_data)])


class HikCamera(Camera):
    """Stream RTSP del terminal; la foto sale por ISAPI y, si no, del stream."""

    _attr_has_entity_name = True
    _attr_translation_key = "camara"
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, coordinator: HikCoordinator) -> None:
        """Arma la cámara."""
        super().__init__()
        self._coordinator = coordinator
        entry = coordinator.config_entry
        port = int(entry.options.get(CONF_RTSP_PORT, DEFAULT_RTSP_PORT))
        self._channel = int(entry.options.get(CONF_CHANNEL, DEFAULT_CHANNEL))
        user = quote(entry.data[CONF_USERNAME], safe="")
        password = quote(entry.data[CONF_PASSWORD], safe="")
        self._rtsp = (
            f"rtsp://{user}:{password}@{host_only(coordinator.client.host)}:{port}/Streaming/Channels/{self._channel}"
        )
        self._no_picture = False
        self._attr_unique_id = f"{coordinator.serial}_camara"
        self._attr_device_info = device_info(coordinator)

    async def stream_source(self) -> str | None:
        """URL RTSP."""
        return self._rtsp

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        """Foto."""
        if not self._no_picture:
            try:
                return await self._coordinator.client.snapshot(self._channel)
            except HikError as err:
                # si el modelo no tiene foto por ISAPI no se la vuelve a pedir (cada pedido ocupa al terminal)
                if "404" in str(err) or "notSupport" in err.sub:
                    self._no_picture = True
        return await async_get_image(self.hass, self._rtsp, width=width, height=height)
