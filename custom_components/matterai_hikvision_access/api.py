"""Cliente ISAPI (HTTP local con autenticación digest) para terminales de acceso Hikvision."""

from __future__ import annotations

from datetime import datetime
import json
import logging
import time
from typing import Any
import xml.etree.ElementTree as ET

import httpx

from .const import EVENT_ALLOWED, EVENT_OTHER, MAX_PAGES, METHOD, MINOR, PAGE_SIZE

_LOGGER = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0, connect=8.0)


class HikError(Exception):
    """Error al hablar con el terminal."""


class HikConnectionError(HikError):
    """El terminal no responde."""


class HikAuthError(HikError):
    """Usuario o clave incorrectos."""


def clean_host(host: str) -> str:
    """Saca el esquema y las barras finales: '192.168.0.13' o '192.168.0.13:8080'."""
    host = host.strip()
    for prefix in ("http://", "https://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix) :]
    return host.strip("/")


def host_only(host: str) -> str:
    """Host sin el puerto HTTP (para armar la URL RTSP)."""
    host = clean_host(host)
    if host.startswith("["):  # IPv6 entre corchetes
        return host.split("]")[0] + "]"
    return host.split(":")[0]


def iso(dt: datetime) -> str:
    """Fecha con zona horaria y sin microsegundos. Sin zona el terminal responde 400 badJsonContent."""
    if dt.tzinfo is None:
        raise ValueError("la fecha tiene que tener zona horaria")
    return dt.replace(microsecond=0).isoformat()


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def classify(ev: dict[str, Any]) -> dict[str, Any]:
    """Evento del terminal -> evento normalizado (texto, tipo y método en español)."""
    minor = ev.get("minor")
    try:
        minor = int(minor)
    except (TypeError, ValueError):
        minor = None
    person = bool(ev.get("name") or ev.get("employeeNoString"))
    known = MINOR.get(minor) if minor is not None else None
    if known:
        text, kind = known
    elif person:
        text, kind = "Acceso", EVENT_ALLOWED
    else:
        text, kind = f"Evento {minor}", EVENT_OTHER
    mode = ev.get("currentVerifyMode")
    serial = ev.get("serialNo")
    try:
        serial = int(serial)
    except (TypeError, ValueError):
        serial = None
    return {
        "hora": ev.get("time"),
        "nombre": ev.get("name") or None,
        "legajo": ev.get("employeeNoString") or None,
        "tarjeta": ev.get("cardNo") or None,
        "metodo": METHOD.get(mode, mode) if mode else None,
        "evento": text,
        "tipo": kind,
        "permitido": kind == EVENT_ALLOWED,
        "persona": person,
        "puerta": ev.get("doorNo"),
        "minor": minor,
        "serie": serial,
    }


class HikClient:
    """Acceso al terminal por ISAPI."""

    def __init__(self, client: httpx.AsyncClient, host: str, username: str, password: str) -> None:
        """Arma el cliente."""
        self._client = client
        self.host = clean_host(host)
        self._username = username
        self._password = password
        self._base = f"http://{self.host}"

    async def _request(
        self, method: str, path: str, *, content: str | bytes | None = None, headers: dict | None = None
    ) -> httpx.Response:
        try:
            resp = await self._client.request(
                method,
                self._base + path,
                content=content,
                headers=headers,
                # DigestAuth nuevo en cada pedido: httpx reusa el nonce anterior y el terminal lo toma
                # como un login fallido; con varios seguidos bloquea la IP de Home Assistant.
                auth=httpx.DigestAuth(self._username, self._password),
                timeout=TIMEOUT,
            )
        except (httpx.TimeoutException, httpx.TransportError) as err:
            raise HikConnectionError(f"{self.host}: {err}") from err
        if resp.status_code == 401:
            raise HikAuthError("usuario o clave incorrectos")
        if resp.status_code >= 400:
            raise HikError(f"{method} {path}: HTTP {resp.status_code} {resp.text[:200]}")
        return resp

    async def device_info(self) -> dict[str, str]:
        """Modelo, serie, firmware, MAC y nombre del equipo."""
        resp = await self._request("GET", "/ISAPI/System/deviceInfo")
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as err:
            raise HikError(f"deviceInfo inválido: {err}") from err
        info = {_strip_ns(el.tag): (el.text or "").strip() for el in root}
        if not info.get("serialNumber"):
            raise HikError("deviceInfo sin número de serie")
        return info

    async def open_door(self, door: int = 1) -> None:
        """Abre la puerta (pulso del relé)."""
        await self._request(
            "PUT",
            f"/ISAPI/AccessControl/RemoteControl/door/{int(door)}",
            content="<RemoteControlDoor><cmd>open</cmd></RemoteControlDoor>",
            headers={"Content-Type": "application/xml"},
        )

    async def snapshot(self, channel: int) -> bytes:
        """Foto de la cámara."""
        resp = await self._request("GET", f"/ISAPI/Streaming/channels/{int(channel)}/picture")
        return resp.content

    async def _events_page(self, start: str, end: str, pos: int, max_results: int) -> dict[str, Any]:
        body = {
            "AcsEventCond": {
                "searchID": str(int(time.time() * 1000)),
                "searchResultPosition": pos,
                "maxResults": max_results,
                "major": 5,
                "minor": 0,
                "startTime": start,
                "endTime": end,
            }
        }
        resp = await self._request(
            "POST",
            "/ISAPI/AccessControl/AcsEvent?format=json",
            content=json.dumps(body),
            headers={"Content-Type": "application/json"},
        )
        try:
            data = resp.json()
        except ValueError as err:
            raise HikError(f"respuesta de eventos inválida: {err}") from err
        return data.get("AcsEvent") or {}

    async def events(
        self, start: datetime, end: datetime, max_pages: int = MAX_PAGES
    ) -> tuple[list[dict[str, Any]], bool]:
        """Todos los eventos crudos entre dos fechas (con zona). Devuelve (eventos, truncado)."""
        s, e = iso(start), iso(end)
        out: list[dict[str, Any]] = []
        pos = 0
        for _ in range(max_pages):
            page = await self._events_page(s, e, pos, PAGE_SIZE)
            items = page.get("InfoList") or []
            out.extend(items)
            pos += len(items)
            if page.get("responseStatusStrg") != "MORE" or not items:
                return out, False
        return out, True
