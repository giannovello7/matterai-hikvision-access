<p align="center"><a href="https://matterai.com.ar"><img src="logo.png" alt="MatterAI" height="80"></a></p>

# MatterAI Hikvision Access

Integración de Home Assistant para **terminales de acceso Hikvision** (probada con el terminal facial **DS-K1T320MFWX**) por **ISAPI local**: sin nube, sin Hik-Connect y sin el SDK de Hikvision.

- Abrir la puerta desde Home Assistant.
- Saber quién entró, a qué hora y cómo (rostro, huella, tarjeta, clave).
- Disparar automatizaciones con cada acceso permitido, rechazado o movimiento de puerta.
- Ver la cámara del terminal.
- Registro de accesos con búsqueda por fechas, persona y tipo, y exportación a CSV.
- Varios terminales en la misma casa u oficina.

## Instalación (HACS)

1. En Home Assistant abrí **HACS**.
2. Arriba a la derecha tocá **⋮ → Repositorios personalizados**.
3. En *Repositorio* pegá `https://github.com/giannovello7/matterai-hikvision-access`, en *Tipo* elegí **Integración** y tocá **Agregar**.
4. Buscá **MatterAI Hikvision Access** en HACS, entrá y tocá **Descargar** (la última versión).
5. Reiniciá Home Assistant (**Ajustes → Sistema → ⏻ → Reiniciar Home Assistant**).
6. Andá a **Ajustes → Dispositivos y servicios → + Agregar integración** y buscá **MatterAI Hikvision Access**.
7. Completá la **IP del terminal**, el **usuario** (normalmente `admin`) y la **clave**. Se valida contra el equipo y queda agregado con su modelo, serie y firmware.

Para sumar otro terminal, repetí el paso 6.

Las actualizaciones aparecen solas en **Ajustes → Actualizaciones** (o en HACS). Después de actualizar, reiniciá Home Assistant.

> El terminal tiene que estar en la misma red que Home Assistant, con ISAPI habilitado (viene así de fábrica). Cuidado con la clave: después de varios intentos fallidos el terminal bloquea la IP unos minutos.

## Qué crea

Por cada terminal, un dispositivo con:

| Entidad | Tipo | Para qué |
|---|---|---|
| Abrir puerta | botón | Abre la puerta (una por puerta) |
| Último acceso | sensor | Nombre de la última persona. Atributos: `hora`, `metodo`, `permitido`, `legajo`, `tarjeta`, `asistencia`, `estado_asistencia`, `etiqueta_asistencia`, `evento`, `puerta` |
| Hora del último acceso | sensor (timestamp) | Cuándo fue |
| Online | sensor binario (conectividad) | Si el terminal responde |
| Acceso | evento | Dispara en cada evento nuevo, con tipo `permitido`, `rechazado` o `puerta` |
| Cámara | cámara | Stream RTSP del terminal |

Los eventos no se repiten: se recuerda el último visto (también después de reiniciar Home Assistant).

### Opciones

En **Ajustes → Dispositivos y servicios → MatterAI Hikvision Access → Configurar**:

- **Consultar eventos cada**: segundos entre consultas (5 por defecto).
- **Cantidad de puertas**: un botón *Abrir puerta* por cada una.
- **Crear la cámara**, **puerto RTSP** (554) y **canal** (101 principal, 102 secundario).

## Cards

Vienen con la integración y se cargan solas: no hay que agregar recursos. En un dashboard: **Editar → + Agregar tarjeta** y buscá «MatterAI».

### Control de acceso (la completa)

```yaml
type: custom:matterai-hik-access-card
# title: Oficina          # opcional (por defecto, el nombre del terminal)
# config_entry: 01J...    # opcional: fija un terminal. Si hay varios y no se pone, la card muestra un selector.
# camera: true            # opcional: cámara del terminal
# cameras:                # opcional: más cámaras (por ejemplo las de Frigate)
#   - camera.entrada
# confirm_open: false     # opcional: pide confirmación antes de abrir
# personas: true          # opcional: pestaña Personas (sólo para administradores)
```

