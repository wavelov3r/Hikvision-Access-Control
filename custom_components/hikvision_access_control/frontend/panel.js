const T = "hikvision_access_control";
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

class HikvisionAccessPanel extends HTMLElement {
  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first) { this._init(); this.reload(); }
  }

  _init() {
    this.tab = "all"; this.dev = ""; this.filter = ""; this.msg = ""; this.modal = "";
    let storedLanguage;
    try { storedLanguage = globalThis.localStorage?.getItem(`${T}_language`); }
    catch (err) {
      if (err.name !== "SecurityError") throw err;
      console.warn("Cannot read the panel language preference", err);
    }
    this.lang = storedLanguage === "it" || storedLanguage === "en" ? storedLanguage
      : (this._hass?.language || "").startsWith("en") ? "en" : "it";
    this.drafts = {}; this.noteDrafts = Object.create(null); this.noteSaves = Object.create(null);
    this.noteQueued = Object.create(null); this.noteStatuses = Object.create(null);
    this.newPeople = []; this.nextPerson = 0; this.saving = false; this.needsReload = false;
    this.data = { devices: [], people: [], card_descriptions: {}, device_notes: {} };
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>
      :host{display:block;box-sizing:border-box;padding:24px;font-family:var(--paper-font-body1_-_font-family,Roboto,sans-serif);color:var(--primary-text-color,#212121);background:var(--primary-background-color,#fafafa);min-height:100%}
      *,*::before,*::after{box-sizing:border-box}
      [hidden]{display:none!important}
      h1{font-size:22px;margin:0 0 12px}
      button{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:36px;padding:8px 16px;border-radius:var(--ha-control-border-radius,8px);border:1px solid var(--divider-color,#bdbdbd);background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font:500 14px var(--paper-font-body1_-_font-family,Roboto,sans-serif);cursor:pointer}
      button:hover:not(:disabled){background:var(--secondary-background-color,#f0f0f0)}
      button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,summary:focus-visible{outline:2px solid var(--primary-color,#03a9f4);outline-offset:2px}
      button.on{background:var(--primary-color,#1769aa);color:#fff} button.danger{color:var(--error-color,#b00020)}
      button.on:hover:not(:disabled){background:var(--dark-primary-color,var(--primary-color,#1769aa))}
      ha-icon{--mdc-icon-size:20px;flex-shrink:0}
      .none{color:var(--disabled-text-color,#757575)}
      input[type=text],input[type=search],select,textarea{min-height:40px;padding:8px 12px;border:1px solid var(--divider-color,#bdbdbd);border-radius:var(--ha-control-border-radius,8px);background:var(--card-background-color,#fff);color:inherit;font:inherit}
      .modal{position:fixed;inset:0;background:rgba(0,0,0,.5);display:flex;align-items:center;justify-content:center;z-index:9}
      .box{background:var(--card-background-color,#fff);padding:24px;border-radius:var(--ha-card-border-radius,12px);width:min(520px,calc(100vw - 32px));max-height:90vh;overflow:auto;box-shadow:var(--ha-card-box-shadow,0 8px 24px rgba(0,0,0,.2))}
      .box label{display:block;margin:8px 0 2px;font-size:13px;opacity:.8} .box input[type=text]{width:100%;box-sizing:border-box}
      .msg{margin:12px 0;padding:12px 16px;border-radius:var(--ha-card-border-radius,12px);background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#ddd);white-space:pre-wrap}
      .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:8px 0} .tgt{border:1px solid var(--divider-color);border-radius:8px;padding:8px;margin:8px 0}
      .doors label{margin-right:10px;display:inline;font-size:14px;opacity:1}
      #root{max-width:1440px;margin:0 auto}
      .hero{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:20px}
      .hero h1{font-size:24px;font-weight:400;margin:0}.subtitle{color:var(--secondary-text-color,#727272);font-size:14px;margin-top:4px}
      .language{display:flex;align-items:center;gap:8px;color:var(--secondary-text-color,#727272);font-size:14px}
      .toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:20px 0}
      .toolbar input{flex:1;min-width:220px}
      .people-list{display:grid;gap:12px}.person{background:var(--card-background-color,#fff);border:2px solid hsl(var(--person-hue) 55% 55%);border-radius:var(--ha-card-border-radius,12px);box-shadow:0 3px 10px rgba(0,0,0,.18);padding:16px;border-left-width:4px}
      .person-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,.65fr) minmax(0,1fr);gap:12px 16px;align-items:start}
      .identity{display:contents}
      .identity label{font-size:11px;color:var(--secondary-text-color);font-weight:600;display:grid;gap:3px;align-self:end}
      .identity input{width:100%;box-sizing:border-box;min-width:0}
      .card-descriptions{grid-column:3;grid-row:2;display:grid;gap:6px;min-width:0}.card-description{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,2fr);align-items:center;gap:8px;font-size:12px;overflow-wrap:anywhere}.card-description input{width:100%;min-width:0}
      .groups{grid-column:1 / 3;grid-row:2;display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start;min-width:0}
      .group{background:var(--secondary-background-color,#f5f5f5);border-radius:8px;padding:10px 12px;min-width:135px;max-width:100%}
      .group-title{font-size:12px;font-weight:700;margin-bottom:5px}.group-title small{font-weight:400;color:var(--secondary-text-color)}
      .door-option{display:flex;align-items:center;gap:5px;font-size:13px;margin:4px 0;cursor:pointer}
      .door-option input{accent-color:var(--primary-color);margin:0}.person-actions{display:flex;align-items:center;gap:8px;margin-top:10px;flex-wrap:wrap}
      .badge{font-size:12px;color:var(--secondary-text-color)}.pending .badge{color:var(--primary-color);font-weight:600}
      button:disabled{opacity:.5;cursor:not-allowed}.note{font-size:12px;color:var(--secondary-text-color);line-height:1.4}
      .warn{color:var(--warning-color,#d88700)}.empty{text-align:center;padding:32px;color:var(--secondary-text-color)}
      .device-card{background:var(--card-background-color,#fff);border:2px solid hsl(var(--device-hue) 55% 55%);border-left-width:4px;border-radius:var(--ha-card-border-radius,12px);box-shadow:0 3px 10px rgba(0,0,0,.18);margin:0 0 16px;overflow:hidden}
      .device-heading{display:flex;align-items:flex-start;gap:16px;padding:14px 16px}
      .device-info,.device-notes{flex:1 1 50%;min-width:0}.device-notes label{display:block;font-size:12px;font-weight:600}
      .device-notes textarea{display:block;box-sizing:border-box;width:100%;resize:vertical;margin:4px 0}
      .device-heading h2{font-size:16px;margin:0}.device-heading .note{margin-top:3px}
      .device-doors{display:flex;align-items:flex-start;gap:8px;flex-wrap:wrap;padding:16px}
      .device-door{flex:1 1 180px}
      .device-door-name{font-size:12px;font-weight:700;margin-bottom:5px}
      .door-users{display:flex;gap:6px;flex-wrap:wrap}
      .user-flag{display:flex;align-items:center;gap:6px;padding:7px 9px;border:1px solid var(--divider-color,#ccc);border-radius:8px;background:hsl(var(--person-hue) 55% 65% / .12);font-size:13px;cursor:pointer}
      .user-flag input{margin:0;accent-color:var(--primary-color,#1769aa)}
      .device-settings{padding:12px 16px;border-top:1px solid var(--divider-color,#ddd)}
      .device-settings summary{cursor:pointer;font-weight:600;font-size:13px}
      .settings-user{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:8px 0}
      .settings-user span{flex:1}.pending-list{margin:18px 0}
      .toolbar select{max-width:100%}.navigation{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;border-bottom:1px solid var(--divider-color,#ddd)}
      nav{display:flex;gap:4px;flex-wrap:wrap}nav button{border:0;border-bottom:3px solid transparent;border-radius:0;background:transparent;color:var(--secondary-text-color,#727272);padding:12px 16px}
      nav button.on,nav button.on:hover:not(:disabled){background:transparent;color:var(--primary-color,#1769aa);border-bottom-color:var(--primary-color,#1769aa)}
      .refresh{margin-bottom:4px}
      @media(max-width:600px){:host{padding:16px}.hero h1{font-size:22px}.navigation{align-items:flex-end}.person-layout{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.identity label.cards{grid-column:1 / -1}.groups{grid-column:1 / -1;grid-row:auto}.card-descriptions{grid-column:1 / -1;grid-row:auto}.group{flex:1 1 135px}.device-heading{flex-direction:column}.device-info,.device-notes{width:100%}}
    </style><div id="root"></div>`;
    const sr = this.shadowRoot;
    sr.addEventListener("click", (e) => this._click(e));
    sr.addEventListener("input", (e) => {
      if (e.target.id === "flt") { this.filter = e.target.value.toLowerCase(); this._render(true); }
      if (e.target.dataset.field) {
        const p = this._person(e.target.dataset.p), draft = this._draft(p);
        draft[e.target.dataset.field] = e.target.value;
        if (e.target.dataset.field === "name") draft.nameTouched = true;
        if (e.target.dataset.field === "cards") draft.cardsTouched = true;
        this._updatePending(e.target.closest(".person"), p);
      }
      if (e.target.dataset.description !== undefined) {
        const p = this._person(e.target.dataset.p);
        this._draft(p).descriptions[e.target.dataset.description] = e.target.value;
        this._updatePending(e.target.closest(".person"), p);
      }
      if (e.target.dataset.deviceNote !== undefined) {
        const id = e.target.dataset.deviceNote;
        if (!this.noteDrafts[id]) {
          this.noteDrafts[id] = { original: this.data.device_notes?.[id] || "", value: "" };
        }
        this.noteDrafts[id].value = e.target.value;
        if (!this.noteSaves[id]) this._setNoteStatus(id, "", false);
      }
    });
    sr.addEventListener("focusout", (e) => {
      if (e.target.dataset.deviceNote !== undefined) void this._saveNote(e.target.dataset.deviceNote);
    });
    this._windowBlur = () => {
      const focused = this.shadowRoot.activeElement;
      if (focused?.dataset.deviceNote !== undefined) void this._saveNote(focused.dataset.deviceNote);
    };
    globalThis.addEventListener?.("blur", this._windowBlur);
    sr.addEventListener("change", (e) => {
      if (e.target.id === "dev") { this.dev = e.target.value; this._render(); }
      if (e.target.id === "language") {
        this.lang = e.target.value;
        this.msg = "";
        try { globalThis.localStorage?.setItem(`${T}_language`, this.lang); }
        catch (err) {
          if (err.name !== "SecurityError" && err.name !== "QuotaExceededError") throw err;
          console.warn("Cannot save the panel language preference", err);
          this.msg = this._t("Impossibile salvare la lingua in questo browser.", "Cannot save the language in this browser.");
        }
        this._render();
      }
      if (e.target.dataset.field === "cards") this._render();
      if (e.target.dataset.door) {
        const p = this._person(e.target.dataset.p), draft = this._draft(p), d = this._dev(e.target.dataset.device);
        const doors = draft.doors[d.entry_id], n = Number(e.target.dataset.door);
        if (e.target.checked && d.max_doors && doors.length >= Number(d.max_doors)) {
          e.target.checked = false; this.msg = this._t(`${d.name}: massimo ${d.max_doors} porte per utente.`, `${d.name}: maximum ${d.max_doors} doors per user.`);
        } else {
          draft.doors[d.entry_id] = e.target.checked ? [...doors, n].sort((a, b) => a - b) : doors.filter((x) => x !== n);
          if (e.target.checked) delete draft.removals[d.entry_id];
          this.msg = "";
        }
        this._render();
      }
      if (e.target.dataset.remove) {
        const draft = this._draft(this._person(e.target.dataset.p));
        draft.removals[e.target.dataset.remove] = e.target.checked;
        this._render();
      }
    });
  }

  connectedCallback() {
    if (this._windowBlur) globalThis.addEventListener?.("blur", this._windowBlur);
  }

  disconnectedCallback() {
    if (this._windowBlur) globalThis.removeEventListener?.("blur", this._windowBlur);
  }

  async reload(note, discardEmployee = null) {
    this.msg = this._t("Caricamento…", "Loading…"); this._render();
    try {
      const data = await this._hass.callWS({ type: `${T}/people` });
      if (discardEmployee !== null) delete this.drafts[`employee:${discardEmployee}`];
      this.data = data;
      this.msg = note || "";
      if (this.dev && !this._dev(this.dev)) this.dev = "";
      this.needsReload = false; this._render(); return true;
    } catch (e) {
      this.msg = this._t("Errore: ", "Error: ") + this._error(e.message || JSON.stringify(e));
      this._render(); return false;
    }
  }

  _dev(id) { return this.data.devices.find((d) => d.entry_id === id); }
  _t(it, en) { return this.lang === "en" ? en : it; }
  _error(message) {
    const translations = [
      ["Matricola, nome o schede non validi", "Invalid employee number, name or cards"],
      ["Elenco dispositivi cambiato; aggiorna la schermata", "Device list changed; refresh the page"],
      ["Dispositivo non disponibile: aggiorna la schermata", "Device unavailable; refresh the page"],
      ["porte non valide", "invalid doors"],
      ["limite porte superato o non disponibile", "door limit exceeded or unavailable"],
      ["dati modificati; aggiorna prima di salvare", "data changed; refresh before saving"],
      ["rimozione non valida", "invalid removal"],
      ["dati utente insufficienti per una modifica sicura", "insufficient user data for a safe update"],
      ["programmi di accesso non disponibili", "access schedules unavailable"],
      ["nome troppo lungo", "name too long"],
      ["gestione schede non disponibile", "card management unavailable"],
      ["una scheda appartiene già a un altro utente", "a card already belongs to another user"],
      ["codice scheda troppo lungo", "card code too long"],
      ["Conferma la rimozione dall'ultimo dispositivo", "Confirm removal from the last device"],
      ["rimozione inviata ma non ancora confermata dal dispositivo", "removal sent but not yet confirmed by the device"],
      ["modifiche inviate ma non confermate dal dispositivo", "changes sent but not confirmed by the device"],
      ["Seleziona almeno una porta", "Select at least one door"],
      ["Descrizioni scheda modificate; aggiorna prima di salvare", "Card descriptions changed; refresh before saving"],
      ["Codici descrizione scheda non validi", "Invalid card description codes"],
      ["Note dispositivo modificate; aggiorna prima di salvare", "Device notes changed; refresh before saving"],
    ];
    let text = String(message);
    for (const [it, en] of translations) text = text.replace(this.lang === "en" ? it : en, this.lang === "en" ? en : it);
    return text;
  }

  _render(keepFocus) {
    const root = this.shadowRoot.getElementById("root");
    const tabs = [["all", this._t("Per utente", "By user")], ["people", this._t("Per dispositivo", "By device")]];
    root.innerHTML = `<div class="hero"><div><h1>${this._t("Accessi Hikvision", "Hikvision Access")}</h1><div class="subtitle">${this._t("Utenti, schede e permessi dei dispositivi", "Users, cards and device permissions")}</div></div>
      <label class="language">${this._t("Lingua", "Language")} <select id="language" ${this.saving ? "disabled" : ""}><option value="it" ${this.lang !== "en" ? "selected" : ""}>Italiano</option><option value="en" ${this.lang === "en" ? "selected" : ""}>English</option></select></label></div>
      <div class="navigation"><nav aria-label="${this._t("Viste accessi", "Access views")}">${tabs.map(([k, l]) => `<button data-a="tab" data-v="${k}" class="${this.tab === k ? "on" : ""}" aria-pressed="${this.tab === k}" ${this.saving ? "disabled" : ""}>${l}</button>`).join("")}</nav>
      <button class="refresh" data-a="reload" ${this.saving ? "disabled" : ""}><ha-icon icon="mdi:refresh"></ha-icon>${this._t("Aggiorna", "Refresh")}</button></div>
      ${this.msg ? `<div class="msg" role="status">${esc(this.msg)}</div>` : ""}
      ${this.tab === "all" ? this._all() : this._users()}
      ${this.modal}`;
    if (keepFocus) { const f = root.querySelector("#flt"); if (f) { f.focus(); f.setSelectionRange(f.value.length, f.value.length); } }
  }

  _person(id) { return [...this.newPeople, ...this.data.people].find((p) => String(p.id) === String(id)); }
  _personStyle(p) {
    const keys = [...this.newPeople, ...this.data.people].map((person) => String(person.isNew ? person.id : person.employee_no)).sort();
    const key = String(p.isNew ? p.id : p.employee_no);
    return `--person-hue:${Math.round(keys.indexOf(key) * 137.508) % 360}`;
  }
  _draftKey(p) { return p.isNew ? p.id : `employee:${p.employee_no}`; }
  _draft(p) {
    const key = this._draftKey(p);
    if (!this.drafts[key]) this.drafts[key] = {
      employee_no: p.employee_no, name: p.name, cards: p.cards.join(", "),
      descriptions: Object.create(null),
      descriptionOriginal: { ...(this.data.card_descriptions || {}) },
      removals: {},
      doors: Object.fromEntries(this.data.devices.map((d) => [d.entry_id, [...(p.entries[d.entry_id]?.doors || [])]])),
    };
    for (const dev of this.data.devices) {
      if (!this.drafts[key].doors[dev.entry_id]) this.drafts[key].doors[dev.entry_id] = [...(p.entries[dev.entry_id]?.doors || [])];
    }
    return this.drafts[key];
  }
  _cards(value) { return value.split(",").map((s) => s.trim()).filter(Boolean); }
  _same(a, b) { return JSON.stringify([...a].sort()) === JSON.stringify([...b].sort()); }
  _namesDiffer(p) { return new Set(Object.values(p.entries).map((u) => u.name)).size > 1; }
  _cardsDiffer(p) { return new Set(Object.values(p.entries).map((u) => JSON.stringify([...(u.cards || [])].sort()))).size > 1; }
  _syncName(p, draft) { return draft.name.trim() !== p.name || (!!draft.nameTouched && this._namesDiffer(p)); }
  _syncCards(p, draft) { return !this._same(this._cards(draft.cards), p.cards) || (!!draft.cardsTouched && this._cardsDiffer(p)); }
  _descriptionChanges(draft) {
    return [...new Set(this._cards(draft.cards))].filter((card) =>
      Object.hasOwn(draft.descriptions, card) &&
      draft.descriptions[card].trim() !== (Object.hasOwn(draft.descriptionOriginal, card) ? draft.descriptionOriginal[card] : "")
    ).map((card) => ({
      card, description: draft.descriptions[card].trim(),
      original: Object.hasOwn(draft.descriptionOriginal, card) ? draft.descriptionOriginal[card] : "",
    }));
  }
  _deviceDirty(p) {
    const d = this._draft(p);
    return p.isNew || this._syncName(p, d) || this._syncCards(p, d) ||
      this.data.devices.some((dev) => d.removals[dev.entry_id] ||
        !this._same(d.doors[dev.entry_id] || [], p.entries[dev.entry_id]?.doors || []));
  }
  _dirty(p) { return this._deviceDirty(p) || this._descriptionChanges(this._draft(p)).length > 0; }
  _updatePending(node, p) {
    const dirty = this._dirty(p); node.classList.toggle("pending", dirty);
    node.querySelector(".badge").textContent = dirty ? this._t("Modifiche in attesa", "Changes pending") : this._t("Aggiornato", "Up to date");
    node.querySelector('[data-a="saveall"]').disabled = !dirty || this.saving || this.needsReload;
    node.querySelector('[data-a="discard"]').disabled = !dirty || this.saving;
  }
  _personActions(p, dirty) {
    return `<div class="person-actions"><span class="badge">${dirty ? this._t("Modifiche in attesa", "Changes pending") : this._t("Aggiornato", "Up to date")}</span>
      <button class="on" data-a="saveall" data-p="${esc(p.id)}" ${!dirty || this.saving || this.needsReload ? "disabled" : ""}>${this._t("Salva modifiche", "Save changes")}</button>
      <button data-a="discard" data-p="${esc(p.id)}" ${!dirty || this.saving ? "disabled" : ""}>${this._t("Annulla", "Discard")}</button></div>`;
  }
  _doorCheckbox(p, d, n, selected) {
    return `<label class="door-option"><input type="checkbox" data-p="${esc(p.id)}" data-device="${esc(d.entry_id)}" data-door="${n}" ${selected ? "checked" : ""} ${this.saving || this.needsReload ? "disabled" : ""}>${esc(this._doorName(d, n))}</label>`;
  }
  _all() {
    const rows = [...this.newPeople, ...this.data.people].filter((p) => p.isNew || this._match(p)).map((p) => {
      const draft = this._draft(p), dirty = this._dirty(p);
      const cardFields = [...new Set(this._cards(draft.cards))].map((card) => {
        const description = Object.hasOwn(draft.descriptions, card) ? draft.descriptions[card]
          : Object.hasOwn(draft.descriptionOriginal, card) ? draft.descriptionOriginal[card] : "";
        return `<label class="card-description"><span>${esc(card)}</span><input type="text" data-p="${esc(p.id)}"
          data-description="${esc(card)}" value="${esc(description)}" placeholder="${this._t("Descrizione", "Description")}"
          aria-label="${this._t("Descrizione scheda", "Card description")} ${esc(card)}" ${this.saving || this.needsReload ? "disabled" : ""}></label>`;
      }).join("");
      const namesDiffer = this._namesDiffer(p), cardsDiffer = this._cardsDiffer(p);
      const groups = this.data.devices.map((d) => {
        const selected = draft.doors[d.entry_id] || [], original = p.entries[d.entry_id];
        const boxes = Array.from({ length: d.doors }, (_, i) => i + 1).map((n) =>
          this._doorCheckbox(p, d, n, selected.includes(n))).join("");
        const count = selected.length ? this._t(`${selected.length} attiv${selected.length === 1 ? "a" : "e"}`, `${selected.length} active`) : this._t("nessuna", "none");
        return `<div class="group"><div class="group-title">${esc(d.name)} <small title="${esc(d.host)}">${count}</small></div>
          ${boxes || `<span class="note warn">${this._t("Porte non disponibili", "Doors unavailable")}</span>`}
          ${original?.enabled === false ? `<div class="note warn">${this._t("Utente disabilitato sul dispositivo", "User disabled on device")}</div>` : ""}
          ${original && !original.doors.length ? `<div class="note warn">${this._t("Permessi non rilevati", "Permissions not detected")}</div>
            <label class="door-option"><input type="checkbox" data-p="${esc(p.id)}" data-remove="${esc(d.entry_id)}"
              ${draft.removals[d.entry_id] ? "checked" : ""} ${selected.length || this.saving || this.needsReload ? "disabled" : ""}>${this._t("Rimuovi utente", "Remove user")}</label>` : ""}
          ${d.max_doors && Number(d.max_doors) < d.doors ? `<div class="note">${this._t("Massimo", "Maximum")} ${esc(d.max_doors)} ${this._t("porte", "doors")}</div>` : ""}</div>`;
      }).join("");
      return `<article class="person ${dirty ? "pending" : ""}" style="${this._personStyle(p)}"><div class="person-layout">
        <div class="identity">
          <label>${this._t("UTENTE", "USER")}<input type="text" data-p="${esc(p.id)}" data-field="name" value="${esc(draft.name)}" ${this.saving || this.needsReload ? "disabled" : ""}></label>
          <label>${this._t("MATRICOLA", "EMPLOYEE ID")}<input type="text" data-p="${esc(p.id)}" data-field="employee_no" value="${esc(draft.employee_no)}" ${!p.isNew || this.saving || this.needsReload ? "disabled" : ""}></label>
          <label class="cards"><span>${this._t("SCHEDE", "CARDS")} <span class="note">${this._t("Separale con una virgola", "Separate with commas")}</span></span><input type="text" data-p="${esc(p.id)}" data-field="cards" value="${esc(draft.cards)}" ${this.saving || this.needsReload ? "disabled" : ""}></label>
        </div><div class="groups">${groups || `<span class="note">${this._t("Nessun dispositivo disponibile", "No devices available")}</span>`}</div>
        <div class="card-descriptions">${cardFields}</div></div>
        ${this._personActions(p, dirty)}
        ${namesDiffer || cardsDiffer ? `<span class="note warn">${this._t("Dati diversi tra dispositivi", "Data differs between devices")}: ${namesDiffer ? this._t("nome", "name") : ""}${namesDiffer && cardsDiffer ? this._t(" e ", " and ") : ""}${cardsDiffer ? this._t("schede", "cards") : ""}. ${this._t("Modifica il campo per uniformarlo.", "Edit the field to synchronize it.")}</span>` : ""}
        </article>`;
    }).join("");
    return `<div class="toolbar"><input id="flt" type="search" placeholder="${this._t("Cerca utente, matricola o scheda", "Search user, employee ID or card")}" value="${esc(this.filter)}">
      <button class="on" data-a="newall" ${this.saving || this.needsReload ? "disabled" : ""}>+ ${this._t("Nuovo utente", "New user")}</button></div>
      <div class="people-list">${rows || `<div class="empty">${this._t("Nessun utente trovato", "No users found")}</div>`}</div>
      <p class="note">${this._t("Seleziona le porte per dispositivo. Nome e schede modificati vengono aggiornati sui dispositivi selezionati. Le modifiche sono inviate solo con “Salva modifiche”. Rimuovere un utente da un dispositivo può cancellare PIN e impostazioni specifiche non copiabili.", "Select doors for each device. Changed names and cards are updated on the selected devices. Changes are sent only when you save. Removing a user from a device may erase PINs and device-specific settings.")}</p>
      <p class="note">${this._t("Le descrizioni sono salvate in Home Assistant per codice scheda, non sui dispositivi. Per eliminarne una, svuota il campo e salva.", "Descriptions are stored in Home Assistant by card code, not on devices. To remove one, clear the field and save.")}</p>`;
  }
  async _savePerson(p) {
    const draft = this._draft(p), employee = draft.employee_no.trim(), name = draft.name.trim(), cards = this._cards(draft.cards);
    if (!employee || !name || cards.length !== new Set(cards).size) {
      this.msg = this._t("Inserisci matricola e nome; le schede non devono essere duplicate.", "Enter an employee ID and name; cards must not be duplicated."); this._render(); return;
    }
    if (p.isNew && this.data.people.some((x) => x.employee_no === employee)) {
      this.msg = this._t("La matricola esiste già.", "The employee ID already exists."); this._render(); return;
    }
    const targets = this.data.devices.map((dev) => {
      const u = p.entries[dev.entry_id], doors = draft.doors[dev.entry_id] || [];
      return { entry_id: dev.entry_id, doors, remove: !!u && !doors.length && (!!u.doors.length || !!draft.removals[dev.entry_id]),
        original: u ? { name: u.name, doors: u.doors, cards: u.cards } : null };
    });
    if (p.isNew && !targets.some((t) => t.doors.length)) {
      this.msg = this._t("Seleziona almeno una porta.", "Select at least one door."); this._render(); return;
    }
    const deleteAll = targets.some((t) => t.remove) && !targets.some((t) => t.doors.length || (t.original && !t.remove));
    if (deleteAll && !confirm(this._t("Rimuovere l'utente da tutti i dispositivi? Nome, schede e impostazioni non saranno più disponibili nel pannello.", "Remove the user from all devices? Name, cards and settings will no longer be available in the panel."))) return;
    const deviceDirty = this._deviceDirty(p), descriptionChanges = this._descriptionChanges(draft);
    this.saving = true; this._render();
    if (deviceDirty) {
      const res = await this._call({
        type: `${T}/sync_person`, employee_no: employee, name, cards,
        sync_name: p.isNew || this._syncName(p, draft), sync_cards: p.isNew || this._syncCards(p, draft),
        confirm_delete_all: deleteAll, targets,
      });
      if (!res) {
        this.saving = false; this.needsReload = true;
        this.msg += this._t(" Aggiorna per verificare lo stato prima di riprovare.", " Refresh to check the state before retrying.");
        this._render(); return;
      }
      const failed = Object.entries(res).find(([, r]) => !r.ok);
      if (failed || Object.keys(res).length !== targets.length) {
        this.saving = false; this.needsReload = true;
        this.msg = `${this._t("Salvataggio parziale", "Partial save")}: ${failed ? `${this._dev(failed[0])?.name || failed[0]}: ${this._error(failed[1].error)}` : this._t("alcuni dispositivi non sono stati aggiornati", "some devices were not updated")}. ${this._t("Aggiorna per verificare lo stato prima di riprovare.", "Refresh to check the state before retrying.")}`;
        this._render(); return;
      }
    }
    if (descriptionChanges.length) {
      const res = await this._call({ type: `${T}/set_card_descriptions`, changes: descriptionChanges });
      if (!res) {
        this.saving = false; this.needsReload = true;
        this.msg = `${deviceDirty ? this._t("Dispositivi aggiornati, ma descrizioni non salvate.", "Devices updated, but descriptions were not saved.") : this._t("Descrizioni non salvate.", "Descriptions were not saved.")} ${this.msg} ${this._t("Aggiorna prima di riprovare.", "Refresh before retrying.")}`;
        this._render(); return;
      }
    }
    if (await this.reload(this._t("Modifiche salvate.", "Changes saved."), p.isNew ? null : p.employee_no)) {
      if (p.isNew) {
        delete this.drafts[this._draftKey(p)];
        this.newPeople = this.newPeople.filter((x) => x !== p);
      }
    } else {
      this.needsReload = true;
      this.msg = `${this._t("Modifiche salvate, ma rilettura non riuscita.", "Changes saved, but reloading failed.")} ${this.msg}`;
    }
    this.saving = false;
    this._render();
  }
  _match(p) {
    if (!this.filter) return true;
    return [p.name, p.employee_no, ...p.cards, ...p.cards.map((card) => this.data.card_descriptions?.[card] || ""),
      ...Object.values(p.entries).flatMap((u) => [u.employee_no, u.name, ...(u.cards || [])])]
      .join(" ").toLowerCase().includes(this.filter);
  }

  _doorName(d, n) {
    const name = String(d?.door_names?.[n] || "").trim();
    return name || `${this._t("Porta", "Door")} ${n}`;
  }

  _deviceStyle(d) {
    const ids = this.data.devices.map((device) => device.entry_id).sort();
    return `--device-hue:${Math.round(ids.indexOf(d.entry_id) * 137.508) % 360}`;
  }

  _users() {
    const devs = this.dev ? this.data.devices.filter((d) => d.entry_id === this.dev) : this.data.devices;
    const opts = this.data.devices.map((d) => `<option value="${esc(d.entry_id)}" ${d.entry_id === this.dev ? "selected" : ""}>${esc(d.name)} (${esc(d.host)})</option>`).join("");
    const people = this.data.people.filter((p) => this._match(p));
    const sections = devs.map((d) => {
      const doors = Array.from({ length: d.doors }, (_, i) => i + 1).map((n) => {
        const flags = people.map((p) => {
          const user = p.entries[d.entry_id], selected = this._draft(p).doors[d.entry_id].includes(n);
          const name = user?.name || p.name;
          return `<label class="user-flag" style="${this._personStyle(p)}" title="${this._t("Matricola", "Employee ID")} ${esc(p.employee_no)}">
            <input type="checkbox" data-p="${esc(p.id)}" data-device="${esc(d.entry_id)}" data-door="${n}"
              aria-label="${esc(name)} · ${esc(this._doorName(d, n))} · ${esc(d.name)}" ${selected ? "checked" : ""} ${this.saving || this.needsReload ? "disabled" : ""}>
            <span>${esc(name)}${user?.enabled === false ? ` <span class="warn">(${this._t("disattivo", "disabled")})</span>` : ""}</span></label>`;
        }).join("");
        return `<div class="group device-door"><div class="device-door-name">${esc(this._doorName(d, n))}</div>
          <div class="door-users">${flags || `<span class="note">${this._t("Nessun utente trovato", "No users found")}</span>`}</div></div>`;
      }).join("");
      const settings = people.filter((p) => p.entries[d.entry_id]).map((p) => {
        const u = p.entries[d.entry_id];
        return `<div class="settings-user"><span>${esc(u.name)} <small class="note">· ${esc(u.employee_no)}${u.enabled === false ? ` · ${this._t("disattivo", "disabled")}` : ""}</small></span>
          <button data-a="edit" data-d="${esc(d.entry_id)}" data-e="${esc(u.employee_no)}" ${this.saving || this.needsReload ? "disabled" : ""}>${this._t("Modifica", "Edit")}</button>
          <button class="danger" data-a="del" data-d="${esc(d.entry_id)}" data-e="${esc(u.employee_no)}" ${this.saving || this.needsReload ? "disabled" : ""}>${this._t("Elimina", "Delete")}</button></div>`;
      }).join("");
      const savedNote = this.data.device_notes?.[d.entry_id] || "";
      const noteDraft = this.noteDrafts[d.entry_id], note = noteDraft ? noteDraft.value : savedNote;
      const noteStatus = this.noteStatuses[d.entry_id];
      return `<section class="device-card" style="${this._deviceStyle(d)}"><div class="device-heading"><div class="device-info"><h2>${esc(d.name)}</h2><div class="note">${esc(d.host)}${d.model ? ` · ${this._t("Modello", "Model")} ${esc(d.model)}` : ""}</div>
        ${d.max_doors && Number(d.max_doors) < d.doors ? `<div class="note">${this._t("Massimo", "Maximum")} ${esc(d.max_doors)} ${this._t("porte per utente", "doors per user")}</div>` : ""}</div>
        <div class="device-notes"><label>${this._t("Note", "Notes")}<textarea rows="3" data-device-note="${esc(d.entry_id)}" ${this.saving || this.needsReload ? "disabled" : ""}>${esc(note)}</textarea></label>
          <div class="note-save-status note" role="status">${esc(noteStatus?.text || "")}</div>
          <button data-a="save-note" data-d="${esc(d.entry_id)}" ${noteStatus?.failed ? "" : "hidden"}>${this._t("Riprova", "Retry")}</button></div></div>
        <div class="device-doors">${doors || `<div class="note warn">${this._t("Porte non disponibili", "Doors unavailable")}</div>`}</div>
        <details class="device-settings"><summary>${this._t("Impostazioni utenti del dispositivo", "Device user settings")}</summary>
          ${settings || `<div class="note">${this._t("Nessun utente trovato", "No users found")}</div>`}
          <button data-a="new" data-d="${esc(d.entry_id)}" ${this.saving || this.needsReload ? "disabled" : ""}>${this._t("Nuovo utente", "New user")}</button></details></section>`;
    }).join("");
    const pending = this.data.people.filter((p) => this.drafts[this._draftKey(p)] && this._dirty(p)).map((p) =>
      `<article class="person pending" style="${this._personStyle(p)}"><strong>${esc(p.name)}</strong> <span class="note">· ${esc(p.employee_no)}</span>${this._personActions(p, true)}</article>`).join("");
    return `<div class="toolbar"><select id="dev" aria-label="${this._t("Filtra dispositivo", "Filter device")}"><option value="">${this._t("Tutti i dispositivi", "All devices")}</option>${opts}</select>
      <input id="flt" type="search" placeholder="${this._t("Cerca utente, matricola o scheda", "Search user, employee ID or card")}" value="${esc(this.filter)}"></div>
      ${sections || `<div class="empty">${this._t("Nessun dispositivo disponibile", "No devices available")}</div>`}
      ${pending ? `<div class="pending-list"><h2>${this._t("Modifiche in attesa", "Changes pending")}</h2><div class="people-list">${pending}</div></div>` : ""}
      <p class="note">${this._t("Le caselle mostrano i permessi configurati. Un utente disattivo non può accedere anche se la casella è selezionata. Selezionare un utente assente dal dispositivo lo aggiunge con le sue schede al salvataggio. Rimuovere l'ultima porta elimina l'utente e le schede dal dispositivo e può far perdere PIN e impostazioni specifiche. Il salvataggio include tutte le modifiche in attesa per l'utente.", "Checkboxes show configured permissions. A disabled user cannot access a door even if checked. Selecting a user not on the device adds the user and their cards when saved. Removing the last door deletes the user and cards from the device and may erase PINs and device-specific settings. Saving includes all pending changes for that user.")}</p>`;
  }

  _editor(devId, u) {
    const d = this._dev(devId);
    const boxes = Array.from({ length: d.doors }, (_, i) => i + 1).map((n) => `<label><input type="checkbox" class="dr" value="${n}" ${(u.doors || []).includes(n) ? "checked" : ""}> ${esc(this._doorName(d, n))}</label>`).join("");
    this.modal = `<div class="modal"><div class="box"><b>${esc(d.name)}</b>
      <label>${this._t("Matricola", "Employee ID")}</label><input type="text" id="f_emp" value="${esc(u.employee_no)}" ${u.exists ? "disabled" : ""}>
      <label>${this._t("Nome", "Name")}</label><input type="text" id="f_name" value="${esc(u.name)}">
      <label>${this._t("Porte", "Doors")}</label><div class="doors">${boxes}</div>
      <label>${this._t("Schede (separate da virgola)", "Cards (comma-separated)")}</label><input type="text" id="f_cards" value="${esc((u.cards || []).join(", "))}">
      ${d.pin ? `<label>${this._t("PIN (vuoto = invariato; il dispositivo non lo restituisce)", "PIN (leave blank to keep unchanged; the device does not return it)")}</label><input type="text" id="f_pin" maxlength="8">` : ""}
      ${d.room ? `<label>${this._t("Interno / stanza", "Extension / room")}</label><input type="text" id="f_room" value="${esc(u.room || "")}">` : ""}
      <label><input type="checkbox" id="f_en" ${u.enabled === false ? "" : "checked"}> ${this._t("Abilitato", "Enabled")}</label>
      <div class="row"><button class="on" data-a="save" data-d="${esc(devId)}">${this._t("Salva", "Save")}</button><button data-a="close">${this._t("Annulla", "Cancel")}</button></div></div></div>`;
    this._render();
  }

  async _call(msg) {
    try { return await this._hass.callWS(msg); }
    catch (e) { this.msg = this._t("Errore: ", "Error: ") + this._error(e.message || JSON.stringify(e)); return null; }
  }

  _setNoteStatus(id, text, failed) {
    this.noteStatuses[id] = { text, failed };
    const nodes = this.shadowRoot?.querySelectorAll?.(".device-notes") || [];
    for (const node of nodes) {
      if (node.querySelector("textarea")?.dataset.deviceNote !== id) continue;
      node.querySelector(".note-save-status").textContent = text;
      node.querySelector("button").hidden = !failed;
    }
  }

  async _saveNote(id) {
    if (this.noteSaves[id]) {
      this.noteQueued[id] = true;
      return this.noteSaves[id];
    }
    const draft = this.noteDrafts[id];
    if (!draft || draft.value.trim() === draft.original) return;
    const save = (async () => {
      do {
        this.noteQueued[id] = false;
        const note = draft.value.trim();
        this._setNoteStatus(id, this._t("Salvataggio…", "Saving…"), false);
        try {
          await this._hass.callWS({ type: `${T}/set_device_note`, entry_id: id, original: draft.original, note });
        } catch (e) {
          this._setNoteStatus(id, this._t("Note non salvate: ", "Notes not saved: ") + this._error(e.message || JSON.stringify(e)), true);
          return;
        }
        if (!this.data.device_notes) this.data.device_notes = {};
        if (note) this.data.device_notes[id] = note;
        else delete this.data.device_notes[id];
        draft.original = note;
        if (draft.value.trim() === note) {
          delete this.noteDrafts[id];
          this._setNoteStatus(id, "", false);
          return;
        }
        this._setNoteStatus(id, this._t("Modifiche in attesa", "Changes pending"), false);
      } while (this.noteQueued[id]);
    })();
    this.noteSaves[id] = save;
    try { await save; }
    finally { delete this.noteSaves[id]; delete this.noteQueued[id]; }
  }

  _prepareAdvanced(p) {
    if (!p) return false;
    const key = this._draftKey(p);
    if (this.drafts[key] && this._dirty(p)) {
      if (!confirm(this._t("Questo utente ha modifiche in attesa. Scartarle per modificare direttamente il dispositivo?", "This user has pending changes. Discard them to edit the device directly?"))) return false;
      delete this.drafts[key];
    }
    return true;
  }

  async _click(e) {
    const b = e.target.closest("[data-a]"); const sr = this.shadowRoot;
    if (!b) return;
    const a = b.dataset.a, d = b.dataset.d, emp = b.dataset.e;
    const find = (dev, en) => this.data.people.map((p) => p.entries[dev]).find((u) => u && u.employee_no === en);
    if (a === "tab") { this.tab = b.dataset.v; this.filter = ""; this._render(); }
    else if (a === "reload") {
      await Promise.all(Object.values(this.noteSaves));
      if (([...this.newPeople, ...this.data.people].some((p) => this.drafts[this._draftKey(p)] && this._dirty(p)) ||
          Object.values(this.noteDrafts).some((draft) => draft.value.trim() !== draft.original)) &&
          !confirm(this._t("Aggiornando perderai le modifiche in attesa. Continuare?", "Refreshing will discard pending changes. Continue?"))) return;
      this.drafts = {}; this.noteDrafts = Object.create(null); this.noteStatuses = Object.create(null); this.newPeople = []; await this.reload();
    }
    else if (a === "newall") {
      this.newPeople.unshift({ id: `new-${this.nextPerson++}`, isNew: true, employee_no: "", name: "", cards: [], entries: {} });
      this._render();
    }
    else if (a === "discard") {
      const p = this._person(b.dataset.p);
      delete this.drafts[this._draftKey(p)];
      this.newPeople = this.newPeople.filter((x) => x !== p);
      this._render();
    }
    else if (a === "saveall") await this._savePerson(this._person(b.dataset.p));
    else if (a === "save-note") await this._saveNote(d);
    else if (a === "close") { this.modal = ""; this._render(); }
    else if (a === "new") this._editor(d, { employee_no: "", name: "", doors: [1], cards: [] });
    else if (a === "edit") {
      const p = this.data.people.find((x) => x.entries[d]?.employee_no === emp);
      if (this._prepareAdvanced(p)) this._editor(d, { ...find(d, emp), exists: true });
    }
    else if (a === "save") {
      const user = {
        employee_no: sr.getElementById("f_emp").value.trim(), name: sr.getElementById("f_name").value.trim(),
        doors: [...sr.querySelectorAll(".dr:checked")].map((x) => +x.value),
        cards: sr.getElementById("f_cards").value.split(",").map((s) => s.trim()).filter(Boolean),
        enabled: sr.getElementById("f_en").checked,
      };
      const pin = sr.getElementById("f_pin"), room = sr.getElementById("f_room");
      if (pin && pin.value) user.pin = pin.value;
      if (room) user.room = room.value;
      if (!user.employee_no || !user.name || !user.doors.length) { this.msg = this._t("Matricola, nome e almeno una porta sono obbligatori", "Employee ID, name and at least one door are required"); this._render(); return; }
      if (await this._call({ type: `${T}/save_user`, entry_id: d, user })) { this.modal = ""; await this.reload(this._t("Salvato", "Saved"), user.employee_no); }
      else this._render();
    }
    else if (a === "del") {
      const p = this.data.people.find((x) => x.entries[d]?.employee_no === emp);
      if (!this._prepareAdvanced(p)) return;
      if (!confirm(this._t(`Eliminare ${emp} da questo dispositivo (schede incluse)?`, `Delete ${emp} from this device (including cards)?`))) return;
      const ok = await this._call({ type: `${T}/delete_user`, entry_id: d, employee_no: emp });
      await this.reload(ok ? this._t("Eliminato", "Deleted") : this.msg, ok ? emp : null);
    }
  }
}

customElements.define("hikvision-access-panel", HikvisionAccessPanel);
