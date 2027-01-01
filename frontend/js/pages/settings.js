"use strict";

/* llama-monitor — settings page: executable, models root, panel ports */

function settingNumber(value, fallback = 0, digits = 6) {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(fallback);
  const fixed = n.toFixed(digits);
  return fixed.includes(".") ? fixed.replace(/\.?0+$/, "") : fixed;
}

function nonNegativeNumber(value) {
  if (typeof value !== "string" && typeof value !== "number") return null;
  if (typeof value === "string" && !value.trim()) return null;
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

const Settings = {
  llamaBackend: null,
  dashboard: null,
  _configSeq: 0,
  _savePending: 0,

  init() {
    Browse.init();
    document.getElementById("btn-save-settings").addEventListener("click", () => this.save());
    // usage-style toggle: applies live (the dashboard reads it from the
    // metrics WS payload), and persists straight away
    document.querySelectorAll("#set-usage-style .seg-btn").forEach((b) => {
      b.addEventListener("click", () => this.setUsageStyle(b.dataset.style));
    });
    document.getElementById("btn-check-updates").addEventListener("click", async () => {
      const b = document.getElementById("btn-check-updates");
      const label = b.textContent;
      b.disabled = true;
      b.textContent = "Checking…";
      let d = null;
      try {
        d = await Update.check(true); // fetches + shows the update toast if behind
        await this.refreshUpdateStatus(true, d);
        if (!d) UI.toast("update check failed", "err");
        else if (d.ok === false || d.error) UI.toast(`update check failed: ${d.error || "panel request failed"}`, "err");
        else if (d.behind > 0) UI.toast(`${d.behind} new commit${d.behind > 1 ? "s" : ""} available`, "ok");
        else if (!d.git) UI.toast("git is not installed — auto-updates unavailable", "err");
        else if (!d.repo) UI.toast("not running from a git checkout — auto-updates unavailable", "err");
        else UI.toast("✓ You're up to date", "ok");
      } finally {
        b.disabled = false;
        b.textContent = label;
      }
    });
    document.getElementById("btn-apply-update").addEventListener("click", async () => {
      await Update.apply();
      this.refreshUpdateStatus(true);
    });
    this.load();
  },

  async load() {
    if (this._savePending) return;
    const my = ++this._configSeq;
    try {
      const cfg = API.expectObject(await API.get("/api/config"));
      if (my !== this._configSeq) return;
      document.getElementById("set-exe").value = cfg.llama_server_exe || "";
      document.getElementById("set-root").value = cfg.models_root || "";
      document.getElementById("set-port").value = cfg.default_server_port || 9931;
      const panel = cfg.panel || {};
      document.getElementById("set-phost").value = panel.host || "127.0.0.1";
      document.getElementById("set-pport").value = panel.port || 8000;
      document.getElementById("set-ptoken").value = panel.token || "";
      document.getElementById("set-tlscert").value = panel.tls_cert || "";
      document.getElementById("set-tlskey").value = panel.tls_key || "";
      document.getElementById("set-energy-price").value = settingNumber(cfg.energy_price_eur_kwh ?? 0.2, 0.2);
      document.getElementById("set-energy-overhead").value = settingNumber(cfg.energy_overhead_w ?? 0, 0, 3);
      document.getElementById("set-datadir").textContent = cfg.data_dir
        ? `Data (config, presets, analytics history) is stored in: ${cfg.data_dir}`
        : "";
      document.getElementById("set-update-interval").value = String(cfg.update_check_minutes ?? 5);
      const dash = cfg.dashboard || {};
      this.dashboard = { usage_style: dash.usage_style || "graph" };
      this.setSegActive(this.dashboard.usage_style);
      // llama.cpp backend card — kept in memory so save() can merge the
      // form fields without clobbering last_check / pending
      const lb = cfg.llama_backend || {};
      this.llamaBackend = {
        channel: lb.channel || "stable",
        auto_download: !!lb.auto_download,
        variant: lb.variant || "cpu",
        storage_dir: lb.storage_dir || "",
        last_check: lb.last_check || "",
        pending: lb.pending || null,
        expected_sha256: lb.expected_sha256 || "", // (#129) carry the pin through the save
      };
      document.getElementById("be-channel").value = this.llamaBackend.channel;
      // the variant select is filled by Backend.renderVariants() from the
      // target release's assets; make sure the stored value is selectable
      // even when that release no longer ships it (#85)
      const vSel = document.getElementById("be-variant");
      if (![...vSel.options].some((o) => o.value === this.llamaBackend.variant)) {
        const o = document.createElement("option");
        o.value = this.llamaBackend.variant;
        o.textContent = `${this.llamaBackend.variant} — not in the latest build`;
        vSel.appendChild(o);
      }
      vSel.value = this.llamaBackend.variant;
      document.getElementById("be-storage").value = this.llamaBackend.storage_dir;
      document.getElementById("be-autodl").checked = this.llamaBackend.auto_download;
      PathHints.validateAll(); // show field validation for the stored values
    } catch (e) {
      if (my !== this._configSeq) return;
      UI.toast(`failed to load settings: ${e}`, "err");
    }
    if (my === this._configSeq) this.refreshUpdateStatus();
  },

  async refreshUpdateStatus(force = false, data = undefined) {
    const ver = document.getElementById("set-app-version");
    const status = document.getElementById("set-update-status");
    const applyBtn = document.getElementById("btn-apply-update");
    // An explicitly supplied result (including null after a failed check) is
    // already the answer to this request; do not issue a second forced GET.
    const hasData = arguments.length > 1;
    try {
      const d = hasData ? data : await API.get(`/api/update/check${force ? "?force=true" : ""}`);
      if (!d || typeof d !== "object" || Array.isArray(d)) {
        status.textContent = "Update check unavailable.";
        applyBtn.disabled = true;
        return;
      }
      const dirtyList = (paths, n = 3) => (paths || []).slice(0, n).join(", ") + ((paths || []).length > n ? "…" : "");
      const cur = d.current || {};
      const when = cur.date ? " · " + cur.date.replace("T", " ").slice(0, 16) : "";
      ver.textContent = cur.sha
        ? `${cur.sha} (${cur.source === "build" ? "build" : "dev"}${when})`
        : "unknown";
      if (d.ok === false) {
        status.textContent = `Update check failed: ${d.error || "panel request failed"}`;
        applyBtn.disabled = true;
      } else if (!d.git) {
        status.textContent = "git is not installed — auto-updates are unavailable.";
        applyBtn.disabled = true;
      } else if (!d.repo) {
        status.textContent = "Not running from a git checkout — auto-updates are unavailable (the bundled exe must live in the repository).";
        applyBtn.disabled = true;
      } else if (d.error) {
        status.textContent = `Update check failed: ${d.error}`;
        applyBtn.disabled = true;
      } else if (d.behind > 0) {
        const issues = [];
        if (d.dirty) issues.push(`local changes: ${dirtyList(d.dirty_paths)}`);
        if (d.ahead > 0) issues.push(`${d.ahead} local commit(s) to push`);
        status.textContent = `${d.behind} commit${d.behind > 1 ? "s" : ""} behind origin${issues.length ? " — " + issues.join(", ") : ""}`;
        applyBtn.disabled = issues.length > 0;
      } else {
        const notes = [];
        if (d.ahead > 0) notes.push(`${d.ahead} local commit(s) to push`);
        if (d.dirty) notes.push(`local changes: ${dirtyList(d.dirty_paths)}`);
        const base = d.origin
          ? `Up to date (${(d.latest || {}).sha || "HEAD"})`
          : "Up to date";
        status.textContent = notes.length
          ? `${base} — ${notes.join(", ")}`
          : d.origin ? `${base} · ${d.origin}` : base;
        applyBtn.disabled = true;
      }
    } catch (_) {
      status.textContent = "Update check unavailable.";
      applyBtn.disabled = true;
    }
  },

  setSegActive(style) {
    document.querySelectorAll("#set-usage-style .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.style === style);
    });
  },

  syncBrowserToken(token) {
    try {
      if (token) localStorage.setItem("lm.panel.token", token);
      else localStorage.removeItem("lm.panel.token");
    } catch (_) { /* private mode */ }
  },

  async setUsageStyle(style) {
    if (style !== "graph" && style !== "bar" || this._savePending) return;
    const my = ++this._configSeq;
    this.setSegActive(style); // optimistic — the metrics tick confirms it
    try {
      const res = await API.post("/api/config", { dashboard: { usage_style: style } });
      if (my !== this._configSeq) return;
      if (!res.ok) {
        UI.toast(res.error || "save failed", "err");
        this.load();
        return;
      }
      if (this.dashboard) this.dashboard.usage_style = style;
      if (res.config && res.config.panel) this.syncBrowserToken(res.config.panel.token || "");
      UI.toast(style === "bar" ? "Dashboard: bars" : "Dashboard: graphs");
    } catch (e) {
      if (my !== this._configSeq) return;
      UI.toast(`save failed: ${e}`, "err");
      this.load();
    }
  },

  async save() {
    if (this._savePending) return;
    const P = PathHints.norm;
    const val = (id) => document.getElementById(id).value;
    const energyPrice = nonNegativeNumber(val("set-energy-price"));
    const energyOverhead = nonNegativeNumber(val("set-energy-overhead"));
    if (energyPrice === null || energyOverhead === null) {
      UI.toast("Energy price and overhead must be non-negative numbers", "err");
      return;
    }
    const body = {
      update_check_minutes: parseInt(document.getElementById("set-update-interval").value, 10) || 0,
      llama_server_exe: P(val("set-exe")),
      models_root: P(val("set-root")),
      default_server_port: parseInt(document.getElementById("set-port").value, 10) || 9931,
      panel: {
        host: document.getElementById("set-phost").value.trim() || "127.0.0.1",
        port: parseInt(document.getElementById("set-pport").value, 10) || 8000,
        token: document.getElementById("set-ptoken").value.trim(),
        tls_cert: P(val("set-tlscert")),
        tls_key: P(val("set-tlskey")),
      },
      energy_price_eur_kwh: energyPrice,
      energy_overhead_w: energyOverhead,
    };
    if (this.llamaBackend) {
      // nested model: send the FULL object (last_check/pending preserved
      // from the in-memory copy — a scheduled check may have advanced them)
      body.llama_backend = {
        ...this.llamaBackend,
        channel: document.getElementById("be-channel").value,
        auto_download: document.getElementById("be-autodl").checked,
        variant: document.getElementById("be-variant").value,
        storage_dir: P(val("be-storage")),
      };
    }
    if (this.dashboard) {
      // nested model: send the full object
      body.dashboard = { ...this.dashboard };
    }
    const certConfigured = Boolean(body.panel.tls_cert);
    const keyConfigured = Boolean(body.panel.tls_key);
    if (certConfigured !== keyConfigured) {
      UI.toast("TLS certificate and key must be configured together", "err");
      return;
    }
    if (!UI.isLoopbackHost(body.panel.host) && !certConfigured) {
      UI.toast("non-loopback panel binding requires a TLS certificate and key", "err");
      return;
    }
    const my = ++this._configSeq;
    const saveButton = document.getElementById("btn-save-settings");
    this._savePending += 1;
    if (saveButton) saveButton.disabled = true;
    try {
      const res = await API.post("/api/config", body);
      if (my !== this._configSeq) return;
      if (!res.ok) { UI.toast(res.error || "save failed", "err"); return; }
      if (body.llama_backend) this.llamaBackend = { ...this.llamaBackend, ...body.llama_backend };
      Backend.refresh();
      UI.toast("settings saved");
      // keep this browser's stored token in sync with the saved setting (#92)
      this.syncBrowserToken(body.panel.token);
      const loopback = UI.isLoopbackHost(body.panel.host);
      if (!loopback && !body.panel.token) {
        UI.toast("panel listens on a non-loopback address without a token — "
               + "anyone who can reach the port can launch programs. Set a Panel token.",
               "warn");
      }
      // echo the normalized values into the fields (quotes/trailing seps gone)
      for (const key of Object.keys(PATH_FIELDS)) {
        const inp = document.getElementById(PATH_FIELDS[key].input);
        inp.value = PathHints.norm(inp.value);
      }
    } catch (e) {
      if (my !== this._configSeq) return;
      UI.toast(`save failed: ${e}`, "err");
    } finally {
      this._savePending -= 1;
      if (this._savePending === 0 && saveButton) saveButton.disabled = false;
    }
  },
};

