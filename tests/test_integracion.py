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
        self.users: dict[str, dict] = {}
        self.cards: dict[str, str] = {}  # tarjeta -> legajo
        self.faces: dict[str, bytes] = {}
        self.fps: dict[str, set] = {}
        self.user_searches = 0
        self.drop = 0  # cuántos pedidos siguientes cortan la conexión (como un keep-alive vencido)

    def add(
        self,
        minor: int,
        when: datetime,
        name: str | None = None,
        emp: str | None = None,
        attendance: str | None = "checkIn",
    ):
        """Evento como los manda el terminal real: los de rostro sin "name" y siempre cardOrFaceOrFp."""
        self.serial += 1
        ev = {
            "major": 5,
            "minor": minor,
            "time": when.replace(microsecond=0).isoformat(),
            "cardType": 1,
            "cardReaderNo": 1,
            "doorNo": 1,
            "type": 0,
            "serialNo": self.serial,
            "currentVerifyMode": "cardOrFaceOrFp",
            "mask": "no",
        }
        if name:
            ev["name"] = name
        if emp:
            ev["employeeNoString"] = emp
            ev["userType"] = "normal"
            if attendance:
                ev["attendanceStatus"] = attendance
                ev["label"] = {"checkIn": "Check In", "checkOut": "Check Out"}.get(attendance, attendance)
        self.events.append(ev)
        return ev

    def user(self, emp: str, name: str) -> None:
        """Persona cargada en el terminal."""
        self.users[emp] = {
            "employeeNo": emp,
            "name": name,
            "userType": "normal",
            "Valid": {"enable": True, "beginTime": "2020-01-01T00:00:00", "endTime": "2037-12-31T23:59:59"},
        }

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
        if self.drop:
            self.drop -= 1
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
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
        return self._people(req, path)

    def _page(self, key, items, cond):
        pos, mx = cond["searchResultPosition"], cond["maxResults"]
        page = items[pos : pos + mx]
        body = {"responseStatusStrg": "MORE" if pos + mx < len(items) else "OK", "numOfMatches": len(page)}
        if page:
            body[key] = page
        return body

    def _people(self, req: httpx.Request, path: str) -> httpx.Response:
        ok = httpx.Response(200, json={"statusCode": 1, "statusString": "OK"})
        err = lambda sub: httpx.Response(400, json={"statusCode": 6, "subStatusCode": sub, "errorMsg": sub})  # noqa: E731
        if path == "/ISAPI/AccessControl/UserInfo/Search":
            self.user_searches += 1
            cond = json.loads(req.content)["UserInfoSearchCond"]
            users = [
                {
                    **u,
                    "numOfCard": sum(1 for v in self.cards.values() if v == k),
                    "numOfFace": int(k in self.faces),
                    "numOfFP": len(self.fps.get(k, ())),
                }
                for k, u in self.users.items()
            ]
            return httpx.Response(200, json={"UserInfoSearch": self._page("UserInfo", users, cond)})
        if path == "/ISAPI/AccessControl/UserInfo/Record":
            u = json.loads(req.content)["UserInfo"]
            if u["employeeNo"] in self.users:
                return err("employeeNoAlreadyExist")
            assert u["Valid"]["beginTime"] and u["Valid"]["endTime"]
            self.users[u["employeeNo"]] = u
            return ok
        if path == "/ISAPI/AccessControl/UserInfo/Modify":
            u = json.loads(req.content)["UserInfo"]
            if u["employeeNo"] not in self.users:
                return err("employeeNoNotExist")
            assert not any(k.startswith("numOf") for k in u)
            self.users[u["employeeNo"]] = u
            return ok
        if path == "/ISAPI/AccessControl/UserInfo/Delete":
            for e in json.loads(req.content)["UserInfoDelCond"]["EmployeeNoList"]:
                k = e["employeeNo"]
                self.users.pop(k, None)
                self.faces.pop(k, None)
                self.fps.pop(k, None)
                self.cards = {c: v for c, v in self.cards.items() if v != k}
            return ok
        if path == "/ISAPI/AccessControl/CardInfo/Search":
            cond = json.loads(req.content)["CardInfoSearchCond"]
            cards = [{"employeeNo": v, "cardNo": c, "cardType": "normalCard"} for c, v in self.cards.items()]
            return httpx.Response(200, json={"CardInfoSearch": self._page("CardInfo", cards, cond)})
        if path == "/ISAPI/AccessControl/CardInfo/Record":
            c = json.loads(req.content)["CardInfo"]
            if c["employeeNo"] not in self.users:
                return err("employeeNoNotExist")
            if c["cardNo"] in self.cards:
                return err("cardNoAlreadyExist")
            self.cards[c["cardNo"]] = c["employeeNo"]
            return ok
        if path == "/ISAPI/AccessControl/CardInfo/Delete":
            for c in json.loads(req.content)["CardInfoDelCond"]["CardNoList"]:
                self.cards.pop(c["cardNo"], None)
            return ok
        if path == "/ISAPI/Intelligent/FDLib/FaceDataRecord":
            ctype = req.headers["content-type"]
            assert ctype.startswith("multipart/form-data; boundary=")
            boundary = ctype.split("boundary=")[1].encode()
            parts = req.content.split(b"--" + boundary)
            meta = json.loads(parts[1].split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0])
            img = parts[2].split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0]
            assert meta["faceLibType"] == "blackFD" and meta["FDID"] == "1"
            assert img.startswith(b"\xff\xd8") and len(img) <= 200 * 1024
            if meta["FPID"] in self.faces:
                return err("deviceUserAlreadyExistFace")
            self.faces[meta["FPID"]] = img
            return ok
        if path == "/ISAPI/Intelligent/FDLib/FDSearch/Delete":
            assert req.url.params["FDID"] == "1"
            for f in json.loads(req.content)["FPID"]:
                self.faces.pop(f["value"], None)
            return ok
        if path == "/ISAPI/AccessControl/CaptureFingerPrint":
            assert b"<fingerNo>" in req.content
            return httpx.Response(
                200,
                content=b'<CaptureFingerPrint xmlns="http://www.hikvision.com/ver20/XMLSchema">'
                b"<fingerData>QUJD</fingerData><fingerNo>2</fingerNo></CaptureFingerPrint>",
            )
        if path == "/ISAPI/AccessControl/FingerPrint/SetUp":
            cfg = json.loads(req.content)["FingerPrintCfg"]
            assert cfg["fingerData"] == "QUJD"
            self.fps.setdefault(cfg["employeeNo"], set()).add(cfg["fingerPrintID"])
            return httpx.Response(
                200, json={"FingerPrintStatus": {"StatusList": [{"id": 1, "cardReaderRecvStatus": 1}]}}
            )
        return httpx.Response(404)


