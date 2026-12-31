"use strict";

/* llama-monitor — presets page: list + grouped form (plan 4.3 / 4.8) */

const Presets = {
  editingId: "",

  /* element id -> launch path, type */
  FIELDS: [
    ["pf-model", "model", "str"],
    /* router / multi-model server mode (#196 phase 1, #208) */
    ["pf-modelsdir", "models_dir", "str"],
    ["pf-modelspreset", "models_preset", "str"],
    ["pf-modelsmax", "models_max", "int"],
    ["pf-modelsmargin", "models_memory_margin", "int0"],
    ["pf-modelsautoload", "models_autoload", "bool"],
    ["pf-alias", "alias", "str"],
    ["pf-mmproj", "mmproj", "str"],
    ["pf-lora", "lora", "strlist"],
    ["pf-loriano", "lora_init_without_apply", "bool"],
    ["pf-ctx", "context_size", "int"],
    ["pf-ngl", "n_gpu_layers", "int"],
    ["pf-ncmoe", "n_cpu_moe", "int0"],
    /* MoE / dense offload + expert cache (#191) */
    ["pf-cpumoe", "cpu_moe", "bool"],
    ["pf-ncffn", "n_cpu_ffn", "int0"],
    ["pf-moecache", "moe_cache_mib", "int0"],
    ["pf-moeshare", "moe_cache_cpu_share", "float0"],
    ["pf-moefit", "moe_cache_fit", "bool"],
    ["pf-override", "override_tensors", "strlist"],
    ["pf-fa", "flash_attn", "str"],
    ["pf-ctk", "cache_type_k", "str"],
    ["pf-ctv", "cache_type_v", "str"],
    ["pf-load", "load_mode", "str"],
    ["pf-lazy", "lazy_mode", "str"],
    ["pf-ts", "tensor_split", "intlist"],
    ["pf-mg", "main_gpu", "int"],
    ["pf-sm", "split_mode", "str"],
    ["pf-threads", "threads", "int0"],
    ["pf-tb", "threads_batch", "int0"],
    ["pf-b", "batch_size", "int"],
    ["pf-ub", "micro_batch", "int"],
    ["pf-reuse", "cache_reuse", "int0"],
    ["pf-cram", "cache_ram", "int"],
    ["pf-cacheidle", "cache_idle_slots", "bool"],
    ["pf-cachedisk", "cache_disk", "str"],
    ["pf-cachediskmax", "cache_disk_max_mib", "int"],
    ["pf-cachediskmin", "cache_disk_min_tokens", "int"],
    /* spec.spec_type is handled separately (select + ngram checkboxes,
       stored as a comma list) */
    ["pf-draft", "spec.draft_model", "str"],
    ["pf-dnmax", "spec.draft_n_max", "int0"],
    ["pf-dnmin", "spec.draft_n_min", "int0"],
    ["pf-dconf", "spec.draft_conf_min", "float0"],
    /* draft-model resource controls (#190) — shown only for draft-model
       types (the pf-draftres-wrap toggle in syncSpecFields) */
    ["pf-dngl", "spec.draft_ngl", "str"],
    ["pf-ddev", "spec.draft_device", "str"],
    ["pf-dctk", "spec.draft_cache_type_k", "str"],
    ["pf-dctv", "spec.draft_cache_type_v", "str"],
    ["pf-dsamp", "spec.draft_sampling", "str"],
    ["pf-dnub", "spec.draft_n_ubatch", "int0"],
    ["pf-ng-simple-n", "spec.ngram_simple.size_n", "int"],
    ["pf-ng-simple-m", "spec.ngram_simple.size_m", "int"],
    ["pf-ng-simple-hits", "spec.ngram_simple.min_hits", "int"],
    ["pf-ng-mapk-n", "spec.ngram_map_k.size_n", "int"],
    ["pf-ng-mapk-m", "spec.ngram_map_k.size_m", "int"],
    ["pf-ng-mapk-hits", "spec.ngram_map_k.min_hits", "int"],
    ["pf-ng-mapk4v-n", "spec.ngram_map_k4v.size_n", "int"],
    ["pf-ng-mapk4v-m", "spec.ngram_map_k4v.size_m", "int"],
    ["pf-ng-mapk4v-hits", "spec.ngram_map_k4v.min_hits", "int"],
    ["pf-ng-mod-match", "spec.ngram_mod.n_match", "int"],
    ["pf-ng-mod-nmin", "spec.ngram_mod.n_min", "int"],
    ["pf-ng-mod-nmax", "spec.ngram_mod.n_max", "int"],
    ["pf-slots", "slots", "int"],
    ["pf-cb", "cont_batching", "str"],
    ["pf-kvu", "kv_unified", "str"],
    ["pf-kvpreempt", "kv_unified_preempt", "bool"],
    ["pf-host", "host", "str"],
    ["pf-port", "port", "int"],
    ["pf-apikey", "api_key", "str"],
    ["pf-jinja", "jinja", "bool"],
    ["pf-prompt-hints", "prompt_hints", "bool"],
    ["pf-chatspecial", "chat_input_special", "bool"],
    ["pf-reasoning", "reasoning_preserve", "bool"],
    /* reasoning / thinking controls (#193) */
    ["pf-reasoning-mode", "reasoning", "str"],
    ["pf-reffort", "reasoning_effort", "str"],
    ["pf-rformat", "reasoning_format", "str"],
    ["pf-rbudget", "reasoning_budget", "int"],
    ["pf-rbmsg", "reasoning_budget_message", "str"],
    ["pf-fit", "fit", "bool"],
    ["pf-fitctx", "fit_ctx", "int0"],
    ["pf-fittarget", "fit_target", "intlist"],
    ["pf-extra", "extra_flags", "str"],
    ["pf-apply-extra", "apply_extra_flags", "bool"],
  ],

  DEFAULTS: {
    model: "", alias: "", mmproj: "", lora: [], lora_init_without_apply: false,
    /* router / multi-model server mode (#196 phase 1, #208) */
    models_dir: "", models_preset: "", models_max: 4, models_memory_margin: 0,
    models_autoload: true,
    context_size: 0, n_gpu_layers: 99, n_cpu_moe: 0,
    cpu_moe: false, n_cpu_ffn: 0, moe_cache_mib: 0, moe_cache_cpu_share: 0,
    moe_cache_fit: false,
    override_tensors: [], flash_attn: "auto", cache_type_k: "f16", cache_type_v: "f16",
    load_mode: "mmap", lazy_mode: "auto", tensor_split: [], main_gpu: 0, split_mode: "layer",
    threads: 0, threads_batch: 0, batch_size: 2048, micro_batch: 512, cache_reuse: 0,
    cache_ram: -1, cache_idle_slots: true, cache_disk: "", cache_disk_max_mib: 0,
    cache_disk_min_tokens: 0,
    spec: {
      spec_type: "none", draft_model: "", draft_n_max: 3, draft_n_min: 0, draft_conf_min: 0,
      draft_ngl: "", draft_device: "", draft_cache_type_k: "", draft_cache_type_v: "",
      draft_sampling: "", draft_n_ubatch: 0,
      ngram_simple: { size_n: 12, size_m: 48, min_hits: 1 },
      ngram_map_k: { size_n: 12, size_m: 48, min_hits: 1 },
      ngram_map_k4v: { size_n: 12, size_m: 48, min_hits: 1 },
      ngram_mod: { n_match: 24, n_min: 48, n_max: 64 },
    },
    slots: -1, cont_batching: "auto", kv_unified: "auto", kv_unified_preempt: true,
    host: "127.0.0.1", port: 9931, api_key: "",
    jinja: true, reasoning_preserve: false, prompt_hints: true, chat_input_special: true,
    reasoning: "auto", reasoning_effort: "", reasoning_format: "",
    reasoning_budget: -1, reasoning_budget_message: "",
    fit: false, fit_ctx: 0, fit_target: [], extra_flags: "", apply_extra_flags: true,
  },

  init() {
    document.getElementById("btn-new-preset").addEventListener("click", () => this.openForm(null));
    document.getElementById("btn-preset-back").addEventListener("click", () => this.showList());
    document.getElementById("preset-form").addEventListener("submit", (e) => {
      e.preventDefault();
      this.save();
    });
    document.getElementById("presets-list").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-act]");
      if (btn) {
        const act = btn.dataset.act;
        const id = btn.dataset.id;
        if (act === "edit") this.openForm(id);
        else if (act === "dup") this.duplicate(id);
        else if (act === "del") this.remove(id);
        return;
      }
      const card = e.target.closest(".preset-card");
      // (#124) broken preset cards have no form to open — Delete only
      if (card && !card.classList.contains("preset-broken")) this.openForm(card.dataset.id);
    });
    document.getElementById("pf-spectype").addEventListener("change", () => {
      this.syncSpecFields();
    });
    document.querySelectorAll("#spec-ngram-checks input[type=checkbox]").forEach((cb) => {
      cb.addEventListener("change", () => this.syncSpecFields());
    });
    this.loadSpecGating().then((supported) => this.applySpecGating(supported));
    document.getElementById("pf-model").addEventListener("change", () => this.suggestMmproj());
    /* router mode disables the model path (mutually exclusive, #208) */
    for (const id of ["pf-modelsdir", "pf-modelspreset"]) {
      document.getElementById(id).addEventListener("input", () => this.syncRouterFields());
    }
    this.showList();
  },

  syncRouterFields() {
    const router = !!(document.getElementById("pf-modelsdir").value.trim()
                      || document.getElementById("pf-modelspreset").value.trim());
    document.getElementById("pf-model").disabled = router;
    document.getElementById("pf-router-hint").hidden = !router;
  },

  /* ---------------- model browser integration ---------------- */

  refreshDatalists() {
    const models = (typeof Models !== "undefined" && Models.models) || [];
    const modelsList = document.getElementById("models-datalist");
    const mmprojList = document.getElementById("mmproj-datalist");
    if (modelsList) {
      modelsList.innerHTML = models.map((m) => `<option value="${UI.esc(m.path)}">`).join("");
    }
    const mm = new Set();
    for (const m of models) for (const p of m.mmproj) mm.add(p);
    if (mmprojList) {
      mmprojList.innerHTML = [...mm].map((p) => `<option value="${UI.esc(p)}">`).join("");
    }
  },

  suggestMmproj() {
    const model = document.getElementById("pf-model").value.trim();
    const mmprojEl = document.getElementById("pf-mmproj");
    if (!model || mmprojEl.value.trim()) return;
    const m = typeof Models !== "undefined" && Models.find(model);
    if (m && m.mmproj.length) mmprojEl.value = m.mmproj[0];
  },

  /* spec_type is stored as the comma list the server expects (#55):
     at most one draft-model type + any number of ngram types. The UI
     splits it into the primary select and the ngram checkboxes. */
  specTypeFromDOM() {
    const primary = document.getElementById("pf-spectype").value;
    const ngrams = [...document.querySelectorAll("#spec-ngram-checks input[type=checkbox]")]
      .filter((cb) => cb.checked).map((cb) => cb.value);
    const parts = (primary !== "none" ? [primary] : []).concat(ngrams);
    return parts.length ? parts.join(",") : "none";
  },

  /* push a full comma list into the select + checkboxes (form fill) */
  setSpecTypeUI(specType) {
    const types = (specType || "none").split(",").map((t) => t.trim()).filter(Boolean);
    const primary = types.find((t) => !t.startsWith("ngram-")) || "none";
    document.getElementById("pf-spectype").value = primary;
    document.querySelectorAll("#spec-ngram-checks input[type=checkbox]").forEach((cb) => {
      cb.checked = types.includes(cb.value);
    });
    this.syncSpecFields();
  },

  /* visibility of the drafter / n-max / n-min / p-min fields (draft-model
     types only) and the per-ngram param blocks (each checked type) */
  syncSpecFields() {
    const primary = document.getElementById("pf-spectype").value;
    const ngrams = new Set([...document.querySelectorAll("#spec-ngram-checks input[type=checkbox]")]
      .filter((cb) => cb.checked).map((cb) => cb.value));
    const hasDraft = primary !== "none";
    document.getElementById("pf-draftwrap").classList.toggle("hidden", !hasDraft);
    document.getElementById("pf-dnmaxwrap").classList.toggle("hidden", !hasDraft);
    document.getElementById("pf-dnminwrap").classList.toggle("hidden", !hasDraft);
    // draft-mtp: the drafter is optional — empty = the target's built-in MTP head
    document.getElementById("pf-draft-label").textContent = primary === "draft-mtp"
      ? "MTP model (--spec-draft-model, optional — empty = built-in head)"
      : "Drafter model (--spec-draft-model)";
    // confidence early-stop (--spec-draft-p-min): the DFlash-family types
    // (dflash / dspark / dflash2 / lilicorr) all honour it (#189)
    document.getElementById("pf-dconfwrap").classList.toggle(
      "hidden", !["draft-dflash", "draft-dspark", "draft-dflash2",
                  "draft-lilicorr"].includes(primary)
    );
    // draft-model resource controls (#190): only meaningful with a draft
    // model type selected — one wrapper + hint for the whole group
    document.getElementById("pf-draftres-wrap").classList.toggle("hidden", !hasDraft);
    document.getElementById("pf-draftres-hint").classList.toggle("hidden", !hasDraft);
    const show = (id, t) => document.getElementById(id).classList.toggle("hidden", !ngrams.has(t));
    show("pf-ng-simple-params", "ngram-simple");
    show("pf-ng-mapk-params", "ngram-map-k");
    show("pf-ng-mapk4v-params", "ngram-map-k4v");
    show("pf-ng-mod-params", "ngram-mod");
  },

  /* --spec-type gating: types the installed build doesn't document are
     disabled (the backend blocks such launches with a clear error). */
  _specGating: { loaded: false, supported: null },

  async loadSpecGating() {
    if (this._specGating.loaded) return this._specGating.supported;
    this._specGating.loaded = true;
    try {
      const res = await API.get("/api/spec/types");
      if (res.ok) this._specGating.supported = res.supported?.length ? res.supported : null;
    } catch { /* no gating if the endpoint is unreachable */ }
    return this._specGating.supported;
  },

  applySpecGating(supported) {
    const sel = document.getElementById("pf-spectype");
    for (const opt of sel.options) {
      const blocked = !!supported && !supported.includes(opt.value);
      opt.disabled = blocked;
      opt.title = blocked ? "Not documented by this llama-server build — update llama-server to enable it" : "";
    }
    for (const cb of document.querySelectorAll("#spec-ngram-checks input[type=checkbox]")) {
      const blocked = !!supported && !supported.includes(cb.value);
      cb.disabled = blocked;
      cb.title = blocked ? "Not documented by this llama-server build — update llama-server to enable it" : "";
    }
  },

  /* ---------------- list ---------------- */

  /* logo chip: the preset's model (brand icon / provider monogram, same
     rules as the models page); a monogram of the preset name when it has
     no model yet */
  logoForPreset(p) {
    const model = p.model || "";
    if (model && typeof Models !== "undefined") {
      const m = { name: model.split("/").pop() || model, path: model, mmproj: [] };
      const { icon, label } = Models.iconForModel(m);
      if (icon) {
        return `<span class="model-logo preset-logo" title="${UI.esc(label || model)}">` +
               `<img class="model-icon" src="${icon}" alt="" loading="lazy"></span>`;
      }
      const provider = Models.providerOf(m);
      const l = Models.logoFor(provider);
      return `<span class="model-logo preset-logo" style="background:${l.bg};color:${l.fg}" title="${UI.esc(provider || "no provider folder")}">${UI.esc(l.label)}</span>`;
    }
    const l = typeof Models !== "undefined" && typeof monogram === "function"
      ? Models.logoFor(p.name)
      : { label: p.name.slice(0, 2).toUpperCase(), bg: "#444", fg: "#fff" };
    return `<span class="model-logo preset-logo" style="background:${l.bg};color:${l.fg}" title="${UI.esc(p.name)}">${UI.esc(l.label)}</span>`;
  },

  async showList() {
    this.editingId = "";
    document.getElementById("presets-list-view").classList.remove("hidden");
    document.getElementById("presets-form-view").classList.add("hidden");
    await this.load();
  },

  /* info chips for a preset card (shared with the dashboard picker) */
  chipsFor(p) {
    const chips = [];
    if (p.alias) chips.push(`<span class="chip">${UI.esc(p.alias)}</span>`);
    if (p.context_size) chips.push(`<span class="chip chip-params">${Number(p.context_size).toLocaleString()} ctx</span>`);
    else if (p.context_size === 0) chips.push(`<span class="chip chip-params">native ctx</span>`);
    // KV cache quant chip (#80): one token when K/V match, K/V order when mixed
    {
      const ctk = p.cache_type_k || "f16";
      const ctv = p.cache_type_v || "f16";
      const kv = ctk === ctv ? `KV ${ctk}` : `KV ${ctk}/${ctv}`;
      chips.push(`<span class="chip chip-params">${UI.esc(kv)}</span>`);
    }
    if (p.spec_type && p.spec_type !== "none") {
      // suffix the draft-model type with its --spec-draft-n-max (#79);
      // ngram types are stateless and don't get a suffix
      const label = p.spec_type
        .split(",")
        .map((t) => {
          const s = t.trim();
          return s && !s.startsWith("ngram-") && p.draft_n_max != null ? `${s}-${p.draft_n_max}` : s;
        })
        .filter(Boolean)
        .join(", ");
      chips.push(`<span class="chip chip-vision">${UI.esc(label)}</span>`);
    }
    return chips;
  },

  /* the card body (logo / name + chips / sub + trailing cell) — shared with
     the dashboard picker, which passes its own chevron/check as trailing and
     may append extra chips (e.g. the "running" marker) */
  cardInner(p, trailingHtml, extraChips = "") {
    const chips = this.chipsFor(p);
    if (extraChips) chips.push(extraChips);
    const sub = `${UI.esc(p.model || "no model set")} · updated ${UI.timeAgo(p.updated_at)}`;
    return `
        ${this.logoForPreset(p)}
        <div class="preset-main">
          <div class="preset-line1">
            <h3 class="preset-name" title="${UI.esc(p.name)}">${UI.esc(p.name)}</h3>
            ${chips.length ? `<span class="preset-chips">${chips.join("")}</span>` : ""}
          </div>
          <div class="preset-sub" title="${UI.esc(p.model)}">${sub}</div>
        </div>
        ${trailingHtml}`;
  },

  /* one preset card; the trailing cell defaults to the action buttons */
  cardHtml(p, { trailing = null } = {}) {
    const t = trailing === null ? `
        <div class="preset-actions">
          <button type="button" class="btn" data-act="edit" data-id="${UI.esc(p.id)}">Edit</button>
          <button type="button" class="btn" data-act="dup" data-id="${UI.esc(p.id)}">Duplicate</button>
          <button type="button" class="btn btn-danger" data-act="del" data-id="${UI.esc(p.id)}">Delete</button>
        </div>` : trailing;
    return `<div class="preset-card" data-id="${UI.esc(p.id)}">` + this.cardInner(p, t) + `</div>`;
  },

  /* (#124) one unreadable preset file: red row with the error text and a
     Delete button (delete works on the id/filename without loading the
     JSON), so the user can see and remove it instead of it vanishing */
  brokenCardHtml(b) {
    const active = b.id && b.id === this.activeId
      ? `<span class="chip chip-err">active</span>` : "";
    return `<div class="preset-card preset-broken" data-id="${UI.esc(b.id)}">
        <span class="model-logo preset-logo" style="background:rgba(255,100,103,.18);color:var(--err)" title="Unreadable preset">!</span>
        <div class="preset-main">
          <div class="preset-line1">
            <h3 class="preset-name" title="${UI.esc(b.name)}">${UI.esc(b.name)}</h3>
            <span class="preset-chips"><span class="chip chip-err">unreadable</span>${active}</span>
          </div>
          <div class="preset-sub" title="${UI.esc(b.error)}">${UI.esc(b.error)}</div>
        </div>
        <div class="preset-actions">
          <button type="button" class="btn btn-danger" data-act="del" data-id="${UI.esc(b.id)}">Delete</button>
        </div>
      </div>`;
  },

  async load() {
    let data;
    try {
      data = API.expectObject(await API.get("/api/presets"));
    } catch (e) {
      UI.toast(`failed to load presets: ${e}`, "err");
      return;
    }
    const rows = data.presets || [];
    const broken = data.broken || [];
    this.activeId = data.active_id || "";
    const list = document.getElementById("presets-list");
    list.innerHTML = rows.map((p) => this.cardHtml(p)).join("")
      + broken.map((b) => this.brokenCardHtml(b)).join("");
    document.getElementById("presets-count").textContent =
      rows.length + broken.length
        ? `${rows.length} preset${rows.length === 1 ? "" : "s"}`
          + (broken.length ? ` (+${broken.length} unreadable)` : "")
        : "";
    document.getElementById("presets-empty").classList.toggle("hidden", rows.length + broken.length > 0);
    this.refreshDatalists();
  },

  async duplicate(id) {
    try {
      const res = await API.post(`/api/presets/${id}/duplicate`, {});
      if (!res.ok) { UI.toast(res.error || "duplicate failed", "err"); return; }
      UI.toast(`created "${res.preset.name}"`);
      await this.load();
      Dashboard.refreshPresets();
    } catch (e) { UI.toast(`duplicate failed: ${e}`, "err"); }
  },

  async remove(id) {
    if (!confirm("Delete this preset?")) return;
    try {
      const res = await API.del(`/api/presets/${id}`);
      if (!res.ok) { UI.toast("delete failed", "err"); return; }
      UI.toast("preset deleted");
      await this.load();
      Dashboard.refreshPresets();
    } catch (e) {
      UI.toast(`delete failed: ${e}`, "err");
    }
  },

  /* ---------------- form ---------------- */

  getPath(obj, path) {
    return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
  },

  setPath(obj, path, value) {
    const keys = path.split(".");
    const last = keys.pop();
    const target = keys.reduce((o, k) => (o[k] = o[k] || {}), obj);
    target[last] = value;
  },

  readFields() {
    const launch = {};
    for (const [id, path, type] of this.FIELDS) {
      const el = document.getElementById(id);
      let v;
      if (type === "bool") v = el.checked;
      else if (type === "intlist") v = UI.parseIntList(el.value);
      else if (type === "strlist") v = el.value.split(",").map((s) => s.trim()).filter(Boolean);
      else if (type === "int" || type === "int0" || type === "float0") {
        // (#135) blank/garbage must NOT store 0 — 0 poisons the preset (applyDefaults
        // never refills it) and emitted verbatim it dies the launch (-b 0). Omit the
        // key: applyDefaults + Pydantic defaults fill it instead.
        const n = type === "float0" ? parseFloat(el.value) : parseInt(el.value, 10);
        if (!Number.isFinite(n)) continue;
        v = n;
      } else v = el.value;
      this.setPath(launch, path, v);
    }
    this.setPath(launch, "spec.spec_type", this.specTypeFromDOM());
    return launch;
  },

  defaultsFor(path) {
    let o = this.DEFAULTS;
    for (const k of path.split(".")) {
      if (o == null) return undefined;
      o = o[k];
    }
    return o;
  },

  fillFields(launch) {
    for (const [id, path, type] of this.FIELDS) {
      const el = document.getElementById(id);
      const v = this.getPath(launch, path);
      if (type === "bool") {
        // presets saved before a bool field existed lack the key: fall back to
        // the DEFAULTS value, else opening an old preset would silently flip
        // default-true fields off on the next save
        el.checked = v == null ? !!this.defaultsFor(path) : !!v;
      }
      else if (type === "strlist" || type === "intlist") el.value = (v || []).join(",");
      else el.value = v == null ? "" : v;
    }
    this.setSpecTypeUI(this.getPath(launch, "spec.spec_type") || "none");
    this.syncRouterFields();
  },

  applyDefaults(launch) {
    for (const key of Object.keys(this.DEFAULTS)) {
      const d = this.DEFAULTS[key];
      if (Array.isArray(d)) {
        if (!Array.isArray(launch[key])) launch[key] = [...d];
      } else if (key === "spec") {
        // deep-merge the per-ngram sub-objects (presets saved before #55
        // lack them — the backend fills pydantic defaults, but a fresh
        // in-form save must not write zeros)
        const spec = Object.assign({ ...d }, launch.spec || {});
        for (const k of Object.keys(d)) {
          if (typeof d[k] === "object" && d[k] !== null) {
            spec[k] = Object.assign({}, d[k], spec[k] || {});
          }
        }
        launch.spec = spec;
      } else if (launch[key] === undefined || launch[key] === "" || launch[key] === null) {
        launch[key] = d;
      }
    }
    return launch;
  },

  async openForm(id) {
    document.getElementById("presets-list-view").classList.add("hidden");
    document.getElementById("presets-form-view").classList.remove("hidden");
    if (id) {
      try {
        const res = await API.get(`/api/presets/${id}`);
        if (!res.ok) { UI.toast(res.error || "not found", "err"); this.showList(); return; }
        this.editingId = id;
        document.getElementById("preset-form-title").textContent = res.preset.name;
        document.getElementById("pf-name").value = res.preset.name;
        this.fillFields(res.preset.launch);
      } catch (e) {
        UI.toast(`failed to load preset: ${e}`, "err");
        this.showList();
        return;
      }
    } else {
      this.editingId = "";
      document.getElementById("preset-form-title").textContent = "New preset";
      document.getElementById("pf-name").value = "New preset";
      this.fillFields(this.DEFAULTS);
    }
    this.applySpecGating(await this.loadSpecGating());
  },

  async save() {
    const name = document.getElementById("pf-name").value.trim() || "Untitled preset";
    const launch = this.readFields();
    this.applyDefaults(launch);
    if (!Number.isInteger(launch.port) || launch.port < 1 || launch.port > 65535) {
      UI.toast("port must be a number between 1 and 65535", "err");
      return;
    }
    const body = { name, launch };
    try {
      let res;
      if (this.editingId) {
        res = await API.put(`/api/presets/${this.editingId}`, body);
      } else {
        res = await API.post("/api/presets", body);
      }
      if (!res.ok) { UI.toast(res.error || "save failed", "err"); return; }
      UI.toast(`saved "${name}"`);
      this.showList();
      Dashboard.refreshPresets();
    } catch (e) {
      UI.toast(`save failed: ${e}`, "err");
    }
  },
};