/* ---------- path fields (#84): normalization, live validation, picker ---------- */

/* The five path settings fields. Key = the validation key POSTed to
   /api/validate-paths; picker: dir = folders only, exe = server binary,
   cert = certificate/key file types. */
const PATH_FIELDS = {
  exe:         { input: "set-exe",     hint: "hint-exe",     picker: "exe",  title: "Choose llama-server executable" },
  models_root: { input: "set-root",    hint: "hint-root",    picker: "dir",  title: "Choose models root folder" },
  tls_cert:    { input: "set-tlscert", hint: "hint-tlscert", picker: "cert", title: "Choose TLS certificate file" },
  tls_key:     { input: "set-tlskey",  hint: "hint-tlskey",  picker: "cert", title: "Choose TLS key file" },
  storage_dir: { input: "be-storage",  hint: "hint-storage", picker: "dir",  title: "Choose download folder" },
};

const PathHints = {
  _timers: {},

  /* Mirrors normalize_path_str in backend/config.py — both sides normalize,
     so what is displayed is what gets stored (quotes from Explorer/Finder
     "copy as path", trailing spaces/separators). */
  norm(v) {
    let s = (v || "").trim();
    while (s.length >= 2 && s[0] === s[s.length - 1] && (s[0] === '"' || s[0] === "'")) {
      s = s.slice(1, -1).trim();
    }
    while (s.length > 1 && (s.endsWith("/") || s.endsWith("\\")) && !/^[A-Za-z]:[/\\]$/.test(s)) {
      s = s.slice(0, -1);
    }
    return s;
  },

  schedule(key) {
    clearTimeout(this._timers[key]);
    this._timers[key] = setTimeout(() => this.validate([key]), 400);
  },

  validateAll() {
    const keys = Object.keys(PATH_FIELDS)
      .filter((k) => document.getElementById(PATH_FIELDS[k].input).value.trim());
    if (keys.length) this.validate(keys);
  },

  validate(keys) {
    // TLS cert + key always validate as a pair: the backend load-tests them
    if (keys.includes("tls_cert") && !keys.includes("tls_key")) keys.push("tls_key");
    if (keys.includes("tls_key") && !keys.includes("tls_cert")) keys.push("tls_cert");
    const body = {};
    for (const k of keys) body[k] = document.getElementById(PATH_FIELDS[k].input).value;
    API.post("/api/validate-paths", body)
      .then((res) => {
        if (!res.ok || !res.results) return;
        for (const [k, r] of Object.entries(res.results)) {
          if (PATH_FIELDS[k]) this.render(k, r);
        }
      })
      .catch(() => { /* hints are best-effort: keep the last state */ });
  },

  render(key, r) {
    const f = PATH_FIELDS[key];
    const el = document.getElementById(f.hint);
    const inp = document.getElementById(f.input);
    const level = r.level === "muted" ? "" : r.level;
    el.textContent = r.message;
    el.hidden = !r.message;
    el.className = "field-hint" + (level ? ` ${level}` : "");
    inp.classList.remove("in-ok", "in-warn", "in-err");
    if (level) inp.classList.add(`in-${level}`);
  },
};

