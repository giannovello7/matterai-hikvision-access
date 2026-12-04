"""Constantes de MatterAI Hikvision Access."""

from __future__ import annotations

DOMAIN = "matterai_hikvision_access"
VERSION = "0.5.1"
MANUFACTURER = "Hikvision"

CONF_SCAN_INTERVAL = "scan_interval"
CONF_DOORS = "doors"
CONF_CAMERA = "camera"
CONF_RTSP_PORT = "rtsp_port"
CONF_CHANNEL = "channel"

DEFAULT_SCAN_INTERVAL = 5
DEFAULT_DOORS = 1
DEFAULT_RTSP_PORT = 554
DEFAULT_CHANNEL = 101

# Ventana de consulta del coordinador
FIRST_WINDOW_S = 120  # al arrancar sin historial guardado
MAX_WINDOW_S = 600  # después de un corte no se mira más atrás que esto
OVERLAP_S = 30  # se repite un poco la ventana anterior para no perder nada
FUTURE_S = 60  # tolerancia si el reloj del terminal va adelantado

PAGE_SIZE = 30
MAX_PAGES = 200  # tope de seguridad del servicio: 6000 eventos

SERVICE_SEARCH = "buscar_eventos"
ATTR_CONFIG_ENTRY = "config_entry"
ATTR_FROM = "desde"
ATTR_TO = "hasta"

EVENT_ALLOWED = "permitido"
EVENT_DENIED = "rechazado"
EVENT_DOOR = "puerta"
EVENT_OTHER = "otro"
EVENT_TYPES = [EVENT_ALLOWED, EVENT_DENIED, EVENT_DOOR]

# Eventos de acceso (major 5). "minor" -> (texto, tipo)
MINOR: dict[int, tuple[str, str]] = {
    1: ("Acceso con tarjeta", EVENT_ALLOWED),
    9: ("Tarjeta no registrada", EVENT_DENIED),
    21: ("Puerta desbloqueada", EVENT_DOOR),
    22: ("Puerta bloqueada", EVENT_DOOR),
    38: ("Acceso con huella", EVENT_ALLOWED),
    39: ("Huella rechazada", EVENT_DENIED),
    75: ("Acceso con rostro", EVENT_ALLOWED),
    76: ("Rostro rechazado", EVENT_DENIED),
    113: ("Acceso concedido", EVENT_ALLOWED),
}

# El método sale del minor: el terminal manda siempre el mismo currentVerifyMode (cardOrFaceOrFp)
MINOR_METHOD: dict[int, str] = {
    1: "Tarjeta",
    9: "Tarjeta",
    38: "Huella",
    39: "Huella",
    75: "Rostro",
    76: "Rostro",
}

# attendanceStatus -> texto (si no está, se usa el "label" que manda el terminal)
ATTENDANCE: dict[str, str] = {
    "checkIn": "Entrada",
    "checkOut": "Salida",
    "breakOut": "Salida a descanso",
    "breakIn": "Vuelta de descanso",
    "overtimeIn": "Entrada horas extra",
    "overtimeOut": "Salida horas extra",
}

NAMES_REFRESH_S = 600  # el mapa legajo -> nombre se relee cada 10 min

# Sólo para minors que no están en MINOR_METHOD
METHOD: dict[str, str] = {
    "face": "Rostro",
    "card": "Tarjeta",
    "fingerPrint": "Huella",
    "password": "Clave",
    "cardOrFace": "Rostro o tarjeta",
    "faceOrFpOrCardOrPw": "Rostro",
    "cardOrFaceOrPw": "Rostro, tarjeta o clave",
    "cardOrFaceOrFp": "Rostro, tarjeta o huella",
    "cardAndPw": "Tarjeta y clave",
    "cardAndFace": "Tarjeta y rostro",
    "faceAndPw": "Rostro y clave",
    "fpOrCard": "Huella o tarjeta",
    "employeeNoAndPw": "Legajo y clave",
    "invalid": "-",
}

FRONTEND_URL = f"/{DOMAIN}/matterai-hik-cards.js"
BRAND_URL = f"/{DOMAIN}/brand"
