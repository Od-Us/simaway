/*
 * Carte « Simulateur de présence » (SimAway).
 * Chargée automatiquement par l'intégration : elle apparaît dans
 * « Ajouter une carte » du tableau de bord (rechercher « SimAway »).
 *
 *   type: custom:simaway-card
 *   title: Simulateur de présence   # facultatif
 *   show_schedule: true             # facultatif
 *   show_test: true                 # facultatif
 *   show_preview: true              # facultatif
 */

const STATUS = {
  off: { label: "Arrêtée", color: "var(--disabled-color, #9e9e9e)", icon: "mdi:home-outline" },
  scheduled: { label: "Programmée", color: "var(--warning-color, #ff9800)", icon: "mdi:home-clock" },
  active: { label: "En cours", color: "var(--success-color, #4caf50)", icon: "mdi:home-account" },
  test: { label: "Test en cours", color: "var(--info-color, #2196f3)", icon: "mdi:play-speed" },
};

const KEYS = {
  status: "status",
  simulation: "simulation",
  test: "test_mode",
  nextAction: "next_action",
  nextDescription: "next_action_description",
  scheduled: "scheduled_start",
};

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function relative(date) {
  const minutes = Math.round((date.getTime() - Date.now()) / 60000);
  if (minutes <= 0) return "maintenant";
  if (minutes < 60) return `dans ${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h < 24) return `dans ${h} h${m ? ` ${String(m).padStart(2, "0")}` : ""}`;
  return `dans ${Math.round(h / 24)} j`;
}

function formatDateTime(value) {
  if (!value) return "";
  const d = new Date(value);
  return d.toLocaleString("fr-FR", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function localInputValue(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

class SimawayCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._form = { start: "", period: "evening", speed: "30", dryRun: false };
    this._preview = null;
    this._previewOpen = false;
    this._busy = false;
    this._error = "";
    this._signature = "";
  }

  static getStubConfig() {
    return {};
  }

  setConfig(config) {
    this._config = { show_schedule: true, show_test: true, show_preview: true, ...config };
    this._signature = "";
    if (this._hass) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._findEntities();
    const signature = Object.values(this._entities || {})
      .map((id) => {
        const s = hass.states[id];
        return s ? `${id}:${s.state}:${s.last_updated}` : id;
      })
      .join("|");
    if (signature !== this._signature) {
      this._signature = signature;
      this._render();
    }
  }

  connectedCallback() {
    // Rafraîchit les délais relatifs (« dans 12 min »).
    this._timer = setInterval(() => {
      if (this._hass && !this.shadowRoot.activeElement) this._render();
    }, 30000);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  getCardSize() {
    return 6;
  }

  _findEntities() {
    const found = {};
    const registry = this._hass.entities || {};
    for (const entry of Object.values(registry)) {
      if (entry.platform !== "simaway" || !entry.translation_key) continue;
      for (const [name, key] of Object.entries(KEYS)) {
        if (entry.translation_key === key) found[name] = entry.entity_id;
      }
    }
    // Repli : noms par défaut (français puis anglais).
    const fallback = {
      status: ["sensor.simulateur_de_presence_etat", "sensor.simulateur_de_presence_status"],
      simulation: ["switch.simulateur_de_presence_simulation_de_presence", "switch.simulateur_de_presence_presence_simulation"],
      test: ["switch.simulateur_de_presence_mode_test_accelere", "switch.simulateur_de_presence_test_mode_accelerated"],
      nextAction: ["sensor.simulateur_de_presence_prochaine_action", "sensor.simulateur_de_presence_next_action"],
      nextDescription: ["sensor.simulateur_de_presence_prochaine_action_detail", "sensor.simulateur_de_presence_next_action_details"],
    };
    for (const [name, ids] of Object.entries(fallback)) {
      if (!found[name]) found[name] = ids.find((id) => this._hass.states[id]);
    }
    this._entities = found;
  }

  _state(name) {
    const id = this._entities?.[name];
    return id ? this._hass.states[id] : undefined;
  }

  async _call(service, data = {}, withResponse = false) {
    this._busy = true;
    this._error = "";
    this._render();
    try {
      const result = await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "simaway",
        service,
        service_data: data,
        ...(withResponse ? { return_response: true } : {}),
      });
      return result?.response;
    } catch (err) {
      this._error = err?.message || String(err);
      return undefined;
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _togglePreview() {
    if (this._previewOpen) {
      this._previewOpen = false;
      this._render();
      return;
    }
    const response = await this._call("preview", { hours: 48, notify: false }, true);
    if (response) {
      this._preview = response.actions || [];
      this._previewOpen = true;
      this._render();
    }
  }

  _onClick(ev) {
    const action = ev.target.closest("[data-action]")?.dataset.action;
    if (!action || this._busy) return;
    const status = this._state("status")?.state;
    switch (action) {
      case "toggle":
        this._call(status === "active" || status === "scheduled" ? "stop" : "start");
        break;
      case "schedule":
        if (!this._form.start) {
          this._error = "Choisissez une date et une heure de démarrage.";
          this._render();
          return;
        }
        this._call("start", { start_at: `${this._form.start.replace("T", " ")}:00` });
        break;
      case "test":
        if (status === "test") this._call("stop", { restore: true });
        else
          this._call("test", {
            period: this._form.period,
            speed: Number(this._form.speed),
            dry_run: this._form.dryRun,
          });
        break;
      case "preview":
        this._togglePreview();
        break;
      case "more": {
        const entityId = ev.target.closest("[data-entity]")?.dataset.entity;
        if (entityId)
          this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
        break;
      }
    }
  }

  _onInput(ev) {
    const field = ev.target.dataset.field;
    if (!field) return;
    this._form[field] = ev.target.type === "checkbox" ? ev.target.checked : ev.target.value;
  }

  _renderPreview() {
    if (!this._previewOpen || !this._preview) return "";
    if (!this._preview.length) return `<div class="preview empty">Aucune action prévue dans les 48 heures.</div>`;
    let day = "";
    const rows = this._preview
      .map((a) => {
        const header = a.day !== day ? `<div class="day">${esc((day = a.day))}</div>` : "";
        return `${header}
          <div class="row ${a.service === "turn_off" || a.service === "close_cover" ? "off" : "on"}">
            <span class="time">${esc(a.time)}</span>
            <span class="icon">${esc(a.icon)}</span>
            <span class="what"><b>${esc(a.verb)}</b> ${esc(a.name)}
              <small>${esc(a.area || "Sans pièce")} · ${esc(a.reason)}</small></span>
          </div>`;
      })
      .join("");
    return `<div class="preview">${rows}</div>`;
  }

  _render() {
    if (!this._hass || !this._config) return;
    const statusState = this._state("status");
    if (!statusState) {
      this.shadowRoot.innerHTML = `<ha-card header="${esc(this._config.title || "Simulateur de présence")}">
        <div class="card-content">L'intégration SimAway n'est pas configurée (ou ses entités sont introuvables).</div></ha-card>`;
      return;
    }
    const status = statusState.state;
    const attrs = statusState.attributes || {};
    const info = STATUS[status] || STATUS.off;
    const running = status === "active" || status === "scheduled";

    let subtitle = "";
    if (status === "scheduled" && attrs.scheduled_start)
      subtitle = `Démarrage ${formatDateTime(attrs.scheduled_start)} (${relative(new Date(attrs.scheduled_start))})`;
    else if (status === "active" && attrs.started_at) subtitle = `Depuis ${formatDateTime(attrs.started_at)}`;
    else if (status === "test")
      subtitle = `Heure simulée ${esc(attrs.simulated_time || "—")} · ×${Number(attrs.test_speed || 0)}${attrs.test_dry_run ? " · à blanc" : ""}`;
    else subtitle = `${attrs.devices ?? 0} appareil(s) inclus`;

    const next = this._state("nextAction");
    const nextDesc = this._state("nextDescription");
    let nextHtml = "";
    if (next && next.state && !["unknown", "unavailable"].includes(next.state)) {
      const desc = next.attributes.description || nextDesc?.state || "";
      nextHtml = `<div class="next" data-action="more" data-entity="${esc(next.entity_id)}">
          <ha-icon icon="mdi:calendar-clock"></ha-icon>
          <div><div class="label">Prochaine action · ${esc(relative(new Date(next.state)))}</div>
          <div class="desc">${esc(desc)}</div></div></div>`;
    } else if (status !== "off") {
      nextHtml = `<div class="next"><ha-icon icon="mdi:calendar-clock"></ha-icon><div class="desc">Aucune action en attente</div></div>`;
    }

    if (!this._form.start) {
      const d = new Date(Date.now() + 60 * 60000);
      d.setMinutes(0);
      this._form.start = localInputValue(d);
    }
    const f = this._form;
    const disabled = this._busy ? "disabled" : "";

    const scheduleHtml =
      this._config.show_schedule && status !== "test"
        ? `<div class="section">
            <div class="section-title">Anticiper le départ</div>
            <div class="line">
              <input type="datetime-local" data-field="start" value="${esc(f.start)}" />
              <button data-action="schedule" ${disabled}>Programmer</button>
            </div></div>`
        : "";

    const testHtml = this._config.show_test
      ? `<div class="section">
          <div class="section-title">Mode test</div>
          ${
            status === "test"
              ? `<div class="line"><span class="hint">Les appareils retrouveront leur état initial à la fin.</span>
                 <button class="warn" data-action="test" ${disabled}>Arrêter le test</button></div>`
              : `<div class="line">
                  <select data-field="period">
                    ${[["evening", "Soirée"], ["morning", "Matin"], ["daytime", "Journée"], ["full_day", "24 h"]]
                      .map(([v, l]) => `<option value="${v}" ${f.period === v ? "selected" : ""}>${l}</option>`)
                      .join("")}
                  </select>
                  <select data-field="speed">
                    ${[["10", "×10 · 6 min/h"], ["30", "×30 · 2 min/h"], ["60", "×60 · 1 min/h"], ["120", "×120 · 30 s/h"]]
                      .map(([v, l]) => `<option value="${v}" ${f.speed === v ? "selected" : ""}>${l}</option>`)
                      .join("")}
                  </select>
                  <label class="check"><input type="checkbox" data-field="dryRun" ${f.dryRun ? "checked" : ""}/> À blanc</label>
                  <button data-action="test" ${disabled || (running ? "disabled" : "")}>Lancer</button>
                </div>
                ${running ? `<div class="hint">Arrêtez la simulation pour lancer un test.</div>` : ""}`
          }</div>`
      : "";

    const previewHtml = this._config.show_preview
      ? `<div class="section">
          <button class="flat" data-action="preview" ${disabled}>
            <ha-icon icon="${this._previewOpen ? "mdi:chevron-up" : "mdi:calendar-search"}"></ha-icon>
            ${this._previewOpen ? "Masquer l'aperçu" : "Aperçu du planning (48 h)"}
          </button>
          ${this._renderPreview()}
        </div>`
      : "";

    this.shadowRoot.innerHTML = `
      <style>
        ha-card { overflow: hidden; }
        .head { display: flex; align-items: center; gap: 12px; padding: 16px; }
        .badge { width: 44px; height: 44px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
                 background: color-mix(in srgb, ${info.color} 20%, transparent); color: ${info.color}; flex: none; }
        .titles { flex: 1; min-width: 0; }
        .title { font-size: 1.1em; font-weight: 500; }
        .status { color: ${info.color}; font-weight: 500; }
        .sub { color: var(--secondary-text-color); font-size: .9em; }
        .content { padding: 0 16px 16px; display: flex; flex-direction: column; gap: 12px; }
        .next { display: flex; gap: 12px; align-items: flex-start; padding: 10px 12px; border-radius: 12px; cursor: pointer;
                background: var(--secondary-background-color); }
        .next ha-icon { color: var(--primary-color); margin-top: 2px; }
        .label { font-size: .85em; color: var(--secondary-text-color); }
        .desc { font-weight: 500; }
        .section-title { font-size: .85em; text-transform: uppercase; letter-spacing: .04em; color: var(--secondary-text-color); margin-bottom: 6px; }
        .line { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
        .hint { font-size: .85em; color: var(--secondary-text-color); flex: 1; }
        input[type="datetime-local"], select { flex: 1; min-width: 120px; padding: 8px; border-radius: 8px; font: inherit;
          border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color); }
        label.check { display: flex; align-items: center; gap: 4px; font-size: .9em; }
        button { font: inherit; border: none; border-radius: 18px; padding: 8px 16px; cursor: pointer;
                 background: var(--primary-color); color: var(--text-primary-color, #fff); }
        button.main { width: 100%; padding: 12px; font-size: 1.05em; }
        button.main.stop, button.warn { background: var(--error-color, #db4437); }
        button.flat { background: none; color: var(--primary-color); padding: 4px 0; display: flex; align-items: center; gap: 6px; }
        button[disabled] { opacity: .5; cursor: default; }
        .error { color: var(--error-color, #db4437); font-size: .9em; }
        .alert { display: flex; gap: 10px; align-items: center; padding: 10px 12px; border-radius: 12px; font-size: .9em;
                 background: color-mix(in srgb, var(--warning-color, #ff9800) 18%, transparent); }
        .alert ha-icon { color: var(--warning-color, #ff9800); }
        .preview { max-height: 360px; overflow-y: auto; margin-top: 6px; border-top: 1px solid var(--divider-color); }
        .preview.empty { padding: 8px 0; color: var(--secondary-text-color); }
        .day { font-weight: 500; text-transform: capitalize; padding: 8px 0 4px; color: var(--primary-color); }
        .row { display: flex; gap: 8px; align-items: baseline; padding: 3px 0; }
        .row.off { opacity: .65; }
        .time { font-family: var(--code-font-family, monospace); flex: none; }
        .what small { display: block; color: var(--secondary-text-color); }
      </style>
      <ha-card>
        <div class="head">
          <div class="badge"><ha-icon icon="${info.icon}"></ha-icon></div>
          <div class="titles">
            <div class="title">${esc(this._config.title || "Simulateur de présence")}</div>
            <div><span class="status">${info.label}</span> <span class="sub">· ${subtitle}</span></div>
          </div>
        </div>
        <div class="content">
          ${
            status === "test"
              ? ""
              : `<button class="main ${running ? "stop" : ""}" data-action="toggle" ${disabled}>
                  ${status === "active" ? "Arrêter la simulation" : status === "scheduled" ? "Annuler la programmation" : "Démarrer maintenant"}
                </button>`
          }
          ${this._error ? `<div class="error">${esc(this._error)}</div>` : ""}
          ${
            attrs.weather_alert
              ? `<div class="alert"><ha-icon icon="mdi:weather-lightning-rainy"></ha-icon>
                 <div>Vigilance météo en cours : tous les volets restent fermés jusqu'à la fin de l'alerte.</div></div>`
              : ""
          }
          ${nextHtml}
          ${scheduleHtml}
          ${testHtml}
          ${previewHtml}
        </div>
      </ha-card>`;

    this.shadowRoot.querySelector("ha-card").addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.querySelectorAll("[data-field]").forEach((el) => {
      el.addEventListener("change", (ev) => this._onInput(ev));
      el.addEventListener("input", (ev) => this._onInput(ev));
    });
  }
}

if (!customElements.get("simaway-card")) {
  customElements.define("simaway-card", SimawayCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "simaway-card",
    name: "SimAway – Simulateur de présence",
    description: "Démarrer, programmer, tester la simulation de présence et voir le planning.",
    preview: true,
    documentationURL: "https://github.com/od-us/simaway",
  });
}