/* Settings-page file/folder picker backed by GET /api/browse: the panel may
   be opened from another device, so a native OS dialog would be wrong —
   the list always shows the PANEL HOST's filesystem (issue decision, #84). */
const Browse = {
  _field: "",
  _kind: "dir",
  _at: "",
  _parent: null,
  _showAll: false,

  init() {
    for (const [key, f] of Object.entries(PATH_FIELDS)) {
      const btn = document.querySelector(`.btn-browse[data-path="${key}"]`);
      if (btn) btn.addEventListener("click", () => this.open(key));
      const inp = document.getElementById(f.input);
      inp.addEventListener("change", () => {
        inp.value = PathHints.norm(inp.value);
        PathHints.schedule(key);
      });
    }
    document.getElementById("browse-up").addEventListener("click", () => this._load(this._parent || ""));
    document.getElementById("browse-select").addEventListener("click", () => { if (this._at) this._select(this._at); });
    document.getElementById("browse-cancel").addEventListener("click", () => this.close());
    document.getElementById("browse-all").addEventListener("change", (e) => {
      this._showAll = e.target.checked;
      this._load(this._at);
    });
    const ov = document.getElementById("browse-overlay");
    ov.addEventListener("pointerdown", (e) => { if (e.target === ov) this.close(); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !ov.hidden) this.close();
    });
  },

  open(key) {
    this._field = key;
    this._kind = PATH_FIELDS[key].picker;
    this._showAll = false;
    document.getElementById("browse-title").textContent = PATH_FIELDS[key].title;
    document.getElementById("browse-all-row").hidden = this._kind !== "cert";
    document.getElementById("browse-all").checked = false;
    document.getElementById("browse-overlay").hidden = false;
    // open where the current value lives (the backend walks files up to
    // their parent folder, so a typed exe path opens its folder)
    this._load(document.getElementById(PATH_FIELDS[key].input).value.trim());
  },

  close() {
    document.getElementById("browse-overlay").hidden = true;
  },

  async _load(startPath) {
    // (#134) every folder click is an independent /api/browse GET; rapid
    // clicks could land out of order and leave the label of one folder with
    // the entries of another — only the newest request may write state
    const my = (this._seq = (this._seq || 0) + 1);
    const list = document.getElementById("browse-list");
    const status = document.getElementById("browse-status");
    status.hidden = true;
    list.replaceChildren(this._note("loading…"));
    let d = null;
    try {
      d = await API.get(
        `/api/browse?path=${encodeURIComponent(startPath || "")}&kind=${this._kind}&show_all=${this._showAll ? 1 : 0}`,
      );
    } catch (_) { /* reported as unreachable below */ }
    if (my !== this._seq) return; // a newer navigation won the race (#134)
    if (!d || !d.ok) {
      this._at = "";
      this._parent = null;
      this._pathLabel("");
      list.replaceChildren(this._note((d && d.error) || "could not reach the panel"));
      status.className = "browse-status err";
      status.textContent = "you can still type the path manually";
      status.hidden = false;
      this._footer();
      return;
    }
    this._at = d.at || "";
    this._parent = d.parent || null;
    this._pathLabel(d.at);
    list.replaceChildren(...d.entries.map((e) => this._row(e)));
    if (!d.entries.length) {
      list.appendChild(this._note(this._kind === "dir"
        ? "no subfolders here — select this folder"
        : "no matching files — try “Show all files” or type the name"));
    } else if (d.truncated) {
      list.appendChild(this._note("list truncated — select a folder to narrow down"));
    }
    this._footer();
  },

  _note(text) {
    const el = document.createElement("div");
    el.className = "browse-empty";
    el.textContent = text;
    return el;
  },

  _row(e) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = `browse-row ${e.dir ? "dir" : "file"}`;
    const mark = document.createElement("span");
    mark.className = "br-mark";
    mark.textContent = e.dir ? "›" : "";
    const name = document.createElement("span");
    name.className = "br-name";
    name.textContent = e.name;
    row.append(mark, name);
    if (!e.dir && typeof e.size === "number") {
      const size = document.createElement("span");
      size.className = "br-size";
      size.textContent = this._fmtSize(e.size);
      row.appendChild(size);
    }
    row.addEventListener("click", () => (e.dir ? this._load(e.path) : this._select(e.path)));
    return row;
  },

  _pathLabel(at) {
    const el = document.getElementById("browse-path");
    el.textContent = "";
    if (!at) { // Windows drive list ("This PC") — there is nothing to select
      const p = document.createElement("span");
      p.className = "bp-parent";
      p.textContent = "This PC";
      el.appendChild(p);
      return;
    }
    const disp = at.length > 1 ? at.replace(/[/\\]$/, "") : at;
    const i = Math.max(disp.lastIndexOf("/"), disp.lastIndexOf("\\"));
    if (i < 0) {
      el.textContent = disp;
      return;
    }
    const parent = document.createElement("span");
    parent.className = "bp-parent";
    parent.textContent = disp.slice(0, i + 1);
    el.append(parent, document.createTextNode(disp.slice(i + 1)));
  },

  _footer() {
    document.getElementById("browse-up").disabled = !this._parent;
    document.getElementById("browse-select").disabled = !this._at;
  },

  _select(path) {
    const f = PATH_FIELDS[this._field];
    document.getElementById(f.input).value = PathHints.norm(path);
    this.close();
    PathHints.validate([this._field]);
  },

  _fmtSize(b) {
    if (b < 1024) return `${b} B`;
    const kb = b / 1024;
    if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
    const mb = kb / 1024;
    if (mb < 1024) return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
    return `${(mb / 1024).toFixed(2)} GB`;
  },
};
