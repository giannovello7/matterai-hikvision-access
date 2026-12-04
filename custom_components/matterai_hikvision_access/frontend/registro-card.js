/*
 * MatterAI Hikvision Access - Registro de accesos
 * La sirve la integración y se carga sola (no hace falta agregar recursos).
 *
 * YAML de la card:
 *   type: custom:matterai-hik-registro-card
 *   title: Registro de accesos        # opcional
 *   config_entry: 01J...              # opcional: fija un terminal (si no, se elige en la card)
 */

(() => {
  const TAG = "matterai-hik-registro-card";
  if (customElements.get(TAG)) return;

  const DOMAIN = "matterai_hikvision_access";
  const LOGO = `/${DOMAIN}/brand/icon.png`;
  const ROWS_PER_VIEW = 50;

  const pad = (n) => String(n).padStart(2, "0");

  // Fecha local -> "YYYY-MM-DDTHH:MM:SS-03:00" (el terminal exige la zona horaria)
  function isoLocal(d) {
    const off = -d.getTimezoneOffset();
    const s = off >= 0 ? "+" : "-";
    const a = Math.abs(off);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
      `T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` +
      `${s}${pad(Math.floor(a / 60))}:${pad(a % 60)}`;
  }

  const inputValue = (d) =>
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  class MatteraiHikRegistroCard extends HTMLElement {
    setConfig(config) {
      this._config = { title: "Registro de accesos", ...config };
      this._eventos = [];
      this._vista = 0;
      this._terminales = null;
      this._entry = this._config.config_entry || "";
      this._render();
      if (this._hass) this._cargarTerminales();
    }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (first && this.shadowRoot) this._cargarTerminales();
    }

    getCardSize() { return 8; }

    _$(id) { return this.shadowRoot.getElementById(id); }

    _render() {
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      this.shadowRoot.innerHTML = `
        <style>
          ha-card { padding: 16px; }
          .cab { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
          .cab img { width: 32px; height: 32px; border-radius: 8px; flex: none; }
          h2 { margin: 0; font-size: 1.3em; font-weight: 500; flex: 1; }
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
          .permitido { background: rgba(67,160,71,.15); color: #2e7d32; }
          .rechazado { background: rgba(229,57,53,.15); color: #c62828; }
          .puerta { background: rgba(30,136,229,.12); color: #1565c0; }
          .otro { background: rgba(120,120,120,.15); color: var(--secondary-text-color); }
          .pie { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; gap: 8px; flex-wrap: wrap; }
          .vacio { text-align: center; padding: 20px; color: var(--secondary-text-color); }
          .wrap { overflow-x: auto; }
          .hecho { margin-top: 12px; font-size: .75em; color: var(--secondary-text-color); text-align: right; }
          .hecho a { color: inherit; }
          [hidden] { display: none !important; }
        </style>
        <ha-card>
          <div class="cab">
            <img src="${LOGO}" alt="MatterAI">
            <h2>${esc(this._config.title)}</h2>
            <select id="terminal" hidden></select>
          </div>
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
            <label>Persona<input type="search" id="persona" placeholder="Nombre, legajo o tarjeta"></label>
            <label>Tipo
              <select id="tipo">
                <option value="personas">Accesos (con persona)</option>
                <option value="permitido">Solo permitidos</option>
                <option value="rechazado">Solo rechazados</option>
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
          <div class="hecho">Hecho por <a href="https://matterai.com.ar" target="_blank" rel="noopener">MatterAI</a></div>
        </ha-card>`;

      this.shadowRoot.querySelectorAll("[data-p]").forEach((b) =>
        b.addEventListener("click", () => this._preset(b.dataset.p, true)));
      this._$("buscar").addEventListener("click", () => this._buscar());
      this._$("persona").addEventListener("input", () => { this._vista = 0; this._pintar(); });
      this._$("tipo").addEventListener("change", () => { this._vista = 0; this._pintar(); });
      this._$("csv").addEventListener("click", () => this._csv());
      this._$("ant").addEventListener("click", () => { this._vista--; this._pintar(); });
      this._$("sig").addEventListener("click", () => { this._vista++; this._pintar(); });
      this._$("terminal").addEventListener("change", (e) => { this._entry = e.target.value; this._buscar(); });
      this._preset("hoy", false);
      this._pintar();
    }

    async _cargarTerminales() {
      try {
        this._terminales = await this._hass.callWS({ type: `${DOMAIN}/terminales` });
      } catch (e) {
        this._terminales = [];
      }
      const sel = this._$("terminal");
      const lista = this._terminales || [];
      if (!this._config.config_entry && lista.length > 1) {
        if (!lista.some((t) => t.config_entry === this._entry)) this._entry = lista[0].config_entry;
        sel.innerHTML = lista.map((t) =>
          `<option value="${esc(t.config_entry)}">${esc(t.titulo)}</option>`).join("");
        sel.value = this._entry;
        sel.hidden = false;
      } else {
        sel.hidden = true;
        if (!this._config.config_entry && lista.length === 1) this._entry = lista[0].config_entry;
      }
      if (!lista.length) {
        this._$("estado").textContent = "No hay terminales cargados. Agregá uno en Ajustes → Dispositivos y servicios.";
        return;
      }
      this._buscar();
    }

    _preset(p, buscar) {
      const ahora = new Date();
      const ini = new Date(ahora); ini.setHours(0, 0, 0, 0);
      let fin = new Date(ahora); fin.setHours(23, 59, 0, 0);
      if (p === "ayer") { ini.setDate(ini.getDate() - 1); fin = new Date(ini); fin.setHours(23, 59, 0, 0); }
      if (p === "7") ini.setDate(ini.getDate() - 6);
      if (p === "30") ini.setDate(ini.getDate() - 29);
      if (p === "mes") ini.setDate(1);
      this._$("desde").value = inputValue(ini);
      this._$("hasta").value = inputValue(fin);
      if (buscar && this._hass) this._buscar();
    }

    async _buscar() {
      const d = this._$("desde").value, h = this._$("hasta").value;
      if (!d || !h || !this._hass) return;
      const hastaDate = new Date(h); hastaDate.setSeconds(59);
      const data = { desde: isoLocal(new Date(d)), hasta: isoLocal(hastaDate) };
      if (this._entry) data.config_entry = this._entry;
      const pedido = (this._pedido = (this._pedido || 0) + 1);
      this._$("buscar").disabled = true;
      this._$("estado").textContent = "Consultando el terminal…";
      try {
        const res = await this._hass.callService(DOMAIN, "buscar_eventos", data, undefined, false, true);
        if (pedido !== this._pedido) return;
        const r = (res && res.response) || {};
        this._eventos = r.eventos || [];
        this._vista = 0;
        this._$("estado").textContent = r.truncado
          ? `Se muestran los primeros ${this._eventos.length} eventos. Acotá el rango de fechas.`
          : "";
      } catch (e) {
        if (pedido !== this._pedido) return;
        this._eventos = [];
        this._$("estado").textContent = `Error: ${e.message || e}`;
      }
      this._$("buscar").disabled = false;
      this._pintar();
    }

    _filtrados() {
      const q = this._$("persona").value.trim().toLowerCase();
      const t = this._$("tipo").value;
      return this._eventos.filter((ev) => {
        if (t === "personas" && !ev.persona && ev.tipo !== "rechazado") return false;
        if (["permitido", "rechazado", "puerta"].includes(t) && ev.tipo !== t) return false;
        if (q && !`${ev.nombre || ""} ${ev.legajo || ""} ${ev.tarjeta || ""}`.toLowerCase().includes(q)) return false;
        return true;
      });
    }

    _pintar() {
      const lista = this._filtrados();
      const paginas = Math.max(1, Math.ceil(lista.length / ROWS_PER_VIEW));
      this._vista = Math.min(Math.max(0, this._vista), paginas - 1);
      const vista = lista.slice(this._vista * ROWS_PER_VIEW, (this._vista + 1) * ROWS_PER_VIEW);

      const ok = lista.filter((e) => e.tipo === "permitido").length;
      const den = lista.filter((e) => e.tipo === "rechazado").length;
      const personas = new Set(lista.filter((e) => e.nombre).map((e) => e.nombre)).size;
      this._$("resumen").innerHTML = this._eventos.length
        ? `<span><b>${lista.length}</b> eventos</span><span><b>${ok}</b> permitidos</span>` +
          `<span><b>${den}</b> rechazados</span><span><b>${personas}</b> personas</span>`
        : "";

      this._$("tabla").innerHTML = vista.length ? vista.map((ev) => {
        const t = (ev.hora || "").slice(0, 19).split("T");
        const f = t[0] ? t[0].split("-").reverse().join("/") : "";
        return `<tr>
          <td>${esc(f)}</td><td>${esc(t[1] || "")}</td>
          <td>${esc(ev.nombre || "-")}</td><td>${esc(ev.legajo || "")}</td>
          <td>${esc(ev.metodo || "-")}</td>
          <td><span class="tag ${esc(ev.tipo)}">${esc(ev.evento)}</span></td></tr>`;
      }).join("") : `<tr><td colspan="6" class="vacio">Sin eventos para mostrar</td></tr>`;

      this._$("paginas").textContent = lista.length ? `Página ${this._vista + 1} de ${paginas}` : "";
      this._$("ant").disabled = this._vista <= 0;
      this._$("sig").disabled = this._vista >= paginas - 1;
    }

    _csv() {
      const lista = this._filtrados();
      if (!lista.length) return;
      const filas = [["Fecha", "Hora", "Persona", "Legajo", "Tarjeta", "Metodo", "Evento", "Puerta"]];
      lista.forEach((ev) => {
        const t = (ev.hora || "").slice(0, 19).split("T");
        filas.push([t[0] || "", t[1] || "", ev.nombre || "", ev.legajo || "", ev.tarjeta || "",
          ev.metodo || "", ev.evento || "", ev.puerta ?? ""]);
      });
      const csv = "﻿" + filas.map((f) => f.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(";")).join("\r\n");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
      a.download = `accesos_${this._$("desde").value.slice(0, 10)}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    static getStubConfig() { return { title: "Registro de accesos" }; }
  }

  customElements.define(TAG, MatteraiHikRegistroCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TAG,
    name: "Registro de accesos Hikvision (MatterAI)",
    description: "Historial del terminal con búsqueda por fechas, persona y tipo, y exportación a CSV.",
    preview: false,
    documentationURL: "https://github.com/giannovello7/matterai-hikvision-access",
  });
})();
