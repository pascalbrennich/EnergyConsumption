/* NILM Geräteerkennung – sidebar panel (plain web component, no build step). */

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const watts = (w) => (w == null ? "–" : `${Math.round(w).toLocaleString("de-DE")} W`);
const kwh = (v) => `${(v ?? 0).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} kWh`;
const pct = (v) => (v == null ? "–" : `${Math.round(v * 100)} %`);

function duration(s) {
  if (s == null) return null;
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${(s / 3600).toLocaleString("de-DE", { maximumFractionDigits: 1 })} h`;
}

function ago(ts) {
  if (!ts) return "nie";
  const d = Date.now() / 1000 - ts;
  if (d < 60) return "gerade eben";
  if (d < 3600) return `vor ${Math.round(d / 60)} min`;
  if (d < 86400) return `vor ${Math.round(d / 3600)} h`;
  return `vor ${Math.round(d / 86400)} Tagen`;
}

function clock(ts) {
  return new Date(ts * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function hue(id) {
  let h = 0;
  for (const c of String(id)) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}
const color = (id) => (id ? `hsl(${hue(id)} 60% 50%)` : "var(--secondary-text-color)");

class NilmPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._error = null;
    this._open = { watching: false, ignored: false };
    this._editing = null;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._start();
    const btn = this.shadowRoot.querySelector("ha-menu-button");
    if (btn) btn.hass = hass;
  }

  set narrow(v) {
    this._narrow = v;
    const btn = this.shadowRoot.querySelector("ha-menu-button");
    if (btn) btn.narrow = v;
  }

  connectedCallback() {
    if (this._hass && !this._timer) this._start();
    this._ro = new ResizeObserver(() => this._drawChart());
    this._ro.observe(this);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    this._timer = null;
    this._ro?.disconnect();
  }

  _start() {
    this._fetch();
    clearInterval(this._timer);
    this._timer = setInterval(() => this._fetch(), 2000);
  }

  async _fetch() {
    try {
      this._data = await this._hass.callWS({ type: "nilm/state" });
      this._error = null;
    } catch (e) {
      this._error = e.message || String(e);
    }
    this._render();
  }

  async _call(msg) {
    try {
      const r = await this._hass.callWS(msg);
      await this._fetch();
      return r;
    } catch (e) {
      this._toast(e.message || String(e));
    }
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  // ------------------------------------------------------------------ render
  _render() {
    const root = this.shadowRoot;
    const active = root.activeElement;
    if (active && ["INPUT", "SELECT"].includes(active.tagName)) {
      this._drawChart();
      return; // don't interrupt typing
    }
    const kept = {};
    root.querySelectorAll("[data-keep]").forEach((el) => (kept[el.dataset.keep] = el.value));

    root.innerHTML = `<style>${STYLE}</style>${this._template()}`;

    root.querySelectorAll("[data-keep]").forEach((el) => {
      if (kept[el.dataset.keep] !== undefined) el.value = kept[el.dataset.keep];
    });
    const btn = root.querySelector("ha-menu-button");
    if (btn) {
      btn.hass = this._hass;
      btn.narrow = this._narrow;
    }
    root.querySelectorAll("[data-action]").forEach((el) => el.addEventListener("click", (ev) => this._onAction(ev)));
    root.querySelectorAll("details[data-open]").forEach((el) =>
      el.addEventListener("toggle", () => (this._open[el.dataset.open] = el.open))
    );
    this._drawChart();
  }

  _template() {
    const d = this._data;
    const head = `<header><ha-menu-button></ha-menu-button><h1>Geräteerkennung</h1></header>`;
    if (this._error && !d) return `${head}<main><p class="error">Keine Verbindung zur Integration: ${esc(this._error)}</p></main>`;
    if (!d) return `${head}<main><p class="muted">Lade …</p></main>`;

    const apps = d.appliances;
    const named = apps.filter((a) => a.name).sort((a, b) => a.name.localeCompare(b.name, "de"));
    const fresh = apps
      .filter((a) => !a.name && !a.ignored && a.count >= d.min_occurrences)
      .sort((a, b) => b.count - a.count);
    const watching = apps.filter((a) => !a.name && !a.ignored && a.count < d.min_occurrences);
    const ignored = apps.filter((a) => !a.name && a.ignored);
    const running = apps.filter((a) => a.running);

    return `
      ${head}
      <main>
        <section class="live">
          <p class="now">
            <span><b>${watts(d.total_w)}</b> gesamt</span>
            <span><b>${watts(d.residual_w)}</b> nicht zugeordnet</span>
            <span>${running.length ? `läuft: ${running.map((a) => `<i style="--c:${color(a.id)}">${esc(a.name || `~${a.signature_w} W`)}</i>`).join(" ")}` : "kein erkanntes Gerät aktiv"}</span>
          </p>
          ${d.available ? "" : `<p class="error">Quellsensor ${esc(d.source)} ist nicht verfügbar.</p>`}
          <div class="chart" id="chart"></div>
        </section>

        <section>
          <h2>Neu entdeckt</h2>
          ${fresh.length ? fresh.map((a) => this._freshRow(a, apps)).join("") : `<p class="muted">Noch nichts. Ein Verbraucher erscheint hier, sobald er ${d.min_occurrences}× mit gleicher Leistungsänderung ein- und ausgeschaltet wurde. Das kann bei selten genutzten Geräten ein paar Tage dauern.</p>`}
          ${watching.length ? `
            <details data-open="watching" ${this._open.watching ? "open" : ""}>
              <summary>${watching.length} weitere Signaturen in Beobachtung</summary>
              <ul class="plain">${watching.sort((a, b) => b.signature_w - a.signature_w).map((a) => `<li><span class="sw" style="--c:${color(a.id)}"></span>~${watts(a.signature_w)}, ${a.count}× gesehen, ${ago(a.last_seen)}</li>`).join("")}</ul>
            </details>` : ""}
        </section>

        <section>
          <h2>Deine Geräte</h2>
          ${named.length ? `<div class="table">${named.map((a) => this._namedRow(a)).join("")}</div>` : `<p class="muted">Benenne oben einen entdeckten Verbraucher oder lerne unten eines mit einer Steckdose an. Jedes benannte Gerät bekommt einen Leistungs- und einen Energiesensor, die du im Energie-Dashboard verwenden kannst.</p>`}
        </section>

        <section>
          <h2>Mit Steckdose anlernen</h2>
          <p class="muted">Häng das Gerät an eine Steckdose mit Leistungsmessung. Jedes Mal, wenn Steckdose und Hauszähler gleichzeitig denselben Sprung sehen, lernt die Erkennung die Signatur und misst ihre Trefferquote. Sobald die Werte gut sind, kann die Steckdose woanders hin.</p>
          ${this._trainForm(apps)}
        </section>

        ${ignored.length ? `
          <section>
            <details data-open="ignored" ${this._open.ignored ? "open" : ""}>
              <summary>${ignored.length} ignoriert</summary>
              ${ignored.map((a) => `<div class="row"><span class="sw" style="--c:${color(a.id)}"></span><span class="grow">~${watts(a.signature_w)}, ${a.count}× gesehen</span><button class="text" data-action="unignore" data-id="${a.id}">Wieder anzeigen</button></div>`).join("")}
            </details>
          </section>` : ""}

        <section>
          <h2>Ereignisse</h2>
          ${d.events.length ? `<ol class="events">${d.events.slice().reverse().map((e) => this._eventRow(e, apps)).join("")}</ol>` : `<p class="muted">Noch keine Sprünge erkannt.</p>`}
          ${d.unmatched_off ? `<p class="muted small">${d.unmatched_off} Ausschaltvorgänge konnten keinem laufenden Gerät zugeordnet werden.</p>` : ""}
        </section>
      </main>`;
  }

  _freshRow(a, apps) {
    const facts = [`${a.count}× gesehen`];
    if (a.avg_duration_s) facts.push(`läuft meist ${duration(a.avg_duration_s)}`);
    facts.push(`zuletzt ${ago(a.last_seen)}`);
    const others = apps.filter((o) => o.id !== a.id && (o.name || o.count >= this._data.min_occurrences) && !o.ignored);
    return `
      <div class="card fresh">
        <div class="sig">
          <span class="sw big" style="--c:${color(a.id)}"></span>
          <div>
            <div class="w">~${watts(a.signature_w)}${a.running ? ` <span class="badge">läuft</span>` : ""}</div>
            <div class="muted small">${facts.join(", ")}</div>
          </div>
        </div>
        <div class="actions">
          <input data-keep="name-${a.id}" placeholder="Name, z. B. Wasserkocher" maxlength="60" />
          <button data-action="name" data-id="${a.id}">Benennen</button>
          <button class="text" data-action="ignore" data-id="${a.id}">Ignorieren</button>
          ${others.length ? `
            <select data-keep="merge-${a.id}">
              <option value="">Gehört zu …</option>
              ${others.map((o) => `<option value="${o.id}">${esc(o.name || `~${o.signature_w} W`)}</option>`).join("")}
            </select>
            <button class="text" data-action="merge" data-id="${a.id}">Zusammenführen</button>` : ""}
        </div>
      </div>`;
  }

  _namedRow(a) {
    const editing = this._editing === a.id;
    const comps = a.components || [];
    let training = "";
    if (a.plug_entity) {
      const acc = a.accuracy || {};
      const st = this._hass.states[a.plug_entity];
      training = `
        <div class="training">
          <span>Steckdose ${esc(st?.attributes.friendly_name || a.plug_entity)}: ${watts(a.plug_power_w)}</span>
          <span title="Anteil der Steckdosen-Einschaltungen, die auch im Hauszähler erkannt wurden">Erkannt ${pct(acc.recall)}</span>
          <span title="Anteil der Erkennungen, die wirklich dieses Gerät waren">Treffsicher ${pct(acc.precision)}</span>
          <span title="Mittlere Abweichung zwischen Schätzung und Steckdose">Abweichung ${watts(acc.mae_w)}</span>
          <button class="text" data-action="unlink" data-id="${a.id}">Steckdose trennen</button>
        </div>`;
    }
    return `
      <div class="named ${a.running ? "on" : ""}">
        <span class="sw big" style="--c:${color(a.id)}"></span>
        <div class="grow">
          ${editing
            ? `<span class="inline"><input data-keep="rename-${a.id}" value="${esc(a.name)}" maxlength="60" /><button data-action="rename" data-id="${a.id}">Speichern</button><button class="text" data-action="cancel">Abbrechen</button></span>`
            : `<b>${esc(a.name)}</b>`}
          <div class="muted small">${a.count
            ? (comps.length > 1 ? `${comps.length} Stufen` : `Signatur ~${watts(a.signature_w)}`) + `, ${a.count}× erkannt${a.avg_duration_s ? `, läuft meist ${duration(a.avg_duration_s)}` : ""}`
            : "Wartet auf den ersten Einschaltvorgang an der Steckdose"}</div>
          ${comps.length > 1 ? `
            <div class="stages">
              ${comps.map((c) => `<span class="stage">~${watts(c.w)} <span class="muted">${c.count}×</span><button class="text x" title="Stufe entfernen" aria-label="Stufe ~${watts(c.w)} entfernen" data-action="remove-stage" data-id="${a.id}" data-comp="${c.id}">✕</button></span>`).join("")}
            </div>` : ""}
          ${training}
        </div>
        <div class="num"><b>${watts(a.power_w)}</b><span class="muted small">${kwh(a.energy_kwh)}</span></div>
        <div class="menu">
          ${editing ? "" : `<button class="text" data-action="edit" data-id="${a.id}">Umbenennen</button>`}
          <button class="text danger" data-action="delete" data-id="${a.id}">Löschen</button>
        </div>
      </div>`;
  }

  _trainForm(apps) {
    const plugs = Object.values(this._hass.states)
      .filter((s) => s.entity_id.startsWith("sensor.") && s.attributes.device_class === "power" && s.entity_id !== this._data.source)
      .filter((s) => !apps.some((a) => a.plug_entity === s.entity_id))
      .sort((a, b) => (a.attributes.friendly_name || a.entity_id).localeCompare(b.attributes.friendly_name || b.entity_id, "de"));
    const targets = apps.filter((a) => !a.plug_entity && !a.ignored && (a.name || a.count >= this._data.min_occurrences));
    if (!plugs.length) return `<p class="muted">Kein freier Leistungssensor gefunden.</p>`;
    return `
      <div class="train">
        <label>Steckdose
          <select data-keep="train-plug">${plugs.map((s) => `<option value="${s.entity_id}">${esc(s.attributes.friendly_name || s.entity_id)}</option>`).join("")}</select>
        </label>
        <label>Gerät
          <select data-keep="train-target">
            <option value="">Neues Gerät …</option>
            ${targets.map((a) => `<option value="${a.id}">${esc(a.name || `~${a.signature_w} W (unbenannt)`)}</option>`).join("")}
          </select>
        </label>
        <label>Name
          <input data-keep="train-name" placeholder="nur für neues oder unbenanntes Gerät" maxlength="60" />
        </label>
        <button data-action="train">Anlernen starten</button>
      </div>`;
  }

  _eventRow(e, apps) {
    const app = apps.find((a) => a.id === e.appliance_id);
    const label = app ? esc(app.name || `~${app.signature_w} W`) : "unbekannt";
    const kind = { on: "ein", off: "aus", off_unknown: "aus", step_down: "Stufe runter", timeout: "Zeitüberschreitung", dropped: "verworfen" }[e.kind] || e.kind;
    const sign = e.delta > 0 ? "+" : "−";
    return `<li><time>${clock(e.ts)}</time><span class="sw" style="--c:${color(e.appliance_id)}"></span><span class="grow">${label} ${kind}</span><span class="delta">${sign}${watts(Math.abs(e.delta))}</span></li>`;
  }

  // ------------------------------------------------------------------- chart
  _drawChart() {
    const host = this.shadowRoot.getElementById("chart");
    const d = this._data;
    if (!host || !d || d.history.length < 2) return;
    const W = Math.max(280, host.clientWidth);
    const H = 200;
    const top = 34;
    const pts = d.history;
    const t0 = pts[0][0];
    const t1 = pts[pts.length - 1][0];
    const span = Math.max(1, t1 - t0);
    const maxP = Math.max(100, ...pts.map((p) => p[1])) * 1.1;
    const x = (t) => ((t - t0) / span) * W;
    const y = (p) => top + (1 - Math.max(0, p) / maxP) * (H - top - 18);

    let path = `M0 ${y(pts[0][1]).toFixed(1)}`;
    for (let i = 1; i < pts.length; i++) path += `H${x(pts[i][0]).toFixed(1)}V${y(pts[i][1]).toFixed(1)}`;
    const area = `${path}V${H - 18}H0Z`;

    const apps = Object.fromEntries(d.appliances.map((a) => [a.id, a]));
    const marks = d.events
      .filter((e) => e.ts >= t0 && (e.kind === "on" || e.kind === "off"))
      .map((e, i) => {
        const a = apps[e.appliance_id];
        const label = esc(a?.name || `~${Math.abs(Math.round(e.delta))} W`);
        const ex = x(e.ts);
        const ly = 12 + (i % 2) * 14;
        const anchor = ex > W - 80 ? "end" : "start";
        return `<line x1="${ex}" x2="${ex}" y1="${ly + 3}" y2="${H - 18}" stroke="${color(e.appliance_id)}" stroke-width="2" stroke-dasharray="${e.kind === "off" ? "3 3" : ""}"/>
                <text x="${ex + (anchor === "start" ? 4 : -4)}" y="${ly}" text-anchor="${anchor}" fill="${color(e.appliance_id)}">${e.kind === "on" ? "▲" : "▼"} ${label}</text>`;
      })
      .join("");

    const grid = [0.25, 0.5, 0.75].map((f) => {
      const p = maxP * f;
      return `<line x1="0" x2="${W}" y1="${y(p)}" y2="${y(p)}" class="grid"/><text x="${W - 2}" y="${y(p) - 3}" text-anchor="end" class="axis">${watts(p)}</text>`;
    }).join("");

    const minutes = Math.round(span / 60);
    host.innerHTML = `
      <svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Gesamtleistung der letzten ${minutes} Minuten mit erkannten Schaltvorgängen">
        ${grid}
        <path d="${area}" class="area"/>
        <path d="${path}" class="line"/>
        ${marks}
        <text x="0" y="${H - 3}" class="axis">vor ${minutes} min</text>
        <text x="${W}" y="${H - 3}" text-anchor="end" class="axis">jetzt</text>
      </svg>`;
  }

  // ----------------------------------------------------------------- actions
  _val(key) {
    return this.shadowRoot.querySelector(`[data-keep="${key}"]`)?.value?.trim() || "";
  }

  _clear(key) {
    const el = this.shadowRoot.querySelector(`[data-keep="${key}"]`);
    if (el) el.value = "";
  }

  async _onAction(ev) {
    const { action, id } = ev.currentTarget.dataset;
    switch (action) {
      case "name": {
        const name = this._val(`name-${id}`);
        if (!name) return this._toast("Gib zuerst einen Namen ein.");
        this._clear(`name-${id}`);
        await this._call({ type: "nilm/rename", appliance_id: id, name });
        this._toast(`${name} benannt. Leistung und Energie sind jetzt als Sensoren verfügbar.`);
        break;
      }
      case "edit":
        this._editing = id;
        this._render();
        break;
      case "cancel":
        this._editing = null;
        this._render();
        break;
      case "rename": {
        const name = this._val(`rename-${id}`);
        if (!name) return;
        this._editing = null;
        this._clear(`rename-${id}`);
        await this._call({ type: "nilm/rename", appliance_id: id, name });
        break;
      }
      case "ignore":
        await this._call({ type: "nilm/ignore", appliance_id: id, ignored: true });
        break;
      case "unignore":
        await this._call({ type: "nilm/ignore", appliance_id: id, ignored: false });
        break;
      case "merge": {
        const target = this._val(`merge-${id}`);
        if (!target) return this._toast("Wähle aus, zu welchem Gerät die Signatur gehört.");
        await this._call({ type: "nilm/merge", appliance_id: id, target_id: target });
        const into = this._data.appliances.find((a) => a.id === target);
        this._toast(`Als weitere Stufe zu ${into?.name || "dem Gerät"} hinzugefügt.`);
        break;
      }
      case "remove-stage": {
        const comp = ev.currentTarget.dataset.comp;
        const app = this._data.appliances.find((a) => a.id === id);
        const stage = app?.components?.find((c) => c.id === comp);
        if (!confirm(`Stufe ~${watts(stage?.w)} von ${app?.name || "Gerät"} entfernen? Sie wird danach nicht mehr diesem Gerät zugeordnet.`)) return;
        await this._call({ type: "nilm/remove_component", appliance_id: id, component_id: comp });
        break;
      }
      case "delete": {
        const app = this._data.appliances.find((a) => a.id === id);
        if (!confirm(`${app?.name || "Gerät"} löschen? Sensoren und gelernte Signatur werden entfernt.`)) return;
        await this._call({ type: "nilm/delete", appliance_id: id });
        break;
      }
      case "unlink":
        await this._call({ type: "nilm/unlink_plug", appliance_id: id });
        break;
      case "train": {
        const plug = this._val("train-plug");
        const target = this._val("train-target");
        const name = this._val("train-name");
        if (!plug) return;
        if (!target && !name) return this._toast("Gib dem neuen Gerät einen Namen.");
        const msg = { type: "nilm/link_plug", plug_entity: plug };
        if (target) msg.appliance_id = target;
        if (name) msg.name = name;
        this._clear("train-name");
        await this._call(msg);
        this._toast("Anlernen gestartet. Schalte das Gerät ein paar Mal ein und aus.");
        break;
      }
    }
  }
}

const STYLE = `
  :host {
    display: block;
    min-height: 100vh;
    background: var(--primary-background-color);
    color: var(--primary-text-color);
    font-family: var(--paper-font-body1_-_font-family, inherit);
    --gap: 16px;
  }
  header {
    display: flex; align-items: center; gap: 8px;
    height: var(--header-height, 56px); padding: 0 12px;
    background: var(--app-header-background-color, var(--primary-color));
    color: var(--app-header-text-color, var(--text-primary-color));
  }
  h1 { font-size: 20px; font-weight: 400; margin: 0; }
  main { max-width: 1040px; margin: 0 auto; padding: var(--gap); }
  section { margin-bottom: 28px; }
  h2 { font-size: 17px; font-weight: 500; margin: 0 0 10px; }
  b, .num, .delta, .w, time { font-variant-numeric: tabular-nums; }
  .muted { color: var(--secondary-text-color); }
  .small { font-size: 13px; }
  .error { color: var(--error-color); }
  .grow { flex: 1; min-width: 0; }

  .live { background: var(--card-background-color); border-radius: var(--ha-card-border-radius, 12px); padding: 14px 16px 6px; border: 1px solid var(--divider-color); }
  .now { display: flex; flex-wrap: wrap; gap: 6px 22px; margin: 0 0 8px; font-size: 14px; }
  .now b { font-size: 18px; font-weight: 600; }
  .now i { font-style: normal; color: var(--c); font-weight: 500; margin-right: 6px; }
  .chart { width: 100%; overflow: hidden; }
  .chart svg { display: block; }
  .chart text { font-size: 11px; font-family: inherit; }
  .chart .axis { fill: var(--secondary-text-color); }
  .chart .grid { stroke: var(--divider-color); stroke-width: 1; }
  .chart .line { fill: none; stroke: var(--primary-text-color); stroke-width: 1.5; }
  .chart .area { fill: var(--primary-color); opacity: 0.12; }

  .sw { display: inline-block; width: 10px; height: 10px; border-radius: 3px; background: var(--c); flex: none; }
  .sw.big { width: 6px; height: auto; align-self: stretch; border-radius: 3px; }

  .card, .named, .row {
    display: flex; gap: 12px; align-items: center;
    background: var(--card-background-color);
    border: 1px solid var(--divider-color);
    border-radius: 10px; padding: 10px 12px; margin-bottom: 8px;
  }
  .fresh { flex-wrap: wrap; justify-content: space-between; }
  .sig { display: flex; gap: 12px; align-items: stretch; min-width: 220px; }
  .w { font-size: 18px; font-weight: 600; }
  .badge { font-size: 12px; font-weight: 500; padding: 1px 7px; border-radius: 9px; background: var(--success-color, #43a047); color: #fff; vertical-align: 2px; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }

  .named { align-items: stretch; }
  .named.on { border-color: var(--success-color, #43a047); }
  .named .num { display: flex; flex-direction: column; align-items: flex-end; justify-content: center; min-width: 96px; }
  .named .num b { font-size: 18px; }
  .named .menu { display: flex; flex-direction: column; justify-content: center; align-items: flex-end; }
  .training { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 13px; margin-top: 6px; padding-top: 6px; border-top: 1px dashed var(--divider-color); }
  .inline { display: flex; gap: 6px; flex-wrap: wrap; }
  .stages { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
  .stage { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; padding: 2px 2px 2px 10px; border: 1px solid var(--divider-color); border-radius: 12px; font-variant-numeric: tabular-nums; }
  .stage button.x { padding: 2px 7px; font-size: 12px; color: var(--secondary-text-color); }
  .stage button.x:hover { color: var(--error-color); }

  .train { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; align-items: end; }
  label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--secondary-text-color); }

  input, select {
    font: inherit; font-size: 14px; color: var(--primary-text-color);
    background: var(--input-fill-color, var(--secondary-background-color));
    border: 1px solid var(--divider-color); border-radius: 6px; padding: 7px 9px; min-width: 0;
  }
  input:focus, select:focus, button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
  button {
    font: inherit; font-size: 14px; font-weight: 500; cursor: pointer;
    background: var(--primary-color); color: var(--text-primary-color, #fff);
    border: 0; border-radius: 6px; padding: 8px 14px;
  }
  button.text { background: none; color: var(--primary-color); padding: 6px 8px; }
  button.danger { color: var(--error-color); }

  details summary { cursor: pointer; color: var(--secondary-text-color); font-size: 14px; padding: 4px 0; }
  ul.plain { list-style: none; padding: 0; margin: 6px 0; display: grid; gap: 4px; font-size: 13px; }
  ul.plain li { display: flex; gap: 8px; align-items: center; }

  ol.events { list-style: none; padding: 0; margin: 0; max-height: 320px; overflow: auto; font-size: 13px; }
  ol.events li { display: flex; gap: 10px; align-items: center; padding: 5px 2px; border-bottom: 1px solid var(--divider-color); }
  ol.events time { color: var(--secondary-text-color); }

  @media (max-width: 600px) {
    .named { flex-wrap: wrap; }
    .named .num { flex-direction: row; gap: 10px; min-width: 0; }
    .named .menu { flex-direction: row; }
  }
`;

customElements.define("nilm-panel", NilmPanel);
