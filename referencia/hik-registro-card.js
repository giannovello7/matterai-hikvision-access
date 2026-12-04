/*
 * MatterAI - Registro de accesos Hikvision (card para Home Assistant)
 * Archivo: /homeassistant/www/hik-registro-card.js
 * Recurso: /local/hik-registro-card.js (Módulo JavaScript)
 * Usa el servicio rest_command.hik_eventos del paquete hikvision_oficina.yaml
 *
 * YAML de la card:
 *   type: custom:hik-registro-card
 *   title: Registro de accesos
 *   service: rest_command.hik_eventos   # opcional
 */

// Códigos "minor" de eventos de acceso (major 5). Ajustables si el terminal reporta otros.
const MINOR = {
  1: { txt: "Acceso con tarjeta", tipo: "ok" },
  9: { txt: "Tarjeta no registrada", tipo: "denegado" },
  21: { txt: "Puerta desbloqueada", tipo: "puerta" },
  22: { txt: "Puerta bloqueada", tipo: "puerta" },
  38: { txt: "Acceso con huella", tipo: "ok" },
  39: { txt: "Huella rechazada", tipo: "denegado" },
  75: { txt: "Acceso con rostro", tipo: "ok" },
  76: { txt: "Rostro rechazado", tipo: "denegado" },
  113: { txt: "Acceso concedido", tipo: "ok" },
};

const METODO = {
  face: "Rostro", card: "Tarjeta", fingerPrint: "Huella", password: "Clave",
  cardOrFace: "Rostro/Tarjeta", faceOrFpOrCardOrPw: "Rostro", invalid: "-",
};

const PAGE_SIZE = 30;        // resultados por consulta al terminal
const MAX_PAGES = 200;       // tope de seguridad (6000 eventos)
const ROWS_PER_VIEW = 50;    // filas por página en la tabla

function pad(n) { return String(n).padStart(2, "0"); }

