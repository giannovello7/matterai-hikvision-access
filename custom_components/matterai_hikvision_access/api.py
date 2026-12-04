"""Cliente ISAPI (HTTP local con autenticación digest) para terminales de acceso Hikvision."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
import logging
import time
from typing import Any
import xml.etree.ElementTree as ET

import httpx

from .const import ATTENDANCE, EVENT_ALLOWED, EVENT_OTHER, MAX_PAGES, METHOD, MINOR, MINOR_METHOD, PAGE_SIZE

_LOGGER = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(15.0, connect=8.0)
# Los terminales Hikvision atienden pocas conexiones a la vez y cortan las que quedan abiertas sin avisar:
# una sola conexión por terminal, que se descarta a los 2 s sin uso (antes de la próxima consulta).
LIMITS = httpx.Limits(max_connections=1, max_keepalive_connections=1, keepalive_expiry=2.0)
RETRY_ERRORS = (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError, httpx.ConnectError)


def create_client(hass: Any) -> httpx.AsyncClient:
    """Cliente HTTP propio de cada terminal (se cierra al descargar la integración)."""
    from homeassistant.const import APPLICATION_NAME, __version__  # noqa: PLC0415
    from homeassistant.util.ssl import get_default_no_verify_context  # noqa: PLC0415

    return httpx.AsyncClient(
        verify=get_default_no_verify_context(),
        limits=LIMITS,
        headers={"User-Agent": f"{APPLICATION_NAME}/{__version__} MatterAI-Hikvision-Access"},
    )


class HikError(Exception):
    """Error al hablar con el terminal."""

    def __init__(self, msg: str, sub: str | None = None) -> None:
        """sub = subStatusCode del terminal (ej. employeeNoAlreadyExist)."""
        super().__init__(msg)
        self.sub = sub or ""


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


def _error_detail(resp: httpx.Response) -> tuple[str, str]:
    """Saca subStatusCode y el mensaje de una respuesta de error (JSON o XML)."""
    text = resp.text or ""
    try:
        data = resp.json()
        sub = str(data.get("subStatusCode") or "")
        return sub, f"{sub} {data.get('errorMsg') or data.get('statusString') or ''}".strip()
    except ValueError:
        pass
    try:
        root = ET.fromstring(resp.content)
        vals = {_strip_ns(el.tag): (el.text or "").strip() for el in root}
        sub = vals.get("subStatusCode", "")
        return sub, f"{sub} {vals.get('statusString', '')}".strip()
    except ET.ParseError:
        return "", text[:200]


def _check_status(data: dict[str, Any], what: str) -> None:
    """Algunas respuestas vienen con HTTP 200 pero statusCode distinto de 1."""
    code = data.get("statusCode")
    if code is not None and int(code) != 1:
        sub = str(data.get("subStatusCode") or "")
        raise HikError(f"{what}: {sub or data.get('statusString') or code}", sub)


def person_name(ev: dict[str, Any], names: dict[str, str] | None = None) -> str | None:
    """Nombre del evento. Los de rostro no traen "name": se busca por legajo; si no, "Usuario <legajo>"."""
    if ev.get("name"):
        return ev["name"]
    legajo = ev.get("employeeNoString")
    if not legajo:
        return None
    return (names or {}).get(str(legajo)) or f"Usuario {legajo}"


def method(minor: int | None, mode: str | None) -> str | None:
    """Método de verificación a partir del minor. currentVerifyMode es el modo configurado, no el usado."""
    if minor in MINOR_METHOD:
        return MINOR_METHOD[minor]
    if minor in MINOR:  # puerta desbloqueada / bloqueada, acceso genérico
        return None
    return METHOD.get(mode, mode) if mode else None


def classify(ev: dict[str, Any], names: dict[str, str] | None = None) -> dict[str, Any]:
    """Evento del terminal -> evento normalizado (texto, tipo, método y asistencia en español)."""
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
    serial = ev.get("serialNo")
    try:
        serial = int(serial)
    except (TypeError, ValueError):
        serial = None
    status = ev.get("attendanceStatus") or None
    if status == "undefined":
        status = None
    label = ev.get("label") or None
    return {
        "hora": ev.get("time"),
        "nombre": person_name(ev, names),
        "legajo": ev.get("employeeNoString") or None,
        "tarjeta": ev.get("cardNo") or None,
        "metodo": method(minor, ev.get("currentVerifyMode")),
        "evento": text,
        "tipo": kind,
        "permitido": kind == EVENT_ALLOWED,
        "persona": person,
        "asistencia": ATTENDANCE.get(status, label or status) if (status or label) else None,
        "estado_asistencia": status,
        "etiqueta_asistencia": label,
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
        self._lock = asyncio.Lock()  # un pedido por vez: el terminal se traba con pedidos simultáneos

    async def _request(
        self,
        method: str,
        path: str,
        *,
        content: str | bytes | None = None,
        headers: dict | None = None,
        wait: httpx.Timeout = TIMEOUT,
    ) -> httpx.Response:
        async with self._lock:
            for attempt in (1, 2):
                try:
                    resp = await self._client.request(
                        method,
                        self._base + path,
                        content=content,
                        headers=headers,
                        # DigestAuth nuevo en cada pedido: httpx reusa el nonce anterior y el terminal lo toma
                        # como un login fallido; con varios seguidos bloquea la IP de Home Assistant.
                        auth=httpx.DigestAuth(self._username, self._password),
                        timeout=wait,
                    )
                    break
                except RETRY_ERRORS as err:
                    # conexión vieja que el terminal ya cerró: se reintenta una vez con una nueva
                    if attempt == 2:
                        raise HikConnectionError(f"{type(err).__name__}: {err}") from err
                    _LOGGER.debug("%s %s: %s, reintento", method, path, type(err).__name__)
                    await asyncio.sleep(0.5)
                except (httpx.TimeoutException, httpx.TransportError) as err:
                    raise HikConnectionError(f"{type(err).__name__}: {err}") from err
        if resp.status_code == 401:
            # si el terminal bloqueó la IP lo dice en el cuerpo (lockStatus / unlockTime)
            detail = " ".join(resp.text.split())[:200] if resp.content else ""
            raise HikAuthError(f"usuario o clave incorrectos {detail}".strip())
        if resp.status_code >= 400:
            sub, detail = _error_detail(resp)
            raise HikError(f"{method} {path.split('?', maxsplit=1)[0]}: HTTP {resp.status_code} {detail}", sub)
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

    # ---------------- personas ----------------

    async def _json(self, method: str, path: str, body: dict[str, Any], what: str, **kw: Any) -> dict[str, Any]:
        resp = await self._request(
            method, path, content=json.dumps(body), headers={"Content-Type": "application/json"}, **kw
        )
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {}
        _check_status(data, what)
        return data

    async def users(self) -> list[dict[str, Any]]:
        """Todas las personas cargadas en el terminal (UserInfo, paginado)."""
        out: list[dict[str, Any]] = []
        pos = 0
        for _ in range(MAX_PAGES):
            body = {
                "UserInfoSearchCond": {
                    "searchID": str(int(time.time() * 1000)),
                    "searchResultPosition": pos,
                    "maxResults": PAGE_SIZE,
                }
            }
            data = await self._json("POST", "/ISAPI/AccessControl/UserInfo/Search?format=json", body, "buscar personas")
            page = data.get("UserInfoSearch") or {}
            items = page.get("UserInfo") or []
            out.extend(items)
            pos += len(items)
            if page.get("responseStatusStrg") != "MORE" or not items:
                break
        return out

    async def cards(self) -> list[dict[str, Any]]:
        """Todas las tarjetas (CardInfo, paginado)."""
        out: list[dict[str, Any]] = []
        pos = 0
        for _ in range(MAX_PAGES):
            body = {
                "CardInfoSearchCond": {
                    "searchID": str(int(time.time() * 1000)),
                    "searchResultPosition": pos,
                    "maxResults": PAGE_SIZE,
                }
            }
            data = await self._json("POST", "/ISAPI/AccessControl/CardInfo/Search?format=json", body, "buscar tarjetas")
            page = data.get("CardInfoSearch") or {}
            items = page.get("CardInfo") or []
            out.extend(items)
            pos += len(items)
            if page.get("responseStatusStrg") != "MORE" or not items:
                break
        return out

    async def save_user(self, user: dict[str, Any], *, exists: bool) -> None:
        """Alta (Record) o modificación (Modify) de una persona."""
        if exists:
            await self._json(
                "PUT", "/ISAPI/AccessControl/UserInfo/Modify?format=json", {"UserInfo": user}, "modificar persona"
            )
        else:
            await self._json(
                "POST", "/ISAPI/AccessControl/UserInfo/Record?format=json", {"UserInfo": user}, "alta de persona"
            )

    async def delete_user(self, employee_no: str) -> None:
        """Borra la persona (el terminal borra también sus tarjetas, rostro y huellas)."""
        await self._json(
            "PUT",
            "/ISAPI/AccessControl/UserInfo/Delete?format=json",
            {"UserInfoDelCond": {"EmployeeNoList": [{"employeeNo": employee_no}]}},
            "borrar persona",
        )

    async def add_card(self, employee_no: str, card_no: str) -> None:
        """Asocia una tarjeta a la persona."""
        await self._json(
            "POST",
            "/ISAPI/AccessControl/CardInfo/Record?format=json",
            {"CardInfo": {"employeeNo": employee_no, "cardNo": card_no, "cardType": "normalCard"}},
            "agregar tarjeta",
        )

    async def delete_card(self, card_no: str) -> None:
        """Borra una tarjeta."""
        await self._json(
            "PUT",
            "/ISAPI/AccessControl/CardInfo/Delete?format=json",
            {"CardInfoDelCond": {"CardNoList": [{"cardNo": card_no}]}},
            "borrar tarjeta",
        )

    async def _face_record(self, employee_no: str, jpeg: bytes) -> None:
        boundary = f"----MatterAI{int(time.time() * 1000)}"
        meta = json.dumps({"faceLibType": "blackFD", "FDID": "1", "FPID": employee_no})
        body = (
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="FaceDataRecord"\r\n'
                "Content-Type: application/json\r\n\r\n"
                f"{meta}\r\n"
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="img"; filename="rostro.jpg"\r\n'
                "Content-Type: image/jpeg\r\n\r\n"
            ).encode()
            + jpeg
            + f"\r\n--{boundary}--\r\n".encode()
        )
        resp = await self._request(
            "POST",
            "/ISAPI/Intelligent/FDLib/FaceDataRecord?format=json",
            content=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {}
        _check_status(data, "cargar rostro")

    async def delete_face(self, employee_no: str) -> None:
        """Borra el rostro de la persona."""
        await self._json(
            "PUT",
            "/ISAPI/Intelligent/FDLib/FDSearch/Delete?format=json&FDID=1&faceLibType=blackFD",
            {"FPID": [{"value": employee_no}]},
            "borrar rostro",
        )

    async def set_face(self, employee_no: str, jpeg: bytes) -> None:
        """Carga (o reemplaza) la foto del rostro. El terminal pide JPEG de menos de 200 KB."""
        try:
            await self._face_record(employee_no, jpeg)
        except HikError as err:
            text = f"{err.sub} {err}".lower()
            if "exist" not in text:
                raise
            await self.delete_face(employee_no)
            await self._face_record(employee_no, jpeg)

    async def capture_fingerprint(self, finger: int) -> str:
        """Pide al terminal que lea una huella (la persona apoya el dedo). Devuelve el dato en base64."""
        resp = await self._request(
            "POST",
            "/ISAPI/AccessControl/CaptureFingerPrint",
            content=f"<CaptureFingerPrintCond><fingerNo>{int(finger)}</fingerNo></CaptureFingerPrintCond>",
            headers={"Content-Type": "application/xml"},
            wait=httpx.Timeout(70.0, connect=8.0),
        )
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as err:
            raise HikError(f"lectura de huella inválida: {err}") from err
        vals = {_strip_ns(el.tag): (el.text or "").strip() for el in root.iter()}
        if not vals.get("fingerData"):
            raise HikError("el terminal no devolvió la huella (¿se apoyó el dedo a tiempo?)")
        return vals["fingerData"]

    async def set_fingerprint(self, employee_no: str, finger: int, data: str) -> None:
        """Guarda la huella leída en la persona."""
        cfg = {
            "employeeNo": employee_no,
            "enableCardReader": [1],
            "fingerPrintID": int(finger),
            "deleteFingerPrint": False,
            "fingerType": "normalFP",
            "fingerData": data,
        }
        try:
            await self._json(
                "POST", "/ISAPI/AccessControl/FingerPrint/SetUp?format=json", {"FingerPrintCfg": cfg}, "guardar huella"
            )
        except HikError as err:
            if "404" not in str(err) and "notsupport" not in err.sub.lower():
                raise
        else:
            return
        await self._fingerprint_legacy(cfg)

    async def _fingerprint_legacy(self, cfg: dict[str, Any]) -> None:
        """Firmware más viejo: se descarga la huella y después se consulta el progreso."""
        await self._json(
            "POST",
            "/ISAPI/AccessControl/FingerPrintDownload?format=json",
            {"FingerPrintCfg": cfg},
            "guardar huella",
        )
        for _ in range(10):
            resp = await self._request("GET", "/ISAPI/AccessControl/FingerPrintProgress?format=json")
            status = (resp.json().get("FingerPrintStatus") or {}) if resp.content else {}
            if status.get("totalStatus") == 1 or status.get("status") == "success":
                return
            lista = status.get("StatusList") or []
            if lista and all(s.get("cardReaderRecvStatus") == 1 for s in lista):
                return
            if lista and any(s.get("cardReaderRecvStatus") not in (0, 1) for s in lista):
                raise HikError(f"el terminal no aceptó la huella: {lista}")
            await asyncio.sleep(1)
        raise HikError("el terminal no confirmó la huella")
