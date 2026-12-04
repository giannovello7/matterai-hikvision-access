/*
 * MatterAI Hikvision Access - cards de Home Assistant
 * Las sirve la integración y se cargan solas (no hace falta agregar recursos).
 *
 * Card completa (cámara, abrir puerta, último acceso, actividad, registro y asistencia):
 *   type: custom:matterai-hik-access-card
 *   title: Oficina              # opcional (por defecto, el nombre del terminal)
 *   config_entry: 01J...        # opcional: fija un terminal; si hay varios y no se pone, se elige en la card
 *   camera: true                # opcional: mostrar la cámara (true)
 *   confirm_open: false         # opcional: pedir confirmación antes de abrir
 *
 * Sólo el registro (sin cámara ni puerta):
 *   type: custom:matterai-hik-registro-card
 */

(() => {
  const DOMAIN = "matterai_hikvision_access";
  const LOGO = `/${DOMAIN}/brand/icon.png`;
  const ROWS = 50;

  // ---------- utilidades ----------
  const pad = (n) => String(n).padStart(2, "0");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // Fecha local -> "YYYY-MM-DDTHH:MM:SS-03:00" (el terminal exige la zona horaria)
  function isoLocal(d) {
    const off = -d.getTimezoneOffset();
    const a = Math.abs(off);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
      `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` +
      `${off >= 0 ? "+" : "-"}${pad(Math.floor(a / 60))}:${pad(a % 60)}`;
  }
  const inputValue = (d) =>
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

  // "2026-12-04T10:05:33-03:00" -> { fecha: "04/12/2026", hora: "10:05:33", dia: "2026-12-04" }
  function partes(hora) {
    const t = String(hora || "").slice(0, 19).split("T");
    return { dia: t[0] || "", fecha: t[0] ? t[0].split("-").reverse().join("/") : "", hora: t[1] || "" };
  }

  function haceCuanto(hora) {
    const d = new Date(hora);
    if (isNaN(d)) return "";
    const s = Math.round((Date.now() - d.getTime()) / 1000);
    if (s < 60) return "recién";
    if (s < 3600) return `hace ${Math.floor(s / 60)} min`;
    if (s < 86400) return `hace ${Math.floor(s / 3600)} h`;
    const dias = Math.floor(s / 86400);
    return dias === 1 ? "ayer" : `hace ${dias} días`;
  }

  function iniciales(nombre) {
    const p = String(nombre || "").trim().split(/\s+/).filter(Boolean);
    if (!p.length) return "?";
    return (p[0][0] + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase();
  }

  function rango(p) {
    const ahora = new Date();
    const ini = new Date(ahora); ini.setHours(0, 0, 0, 0);
    let fin = new Date(ahora); fin.setHours(23, 59, 0, 0);
    if (p === "ayer") { ini.setDate(ini.getDate() - 1); fin = new Date(ini); fin.setHours(23, 59, 0, 0); }
    if (p === "7") ini.setDate(ini.getDate() - 6);
    if (p === "30") ini.setDate(ini.getDate() - 29);
    if (p === "mes") ini.setDate(1);
    return [ini, fin];
  }

  function descargarCsv(nombre, filas) {
    const csv = "﻿" + filas.map((f) => f.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(";")).join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    a.download = nombre;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  async function buscar(hass, entry, desde, hasta) {
    const data = { desde: isoLocal(desde), hasta: isoLocal(hasta) };
    if (entry) data.config_entry = entry;
    const res = await hass.callService(DOMAIN, "buscar_eventos", data, undefined, false, true);
    return (res && res.response) || { eventos: [] };
  }

  async function terminales(hass) {
    try { return await hass.callWS({ type: `${DOMAIN}/terminales` }); } catch (e) { return []; }
  }

  // Entidades de un terminal, a partir del registro de entidades del frontend
  function entidades(hass, entry) {
    const out = { puertas: [] };
    if (!hass.entities || !hass.devices) return out;
    const dev = Object.values(hass.devices).find((d) => (d.config_entries || []).includes(entry));
    if (!dev) return out;
    out.device = dev;
    for (const e of Object.values(hass.entities)) {
      if (e.device_id !== dev.id || e.platform !== DOMAIN) continue;
      const dom = e.entity_id.split(".")[0];
      const k = e.translation_key;
      if (dom === "button") out.puertas.push(e.entity_id);
      else if (dom === "camera") out.camara = e.entity_id;
      else if (dom === "event") out.evento = e.entity_id;
      else if (dom === "binary_sensor") out.online = e.entity_id;
      else if (k === "ultimo_acceso") out.ultimo = e.entity_id;
      else if (k === "hora_ultimo_acceso") out.hora = e.entity_id;
    }
    out.puertas.sort();
    return out;
  }

  // ---------- estilos comunes ----------
  const CSS = `
    :host { --ok: #2e7d32; --okbg: rgba(67,160,71,.15); --no: #c62828; --nobg: rgba(229,57,53,.15);
            --pu: #1565c0; --pubg: rgba(30,136,229,.12); }
    ha-card { padding: 16px; container-type: inline-size; overflow: hidden; }
    .cab { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
    .cab img { width: 34px; height: 34px; border-radius: 9px; flex: none; }
    .cab h2 { margin: 0; font-size: 1.3em; font-weight: 500; flex: 1; min-width: 120px; }
    .chip { display: inline-flex; align-items: center; gap: 6px; font-size: .8em; padding: 3px 10px; border-radius: 12px;
            background: var(--secondary-background-color); color: var(--secondary-text-color); white-space: nowrap; }
    .chip .pt { width: 8px; height: 8px; border-radius: 50%; background: #9e9e9e; }
    .chip.on .pt { background: #43a047; } .chip.off .pt { background: #e53935; }
    .fila { display: flex; flex-wrap: wrap; gap: 8px; align-items: end; margin-bottom: 10px; }
    label { display: flex; flex-direction: column; font-size: .8em; color: var(--secondary-text-color); gap: 2px; }
    input, select { font: inherit; font-size: .95em; padding: 6px 8px; border-radius: 6px; border: 1px solid var(--divider-color);
                    background: var(--card-background-color); color: var(--primary-text-color); }
    button { font: inherit; font-size: .9em; padding: 7px 12px; border-radius: 6px; cursor: pointer; border: 1px solid var(--divider-color);
             background: var(--secondary-background-color); color: var(--primary-text-color); }
    button.pri { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
    button:disabled { opacity: .5; cursor: default; }
    .chips button { padding: 4px 10px; border-radius: 14px; font-size: .85em; }
    .chips button.sel { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
    .estado { font-size: .85em; color: var(--secondary-text-color); margin: 6px 0; min-height: 1.2em; }
    .kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 6px 0 12px; }
    .kpi { background: var(--secondary-background-color); border-radius: 10px; padding: 8px 10px; }
    .kpi b { display: block; font-size: 1.35em; font-weight: 600; }
    .kpi span { font-size: .75em; color: var(--secondary-text-color); }
    table { width: 100%; border-collapse: collapse; font-size: .9em; }
    th, td { text-align: left; padding: 7px 6px; border-bottom: 1px solid var(--divider-color); }
    th { color: var(--secondary-text-color); font-weight: 500; font-size: .85em; white-space: nowrap; }
    tbody tr:hover { background: var(--secondary-background-color); }
    td.p { cursor: pointer; } td.p:hover { text-decoration: underline; }
    .tag { padding: 2px 8px; border-radius: 10px; font-size: .8em; white-space: nowrap; }
    .permitido { background: var(--okbg); color: var(--ok); } .rechazado { background: var(--nobg); color: var(--no); }
    .puerta { background: var(--pubg); color: var(--pu); } .otro { background: rgba(120,120,120,.15); color: var(--secondary-text-color); }
    .pie { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; gap: 8px; flex-wrap: wrap; }
    .vacio { text-align: center; padding: 20px; color: var(--secondary-text-color); }
    .wrap { overflow-x: auto; }
    .hecho { margin-top: 12px; font-size: .75em; color: var(--secondary-text-color); text-align: right; }
    .hecho a { color: inherit; }
    [hidden] { display: none !important; }
  `;

  // ---------- registro (búsqueda, filtros, asistencia y CSV) ----------
  // Se usa dentro de la card completa y también como card sola.
  class Registro {
    constructor(root, getHass, getEntry) {
      this.root = root; this.getHass = getHass; this.getEntry = getEntry;
      this.eventos = []; this.vista = 0; this.modo = "registro"; this.preset = "hoy";
      root.innerHTML = `
        <div class="fila chips" data-r="presets">
          <button data-p="hoy" class="sel">Hoy</button><button data-p="ayer">Ayer</button>
          <button data-p="7">7 días</button><button data-p="30">30 días</button><button data-p="mes">Este mes</button>
        </div>
        <div class="fila">
          <label>Desde<input type="datetime-local" data-r="desde"></label>
          <label>Hasta<input type="datetime-local" data-r="hasta"></label>
          <button class="pri" data-r="buscar">Buscar</button>
        </div>
        <div class="fila">
          <label>Persona<input type="search" data-r="persona" placeholder="Nombre, legajo o tarjeta"></label>
          <label data-r="tipo-l">Tipo
            <select data-r="tipo">
              <option value="personas">Accesos (con persona)</option>
              <option value="permitido">Sólo permitidos</option>
              <option value="rechazado">Sólo rechazados</option>
              <option value="puerta">Movimientos de puerta</option>
              <option value="todos">Todos los eventos</option>
            </select>
          </label>
          <button data-r="csv">Exportar CSV</button>
        </div>
        <div class="estado" data-r="estado"></div>
        <div class="kpis" data-r="kpis" hidden></div>
        <div class="wrap"><table><thead data-r="thead"></thead><tbody data-r="tabla"></tbody></table></div>
        <div class="pie"><span data-r="paginas"></span>
          <span><button data-r="ant">‹ Anterior</button> <button data-r="sig">Siguiente ›</button></span></div>`;
      const $ = (k) => root.querySelector(`[data-r="${k}"]`);
      this.$ = $;
      root.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => this.setPreset(b.dataset.p, true)));
      $("buscar").addEventListener("click", () => { this.marcarPreset(null); this.buscar(); });
      ["desde", "hasta"].forEach((k) => $(k).addEventListener("change", () => this.marcarPreset(null)));
      $("persona").addEventListener("input", () => { this.vista = 0; this.pintar(); });
      $("tipo").addEventListener("change", () => { this.vista = 0; this.pintar(); });
      $("csv").addEventListener("click", () => this.csv());
      $("ant").addEventListener("click", () => { this.vista--; this.pintar(); });
      $("sig").addEventListener("click", () => { this.vista++; this.pintar(); });
      $("tabla").addEventListener("click", (e) => {
        const td = e.target.closest("td.p");
        if (td) { $("persona").value = td.dataset.q; this.vista = 0; this.pintar(); }
      });
      this.setPreset("hoy", false);
      this.pintar();
    }

    setModo(m) { this.modo = m; this.$("tipo-l").hidden = m === "asistencia"; this.vista = 0; this.pintar(); }

    marcarPreset(p) {
      this.preset = p;
      this.root.querySelectorAll("[data-p]").forEach((b) => b.classList.toggle("sel", b.dataset.p === p));
    }

    setPreset(p, go) {
      const [ini, fin] = rango(p);
      this.$("desde").value = inputValue(ini);
      this.$("hasta").value = inputValue(fin);
      this.marcarPreset(p);
      if (go) this.buscar();
    }

    async buscar() {
      const hass = this.getHass();
      const d = this.$("desde").value, h = this.$("hasta").value;
      if (!hass || !d || !h) return;
      const hasta = new Date(h); hasta.setSeconds(59);
      const n = (this.pedido = (this.pedido || 0) + 1);
      this.$("buscar").disabled = true;
      this.$("estado").textContent = "Consultando el terminal…";
      try {
        const r = await buscar(hass, this.getEntry(), new Date(d), hasta);
        if (n !== this.pedido) return;
        this.eventos = r.eventos || [];
        this.vista = 0;
        this.$("estado").textContent = r.truncado
          ? `Se muestran los primeros ${this.eventos.length} eventos. Acotá el rango de fechas.` : "";
      } catch (e) {
        if (n !== this.pedido) return;
        this.eventos = [];
        this.$("estado").textContent = `Error: ${e.message || e}`;
      }
      this.$("buscar").disabled = false;
      this.pintar();
    }

    filtrados() {
      const q = this.$("persona").value.trim().toLowerCase();
      const t = this.modo === "asistencia" ? "permitido" : this.$("tipo").value;
      return this.eventos.filter((ev) => {
        if (t === "personas" && !ev.persona && ev.tipo !== "rechazado") return false;
        if (["permitido", "rechazado", "puerta"].includes(t) && ev.tipo !== t) return false;
        if (this.modo === "asistencia" && !ev.persona) return false;
        if (q && !`${ev.nombre || ""} ${ev.legajo || ""} ${ev.tarjeta || ""}`.toLowerCase().includes(q)) return false;
        return true;
      });
    }

    // Una fila por persona y por día: primera entrada, última pasada y cantidad
    asistencia(lista) {
      const m = new Map();
      for (const ev of lista) {
        const p = partes(ev.hora);
        const quien = ev.legajo || ev.nombre;
        const k = `${p.dia}|${quien}`;
        let r = m.get(k);
        if (!r) { r = { dia: p.dia, fecha: p.fecha, nombre: ev.nombre, legajo: ev.legajo, entrada: p.hora, salida: p.hora, n: 0, metodos: new Set() }; m.set(k, r); }
        if (p.hora < r.entrada) r.entrada = p.hora;
        if (p.hora > r.salida) r.salida = p.hora;
        if (!r.nombre && ev.nombre) r.nombre = ev.nombre;
        if (ev.metodo) r.metodos.add(ev.metodo);
        r.n++;
      }
      return [...m.values()].sort((a, b) => b.dia.localeCompare(a.dia) || String(a.nombre || "").localeCompare(String(b.nombre || "")));
    }

    permanencia(r) {
      if (r.n < 2) return "-";
      const [h1, m1] = r.entrada.split(":").map(Number), [h2, m2] = r.salida.split(":").map(Number);
      const min = h2 * 60 + m2 - (h1 * 60 + m1);
      return min > 0 ? `${Math.floor(min / 60)} h ${pad(min % 60)} min` : "-";
    }

    pintar() {
      const $ = this.$;
      const lista = this.filtrados();
      const filas = this.modo === "asistencia" ? this.asistencia(lista) : lista;
      const paginas = Math.max(1, Math.ceil(filas.length / ROWS));
      this.vista = Math.min(Math.max(0, this.vista), paginas - 1);
      const vista = filas.slice(this.vista * ROWS, (this.vista + 1) * ROWS);

      const ok = lista.filter((e) => e.tipo === "permitido").length;
      const den = lista.filter((e) => e.tipo === "rechazado").length;
      const personas = new Set(lista.filter((e) => e.persona).map((e) => e.legajo || e.nombre)).size;
      $("kpis").hidden = !this.eventos.length;
      $("kpis").innerHTML = `<div class="kpi"><b>${lista.length}</b><span>eventos</span></div>` +
        `<div class="kpi"><b style="color:var(--ok)">${ok}</b><span>permitidos</span></div>` +
        `<div class="kpi"><b style="color:var(--no)">${den}</b><span>rechazados</span></div>` +
        `<div class="kpi"><b>${personas}</b><span>personas</span></div>`;

      if (this.modo === "asistencia") {
        $("thead").innerHTML = "<tr><th>Fecha</th><th>Persona</th><th>Legajo</th><th>Entrada</th><th>Última</th><th>Permanencia</th><th>Pasadas</th></tr>";
        $("tabla").innerHTML = vista.length ? vista.map((r) => `<tr>
          <td>${esc(r.fecha)}</td><td class="p" data-q="${esc(r.legajo || r.nombre)}">${esc(r.nombre || "-")}</td>
          <td>${esc(r.legajo || "")}</td><td>${esc(r.entrada)}</td><td>${esc(r.n > 1 ? r.salida : "-")}</td>
          <td>${esc(this.permanencia(r))}</td><td>${r.n}</td></tr>`).join("")
          : `<tr><td colspan="7" class="vacio">Sin accesos para mostrar</td></tr>`;
      } else {
        $("thead").innerHTML = "<tr><th>Fecha</th><th>Hora</th><th>Persona</th><th>Legajo</th><th>Método</th><th>Evento</th></tr>";
        $("tabla").innerHTML = vista.length ? vista.map((ev) => {
          const p = partes(ev.hora);
          const q = ev.legajo || ev.nombre;
          return `<tr><td>${esc(p.fecha)}</td><td>${esc(p.hora)}</td>
            <td${q ? ` class="p" data-q="${esc(q)}"` : ""}>${esc(ev.nombre || "-")}</td><td>${esc(ev.legajo || "")}</td>
            <td>${esc(ev.metodo || "-")}</td><td><span class="tag ${esc(ev.tipo)}">${esc(ev.evento)}</span></td></tr>`;
        }).join("") : `<tr><td colspan="6" class="vacio">Sin eventos para mostrar</td></tr>`;
      }
      $("paginas").textContent = filas.length ? `Página ${this.vista + 1} de ${paginas} · ${filas.length} filas` : "";
      $("ant").disabled = this.vista <= 0;
      $("sig").disabled = this.vista >= paginas - 1;
    }

    csv() {
      const lista = this.filtrados();
      if (!lista.length) return;
      const dia = this.$("desde").value.slice(0, 10);
      if (this.modo === "asistencia") {
        const filas = [["Fecha", "Persona", "Legajo", "Entrada", "Ultima", "Permanencia", "Pasadas", "Metodos"]];
        this.asistencia(lista).forEach((r) => filas.push([r.dia, r.nombre || "", r.legajo || "", r.entrada,
          r.n > 1 ? r.salida : "", this.permanencia(r), r.n, [...r.metodos].join(", ")]));
        descargarCsv(`asistencia_${dia}.csv`, filas);
        return;
      }
      const filas = [["Fecha", "Hora", "Persona", "Legajo", "Tarjeta", "Metodo", "Evento", "Puerta"]];
      lista.forEach((ev) => {
        const p = partes(ev.hora);
        filas.push([p.dia, p.hora, ev.nombre || "", ev.legajo || "", ev.tarjeta || "", ev.metodo || "", ev.evento || "", ev.puerta ?? ""]);
      });
      descargarCsv(`accesos_${dia}.csv`, filas);
    }
  }

  // ---------- card completa ----------
  class MatteraiHikAccessCard extends HTMLElement {
    setConfig(config) {
      this._config = { camera: true, confirm_open: false, ...config };
      this._entry = this._config.config_entry || "";
      this._tab = "actividad";
      this._hoy = [];
      if (this.shadowRoot) { this._render(); if (this._hass) this._init(); }
    }

    static getStubConfig() { return {}; }
    getCardSize() { return 12; }
    getGridOptions() { return { columns: "full", min_columns: 6, rows: "auto" }; }

    set hass(hass) {
      const prev = this._hass;
      this._hass = hass;
      if (!this.shadowRoot) { this.attachShadow({ mode: "open" }); this._render(); }
      if (!prev) this._init();
      if (this._camEl) this._camEl.hass = hass;
      this._actualizar(prev);
    }

    async _init() {
      this._terms = await terminales(this._hass);
      if (!this._config.config_entry && this._terms.length && !this._terms.some((t) => t.config_entry === this._entry)) {
        this._entry = this._terms[0].config_entry;
      }
      const sel = this._$("terminal");
      sel.hidden = !!this._config.config_entry || this._terms.length < 2;
      sel.innerHTML = this._terms.map((t) => `<option value="${esc(t.config_entry)}">${esc(t.titulo)}</option>`).join("");
      sel.value = this._entry;
      if (!this._terms.length) {
        this._$("cuerpo").innerHTML = `<div class="vacio">No hay terminales cargados. Agregá uno en Ajustes → Dispositivos y servicios → MatterAI Hikvision Access.</div>`;
        return;
      }
      this._cambioTerminal();
    }

    _cambioTerminal() {
      this._ents = entidades(this._hass, this._entry);
      this._ultimoEvento = undefined;
      this._montarCamara();
      this._pintarPuertas();
      this._cargarHoy();
      this._reg.eventos = []; this._reg.pintar();
      if (this._tab !== "actividad") this._reg.buscar();
      this._actualizar();
    }

    _$(id) { return this.shadowRoot.getElementById(id); }

    _render() {
      this.shadowRoot.innerHTML = `
        <style>${CSS}
          .grid { display: grid; grid-template-columns: 1fr; gap: 16px; }
          @container (min-width: 820px) { .grid { grid-template-columns: minmax(300px, 5fr) 7fr; } }
          .cam { border-radius: 12px; overflow: hidden; background: #000; min-height: 60px; }
          .cam > * { --ha-card-border-radius: 0; --ha-card-border-width: 0; }
          .puertas { display: flex; gap: 8px; margin-top: 10px; }
          .abrir { flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 14px; font-size: 1.05em;
                   font-weight: 600; border-radius: 12px; border: none; background: var(--primary-color); color: var(--text-primary-color, #fff); }
          .abrir ha-icon { --mdc-icon-size: 22px; }
          .abrir.ok { background: #43a047; } .abrir.err { background: #e53935; }
          .msg { font-size: .85em; min-height: 1.2em; margin-top: 6px; color: var(--secondary-text-color); text-align: center; }
          .ultimo { display: flex; align-items: center; gap: 12px; margin-top: 14px; padding: 12px; border-radius: 12px;
                    background: var(--secondary-background-color); }
          .av { width: 44px; height: 44px; border-radius: 50%; display: grid; place-items: center; font-weight: 700; flex: none;
                background: var(--okbg); color: var(--ok); }
          .av.rechazado { background: var(--nobg); color: var(--no); } .av.puerta, .av.otro { background: var(--pubg); color: var(--pu); }
          .ultimo .t { flex: 1; min-width: 0; } .ultimo small { display: block; color: var(--secondary-text-color); font-size: .8em; }
          .ultimo b { font-size: 1.1em; display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
          .tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--divider-color); margin-bottom: 12px; }
          .tabs button { border: none; background: none; border-radius: 0; padding: 9px 14px; color: var(--secondary-text-color);
                         border-bottom: 2px solid transparent; font-weight: 500; }
          .tabs button.sel { color: var(--primary-color); border-bottom-color: var(--primary-color); }
          .feed { list-style: none; margin: 0; padding: 0; max-height: 520px; overflow-y: auto; }
          .feed li { display: flex; align-items: center; gap: 10px; padding: 8px 2px; border-bottom: 1px solid var(--divider-color); }
          .feed .av { width: 36px; height: 36px; font-size: .85em; }
          .feed .t { flex: 1; min-width: 0; } .feed .t b { display: block; font-weight: 500; }
          .feed .t small { color: var(--secondary-text-color); font-size: .8em; }
          .feed .h { font-size: .85em; color: var(--secondary-text-color); text-align: right; white-space: nowrap; }
          @container (max-width: 480px) { .kpis { grid-template-columns: repeat(2, 1fr); } }
        </style>
        <ha-card>
          <div class="cab">
            <img src="${LOGO}" alt="MatterAI">
            <h2 id="titulo">${esc(this._config.title || "Control de acceso")}</h2>
            <select id="terminal" hidden></select>
            <span class="chip" id="online"><span class="pt"></span><span id="online-t">…</span></span>
          </div>
          <div id="cuerpo" class="grid">
            <div>
              <div class="cam" id="cam" ${this._config.camera ? "" : "hidden"}></div>
              <div class="puertas" id="puertas"></div>
              <div class="msg" id="msg"></div>
              <div class="ultimo" id="ultimo"></div>
            </div>
            <div>
              <div class="tabs">
                <button data-t="actividad" class="sel">Actividad de hoy</button>
                <button data-t="registro">Registro</button>
                <button data-t="asistencia">Asistencia</button>
              </div>
              <div id="tab-actividad">
                <div class="kpis" id="kpis-hoy"></div>
                <ul class="feed" id="feed"></ul>
              </div>
              <div id="tab-registro" hidden></div>
            </div>
          </div>
          <div class="hecho">Hecho por <a href="https://matterai.com.ar" target="_blank" rel="noopener">MatterAI</a></div>
        </ha-card>`;
      this._reg = new Registro(this._$("tab-registro"), () => this._hass, () => this._entry);
      this.shadowRoot.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("click", () => this._setTab(b.dataset.t)));
      this._$("terminal").addEventListener("change", (e) => { this._entry = e.target.value; this._cambioTerminal(); });
      this._$("puertas").addEventListener("click", (e) => {
        const b = e.target.closest("button[data-e]");
        if (b) this._abrir(b);
      });
      this._camEl = null;
    }

    _setTab(t) {
      const cambio = (t === "actividad") !== (this._tab === "actividad");
      this._tab = t;
      this.shadowRoot.querySelectorAll("[data-t]").forEach((b) => b.classList.toggle("sel", b.dataset.t === t));
      this._$("tab-actividad").hidden = t !== "actividad";
      this._$("tab-registro").hidden = t === "actividad";
      if (t !== "actividad") {
        this._reg.setModo(t);
        if (cambio && !this._reg.eventos.length) this._reg.buscar();
      }
    }

    async _montarCamara() {
      const box = this._$("cam");
      box.innerHTML = "";
      this._camEl = null;
      const cam = this._ents && this._ents.camara;
      if (!this._config.camera || !cam) { box.hidden = true; return; }
      box.hidden = false;
      try {
        const helpers = await window.loadCardHelpers();
        const el = helpers.createCardElement({
          type: "picture-entity", entity: cam, camera_view: "live", show_name: false, show_state: false,
          tap_action: { action: "more-info" },
        });
        el.hass = this._hass;
        box.appendChild(el);
        this._camEl = el;
      } catch (e) {
        box.hidden = true;
      }
    }

    _pintarPuertas() {
      const p = (this._ents && this._ents.puertas) || [];
      this._$("puertas").innerHTML = p.map((eid, i) =>
        `<button class="abrir" data-e="${esc(eid)}"><ha-icon icon="mdi:door-open"></ha-icon>` +
        `${p.length > 1 ? `Abrir puerta ${i + 1}` : "Abrir puerta"}</button>`).join("");
    }

    async _abrir(btn) {
      if (this._config.confirm_open && !confirm("¿Abrir la puerta?")) return;
      const msg = this._$("msg");
      btn.disabled = true;
      msg.textContent = "Abriendo…";
      try {
        await this._hass.callService("button", "press", { entity_id: btn.dataset.e });
        btn.classList.add("ok");
        msg.textContent = "Puerta abierta";
      } catch (e) {
        btn.classList.add("err");
        msg.textContent = `No se pudo abrir: ${e.message || e}`;
      }
      setTimeout(() => { btn.disabled = false; btn.classList.remove("ok", "err"); msg.textContent = ""; }, 3000);
    }

    _actualizar() {
      if (!this._ents || !this.shadowRoot) return;
      const st = (id) => (id ? this._hass.states[id] : undefined);

      const on = st(this._ents.online);
      const chip = this._$("online");
      chip.className = `chip ${on ? (on.state === "on" ? "on" : "off") : ""}`;
      this._$("online-t").textContent = on ? (on.state === "on" ? "En línea" : "Sin conexión") : "…";

      const term = (this._terms || []).find((t) => t.config_entry === this._entry);
      if (!this._config.title && term) this._$("titulo").textContent = term.titulo;

      const u = st(this._ents.ultimo);
      const a = (u && u.attributes) || {};
      const tiene = u && !["unknown", "unavailable", ""].includes(u.state);
      const tipo = a.permitido === false ? "rechazado" : "permitido";
      this._$("ultimo").innerHTML = tiene
        ? `<div class="av ${tipo}">${esc(iniciales(u.state))}</div>
           <div class="t"><small>Último acceso</small><b>${esc(u.state)}</b>
           <small>${esc(a.metodo || "")}${a.legajo ? ` · legajo ${esc(a.legajo)}` : ""}</small></div>
           <div style="text-align:right"><span class="tag ${tipo}">${a.permitido === false ? "Rechazado" : "Permitido"}</span>
           <small style="display:block;margin-top:4px;color:var(--secondary-text-color)">${esc(partes(a.hora).hora)} · ${esc(haceCuanto(a.hora))}</small></div>`
        : `<div class="t"><small>Último acceso</small><b>Todavía sin accesos registrados</b></div>`;

      // cuando dispara la entidad de evento, se refresca la actividad (y el registro si mira hoy)
      const ev = st(this._ents.evento);
      const marca = ev ? ev.state : null;
      if (this._ultimoEvento !== undefined && marca !== this._ultimoEvento) {
        clearTimeout(this._deb);
        this._deb = setTimeout(() => {
          this._cargarHoy();
          if (this._tab !== "actividad" && this._reg.preset === "hoy") this._reg.setPreset("hoy", true);
        }, 1500);
      }
      this._ultimoEvento = marca;
    }

    async _cargarHoy() {
      if (!this._entry) return;
      const [ini] = rango("hoy");
      const fin = new Date(Date.now() + 60000);
      try {
        const r = await buscar(this._hass, this._entry, ini, fin);
        this._hoy = r.eventos || [];
      } catch (e) {
        this._hoy = null;
        this._$("feed").innerHTML = `<li class="vacio">No se pudo consultar el terminal: ${esc(e.message || e)}</li>`;
        this._$("kpis-hoy").innerHTML = "";
        return;
      }
      this._pintarHoy();
    }

    _pintarHoy() {
      const ev = this._hoy || [];
      const ok = ev.filter((e) => e.tipo === "permitido");
      const den = ev.filter((e) => e.tipo === "rechazado").length;
      const personas = new Set(ok.filter((e) => e.persona).map((e) => e.legajo || e.nombre)).size;
      const primero = ok.length ? partes(ok[ok.length - 1].hora).hora.slice(0, 5) : "-";
      this._$("kpis-hoy").innerHTML =
        `<div class="kpi"><b style="color:var(--ok)">${ok.length}</b><span>accesos</span></div>` +
        `<div class="kpi"><b style="color:var(--no)">${den}</b><span>rechazados</span></div>` +
        `<div class="kpi"><b>${personas}</b><span>personas</span></div>` +
        `<div class="kpi"><b>${esc(primero)}</b><span>primer ingreso</span></div>`;
      const visibles = ev.filter((e) => e.persona || e.tipo === "rechazado" || e.tipo === "puerta").slice(0, 100);
      this._$("feed").innerHTML = visibles.length ? visibles.map((e) => {
        const quien = e.nombre || (e.legajo ? `Legajo ${e.legajo}` : e.tipo === "puerta" ? "Puerta" : "Desconocido");
        const ini = e.tipo === "puerta" ? "🚪" : iniciales(e.nombre || e.legajo);
        return `<li><div class="av ${esc(e.tipo)}">${esc(ini)}</div>
          <div class="t"><b>${esc(quien)}</b><small>${esc(e.evento)}${e.metodo && e.metodo !== "-" ? ` · ${esc(e.metodo)}` : ""}</small></div>
          <div class="h">${esc(partes(e.hora).hora)}<br><span class="tag ${esc(e.tipo)}">${esc(e.tipo === "permitido" ? "Permitido" : e.tipo === "rechazado" ? "Rechazado" : "Puerta")}</span></div></li>`;
      }).join("") : `<li class="vacio">Hoy todavía no hubo accesos</li>`;
    }
  }

  // ---------- card sólo registro ----------
  class MatteraiHikRegistroCard extends HTMLElement {
    setConfig(config) {
      this._config = { title: "Registro de accesos", ...config };
      this._entry = this._config.config_entry || "";
    }

    static getStubConfig() { return { title: "Registro de accesos" }; }
    getCardSize() { return 8; }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (!first) return;
      this.attachShadow({ mode: "open" });
      this.shadowRoot.innerHTML = `<style>${CSS}
          .tabs { display: flex; gap: 4px; margin-bottom: 10px; }
          .tabs button.sel { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }</style>
        <ha-card>
          <div class="cab"><img src="${LOGO}" alt="MatterAI"><h2>${esc(this._config.title)}</h2><select id="terminal" hidden></select></div>
          <div class="tabs chips"><button data-t="registro" class="sel">Registro</button><button data-t="asistencia">Asistencia</button></div>
          <div id="reg"></div>
          <div class="hecho">Hecho por <a href="https://matterai.com.ar" target="_blank" rel="noopener">MatterAI</a></div>
        </ha-card>`;
      this._reg = new Registro(this.shadowRoot.getElementById("reg"), () => this._hass, () => this._entry);
      this.shadowRoot.querySelectorAll("[data-t]").forEach((b) => b.addEventListener("click", () => {
        this.shadowRoot.querySelectorAll("[data-t]").forEach((x) => x.classList.toggle("sel", x === b));
        this._reg.setModo(b.dataset.t);
      }));
      this._init();
    }

    async _init() {
      const lista = await terminales(this._hass);
      const sel = this.shadowRoot.getElementById("terminal");
      if (!this._config.config_entry && lista.length) {
        if (!lista.some((t) => t.config_entry === this._entry)) this._entry = lista[0].config_entry;
        if (lista.length > 1) {
          sel.innerHTML = lista.map((t) => `<option value="${esc(t.config_entry)}">${esc(t.titulo)}</option>`).join("");
          sel.value = this._entry;
          sel.hidden = false;
          sel.addEventListener("change", () => { this._entry = sel.value; this._reg.buscar(); });
        }
      }
      if (!lista.length) {
        this._reg.$("estado").textContent = "No hay terminales cargados. Agregá uno en Ajustes → Dispositivos y servicios.";
        return;
      }
      this._reg.buscar();
    }
  }

  const registrar = (tag, cls, name, description) => {
    if (customElements.get(tag)) return;
    customElements.define(tag, cls);
    window.customCards = window.customCards || [];
    window.customCards.push({ type: tag, name, description, preview: false,
      documentationURL: "https://github.com/giannovello7/matterai-hikvision-access" });
  };
  registrar("matterai-hik-access-card", MatteraiHikAccessCard, "Control de acceso Hikvision (MatterAI)",
    "Cámara, abrir puerta, último acceso, actividad del día, registro con búsqueda por fechas y asistencia.");
  registrar("matterai-hik-registro-card", MatteraiHikRegistroCard, "Registro de accesos Hikvision (MatterAI)",
    "Historial del terminal con búsqueda por fechas, persona y tipo, asistencia y exportación a CSV.");
})();