// Fecha local -> "YYYY-MM-DDTHH:MM:SS-03:00"
function isoLocal(d) {
  const off = -d.getTimezoneOffset();
  const s = off >= 0 ? "+" : "-";
  const a = Math.abs(off);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` +
    `${s}${pad(Math.floor(a / 60))}:${pad(a % 60)}`;
}

function inputValue(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function clasificar(ev) {
  const m = MINOR[ev.minor];
  const conPersona = !!(ev.name || ev.employeeNoString);
  let tipo = m ? m.tipo : (conPersona ? "ok" : "otro");
  let txt = m ? m.txt : `Evento ${ev.minor}`;
  if (conPersona && !m) txt = "Acceso";
  return { tipo, txt };
}

class HikRegistroCard extends HTMLElement {
  setConfig(config) {
    this._config = { title: "Registro de accesos", service: "rest_command.hik_eventos", ...config };
    this._eventos = [];
    this._vista = 0;
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._preset("hoy", true);
  }

  getCardSize() { return 8; }

  _render() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        ha-card { padding: 16px; }
        h2 { margin: 0 0 12px; font-size: 1.3em; font-weight: 500; }
        .fila { display: flex; flex-wrap: wrap; gap: 8px; align-items: end; margin-bottom: 10px; }
        label { display: flex; flex-direction: column; font-size: .8em; color: var(--secondary-text-color); gap: 2px; }
        input, select {
          font: inherit; font-size: .95em; padding: 6px 8px; border-radius: 6px;
          border: 1px solid var(--divider-color); background: var(--card-background-color);
          color: var(--primary-text-color);
        }
        button {
          font: inherit; font-size: .9em; padding: 7px 12px; border-radius: 6px; cursor: pointer;
          border: 1px solid var(--divider-color); background: var(--secondary-background-color);
          color: var(--primary-text-color);
        }
        button.pri { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
        button:disabled { opacity: .5; cursor: default; }
        .chips button { padding: 4px 10px; border-radius: 14px; font-size: .85em; }
        .estado { font-size: .85em; color: var(--secondary-text-color); margin: 6px 0; min-height: 1.2em; }
        .resumen { display: flex; gap: 14px; font-size: .9em; margin: 4px 0 8px; flex-wrap: wrap; }
        table { width: 100%; border-collapse: collapse; font-size: .9em; }
        th, td { text-align: left; padding: 7px 6px; border-bottom: 1px solid var(--divider-color); }
        th { color: var(--secondary-text-color); font-weight: 500; font-size: .85em; }
        tbody tr:hover { background: var(--secondary-background-color); }
        .tag { padding: 2px 8px; border-radius: 10px; font-size: .8em; white-space: nowrap; }
        .ok { background: rgba(67,160,71,.15); color: #2e7d32; }
        .denegado { background: rgba(229,57,53,.15); color: #c62828; }
        .puerta { background: rgba(30,136,229,.12); color: #1565c0; }
        .otro { background: rgba(120,120,120,.15); color: var(--secondary-text-color); }
        .pie { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; gap: 8px; flex-wrap: wrap; }
        .vacio { text-align: center; padding: 20px; color: var(--secondary-text-color); }
        .wrap { overflow-x: auto; }
      </style>
      <ha-card>
        <h2>${esc(this._config.title)}</h2>
        <div class="fila chips">
          <button data-p="hoy">Hoy</button>
          <button data-p="ayer">Ayer</button>
          <button data-p="7">7 días</button>
          <button data-p="30">30 días</button>
          <button data-p="mes">Este mes</button>
        </div>
        <div class="fila">
          <label>Desde<input type="datetime-local" id="desde"></label>
          <label>Hasta<input type="datetime-local" id="hasta"></label>
          <button class="pri" id="buscar">Buscar</button>
        </div>
        <div class="fila">
          <label>Persona<input type="search" id="persona" placeholder="Nombre o legajo"></label>
          <label>Tipo
            <select id="tipo">
              <option value="personas">Accesos (con persona)</option>
              <option value="ok">Solo permitidos</option>
              <option value="denegado">Solo rechazados</option>
              <option value="puerta">Movimientos de puerta</option>
              <option value="todos">Todos los eventos</option>
            </select>
          </label>
          <button id="csv">Exportar CSV</button>
        </div>
        <div class="estado" id="estado"></div>
        <div class="resumen" id="resumen"></div>
        <div class="wrap"><table>
          <thead><tr><th>Fecha</th><th>Hora</th><th>Persona</th><th>Legajo</th><th>Método</th><th>Evento</th></tr></thead>
          <tbody id="tabla"></tbody>
        </table></div>
        <div class="pie">
          <span id="paginas"></span>
          <span><button id="ant">‹ Anterior</button> <button id="sig">Siguiente ›</button></span>
        </div>
      </ha-card>`;

    const $ = (id) => this.shadowRoot.getElementById(id);
    this.shadowRoot.querySelectorAll("[data-p]").forEach((b) =>
      b.addEventListener("click", () => this._preset(b.dataset.p, true)));
    $("buscar").addEventListener("click", () => this._buscar());
    $("persona").addEventListener("input", () => { this._vista = 0; this._pintar(); });
    $("tipo").addEventListener("change", () => { this._vista = 0; this._pintar(); });
    $("csv").addEventListener("click", () => this._csv());
    $("ant").addEventListener("click", () => { this._vista--; this._pintar(); });
    $("sig").addEventListener("click", () => { this._vista++; this._pintar(); });
  }

  _preset(p, buscar) {
    const $ = (id) => this.shadowRoot.getElementById(id);
    const ahora = new Date();
    const ini = new Date(ahora); ini.setHours(0, 0, 0, 0);
    let fin = new Date(ahora); fin.setHours(23, 59, 0, 0);
    if (p === "ayer") { ini.setDate(ini.getDate() - 1); fin = new Date(ini); fin.setHours(23, 59, 0, 0); }
    if (p === "7") ini.setDate(ini.getDate() - 6);
    if (p === "30") ini.setDate(ini.getDate() - 29);
    if (p === "mes") ini.setDate(1);
    $("desde").value = inputValue(ini);
    $("hasta").value = inputValue(fin);
    if (buscar && this._hass) this._buscar();
  }

  async _consultar(desde, hasta, pos) {
    const [domain, service] = this._config.service.split(".");
    const res = await this._hass.callService(domain, service,
      { desde, hasta, pos, max: PAGE_SIZE }, undefined, false, true);
    const r = res && res.response;
    if (!r) throw new Error("Sin respuesta del servicio");
    if (r.status !== 200) throw new Error(`El terminal respondió ${r.status}`);
    const c = typeof r.content === "string" ? JSON.parse(r.content) : r.content;
    return c.AcsEvent || {};
  }

  async _buscar() {
    const $ = (id) => this.shadowRoot.getElementById(id);
    const d = $("desde").value, h = $("hasta").value;
    if (!d || !h) return;
    const desde = isoLocal(new Date(d));
    const hastaDate = new Date(h); hastaDate.setSeconds(59);
    const hasta = isoLocal(hastaDate);
    $("buscar").disabled = true;
    $("estado").textContent = "Consultando el terminal…";
    const eventos = [];
    let truncado = false;
    try {
      let pos = 0;
      for (let i = 0; i < MAX_PAGES; i++) {
        const a = await this._consultar(desde, hasta, pos);
        const lista = a.InfoList || [];
        eventos.push(...lista);
        pos += lista.length;
        $("estado").textContent = `Consultando el terminal… ${eventos.length} eventos`;
        if (a.responseStatusStrg !== "MORE" || lista.length === 0) break;
        if (i === MAX_PAGES - 1) truncado = true;
      }
      eventos.sort((x, y) => (y.time || "").localeCompare(x.time || "") || (y.serialNo || 0) - (x.serialNo || 0));
      this._eventos = eventos.map((ev) => ({ ...ev, _c: clasificar(ev) }));
      this._vista = 0;
      $("estado").textContent = truncado
        ? `Se muestran los primeros ${eventos.length} eventos. Acotá el rango de fechas.`
        : "";
    } catch (e) {
      this._eventos = [];
      $("estado").textContent = `Error: ${e.message || e}`;
    }
    $("buscar").disabled = false;
    this._pintar();
  }

  _filtrados() {
    const $ = (id) => this.shadowRoot.getElementById(id);
    const q = $("persona").value.trim().toLowerCase();
    const t = $("tipo").value;
    return this._eventos.filter((ev) => {
      const conPersona = !!(ev.name || ev.employeeNoString);
      if (t === "personas" && !conPersona && ev._c.tipo !== "denegado") return false;
      if (["ok", "denegado", "puerta"].includes(t) && ev._c.tipo !== t) return false;
      if (q && !`${ev.name || ""} ${ev.employeeNoString || ""} ${ev.cardNo || ""}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }

  _pintar() {
    const $ = (id) => this.shadowRoot.getElementById(id);
    const lista = this._filtrados();
    const paginas = Math.max(1, Math.ceil(lista.length / ROWS_PER_VIEW));
    this._vista = Math.min(Math.max(0, this._vista), paginas - 1);
    const vista = lista.slice(this._vista * ROWS_PER_VIEW, (this._vista + 1) * ROWS_PER_VIEW);

    const ok = lista.filter((e) => e._c.tipo === "ok").length;
    const den = lista.filter((e) => e._c.tipo === "denegado").length;
    const personas = new Set(lista.filter((e) => e.name).map((e) => e.name)).size;
    $("resumen").innerHTML = this._eventos.length
      ? `<span><b>${lista.length}</b> eventos</span><span><b>${ok}</b> permitidos</span>` +
        `<span><b>${den}</b> rechazados</span><span><b>${personas}</b> personas</span>`
      : "";

    $("tabla").innerHTML = vista.length ? vista.map((ev) => {
      const t = (ev.time || "").slice(0, 19).split("T");
      const f = t[0] ? t[0].split("-").reverse().join("/") : "";
      return `<tr>
        <td>${esc(f)}</td><td>${esc(t[1] || "")}</td>
        <td>${esc(ev.name || "-")}</td><td>${esc(ev.employeeNoString || "")}</td>
        <td>${esc(METODO[ev.currentVerifyMode] ?? ev.currentVerifyMode ?? "-")}</td>
        <td><span class="tag ${ev._c.tipo}">${esc(ev._c.txt)}</span></td></tr>`;
    }).join("") : `<tr><td colspan="6" class="vacio">Sin eventos para mostrar</td></tr>`;

    $("paginas").textContent = lista.length ? `Página ${this._vista + 1} de ${paginas}` : "";
    $("ant").disabled = this._vista <= 0;
    $("sig").disabled = this._vista >= paginas - 1;
  }

  _csv() {
    const lista = this._filtrados();
    if (!lista.length) return;
    const filas = [["Fecha", "Hora", "Persona", "Legajo", "Tarjeta", "Metodo", "Evento", "Puerta"]];
    lista.forEach((ev) => {
      const t = (ev.time || "").slice(0, 19).split("T");
      filas.push([t[0] || "", t[1] || "", ev.name || "", ev.employeeNoString || "", ev.cardNo || "",
        METODO[ev.currentVerifyMode] ?? ev.currentVerifyMode ?? "", ev._c.txt, ev.doorNo ?? ""]);
    });
    const csv = "﻿" + filas.map((f) => f.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(";")).join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    a.download = `accesos_${this.shadowRoot.getElementById("desde").value.slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  static getStubConfig() { return { title: "Registro de accesos" }; }
}

customElements.define("hik-registro-card", HikRegistroCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "hik-registro-card",
  name: "Registro de accesos Hikvision",
  description: "Historial del terminal con búsqueda por fechas, persona y tipo (MatterAI)",
});
