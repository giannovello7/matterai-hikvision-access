"""Pruebas con un terminal simulado: ISAPI con digest, eventos paginados y apertura."""

from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import json
import re
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import httpx
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.matterai_hikvision_access.const import DOMAIN

USER, PASSWORD, SERIAL = "admin", "Clave#1", "DS-K1T320MFWX20240101AAWRF12345678"
REALM, NONCE = "DS-K1T320", "abc123"

DEVICE_INFO = f"""<?xml version="1.0" encoding="UTF-8"?>
<DeviceInfo version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
<deviceName>Oficina</deviceName><model>DS-K1T320MFWX</model>
<serialNumber>{SERIAL}</serialNumber><macAddress>AA:BB:CC:DD:EE:FF</macAddress>
<firmwareVersion>V3.2.30</firmwareVersion><firmwareReleasedDate>build 240101</firmwareReleasedDate>
</DeviceInfo>"""


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    yield


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


class FakeTerminal:
    """Terminal simulado."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.serial = 1000
        self.online = True
        self.opened: list[str] = []
        self.requests = 0
        # como el terminal real: cada nonce sirve una sola vez y, tras 3 logins fallidos bloquea la IP
        # (los aciertos no borran los fallos, igual que en el equipo)
        self.nonces: set[str] = set()
        self.nonce_n = 0
        self.failed = 0

    def add(self, minor: int, when: datetime, name: str | None = None, emp: str | None = None, mode="face"):
        self.serial += 1
        ev = {
            "major": 5,
            "minor": minor,
            "time": when.replace(microsecond=0).isoformat(),
            "doorNo": 1,
            "serialNo": self.serial,
            "currentVerifyMode": mode,
        }
        if name:
            ev["name"] = name
        if emp:
            ev["employeeNoString"] = emp
        self.events.append(ev)
        return ev

    def _auth_ok(self, req: httpx.Request) -> bool:
        h = req.headers.get("authorization", "")
        if not h.startswith("Digest "):
            return False
        p = dict(re.findall(r'(\w+)="?([^",]+)"?', h[7:]))
        if p.get("nonce") not in self.nonces:
            return False
        self.nonces.discard(p["nonce"])
        ha1 = _md5(f"{p['username']}:{REALM}:{PASSWORD}")
        ha2 = _md5(f"{req.method}:{p['uri']}")
        expected = _md5(f"{ha1}:{p['nonce']}:{p['nc']}:{p['cnonce']}:{p['qop']}:{ha2}")
        return p["username"] == USER and p["response"] == expected

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests += 1
        if not self.online:
            raise httpx.ConnectError("sin red")
        tried = "authorization" in req.headers
        if self.failed >= 3 or not self._auth_ok(req):
            if tried:
                self.failed += 1
            self.nonce_n += 1
            nonce = f"{NONCE}{self.nonce_n}"
            self.nonces.add(nonce)
            return httpx.Response(
                401, headers={"WWW-Authenticate": f'Digest realm="{REALM}", nonce="{nonce}", qop="auth"'}
            )
        path = req.url.path
        if path == "/ISAPI/System/deviceInfo":
            return httpx.Response(200, content=DEVICE_INFO.encode())
        if path.startswith("/ISAPI/AccessControl/RemoteControl/door/"):
            assert b"<cmd>open</cmd>" in req.content
            self.opened.append(path.rsplit("/", 1)[1])
            return httpx.Response(200, content=b"<ResponseStatus><statusCode>1</statusCode></ResponseStatus>")
        if path == "/ISAPI/AccessControl/AcsEvent":
            cond = json.loads(req.content)["AcsEventCond"]
            start, end = cond["startTime"], cond["endTime"]
            if not re.search(r"[+-]\d\d:\d\d$", start) or not re.search(r"[+-]\d\d:\d\d$", end):
                return httpx.Response(400, json={"subStatusCode": "badJsonContent"})
            s, e = datetime.fromisoformat(start), datetime.fromisoformat(end)
            found = [ev for ev in self.events if s <= datetime.fromisoformat(ev["time"]) <= e]
            pos, mx = cond["searchResultPosition"], cond["maxResults"]
            page = found[pos : pos + mx]
            status = "MORE" if pos + mx < len(found) else "OK"
            body = {
                "AcsEvent": {
                    "searchID": cond["searchID"],
                    "responseStatusStrg": status,
                    "numOfMatches": len(page),
                    "totalMatches": len(found),
                }
            }
            if page:
                body["AcsEvent"]["InfoList"] = page
            return httpx.Response(200, json=body)
        if path.startswith("/ISAPI/Streaming/channels/"):
            return httpx.Response(200, content=b"\xff\xd8jpeg")
        return httpx.Response(404)


@pytest.fixture
def terminal():
    t = FakeTerminal()
    client = httpx.AsyncClient(transport=httpx.MockTransport(t.handler))
    with (
        patch("custom_components.matterai_hikvision_access.get_async_client", return_value=client),
        patch("custom_components.matterai_hikvision_access.config_flow.get_async_client", return_value=client),
    ):
        yield t


async def _setup(hass: HomeAssistant, entry_id: str = "e1") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Oficina",
        unique_id=SERIAL,
        entry_id=entry_id,
        data={"host": "192.168.0.13", "username": USER, "password": PASSWORD},
        options={"scan_interval": 5, "doors": 1, "camera": True, "rtsp_port": 554, "channel": 101},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _ent(hass, platform, key):
    from homeassistant.helpers import entity_registry as er

    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")


async def test_config_flow(hass: HomeAssistant, terminal: FakeTerminal) -> None:
    """Alta: clave mala, alta correcta y duplicado."""
    with patch("custom_components.matterai_hikvision_access.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        assert r["type"] is FlowResultType.FORM
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"host": "http://192.168.0.13/", "username": USER, "password": "mala"}
        )
        assert r["errors"] == {"base": "invalid_auth"}
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"host": "http://192.168.0.13/", "username": USER, "password": PASSWORD}
        )
        assert r["type"] is FlowResultType.CREATE_ENTRY
        assert r["title"] == "Oficina"
        assert r["data"]["host"] == "192.168.0.13"
        assert r["result"].unique_id == SERIAL

        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"host": "192.168.0.13", "username": USER, "password": PASSWORD}
        )
        assert r["type"] is FlowResultType.ABORT
        assert r["reason"] == "already_configured"

        terminal.online = False
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"host": "192.168.0.99", "username": USER, "password": PASSWORD}
        )
        assert r["errors"] == {"base": "cannot_connect"}


async def test_entidades_y_eventos(hass: HomeAssistant, terminal: FakeTerminal) -> None:
    """Entidades, eventos nuevos sin repetir, corte y reinicio."""
    now = dt_util.now()
    terminal.add(75, now - timedelta(seconds=40), "Ana Pérez", "7")
    terminal.add(21, now - timedelta(seconds=39))
    entry = await _setup(hass)

    online = _ent(hass, "binary_sensor", "online")
    ultimo = _ent(hass, "sensor", "ultimo_acceso")
    hora = _ent(hass, "sensor", "hora_ultimo_acceso")
    evento = _ent(hass, "event", "acceso")
    boton = _ent(hass, "button", "abrir_1")
    camara = _ent(hass, "camera", "camara")
    assert all([online, ultimo, hora, evento, boton, camara])
    assert hass.states.get(online).state == "on"
    # lo que ya estaba al arrancar no dispara, pero sí llena el último acceso
    s = hass.states.get(ultimo)
    assert s.state == "Ana Pérez"
    assert s.attributes["metodo"] == "Rostro"
    assert s.attributes["permitido"] is True
    assert s.attributes["legajo"] == "7"
    assert hass.states.get(hora).state != "unknown"
    assert hass.states.get(evento).state == "unknown"

    bus = []
    hass.bus.async_listen(f"{DOMAIN}_evento", lambda e: bus.append(e.data))
    coord = entry.runtime_data
    terminal.add(76, dt_util.now() - timedelta(seconds=2), mode="face")
    terminal.add(38, dt_util.now() - timedelta(seconds=1), "Juan Gómez", "12", mode="fingerPrint")
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert [b["tipo"] for b in bus] == ["rechazado", "permitido"]
    st = hass.states.get(evento)
    assert st.attributes["event_type"] == "permitido"
    assert st.attributes["nombre"] == "Juan Gómez"
    assert st.attributes["metodo"] == "Huella"
    assert hass.states.get(ultimo).state == "Juan Gómez"

    # la misma ventana otra vez: nada nuevo
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert len(bus) == 2

    # corte: Online apagado y sin repetir al volver
    terminal.online = False
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(online).state == "off"
    assert hass.states.get(ultimo).state == "Juan Gómez"
    terminal.online = True
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(online).state == "on"
    assert len(bus) == 2

    # "reinicio": recargar la entrada no repite eventos
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(bus) == 2
    assert hass.states.get(ultimo).state == "Juan Gómez"

    # uno nuevo después del reinicio sí
    terminal.add(1, dt_util.now(), "Ana Pérez", "7", mode="card")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(bus) == 3
    assert hass.states.get(ultimo).attributes["metodo"] == "Tarjeta"

    # abrir
    await hass.services.async_call("button", "press", {"entity_id": boton}, blocking=True)
    assert terminal.opened == ["1"]


async def test_buscar_eventos_paginado(hass: HomeAssistant, terminal: FakeTerminal) -> None:
    """El servicio devuelve todo, paginando de a 30."""
    base = dt_util.now().replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(days=1)
    for i in range(75):
        terminal.add(75 if i % 3 else 76, base + timedelta(minutes=i), f"P{i}" if i % 3 else None)
    await _setup(hass)
    desde = base.replace(tzinfo=None).isoformat(sep=" ")
    hasta = (base + timedelta(hours=3)).replace(tzinfo=None).isoformat(sep=" ")
    r = await hass.services.async_call(
        DOMAIN, "buscar_eventos", {"desde": desde, "hasta": hasta}, blocking=True, return_response=True
    )
    assert r["total"] == 75
    assert r["truncado"] is False
    assert len({e["serie"] for e in r["eventos"]}) == 75
    assert r["eventos"][0]["hora"] > r["eventos"][-1]["hora"]
    assert {e["tipo"] for e in r["eventos"]} == {"permitido", "rechazado"}

    # con zona horaria explícita (como lo manda la card)
    r = await hass.services.async_call(
        DOMAIN,
        "buscar_eventos",
        {"desde": base.isoformat(), "hasta": (base + timedelta(minutes=9)).isoformat()},
        blocking=True,
        return_response=True,
    )
    assert r["total"] == 10

    from homeassistant.exceptions import ServiceValidationError

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "buscar_eventos", {"desde": hasta, "hasta": desde}, blocking=True, return_response=True
        )


async def test_card_y_ws(hass: HomeAssistant, hass_ws_client, hass_client, terminal: FakeTerminal) -> None:
    """La card se sirve sola y el comando websocket lista los terminales."""
    assert await async_setup_component(hass, "http", {})
    await _setup(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/terminales"})
    msg = await ws.receive_json()
    assert msg["success"]
    assert msg["result"] == [{"config_entry": "e1", "titulo": "Oficina", "modelo": "DS-K1T320MFWX", "serie": SERIAL}]
    client = await hass_client()
    resp = await client.get(f"/{DOMAIN}/matterai-hik-cards.js")
    assert resp.status == 200
    body = await resp.text()
    assert "matterai-hik-registro-card" in body
    assert "matterai-hik-access-card" in body
    resp = await client.get(f"/{DOMAIN}/brand/icon.png")
    assert resp.status == 200
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

    assert any("matterai-hik-cards.js" in u for u in hass.data[DATA_EXTRA_MODULE_URL].urls)