@pytest.fixture
def terminal():
    t = FakeTerminal()
    # cliente nuevo cada vez, como en la integración (se cierra al descargarla)
    with patch(
        "custom_components.matterai_hikvision_access.api.create_client",
        side_effect=lambda hass: httpx.AsyncClient(transport=httpx.MockTransport(t.handler)),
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
    """Entidades, nombres por legajo, método por minor, asistencia, sin repetir tras corte y reinicio."""
    now = dt_util.now()
    terminal.user("7", "Ana Pérez")
    # evento real de rostro: sin "name", sólo el legajo
    terminal.add(75, now - timedelta(seconds=40), emp="7")
    terminal.add(21, now - timedelta(seconds=39), attendance=None)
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
    assert s.attributes["asistencia"] == "Entrada"
    assert s.attributes["estado_asistencia"] == "checkIn"
    assert s.attributes["etiqueta_asistencia"] == "Check In"
    assert hass.states.get(hora).state != "unknown"
    assert hass.states.get(evento).state == "unknown"

    bus = []
    hass.bus.async_listen(f"{DOMAIN}_evento", lambda e: bus.append(e.data))
    coord = entry.runtime_data
    terminal.add(76, dt_util.now() - timedelta(seconds=2), attendance=None)
    # los de huella sí traen "name"
    terminal.add(38, dt_util.now() - timedelta(seconds=1), "Juan Gómez", "12", attendance="checkOut")
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert [b["tipo"] for b in bus] == ["rechazado", "permitido"]
    assert bus[0]["metodo"] == "Rostro"
    assert bus[0]["nombre"] is None
    st = hass.states.get(evento)
    assert st.attributes["event_type"] == "permitido"
    assert st.attributes["nombre"] == "Juan Gómez"
    assert st.attributes["metodo"] == "Huella"
    assert st.attributes["asistencia"] == "Salida"
    assert st.attributes["etiqueta_asistencia"] == "Check Out"
    assert hass.states.get(ultimo).state == "Juan Gómez"

    # la misma ventana otra vez: nada nuevo, y no se releen los nombres
    searches = terminal.user_searches
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert len(bus) == 2
    assert terminal.user_searches == searches

    # persona dada de alta en el terminal después: el legajo desconocido hace releer los nombres
    terminal.user("20", "Pedro Ruiz")
    terminal.add(75, dt_util.now(), emp="20")
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert terminal.user_searches == searches + 1
    assert hass.states.get(ultimo).state == "Pedro Ruiz"
    assert hass.states.get(evento).attributes["nombre"] == "Pedro Ruiz"

    # legajo sin persona: "Usuario <legajo>", y no se relee en cada consulta
    terminal.add(75, dt_util.now(), emp="99")
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ultimo).state == "Usuario 99"
    searches = terminal.user_searches
    terminal.add(75, dt_util.now(), emp="99")
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert terminal.user_searches == searches
    assert len(bus) == 5

    # corte: Online se apaga recién a la tercera consulta fallida, y al volver no se repite nada
    terminal.online = False
    for _ in range(3):
        await coord.async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get(online).state == "off"
    assert hass.states.get(ultimo).state == "Usuario 99"
    terminal.online = True
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(online).state == "on"
    assert len(bus) == 5

    # "reinicio": recargar la entrada no repite eventos
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(bus) == 5
    assert hass.states.get(ultimo).state == "Usuario 99"

    # uno nuevo después del reinicio sí (tarjeta: el método sale del minor, no de currentVerifyMode)
    terminal.add(1, dt_util.now(), emp="7")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(bus) == 6
    s = hass.states.get(ultimo)
    assert s.state == "Ana Pérez"
    assert s.attributes["metodo"] == "Tarjeta"

    # abrir
    await hass.services.async_call("button", "press", {"entity_id": boton}, blocking=True)
    assert terminal.opened == ["1"]


