"""Coordinador: consulta el terminal cada pocos segundos y detecta los eventos nuevos."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import HikAuthError, HikClient, HikError, classify
from .const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FIRST_WINDOW_S,
    FUTURE_S,
    MAX_WINDOW_S,
    NAMES_REFRESH_S,
    OVERLAP_S,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
BUS_EVENT = f"{DOMAIN}_evento"
AUTH_BACKOFF_S = 60


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return dt_util.parse_datetime(str(value))
    except ValueError:
        return None


def _key(ev: dict[str, Any]) -> Any:
    if ev.get("serie") is not None:
        return ev["serie"]
    return (ev.get("hora"), ev.get("minor"), ev.get("legajo"), ev.get("tarjeta"))


class HikCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Un coordinador por terminal."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: HikClient, info: dict[str, str]) -> None:
        """Arma el coordinador."""
        seconds = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(seconds=max(2, seconds)),
        )
        self._interval = self.update_interval
        self.config_entry = entry
        self.client = client
        self.info = info
        self.serial = info["serialNumber"]
        self._store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._last_serial: int | None = None
        self._last_time: datetime | None = None
        self._last_ok: datetime | None = None
        self._recent: deque = deque(maxlen=500)
        self._batch = 0
        self.last_access: dict[str, Any] | None = None
        self._names: dict[str, str] = {}
        self._names_at: float | None = None  # monotonic de la última lectura
        self._missing: dict[str, float] = {}  # legajo sin nombre -> cuándo se buscó

    def invalidate_names(self) -> None:
        """Se cambiaron personas: el próximo evento relee los nombres."""
        self._names_at = None

    async def async_names(self, legajos: set[str] | None = None) -> dict[str, str]:
        """Mapa legajo -> nombre. Se relee cada 10 min o si aparece un legajo desconocido."""
        now = time.monotonic()
        stale = self._names_at is None or now - self._names_at > NAMES_REFRESH_S
        unknown = {
            str(x)
            for x in (legajos or set())
            if str(x) not in self._names and now - self._missing.get(str(x), -NAMES_REFRESH_S - 1) > NAMES_REFRESH_S
        }
        if stale or unknown:
            try:
                users = await self.client.users()
            except HikError as err:
                _LOGGER.debug("No se pudieron leer los nombres de las personas: %s", err)
                self._names_at = now  # no insistir en cada consulta; se reintenta en 10 min
            else:
                self._names = {
                    str(u.get("employeeNo")): u["name"] for u in users if u.get("employeeNo") and u.get("name")
                }
                self._names_at = now
            for x in unknown:
                if x not in self._names:
                    self._missing[x] = now
        return self._names

    async def async_load(self) -> None:
        """Lee lo que se guardó antes del reinicio (último evento visto y último acceso)."""
        data = await self._store.async_load() or {}
        self._last_serial = data.get("last_serial")
        self._last_time = _parse_time(data.get("last_time"))
        self.last_access = data.get("last_access")

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {
                "last_serial": self._last_serial,
                "last_time": self._last_time.isoformat() if self._last_time else None,
                "last_access": self.last_access,
            },
            5,
        )

    def _is_new(self, ev: dict[str, Any], when: datetime | None) -> bool:
        if _key(ev) in self._recent:
            return False
        serial = ev.get("serie")
        if self._last_serial is None:
            return True
        if serial is not None and serial > self._last_serial:
            return True
        # el contador de serie vuelve a empezar si se resetea el terminal: ahí manda la hora
        return bool(when and self._last_time and when > self._last_time)

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.now()
        if self._last_ok is None:
            start = now - timedelta(seconds=FIRST_WINDOW_S)
        else:
            start = max(self._last_ok - timedelta(seconds=OVERLAP_S), now - timedelta(seconds=MAX_WINDOW_S))
        end = now + timedelta(seconds=FUTURE_S)
        try:
            raw, _ = await self.client.events(start, end, max_pages=20)
        except HikAuthError as err:
            # el terminal bloquea la IP después de varios logins fallidos: no insistir cada 5 s
            self.update_interval = timedelta(seconds=AUTH_BACKOFF_S)
            raise UpdateFailed(
                f"el terminal rechazó el usuario o la clave ({err}). Si la clave es correcta, la IP puede "
                f"estar bloqueada por intentos fallidos: se reintenta cada {AUTH_BACKOFF_S} s"
            ) from err
        except HikError as err:
            raise UpdateFailed(str(err)) from err
        self.update_interval = self._interval
        self._last_ok = now

        first_time = self._last_serial is None and self._last_time is None
        legajos = {str(r["employeeNoString"]) for r in raw if r.get("employeeNoString") and not r.get("name")}
        names = await self.async_names(legajos)
        events = [classify(r, names) for r in raw]
        timed = [(ev, _parse_time(ev.get("hora"))) for ev in events]
        timed.sort(key=lambda p: (p[1] or now, p[0].get("serie") or 0))

        new: list[dict[str, Any]] = []
        for ev, when in timed:
            if not self._is_new(ev, when):
                continue
            self._recent.append(_key(ev))
            if ev.get("serie") is not None:
                self._last_serial = ev["serie"]
            if when and (self._last_time is None or when > self._last_time):
                self._last_time = when
            if ev["persona"]:
                self.last_access = ev
            new.append(ev)

        if new:
            self._save()
        if first_time:
            # primera vez sin historial: lo que ya estaba en el terminal no se toma como nuevo
            new = []
        for ev in new:
            self.hass.bus.async_fire(BUS_EVENT, {"serie_terminal": self.serial, **ev})

        self._batch += 1
        return {"batch": self._batch, "new": new}
