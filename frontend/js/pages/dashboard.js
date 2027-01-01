"use strict";

/* llama-monitor — dashboard page: preset picker card, flag preview, server log */

const Dashboard = {
  presets: [],
  activeId: "",
  selectedId: "",
  // first successful /api/presets fetch (false until then: the card shows a
  // skeleton row, not the empty state — #58)
  loaded: false,
  // (#133) the last /api/presets fetch FAILED (vs. a real empty list) —
  // renderPick still draws, and the next server-state event retries once
  loadError: false,
  pickOpen: false,
  // the preset the server is ACTUALLY running (from the server state);
  // source of truth for the card while the server is up (#56)
  runningId: "",
  // set when the user explicitly picks in the session — suppresses the
  // auto-snap to the running preset until the next refresh/reconnect
  userPicked: false,
  _presetsSeq: 0,

  init() {
    const pick = document.getElementById("preset-pick");
    pick.addEventListener("click", () => this.togglePick());
    pick.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.togglePick(); }
      else if (e.key === "Escape") this.closePick();
    });
    const pickList = document.getElementById("preset-pick-list");
    pickList.addEventListener("click", (e) => {
      if (e.target.closest("#preset-pick-manage")) {
        this.closePick();
        showPage("presets");
        return;
      }
      const card = e.target.closest(".preset-card");
      if (card) this.selectPreset(card.dataset.id);
    });
    pickList.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const card = e.target.closest(".preset-card");
      if (card) { e.preventDefault(); this.selectPreset(card.dataset.id); }
    });
    document.addEventListener("click", (e) => {
      if (!this.pickOpen) return;
      if (e.target.closest("#preset-pick") || e.target.closest("#preset-pick-list")) return;
      this.closePick();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && this.pickOpen) this.closePick();
    });
    document.getElementById("btn-preview").addEventListener("click", () => this.preview());
    document.getElementById("btn-copy-cmd").addEventListener("click", () => this.copyCommand());
    this.refreshPresets();
  },

  async refreshPresets() {
    const my = ++this._presetsSeq;
    // Preset data may have changed underneath a visible command snapshot.
    this.invalidatePreview();
    let data;
    try {
      data = API.expectObject(await API.get("/api/presets"));
      if (my !== this._presetsSeq) return;
      if (!Array.isArray(data.presets)) {
        throw new Error("panel returned an invalid presets array");
      }
    } catch (e) {
      if (my !== this._presetsSeq) return;
      this.loaded = true; // fall back to the empty state; toast explains
      this.loadError = true;
      UI.toast(`failed to load presets: ${e}`, "err");
      // (#133) "fall back to the empty state" must actually render it —
      // without this the skeleton shimmer stayed on screen forever (only a
      // WS reconnect or a page reload recovered)
      this.renderPick();
      this.renderRunningHint();
      return;
    }
    this.loaded = true;
    this.loadError = false;
    this.presets = data.presets;
    this.activeId = data.active_id || "";
    this.userPicked = false;
    // while the server is up, the card shows the preset it's actually
    // running — not the persisted/last pick (#56); otherwise keep the
    // current pick when possible, then the active preset, then the first
    if (this.runningId && this.presets.some((p) => p.id === this.runningId)) {
      this.selectedId = this.runningId;
    } else if (!this.presets.some((p) => p.id === this.selectedId)) {
      this.selectedId = this.presets.some((p) => p.id === this.activeId)
        ? this.activeId
        : (this.presets[0] ? this.presets[0].id : "");
    }
    this.renderPick();
    this.renderRunningHint();
  },

  /** Called from applyState (REST + WS) with the latest server state. */
  syncRunning(state) {
    // (#133) retry a failed presets fetch on the next state event (the 10 s
    // poll or a WS state push) — a transient hiccup at page-open then heals
    // without a manual reload; a genuinely empty list never re-fetches
    if (this.loadError) this.refreshPresets();
    const previousSelected = this.selectedId;
    const up = state && (state.state === "running" || state.state === "external");
    const newId = up ? (state.preset_id || "") : "";
    const changed = newId !== this.runningId;
    this.runningId = newId;
    if (changed && this.presets.length) {
      // snap the card to the running preset (covers the first state arriving
      // after the presets rendered) unless the user already picked
      if (this.runningId && !this.userPicked
          && this.presets.some((p) => p.id === this.runningId)
          && this.selectedId !== this.runningId) {
        this.selectedId = this.runningId;
      }
      this.renderPick(); // refreshes the "running" chip on/off
    }
    if (previousSelected !== this.selectedId) this.invalidatePreview();
    this.renderRunningHint();
  },

  /* (#185) the "Chat UI" button: opens the server's built-in llama.cpp chat
     (Llama Chat) at its root URL in a new tab. The server always runs on
     the panel's machine, so location.hostname is the right host to reach it
     from THIS browser. server_port/host/no_ui arrive with every state event
     and are cached: the synthesized applyState calls (setBusy) carry only
     the state string, and must not blank the button. */
  _srvUp: false,
  _srvInfo: null,

  syncServerUI(state) {
    if (state) {
      if (typeof state.state === "string") {
        this._srvUp = state.state === "running" || state.state === "external";
      }
      if (state.server_port !== undefined) {
        this._srvInfo = {
          port: state.server_port || null,
          host: state.server_host || null,
          noUi: !!state.server_no_ui,
        };
      }
    }
    const a = document.getElementById("btn-chat-ui");
    if (!a) return;
    const info = this._srvInfo;
    const show = this._srvUp && !!info && !!info.port && !info.noUi;
    a.classList.toggle("hidden", !show);
    if (!show) return;
    const host = location.hostname || "127.0.0.1";
    a.href = `http://${host}:${info.port}/`;
    // when the server is bound to loopback but the panel is opened from
    // another device, the link cannot work — say so instead of a dead tab
    a.title = (info.host && UI.isLoopbackHost(info.host) && !UI.isLoopbackHost(host))
      ? `llama-server is bound to ${info.host} — the chat UI is only reachable from the server's own machine`
      : "Open the built-in llama.cpp chat UI (Llama Chat) in a new tab";
  },

  /* explicit "next" vs "running" distinction: when the pick differs from
     what the server is running, say so under the card (#56) */
  renderRunningHint() {
    const el = document.getElementById("running-hint");
    if (!el) return;
    if (this.runningId && this.selectedId && this.selectedId !== this.runningId) {
      const run = this.presets.find((p) => p.id === this.runningId);
      el.textContent = `server is running “${run ? run.name : this.runningId}” — your pick applies on next start / restart`;
      el.classList.remove("hidden");
    } else {
      el.classList.add("hidden");
    }
  },

  /* the picker card (current selection + chevron) and the in-flow list */
  renderPick() {
    const pick = document.getElementById("preset-pick");
    const list = document.getElementById("preset-pick-list");
    const chev = `<span class="preset-pick-chev" aria-hidden="true">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"></path></svg>
    </span>`;
    const check = `<span class="preset-pick-check" aria-hidden="true">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"></path></svg>
    </span>`;
    if (!this.loaded) {
      pick.innerHTML = '<div class="sk sk-row"></div>';
      list.innerHTML = "";
      return;
    }
    if (!this.presets.length) {
      pick.innerHTML = `<span class="preset-pick-empty">No presets yet — click to create one</span>${chev}`;
      list.innerHTML = "";
      return;
    }
    const p = this.presets.find((x) => x.id === this.selectedId) || this.presets[0];
    pick.innerHTML = Presets.cardInner(p, chev);
    list.innerHTML = this.presets.map((x) =>
      Presets.cardHtml(x, {
        trailing: x.id === this.selectedId ? check : "",
      })
    ).join("") + `\n      <button type="button" class="preset-pick-manage" id="preset-pick-manage">Manage presets →</button>`;
    // current pick: highlight + make the items keyboard reachable
    list.querySelectorAll(".preset-card").forEach((el) => {
      el.tabIndex = 0;
      el.classList.add("preset-pick-item");
      if (el.dataset.id === this.selectedId) el.classList.add("selected");
    });
  },

  togglePick() {
    if (!this.presets.length) { showPage("presets"); return; }
    if (this.pickOpen) this.closePick();
    else this.openPick();
  },

  openPick() {
    this.pickOpen = true;
    const pick = document.getElementById("preset-pick");
    pick.classList.add("open");
    pick.setAttribute("aria-expanded", "true");
    document.getElementById("preset-pick-list").classList.remove("hidden");
  },

  closePick() {
    if (!this.pickOpen) return;
    this.pickOpen = false;
    const pick = document.getElementById("preset-pick");
    pick.classList.remove("open");
    pick.setAttribute("aria-expanded", "false");
    document.getElementById("preset-pick-list").classList.add("hidden");
  },

  selectPreset(id) {
    if (id !== this.selectedId) {
      const pre = document.getElementById("flag-preview");
      const previewVisible = !!pre && !pre.classList.contains("hidden");
      this.selectedId = id;
      this.invalidatePreview();
      this.userPicked = true;
      this.renderPick();
      this.renderRunningHint();
      // (#144) persist the pick as the ACTIVE preset: this is what the
      // tray's Start (via /api/state) and the proxy get_launch fallbacks
      // launch — the /activate route existed with zero callers, so the
      // pick was memory-only and the tray's preset was only controllable
      // by editing config.json.
      this.activeId = id;
      API.post(`/api/presets/${id}/activate`, undefined)
        .then((res) => {
          if (!res || res.ok === false)
            UI.toast(`could not set the active preset: ${(res && res.error) || "panel did not answer"}`, "err");
        })
        .catch(() => UI.toast("could not set the active preset", "err"));
      // Keep a visible preview in sync with the new selection.  Capture the
      // visibility before invalidatePreview() hides the old snapshot.
      if (previewVisible) this.preview(true);
    }
    this.closePick();
  },

  // Line-continuation character per target shell (verified empirically):
  // cmd.exe uses ^, PowerShell a backtick, bash/zsh a backslash. No single
  // character works across all three, so the copy button offers a selector.
  SHELL_CONT: { cmd: "^", powershell: "`", bash: "\\" },

  /* Quote one argv element for the selected shell. Every element is quoted,
     including flags: quoting is removed by the shell and prevents a value
     such as `--model;...` from becoming shell syntax. Windows has a second
     argv parser after the shell, so unsafe quote/control characters are
     refused rather than emitting a command with different semantics. */
  quoteArg(token, shell) {
    if (token === null || token === undefined) return null;
    let s;
    try { s = String(token); } catch (_) { return null; }
    if (!["bash", "powershell", "cmd"].includes(shell)) return null;
    if (s.includes("\0")) return null;
    // Lone UTF-16 surrogates are replaced by the browser's UTF-8 encoder,
    // so pasting them cannot round-trip the original argv element.
    for (let i = 0; i < s.length; i++) {
      const code = s.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff) {
        if (i + 1 >= s.length) return null;
        const next = s.charCodeAt(i + 1);
        if (next < 0xdc00 || next > 0xdfff) return null;
        i++;
      } else if (code >= 0xdc00 && code <= 0xdfff) return null;
    }
    if (s === "") {
      // Bash preserves a quoted empty argument.  Legacy PowerShell native
      // argument passing (and cmd batch invocation) can discard ""; refuse
      // to emit a command which silently changes the argument vector.
      return shell === "bash" ? "''" : null;
    }
    if (shell === "bash") {
      if (/[\x00-\x1f\x7f]/.test(s)) {
        // ANSI-C quoting keeps control characters on one physical line.
        const escaped = Array.from(s, (ch) => {
          const code = ch.charCodeAt(0);
          if (ch === "\\") return "\\\\";
          if (ch === "'") return "\\'";
          if (ch === "\n") return "\\n";
          if (ch === "\r") return "\\r";
          if (ch === "\t") return "\\t";
          if (code < 32 || code === 127) return `\\x${code.toString(16).padStart(2, "0")}`;
          return ch;
        }).join("");
        return `$'${escaped}'`;
      }
      return `'${s.replace(/'/g, "'\"'\"'")}'`;
    }
    // Simple Windows argv elements need no quotes. Leaving them unquoted
    // avoids the legacy native binder's trailing-backslash ambiguity while
    // preserving ordinary executable paths and flags.
    const windowsUnquoted = /^[A-Za-z0-9_./:\\-]+$/;
    if (shell === "powershell") {
      if (windowsUnquoted.test(s)) return s;
      // Backtick is PowerShell's escape character; escape it before `$` so
      // expansions cannot be introduced by the escaping itself. Embedded
      // quotes, controls, and quoted trailing backslashes are refused:
      // legacy PowerShell and the Windows CRT do not share one safe rule.
      if (/[\x00-\x1f\x7f\u2028\u2029"]/.test(s) || /\\+$/.test(s)) return null;
      const escaped = s.replace(/`/g, "``").replace(/\$/g, "`$");
      return `"${escaped}"`;
    }
    // cmd.exe expands %var% and !var! even inside double quotes and gives
    // several metacharacters special meaning around quotes. Refuse those
    // arguments instead of copying a command with different semantics.
    if (windowsUnquoted.test(s)) return s;
    if (/[\x00-\x1f\x7f\u2028\u2029%!"^&|<>()]/.test(s) || /\\+$/.test(s)) return null;
    return `"${s}"`;
  },

  setPreviewButtonLabel(label) {
    const btn = document.getElementById("btn-preview");
    if (!btn) return;
    btn.setAttribute("aria-label", label);
    const labelEl = btn.querySelector ? btn.querySelector(".btn-label") : null;
    if (labelEl) labelEl.textContent = label;
    else btn.textContent = label;
  },

  /** Invalidate the command snapshot as soon as its context changes. */
  invalidatePreview() {
    this.previewGeneration += 1;
    this.lastPreview = null;
    const pre = document.getElementById("flag-preview");
    if (pre) {
      pre.classList.add("hidden");
      pre.textContent = "";
    }
    const toolbar = document.getElementById("preview-toolbar");
    if (toolbar) toolbar.classList.add("hidden");
    this.setPreviewButtonLabel("Preview launch command");
  },

  /** Rebuild the paste-ready command from the last preview.
      One flag per line (a flag+value pair stays together), the selected
      shell's continuation character on every line except the last, so a
      paste leaves ONE pending command and a single Enter starts the server. */
  copyCommand() {
    const p = this.lastPreview;
    if (!p) {
      UI.toast("no launch preview — preview it before copying", "err");
      return;
    }
    if (p.presetId !== this.selectedId || p.generation !== this.previewGeneration) {
      this.invalidatePreview();
      UI.toast("launch preview is stale — preview it again before copying", "err");
      return;
    }
    if (!p.exe) {
      UI.toast("llama-server executable not configured — nothing to copy", "err");
      return;
    }
    if (!Array.isArray(p.args)) {
      UI.toast("launch preview is invalid — preview it again", "err");
      return;
    }
    const shell = document.getElementById("cmd-shell").value || "cmd";
    if (!Object.prototype.hasOwnProperty.call(this.SHELL_CONT, shell)) {
      UI.toast("unknown target shell — choose cmd, PowerShell, or bash", "err");
      return;
    }
    const cont = this.SHELL_CONT[shell];
    const rawArgs = p.args.slice();
    const exe = this.quoteArg(p.exe, shell);
    // Array.from also visits sparse slots, which must be rejected rather
    // than becoming an accidental empty or undefined command argument.
    const args = Array.from(rawArgs, (t) => this.quoteArg(t, shell));
    if (exe === null || args.some((a) => a === null)) {
      UI.toast("this shell cannot safely represent every argument — choose another shell", "err");
      return;
    }
    // a flag = 1-2 dashes + a letter; a value like `-1` (dash + digit)
    // is NOT a flag, so `-np -1` stays on one line
    const isFlag = (t) => /^-{1,2}[A-Za-z]/.test(String(t));
    const lines = [exe];
    for (let i = 0; i < args.length; i++) {
      let line = args[i];
      if (isFlag(rawArgs[i]) && i + 1 < args.length && !isFlag(rawArgs[i + 1])) {
        line += " " + args[i + 1];
        i++;
      }
      lines.push(line);
    }
    // POSIX shells consume LF; the Windows shells expect CRLF when pasted.
    const eol = shell === "bash" ? "\n" : "\r\n";
    const text = lines.map((l, i) => (i < lines.length - 1 ? `${l} ${cont}` : l)).join(eol);
    return UI.copyText(text).then((ok) => UI.toast(
      ok ? `copied launch command (one flag per line, ${shell})` : "clipboard copy failed",
      ok ? "ok" : "err"));
  },

  async preview(force = false) {
    const pre = document.getElementById("flag-preview");
    const toolbar = document.getElementById("preview-toolbar");
    // A visible but invalidated preview is a refresh request, not a toggle-off.
    if (!pre.classList.contains("hidden") && !force && this.lastPreview) {
      pre.classList.add("hidden");
      this.invalidatePreview();
      return null;
    }
    this.invalidatePreview();
    if (!this.selectedId) {
      pre.classList.add("hidden");
      UI.toast("select a preset first", "err");
      return null;
    }
    const presetId = this.selectedId;
    const generation = this.previewGeneration;
    UI.clearBanner(document.getElementById("launch-banner"));
    try {
      const res = await API.post(`/api/presets/${presetId}/preview`);
      if (!res || typeof res !== "object" || Array.isArray(res)) {
        throw new Error("panel returned an invalid launch preview");
      }
      if (res.ok === false) throw new Error(res.error || "preview failed");
      // A slower response for an older request or preset must not resurrect
      // a command that the user has already moved away from.
      if (generation !== this.previewGeneration || presetId !== this.selectedId) return null;
      if (!Array.isArray(res.args)) throw new Error("panel returned an invalid launch preview");
      pre.textContent = res.args.map(UI.quoteForDisplay).join(" ") || "(no flags)";
      pre.classList.remove("hidden");
      toolbar.classList.toggle("hidden", !res.exe);
      this.lastPreview = { presetId, generation, exe: res.exe, args: res.args.slice() };
      this.setPreviewButtonLabel("Hide launch command");
      if (res.errors && res.errors.length) {
        UI.banner(document.getElementById("launch-banner"), "err", res.errors);
      } else if (res.warnings && res.warnings.length) {
        UI.banner(document.getElementById("launch-banner"), "warn", res.warnings);
      }
      return res;
    } catch (e) {
      if (generation !== this.previewGeneration || presetId !== this.selectedId) return null;
      pre.classList.add("hidden");
      toolbar.classList.add("hidden");
      this.lastPreview = null;
      UI.toast(`preview failed: ${e}`, "err");
      return null;
    }
  },

  /** Show warnings returned by start/restart on the dashboard banner. */
  showLaunchResult(res) {
    if (res.warnings && res.warnings.length) {
      UI.banner(document.getElementById("launch-banner"), "warn", res.warnings);
    } else {
      UI.clearBanner(document.getElementById("launch-banner"));
    }
  },

  clearLaunchResult() {
    UI.clearBanner(document.getElementById("launch-banner"));
  },

  lastPreview: null,
  previewGeneration: 0,
};

/* ---------------------------------------------------------------- */
/* router section (#196, #213): embedded in the Server card, shown while a
   RUNNING router server (launched with --models-dir / --models-preset) is
   up; collapsed by default — the head keeps the live summary. Data flows
   through /api/router/* — the panel forwards to the server's /models*
   API with its key. Polled every 5 s while shown; the /models/sse bridge
   (phase 3) pushes live status/download events as router.event WS
   messages, plus the download + delete actions. */

const ROUTER_POLL_MS = 5000;

const RouterCard = {
  up: false,
  router: false,
  autoload: true,
  models: null,   // last /api/router/models data array (null = not loaded)
  note: "",       // error / "server too old" note
  timer: null,
  fetching: false,
  acting: false,
  _raf: 0,

  init() {
    const btn = document.getElementById("btn-router-reload");
    if (btn) btn.addEventListener("click", () => this.fetchModels(true));
    const dl = document.getElementById("btn-router-download");
    const dlInput = document.getElementById("router-dl-input");
    if (dl) dl.addEventListener("click", () => this.downloadFromForm());
    if (dlInput) dlInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); this.downloadFromForm(); }
    });
    // collapsed by default (#213): the head keeps the live summary (render
    // keeps running while collapsed), the body unfolds on demand; the
    // choice persists like lm.sidebar.collapsed
    const tog = document.getElementById("btn-router-toggle");
    const card = document.getElementById("router-section");
    if (tog && card) {
      let collapsed = true;
      try { collapsed = localStorage.getItem("lm.router.collapsed") !== "0"; } catch (_) {}
      const apply = () => {
        card.classList.toggle("collapsed", collapsed);
        tog.textContent = collapsed ? "Show" : "Hide";
        tog.setAttribute("aria-expanded", String(!collapsed));
      };
      apply();
      tog.addEventListener("click", () => {
        collapsed = !collapsed;
        try { localStorage.setItem("lm.router.collapsed", collapsed ? "1" : "0"); } catch (_) {}
        apply();
      });
    }
  },

  /** Called from applyState (REST + WS) with the latest server state.
      Like syncServerUI: synthesized calls (setBusy) carry only some keys —
      undefined must never clobber the cache. */
  sync(state) {
    if (state) {
      if (typeof state.state === "string") {
        this.up = state.state === "running" || state.state === "external";
      }
      if (state.router !== undefined) {
        this.router = !!state.router;
        this.autoload = state.router_autoload !== false;
      }
    }
    const card = document.getElementById("router-section");
    if (!card) return;
    const show = this.up && this.router;
    card.classList.toggle("hidden", !show);
    if (show) {
      this.ensurePolling();
      this.render();
    } else {
      if (this.timer) {
        clearInterval(this.timer);
        this.timer = null;
      }
      // drop the last list: a re-shown card must not flash stale statuses
      // until its first fresh fetch lands
      this.models = null;
      this.note = "";
    }
  },

  ensurePolling() {
    if (this.timer) return;
    this.timer = setInterval(() => this.fetchModels(), ROUTER_POLL_MS);
    this.fetchModels();
  },

  async fetchModels(reload = false) {
    if (this.fetching) return;
    this.fetching = true;
    try {
      // parseBody resolves JSON for ANY status (#105c): the panel's
      // error envelopes arrive as values, only transport fails throw
      const res = await API.get(`/api/router/models${reload ? "?reload=1" : ""}`, 8000);
      if (res && res.ok === false) {
        this.models = null;
        this.note = res.old_server
          ? "this llama-server build has no /models API — router mode needs a newer build"
          : `could not read the model list: ${res.error || "server error"}`;
      } else {
        this.models = Array.isArray(res && res.data) ? res.data : [];
        this.note = "";
      }
    } catch (e) {
      this.models = null;
      this.note = `could not read the model list: ${e}`;
    } finally {
      this.fetching = false;
    }
    this.render();
  },

  async act(kind, id, btn) {
    if (this.acting) return;
    this.acting = true;
    btn.disabled = true;
    try {
      const res = await API.post(`/api/router/${kind}`, { model: id }, 15000);
      if (res && res.ok === false) {
        UI.toast(`${kind} failed: ${res.error || "server error"}`, "err");
      } else {
        UI.toast(kind === "load" ? `loading ${id}` : `unloading ${id}`, "ok");
      }
      await this.fetchModels(); // fresh statuses right away; the poll keeps them fresh
    } catch (e) {
      UI.toast(`${kind} failed: ${e}`, "err");
    } finally {
      btn.disabled = false;
      this.acting = false;
    }
  },

  /* download (#196 p3): POST /models is non-blocking — the row's
     downloading chip + the SSE bridge carry the progress. Resume of an
     incomplete download is the same post (the server continues from the
     files already on disk). */
  async startDownload(id) {
    if (this.acting || !id) return;
    this.acting = true;
    const btn = document.getElementById("btn-router-download");
    if (btn) btn.disabled = true;
    try {
      const res = await API.post("/api/router/download", { model: id }, 15000);
      if (res && res.ok === false) {
        UI.toast(`download failed: ${res.error || "server error"}`, "err");
      } else {
        UI.toast(`downloading ${id}`, "ok");
        await this.fetchModels();
      }
    } catch (e) {
      UI.toast(`download failed: ${e}`, "err");
    } finally {
      if (btn) btn.disabled = false;
      this.acting = false;
    }
  },

  downloadFromForm() {
    const input = document.getElementById("router-dl-input");
    const id = ((input && input.value) || "").trim();
    if (!id) { if (input) input.focus(); return; }
    if (input) input.value = "";
    this.startDownload(id);
  },

  /* delete (#196 p3): destructive, cache-only by server design — the
     confirm names the id; preset entries never get the button (the list
     carries can_remove). Incomplete downloads: delete drops partials. */
  async remove(id, btn) {
    if (this.acting) return;
    const ok = window.confirm(
      `Delete ${id} from the llama.cpp cache?\n\n` +
      "Its files are removed from disk — this cannot be undone.");
    if (!ok) return;
    this.acting = true;
    if (btn) btn.disabled = true;
    try {
      const res = await API.del(
        `/api/router/models?model=${encodeURIComponent(id)}`, 15000);
      if (res && res.ok === false) {
        UI.toast(`delete failed: ${res.error || "server error"}`, "err");
      } else {
        UI.toast(`deleted ${id}`, "ok");
      }
      await this.fetchModels();
    } catch (e) {
      UI.toast(`delete failed: ${e}`, "err");
    } finally {
      if (btn) btn.disabled = false;
      this.acting = false;
    }
  },

  /* SSE bridge event (#196 p3): live status/progress between polls.
     Unknown event names are ignored on purpose (build drift); the 5 s
     poll remains the reconciliation safety net. */
  onEvent(ev) {
    if (!ev || typeof ev !== "object") return;
    const id = String(ev.model || "");
    const data = (ev.data && typeof ev.data === "object") ? ev.data : null;
    const m = (this.models || []).find(
      (x) => x && String(x.id || x.path || "?") === id);
    switch (ev.event) {
      case "model_status":
        if (m) {
          m.status = Object.assign({}, m.status, data || {});
          this.scheduleRender();
        } else {
          this.fetchModels(); // a model we don't know about changed
        }
        break;
      case "download_progress":
        // several files can download in parallel: the data map replaces
        // the whole progress object (row() sums it for the chip)
        if (m) {
          m.status = Object.assign({}, m.status,
                                   { value: "downloading", progress: data || {} });
          this.scheduleRender();
        }
        break;
      case "model_memory":
        if (m) { m.memory = data || {}; this.scheduleRender(); }
        break;
      case "download_finished":
        this.fetchModels(); // the new model appears in the list
        break;
      case "download_failed":
        if (!data || !data.stopped) UI.toast(`download failed: ${id}`, "err");
        this.fetchModels(); // paused (stopped) → incomplete; failed → list state
        break;
      case "model_remove":
        this.fetchModels();
        break;
      case "models_reload":
        this.fetchModels();
        break;
      default:
        break;
    }
  },

  // events can arrive in bursts (parallel downloads) — coalesce renders
  scheduleRender() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => {
      this._raf = 0;
      this.render();
    });
  },

  /* ---- rendering (all server-supplied strings go through textContent) ---- */

  render() {
    const list = document.getElementById("router-models");
    const summary = document.getElementById("router-summary");
    const hint = document.getElementById("router-hint");
    const banner = document.getElementById("router-banner");
    if (!list) return;
    // trust note (#196 §3): inform, don't block — the gpu-banner pattern
    if (banner && !banner.childElementCount) {
      UI.banner(banner, "warn", [
        "the server may download models referenced by your preset into the llama.cpp cache (at start, and on first request while autoload is on)",
      ]);
    }
    if (hint) {
      hint.classList.toggle("hidden", this.autoload);
      if (!this.autoload) {
        hint.textContent = "autoload is off — requests won't auto-load models; use Load";
      }
    }
    list.textContent = "";
    if (this.note) {
      const div = document.createElement("div");
      div.className = "router-note muted";
      div.textContent = this.note;
      list.appendChild(div);
      if (summary) summary.textContent = "";
      return;
    }
    if (this.models === null) {
      const div = document.createElement("div");
      div.className = "router-note muted";
      div.textContent = "reading the model list…";
      list.appendChild(div);
      if (summary) summary.textContent = "";
      return;
    }
    const loaded = this.models.filter(
      (m) => m && m.status && m.status.value === "loaded").length;
    if (summary) {
      summary.textContent = `${loaded} loaded · ${this.models.length} model${this.models.length === 1 ? "" : "s"}`;
    }
    for (const m of this.models) {
      if (m && typeof m === "object") list.appendChild(this.row(m));
    }
  },

  row(m) {
    const id = String(m.id || m.path || "?");
    const st = (m.status && m.status.value) || "unloaded";
    const failed = !!(m.status && m.status.failed);
    const div = document.createElement("div");
    div.className = "router-row";

    const name = document.createElement("span");
    name.className = "router-id mono";
    name.textContent = id;
    name.title = m.path ? `${id}\n${m.path}` : id;

    const chip = document.createElement("span");
    const styles = { loaded: "chip-ok", sleeping: "", loading: "chip-warn",
                     downloading: "chip-vision", incomplete: "chip-warn",
                     unloaded: "" };
    chip.className = `chip ${failed ? "chip-err" : (styles[st] || "")}`.trim();
    let label = st;
    if (st === "downloading" && m.status.progress) {
      // several files can download in parallel: sum the per-file progress
      let done = 0, total = 0;
      for (const p of Object.values(m.status.progress)) {
        done += Number(p.done) || 0;
        total += Number(p.total) || 0;
      }
      if (total > 0) label = `downloading ${Math.round((100 * done) / total)}%`;
    }
    if (failed) label += " (failed)";
    if (m.evicted) label += " (evicted)"; // unloaded to make room (#196 p3)
    chip.textContent = label;

    const mem = document.createElement("span");
    mem.className = "router-mem muted small";
    const memText = this.memText(m);
    mem.textContent = memText;
    mem.hidden = !memText;
    const memTitle = this.memTitle(m);
    if (memTitle) mem.title = memTitle;

    // one action cell: the primary verb + (cache entries only) Delete.
    // can_remove is the server's own flag — preset entries are refused
    // by DELETE /models, so they never get the button.
    const actions = document.createElement("span");
    actions.className = "router-actions";
    const canDelete = m.can_remove !== false &&
      st !== "loaded" && st !== "sleeping" && st !== "loading";
    const mkBtn = (text, fn, title) => {
      const b = document.createElement("button");
      b.className = "btn router-btn";
      b.type = "button";
      b.textContent = text;
      if (title) b.title = title;
      b.addEventListener("click", () => fn(b));
      return b;
    };
    if (st === "loaded" || st === "sleeping") {
      actions.appendChild(mkBtn("Unload", (b) => this.act("unload", id, b)));
    } else if (st === "downloading") {
      // unload pauses the download: partial files stay, the row turns
      // "incomplete" and Resume continues from disk
      actions.appendChild(mkBtn("Pause", (b) => this.act("unload", id, b),
                                "Pause the download (files kept — Resume continues)"));
    } else if (st !== "loading") {
      actions.appendChild(mkBtn(
        st === "incomplete" ? "Resume" : "Load",
        st === "incomplete"
          ? () => this.startDownload(id)
          : (b) => this.act("load", id, b)));
    }
    if (canDelete) {
      actions.appendChild(mkBtn("Delete", (b) => this.remove(id, b),
        st === "incomplete" ? "Drop the partial download files"
                            : "Delete the cached model files"));
    }

    div.append(name, chip, mem, actions);
    return div;
  },

  /* memory measurements (#196 §4): min/max/effective, sizes in bytes.
     Sum model+context+compute across devices; the tooltip keeps the
     per-device detail. */
  memSum(slot) {
    if (!slot || !Array.isArray(slot.devices)) return 0;
    return slot.devices.reduce(
      (acc, d) => acc + (Number(d.model) || 0) + (Number(d.context) || 0)
                      + (Number(d.compute) || 0), 0);
  },

  memText(m) {
    const mem = m.memory;
    if (!mem) return "";
    if (mem.status !== "measured") {
      return mem.status === "measuring" ? "measuring…" : "";
    }
    const fmt = (b) => b >= 2 ** 30 ? `${(b / 2 ** 30).toFixed(1)} GiB`
                     : b >= 2 ** 20 ? `${Math.round(b / 2 ** 20)} MiB`
                     : `${b} B`;
    const min = this.memSum(mem.min);
    const max = this.memSum(mem.max);
    const eff = this.memSum(mem.effective);
    const parts = [];
    if (min) parts.push(`min ${fmt(min)}`);
    if (max && max !== min) parts.push(`max ${fmt(max)}`);
    if (eff) parts.push(`now ${fmt(eff)}`);
    return parts.join(" · ");
  },

  memTitle(m) {
    const mem = m.memory;
    if (!mem || mem.status !== "measured") return "";
    const fmt = (b) => b >= 2 ** 30 ? `${(b / 2 ** 30).toFixed(1)} GiB`
                     : b >= 2 ** 20 ? `${Math.round(b / 2 ** 20)} MiB`
                     : `${b} B`;
    const lines = [];
    for (const key of ["min", "max", "effective"]) {
      const slot = mem[key];
      if (!slot || !Array.isArray(slot.devices)) continue;
      const per = slot.devices
        .map((d) => `${d.name || d.kind || "?"} ${fmt((Number(d.model) || 0) + (Number(d.context) || 0) + (Number(d.compute) || 0))}`)
        .join(", ");
      if (per) lines.push(`${key}${slot.n_ctx ? ` (@ctx ${slot.n_ctx})` : ""}: ${per}`);
    }
    return lines.join("\n");
  },
};
