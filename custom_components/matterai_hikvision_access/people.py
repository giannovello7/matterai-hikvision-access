"""Servicios para administrar las personas del terminal (sólo administradores de Home Assistant)."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Awaitable, Callable
from datetime import datetime
import io
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .api import HikError
from .const import ATTR_CONFIG_ENTRY, CONF_CHANNEL, CONF_DOORS, DEFAULT_CHANNEL, DEFAULT_DOORS, DOMAIN

_LOGGER = logging.getLogger(__name__)

DEFAULT_BEGIN = "2020-01-01T00:00:00"
DEFAULT_END = "2037-12-31T23:59:59"
FACE_MAX_BYTES = 200 * 1024
USER_TYPES = ["normal", "visitor", "blackList"]

LEGAJO = vol.All(cv.string, vol.Strip, vol.Length(min=1, max=32))
BASE = {vol.Optional(ATTR_CONFIG_ENTRY): cv.string}


def resolve_entry(hass: HomeAssistant, entry_id: str | None) -> ConfigEntry:
    """Terminal pedido; si no se indica y hay uno solo, ése."""
    entries = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]
    if entry_id:
        entry = next((e for e in entries if e.entry_id == entry_id), None)
        if entry is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="terminal_desconocido")
        return entry
    if len(entries) == 1:
        return entries[0]
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="elegir_terminal")


def _local(value: datetime | None, default: str) -> str:
    """Fecha para el terminal: hora local sin zona (timeType local)."""
    if value is None:
        return default
    if value.tzinfo is not None:
        from homeassistant.util import dt as dt_util  # noqa: PLC0415

        value = dt_util.as_local(value)
    return value.replace(tzinfo=None, microsecond=0).isoformat()


def person(user: dict[str, Any], cards: list[str]) -> dict[str, Any]:
    """UserInfo del terminal -> persona en español."""
    valid = user.get("Valid") or {}
    return {
        "legajo": str(user.get("employeeNo", "")),
        "nombre": user.get("name") or "",
        "tipo": user.get("userType") or "normal",
        "administrador": bool(user.get("localUIRight")),
        "habilitado": valid.get("enable", True) is not False,
        "desde": valid.get("beginTime"),
        "hasta": valid.get("endTime"),
        "tarjetas": cards,
        "rostros": int(user.get("numOfFace") or 0),
        "huellas": int(user.get("numOfFP") or 0),
        "puertas": user.get("doorRight") or "",
    }


def _shrink_jpeg(data: bytes) -> bytes:
    """Achica la foto a JPEG < 200 KB (lo que acepta el terminal). Corre en un hilo."""
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415
    except ImportError as err:  # Pillow viene con Home Assistant; por las dudas
        raise HomeAssistantError("La foto pesa más de 200 KB y no se pudo achicar") from err
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    for side, quality in ((1024, 85), (800, 80), (640, 75), (480, 70), (360, 65)):
        copy = img.copy()
        copy.thumbnail((side, side))
        out = io.BytesIO()
        copy.save(out, "JPEG", quality=quality)
        if out.tell() <= FACE_MAX_BYTES:
            return out.getvalue()
    raise HomeAssistantError("No se pudo achicar la foto a menos de 200 KB")


async def _admin(hass: HomeAssistant, call: ServiceCall) -> None:
    """Sólo administradores (las automatizaciones y scripts no tienen usuario y pasan)."""
    if not call.context.user_id:
        return
    user = await hass.auth.async_get_user(call.context.user_id)
    if user is None or not user.is_admin:
        raise Unauthorized(context=call.context)


def async_register(hass: HomeAssistant) -> None:
    """Registra los servicios de personas."""

    def handler(
        func: Callable[[ConfigEntry, ServiceCall], Awaitable[ServiceResponse]],
    ) -> Callable[[ServiceCall], Awaitable[ServiceResponse]]:
        async def run(call: ServiceCall) -> ServiceResponse:
            await _admin(hass, call)
            entry = resolve_entry(hass, call.data.get(ATTR_CONFIG_ENTRY))
            try:
                return await func(entry, call)
            except HikError as err:
                raise HomeAssistantError(f"El terminal respondió: {err}") from err

        return run

    def client(entry: ConfigEntry):
        return entry.runtime_data.client

    async def list_people(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        users = await client(entry).users()
        cards: dict[str, list[str]] = {}
        try:
            for c in await client(entry).cards():
                cards.setdefault(str(c.get("employeeNo", "")), []).append(str(c.get("cardNo", "")))
        except HikError as err:  # sin tarjetas o firmware sin búsqueda: la lista igual sirve
            _LOGGER.debug("No se pudieron leer las tarjetas: %s", err)
        people = [person(u, cards.get(str(u.get("employeeNo", "")), [])) for u in users]
        people.sort(key=lambda p: (p["nombre"].lower(), p["legajo"]))
        return {"terminal": entry.title, "total": len(people), "personas": people}

    async def save_person(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        legajo = call.data["legajo"]
        hik = client(entry)
        existing = next((u for u in await hik.users() if str(u.get("employeeNo")) == legajo), None)
        doors = int(entry.options.get(CONF_DOORS, DEFAULT_DOORS))
        if existing:
            # se parte de lo que ya tiene el terminal y se cambia sólo lo pedido
            user = {k: v for k, v in existing.items() if not k.startswith("numOf")}
        else:
            user = {
                "employeeNo": legajo,
                "userType": "normal",
                "localUIRight": False,
                "Valid": {"enable": True, "beginTime": DEFAULT_BEGIN, "endTime": DEFAULT_END, "timeType": "local"},
                "doorRight": ",".join(str(n) for n in range(1, doors + 1)),
                "RightPlan": [{"doorNo": n, "planTemplateNo": "1"} for n in range(1, doors + 1)],
            }
        if "nombre" in call.data:
            user["name"] = call.data["nombre"]
        elif not existing:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="falta_nombre")
        if "tipo" in call.data:
            user["userType"] = call.data["tipo"]
        if "administrador" in call.data:
            user["localUIRight"] = call.data["administrador"]
        valid = dict(user.get("Valid") or {})
        valid.setdefault("timeType", "local")
        if "habilitado" in call.data:
            valid["enable"] = call.data["habilitado"]
        if "desde" in call.data:
            valid["beginTime"] = _local(call.data["desde"], DEFAULT_BEGIN)
        if "hasta" in call.data:
            valid["endTime"] = _local(call.data["hasta"], DEFAULT_END)
        valid.setdefault("beginTime", DEFAULT_BEGIN)
        valid.setdefault("endTime", DEFAULT_END)
        if valid["endTime"] <= valid["beginTime"]:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="rango_invalido")
        user["Valid"] = valid
        await hik.save_user(user, exists=existing is not None)
        entry.runtime_data.invalidate_names()
        if call.data.get("tarjeta"):
            await hik.add_card(legajo, call.data["tarjeta"])
        return {"legajo": legajo, "resultado": "modificada" if existing else "alta"}

    async def delete_person(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        await client(entry).delete_user(call.data["legajo"])
        entry.runtime_data.invalidate_names()
        return None

    async def add_card(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        await client(entry).add_card(call.data["legajo"], call.data["tarjeta"])
        return None

    async def delete_card(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        await client(entry).delete_card(call.data["tarjeta"])
        return None

    async def set_face(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        hik = client(entry)
        if call.data.get("desde_camara"):
            jpeg = await hik.snapshot(int(entry.options.get(CONF_CHANNEL, DEFAULT_CHANNEL)))
        elif call.data.get("foto"):
            raw = call.data["foto"]
            if "," in raw[:100]:  # data:image/jpeg;base64,....
                raw = raw.split(",", 1)[1]
            try:
                jpeg = base64.b64decode(raw, validate=False)
            except (binascii.Error, ValueError) as err:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="foto_invalida") from err
        else:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="falta_foto")
        if len(jpeg) > FACE_MAX_BYTES or not jpeg.startswith(b"\xff\xd8"):
            try:
                jpeg = await hass.async_add_executor_job(_shrink_jpeg, jpeg)
            except (OSError, ValueError) as err:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="foto_invalida") from err
        await hik.set_face(call.data["legajo"], jpeg)
        return None

    async def delete_face(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        await client(entry).delete_face(call.data["legajo"])
        return None

    async def capture_fingerprint(entry: ConfigEntry, call: ServiceCall) -> ServiceResponse:
        hik = client(entry)
        finger = call.data["dedo"]
        data = await hik.capture_fingerprint(finger)
        await hik.set_fingerprint(call.data["legajo"], finger, data)
        return None

    services: list[tuple[str, Callable, dict, SupportsResponse]] = [
        ("listar_personas", list_people, {}, SupportsResponse.ONLY),
        (
            "guardar_persona",
            save_person,
            {
                vol.Required("legajo"): LEGAJO,
                vol.Optional("nombre"): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=64)),
                vol.Optional("tipo"): vol.In(USER_TYPES),
                vol.Optional("administrador"): cv.boolean,
                vol.Optional("habilitado"): cv.boolean,
                vol.Optional("desde"): cv.datetime,
                vol.Optional("hasta"): cv.datetime,
                vol.Optional("tarjeta"): vol.All(cv.string, vol.Strip, vol.Length(min=1, max=32)),
            },
            SupportsResponse.OPTIONAL,
        ),
        ("borrar_persona", delete_person, {vol.Required("legajo"): LEGAJO}, SupportsResponse.NONE),
        (
            "agregar_tarjeta",
            add_card,
            {vol.Required("legajo"): LEGAJO, vol.Required("tarjeta"): vol.All(cv.string, vol.Strip, vol.Length(min=1))},
            SupportsResponse.NONE,
        ),
        (
            "borrar_tarjeta",
            delete_card,
            {vol.Required("tarjeta"): vol.All(cv.string, vol.Strip, vol.Length(min=1))},
            SupportsResponse.NONE,
        ),
        (
            "cargar_rostro",
            set_face,
            {
                vol.Required("legajo"): LEGAJO,
                vol.Optional("foto"): cv.string,
                vol.Optional("desde_camara"): cv.boolean,
            },
            SupportsResponse.NONE,
        ),
        ("borrar_rostro", delete_face, {vol.Required("legajo"): LEGAJO}, SupportsResponse.NONE),
        (
            "capturar_huella",
            capture_fingerprint,
            {vol.Required("legajo"): LEGAJO, vol.Required("dedo"): vol.All(vol.Coerce(int), vol.Range(min=1, max=10))},
            SupportsResponse.NONE,
        ),
    ]
    for name, func, schema, response in services:
        hass.services.async_register(
            DOMAIN, name, handler(func), schema=vol.Schema({**BASE, **schema}), supports_response=response
        )