- Cámara en vivo (la del terminal y las que agregues con `cameras`) y botón grande **Abrir puerta** (uno por puerta).
- Estado del terminal (en línea / sin conexión) y **último acceso** con persona, método y hora.
- **Actividad de hoy**: resumen (accesos, rechazados, personas, primer ingreso) y la lista en vivo, que se actualiza sola con cada evento.
- **Registro** (con columna *Asistencia*): atajos (Hoy, Ayer, 7 días, 30 días, Este mes) o rango libre, filtro por persona / legajo / tarjeta y por tipo, resumen, páginas y **Exportar CSV**. Tocando un nombre se filtra por esa persona.
- **Personas** (sólo la ven los administradores de Home Assistant): ver más abajo.
- **Asistencia**: una fila por persona y por día con entrada, última pasada, permanencia y cantidad de pasadas. También se exporta a CSV.

En un dashboard de una sola columna (vista *Panel*) la card se acomoda en dos columnas; en el celular, en una.

### Sólo el registro

`custom:matterai-hik-registro-card` (el nombre de las primeras versiones) muestra la card completa. Para ver sólo el historial, sin cámara ni botón:

```yaml
type: custom:matterai-hik-registro-card
solo_registro: true
```

## Personas

Desde la pestaña **Personas** de la card (o con los servicios) se administran las personas del terminal:

- Lista con búsqueda, tarjetas, si tiene rostro, cuántas huellas y la vigencia.
- **Agregar persona**: legajo, nombre, tipo (normal, visita o lista negra), habilitada, **administrador del terminal** (puede entrar al menú del equipo) y vigencia (sin vencimiento, o desde / hasta).
- **Editar**: se cambia sólo lo que se toca; lo demás queda como estaba en el terminal.
- **Tarjetas**: agregar y borrar.
- **Rostro**: subir una foto (desde el celular abre la cámara) o sacarla con la cámara del propio terminal. Se achica sola a lo que acepta el equipo (JPEG de menos de 200 KB).
- **Huella**: el terminal pide apoyar el dedo y la guarda (espera hasta un minuto).
- **Borrar persona** (borra también sus tarjetas, rostro y huellas).
- **Descargar respaldo**: JSON y CSV con todas las personas y sus tarjetas. Las fotos y las huellas no salen del terminal, así que no van en el respaldo.

> Antes de empezar a modificar, descargá un respaldo.

Servicios (sólo administradores; las automatizaciones y scripts también pueden usarlos): `listar_personas`, `guardar_persona`, `borrar_persona`, `agregar_tarjeta`, `borrar_tarjeta`, `cargar_rostro`, `borrar_rostro` y `capturar_huella`. Ejemplo:

```yaml
action: matterai_hikvision_access.guardar_persona
data:
  legajo: "12"
  nombre: Juan Gómez
  administrador: false
  hasta: "2027-03-01 18:00:00"   # visita con vencimiento
  tarjeta: "1234567890"
```

## Si cambia la IP del terminal

- **Sola**: si el router le da otra IP, Home Assistant reconoce el terminal por su MAC y actualiza la dirección sin que hagas nada.
- **A mano**: **Ajustes → Dispositivos y servicios → MatterAI Hikvision Access → ⋮ → Reconfigurar**. Ahí se cambia la IP, el usuario o la clave (la clave vacía deja la que estaba). Se verifica que sea el mismo terminal.

Igual conviene fijarle la IP en el router (reserva DHCP).

## Si algo falla

- El sensor **Online** tiene atributos con el último error (`ultimo_error`, `tipo_error`, `hora_ultimo_error`), las fallas seguidas y cuántas consultas anduvieron y cuántas no. Una falla suelta no lo pasa a *Desconectado*: recién a la tercera seguida.
- **Ajustes → Dispositivos y servicios → MatterAI Hikvision Access → ⋮ → Descargar diagnóstico** baja todo eso en un archivo (sin la clave).
- Si después de actualizar la card se ve igual que antes, recargá la página sin caché (Ctrl+F5) o, en la app del celular, *Ajustes de la app → Depuración → Borrar caché del frontend*.