async def test_buscar_eventos_paginado(hass: HomeAssistant, terminal: FakeTerminal) -> None:
    """El servicio devuelve todo, paginando de a 30."""
    base = dt_util.now().replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(days=1)
    for i in range(75):
        if i % 3:
            if i % 2:
                terminal.user(str(i), f"P{i}")
            terminal.add(75, base + timedelta(minutes=i), emp=str(i))
        else:
            terminal.add(76, base + timedelta(minutes=i), attendance=None)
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
    por_legajo = {e["legajo"]: e for e in r["eventos"] if e["legajo"]}
    assert por_legajo["1"]["nombre"] == "P1"  # rostro sin "name": se resuelve por legajo
    assert por_legajo["2"]["nombre"] == "Usuario 2"  # legajo sin persona en el terminal
    assert por_legajo["1"]["metodo"] == "Rostro"
    assert por_legajo["1"]["asistencia"] == "Entrada"
    assert {e["metodo"] for e in r["eventos"]} == {"Rostro"}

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


async def _svc(hass, name, data=None, response=False, context=None):
    return await hass.services.async_call(
        DOMAIN, name, data or {}, blocking=True, return_response=response, context=context
    )


async def test_personas(hass: HomeAssistant, terminal: FakeTerminal, hass_read_only_user) -> None:
    """Alta, modificación, tarjetas, rostro, huella, borrado y permisos."""
    import base64
    import io

    from homeassistant.core import Context
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
    from PIL import Image

    await _setup(hass)
    r = await _svc(hass, "listar_personas", response=True)
    assert r["total"] == 0

    with pytest.raises(ServiceValidationError):  # alta sin nombre
        await _svc(hass, "guardar_persona", {"legajo": "7"})

    r = await _svc(hass, "guardar_persona", {"legajo": "7", "nombre": "Ana Pérez", "tarjeta": "555"}, response=True)
    assert r == {"legajo": "7", "resultado": "alta"}
    u = terminal.users["7"]
    assert u["localUIRight"] is False
    assert u["Valid"]["beginTime"] == "2020-01-01T00:00:00"
    assert u["RightPlan"] == [{"doorNo": 1, "planTemplateNo": "1"}]
    assert terminal.cards == {"555": "7"}

    # vigencia y después sólo admin: la vigencia no se pierde
    await _svc(hass, "guardar_persona", {"legajo": "7", "desde": "2026-12-01 08:00:00", "hasta": "2027-03-01 18:00:00"})
    r = await _svc(hass, "guardar_persona", {"legajo": "7", "administrador": True}, response=True)
    assert r["resultado"] == "modificada"
    u = terminal.users["7"]
    assert u["localUIRight"] is True
    assert u["name"] == "Ana Pérez"
    assert u["Valid"]["beginTime"] == "2026-12-01T08:00:00"
    assert u["Valid"]["endTime"] == "2027-03-01T18:00:00"
    with pytest.raises(ServiceValidationError):
        await _svc(
            hass, "guardar_persona", {"legajo": "7", "desde": "2027-01-01 00:00:00", "hasta": "2026-01-01 00:00:00"}
        )

    await _svc(hass, "agregar_tarjeta", {"legajo": "7", "tarjeta": "777"})
    with pytest.raises(HomeAssistantError, match="cardNoAlreadyExist"):
        await _svc(hass, "agregar_tarjeta", {"legajo": "7", "tarjeta": "777"})
    await _svc(hass, "borrar_tarjeta", {"tarjeta": "555"})

    # rostro: PNG grande -> se achica a JPEG < 200 KB; segunda carga reemplaza
    big = Image.effect_noise((1600, 1600), 90).convert("RGB")
    buf = io.BytesIO()
    big.save(buf, "PNG")
    assert buf.tell() > 200 * 1024
    await _svc(
        hass,
        "cargar_rostro",
        {"legajo": "7", "foto": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()},
    )
    assert terminal.faces["7"].startswith(b"\xff\xd8")
    await _svc(hass, "cargar_rostro", {"legajo": "7", "desde_camara": True})
    assert terminal.faces["7"] == b"\xff\xd8jpeg"
    with pytest.raises(ServiceValidationError):
        await _svc(hass, "cargar_rostro", {"legajo": "7"})

    await _svc(hass, "capturar_huella", {"legajo": "7", "dedo": 2})

    r = await _svc(hass, "listar_personas", response=True)
    p = r["personas"][0]
    assert p == {
        "legajo": "7",
        "nombre": "Ana Pérez",
        "tipo": "normal",
        "administrador": True,
        "habilitado": True,
        "desde": "2026-12-01T08:00:00",
        "hasta": "2027-03-01T18:00:00",
        "tarjetas": ["777"],
        "rostros": 1,
        "huellas": 1,
        "puertas": "1",
    }

    # un usuario que no es administrador no puede
    with pytest.raises(Unauthorized):
        await _svc(hass, "listar_personas", response=True, context=Context(user_id=hass_read_only_user.id))

    await _svc(hass, "borrar_rostro", {"legajo": "7"})
    assert "7" not in terminal.faces
    await _svc(hass, "borrar_persona", {"legajo": "7"})
    assert terminal.users == {} and terminal.cards == {}