## Automatizaciones

Ejemplo: avisar al celular cuando alguien entra.

```yaml
triggers:
  - trigger: state
    entity_id: event.oficina_acceso
    not_from: unavailable
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.attributes.event_type == 'permitido' }}"
actions:
  - action: notify.mobile_app_mi_celular
    data:
      message: >-
        Entró {{ trigger.to_state.attributes.nombre }}
        ({{ trigger.to_state.attributes.metodo }})
```

Atributos del evento: `event_type`, `nombre`, `legajo`, `tarjeta`, `metodo`, `asistencia`, `estado_asistencia`, `etiqueta_asistencia`, `hora`, `evento`, `puerta`, `minor`, `serie`.

También se dispara el evento de Home Assistant `matterai_hikvision_access_evento` con los mismos datos.

## Servicio `matterai_hikvision_access.buscar_eventos`

Devuelve todos los eventos entre dos fechas (pagina solo contra el terminal).

```yaml
action: matterai_hikvision_access.buscar_eventos
data:
  desde: "2026-12-01 00:00:00"
  hasta: "2026-12-04 23:59:59"
  # config_entry: ...   # obligatorio sólo si hay más de un terminal
response_variable: registro
```

Respuesta: `terminal`, `total`, `truncado` (si se cortó en 6000 eventos) y `eventos` (del más nuevo al más viejo), cada uno con `hora`, `nombre`, `legajo`, `tarjeta`, `metodo`, `asistencia`, `estado_asistencia`, `etiqueta_asistencia`, `evento`, `tipo`, `permitido`, `puerta`, `minor` y `serie`.

## Detalles técnicos

- ISAPI por HTTP con autenticación digest.
  - Abrir: `PUT /ISAPI/AccessControl/RemoteControl/door/{n}`.
  - Eventos: `POST /ISAPI/AccessControl/AcsEvent?format=json` (major 5). Las fechas van con zona horaria; sin ella el terminal responde `400 badJsonContent`.
  - Equipo: `GET /ISAPI/System/deviceInfo`. El número de serie identifica al terminal.
- Cámara: `rtsp://usuario:clave@IP:554/Streaming/Channels/101`.
- Este terminal no funciona con el SDK de Hikvision (responde *DeviceType 10547*), por eso se usa sólo ISAPI.

### Nombre, método y asistencia

- **Nombre**: los eventos de rostro no traen el nombre, sólo el legajo. La integración lo busca en las personas del terminal (relee la lista cada 10 minutos, o en el momento si aparece un legajo nuevo). Si el legajo no tiene persona cargada, muestra «Usuario <legajo>».
- **Método**: sale del tipo de evento (`minor`). El terminal manda siempre el mismo `currentVerifyMode` (`cardOrFaceOrFp`), que es el modo configurado y no el que se usó: 1 y 9 tarjeta, 38 y 39 huella, 75 y 76 rostro.
- **Asistencia**: el estado que marca el terminal (`attendanceStatus`, por ejemplo `checkIn`) y su etiqueta (`label`, por ejemplo «Check In»). En la card y en el CSV se muestra como Entrada, Salida, Salida a descanso, Vuelta de descanso, etc.

Eventos reconocidos (`minor`): 1 tarjeta OK, 9 tarjeta no registrada, 21 puerta desbloqueada, 22 puerta bloqueada, 38 huella OK, 39 huella rechazada, 75 rostro OK, 76 rostro rechazado, 113 acceso concedido. Si llega otro código con una persona, cuenta como permitido.

La carpeta `referencia/` tiene la configuración YAML y la card con las que se probó el terminal antes de esta integración. No forma parte de la integración.

## Licencia

[MIT](LICENSE), © MatterAI. El nombre y el logo de MatterAI son marcas: ver [NOTICE.md](NOTICE.md). Hikvision es una marca de su dueño; este proyecto no está afiliado a Hikvision.