async def test_conexion_inestable(hass: HomeAssistant, terminal: FakeTerminal) -> None:
    """Conexión cortada: se reintenta; fallas sueltas no desconectan; el error queda guardado."""
    from custom_components.matterai_hikvision_access.diagnostics import async_get_config_entry_diagnostics

    entry = await _setup(hass)
    coord = entry.runtime_data
    online = _ent(hass, "binary_sensor", "online")

    # un corte: el reintento lo resuelve y no cuenta como falla
    terminal.drop = 1
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert coord.fails == 0
    assert hass.states.get(online).state == "on"

    # dos consultas fallidas seguidas: sigue En línea, con el error a la vista
    for _ in range(2):
        terminal.drop = 2
        await coord.async_refresh()
        await hass.async_block_till_done()
    st = hass.states.get(online)
    assert st.state == "on"
    assert st.attributes["fallas_seguidas"] == 2
    assert st.attributes["tipo_error"] == "HikConnectionError"
    assert "RemoteProtocolError" in st.attributes["ultimo_error"]

    # la tercera: Desconectado
    terminal.drop = 2
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(online).state == "off"

    # vuelve
    await coord.async_refresh()
    await hass.async_block_till_done()
    st = hass.states.get(online)
    assert st.state == "on"
    assert st.attributes["fallas_seguidas"] == 0
    assert st.attributes["consultas_fallidas"] == 3

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entrada"]["data"]["password"] == "**REDACTED**"
    assert len(diag["diagnostico"]["errores"]) == 3

    # el diagnóstico se guarda en .storage (y sobrevive a un reinicio)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.runtime_data.diag["errores"]) == 3


async def test_cambio_de_ip(hass: HomeAssistant, terminal: FakeTerminal) -> None:
    """Reconfigurar la IP a mano, y que se actualice sola cuando el router le da otra (DHCP, por MAC)."""
    from types import SimpleNamespace

    entry = await _setup(hass)

    # Reconfigurar: IP nueva, la clave vacía se mantiene
    r = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert r["type"] is FlowResultType.FORM
    assert r["step_id"] == "reconfigure"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"host": "192.168.0.176", "username": USER})
    assert r["type"] is FlowResultType.ABORT
    assert r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data["host"] == "192.168.0.176"
    assert entry.data["password"] == PASSWORD
    assert entry.runtime_data.client.host == "192.168.0.176"

    # clave equivocada: error y no se toca nada
    r = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"host": "192.168.0.50", "username": USER, "password": "mala"}
    )
    assert r["errors"] == {"base": "invalid_auth"}
    assert entry.data["host"] == "192.168.0.176"

    # DHCP: la MAC del terminal aparece con otra IP -> se actualiza sola
    async def dhcp(ip: str, mac: str):
        info = SimpleNamespace(ip=ip, hostname="", macaddress=mac)
        return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "dhcp"}, data=info)

    r = await dhcp("192.168.0.200", "aabbccddeeff")
    assert r["reason"] == "ip_actualizada"
    await hass.async_block_till_done()
    assert entry.data["host"] == "192.168.0.200"
    assert entry.runtime_data.client.host == "192.168.0.200"
    r = await dhcp("192.168.0.200", "aabbccddeeff")
    assert r["reason"] == "already_configured"
    r = await dhcp("192.168.0.201", "112233445566")  # otro equipo
    assert r["reason"] == "no_es_terminal"
    assert entry.data["host"] == "192.168.0.200"
