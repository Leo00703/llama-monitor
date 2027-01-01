"use strict";

/* llama-monitor — llama.cpp backend (build) updates: check / download /
   apply. The version picker is a card list in the same pattern as the
   dashboard preset picker; installing a build is always a manual choice. */

/* Bounds for the download-reconciliation poll (#86): a 370 MB CUDA companion
   download can legitimately run for minutes, but the poll must always end in
   a state the user can act on — never an endless spinner. */
const BE_POLL_MAX_MS = 15 * 60 * 1000;
const BE_POLL_MAX_ERRORS = 5;

const Backend = {
  data: null,       // last GET /api/backend/versions
  _reqSeq: 0,       // response-ordering token for overlapping refreshes
  _applySeq: 0,     // invalidates a dismissed apply request's late response
  _downloadSeq: 0,  // invalidates late download starts, polls, and events
  _modalSeq: 0,     // invalidates callbacks from a superseded modal
  pickOpen: false,
  downloading: false,
  applying: false,
  modalOpen: false,
  modalKind: "",    // confirm | progress | fail
  modalOperation: "", // download | apply | "" (background/confirmation)
  modalTag: "",
  modalOnDone: null,
  pollTimer: null,   // download-reconciliation poll (#59)
  pollT0: 0,         // when the current poll started — the poll is bounded (#86)
  pollErrors: 0,
  pollInFlight: null,
  pollGeneration: 0,
  downloadTag: "",
  downloadOperation: "",

  init() {
    const pick = document.getElementById("be-pick");
    pick.addEventListener("click", () => this.togglePick());
    pick.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.togglePick(); }
      else if (e.key === "Escape") this.closePick();
    });
    const list = document.getElementById("be-pick-list");
    list.addEventListener("click", (e) => {
      const item = e.target.closest(".be-version");
      if (item) this.onPickItem(item);
    });
    list.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const item = e.target.closest(".be-version");
      if (item) { e.preventDefault(); this.onPickItem(item); }
    });
    document.addEventListener("click", (e) => {
      if (!this.pickOpen) return;
      if (e.target.closest("#be-pick") || e.target.closest("#be-pick-list")) return;
      this.closePick();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (this.pickOpen) this.closePick();
      else if (this.modalOpen) this.modalCancel();   // #86: the modal is dismissible
    });
    document.getElementById("be-check").addEventListener("click", () => this.check());
    document.getElementById("be-download").addEventListener("click", () => this.download());
    document.getElementById("be-update").addEventListener("click", () => {
      this.refresh().then(() => this.openPick());
    });
    document.getElementById("be-detect").addEventListener("click", () => this.detect());
    // channel / variant apply live (no Save round-trip): the check button
    // must always test the channel that is selected on screen
    document.getElementById("be-channel").addEventListener("change", (e) => {
      this.setLlamaField("channel", e.target.value);
    });
    document.getElementById("be-variant").addEventListener("change", (e) => {
      this.setLlamaField("variant", e.target.value);
    });
    // modal buttons
    document.getElementById("be-modal-ok").addEventListener("click", () => this.modalOk());
    document.getElementById("be-modal-cancel").addEventListener("click", () => this.modalCancel());
    this.refresh().then(() => this.restoreDownloadState());
  },

  downloadActive(tag, generation = this._downloadSeq, operationId = "") {
    const operationMatches = !operationId || !this.downloadOperation
      || operationId === this.downloadOperation;
    return generation === this._downloadSeq
      && this.downloading && this.downloadTag === tag && operationMatches;
  },

  downloadModalOpen(tag) {
    return this.modalOpen && this.modalKind === "progress"
      && this.modalOperation === "download" && this.modalTag === tag;
  },

  finishDownload(tag, generation, operationId = "") {
    if (!this.downloadActive(tag, generation, operationId)) return false;
    this.stopPoll();
    this.downloading = false;
    this.downloadTag = "";
    this.downloadOperation = "";
    return true;
  },

  downloadFailed(tag, generation, message, title = "Download failed", operationId = "") {
    if (!this.downloadActive(tag, generation, operationId)) return;
    const showModal = this.downloadModalOpen(tag);
    if (!this.finishDownload(tag, generation, operationId)) return;
    if (showModal) this.modalFail(message, title, "download", tag);
    else {
      UI.toast(message, "err");
      this.refresh();
    }
  },

  downloadSucceeded(tag, generation, operationId = "") {
    if (!this.downloadActive(tag, generation, operationId)) return;
    const showModal = this.downloadModalOpen(tag);
    if (!this.finishDownload(tag, generation, operationId)) return;
    if (showModal) {
      this.openModal({
        kind: "progress",
        title: `${tag} downloaded`,
        status: "Downloaded — it is NOT installed yet. Open 'Update llama.cpp' and pick it to install.",
        spinner: false,
        okLabel: "Close",
        operation: "download",
        tag,
        onDone: () => { this.closeModal(); this.refresh(); },
      });
    } else {
      UI.toast(`${tag} downloaded — pick it in "Update llama.cpp" to install`, "ok");
      this.refresh();
    }
  },

  // a download already in progress (the page was reloaded mid-download, or
  // the completion WS was missed) re-opens the progress modal — the
  // reconciliation poll then converges it instead of leaving a stuck
  // spinner (#59)
  restoreDownloadState() {
    if (this.downloading || this.applying || this.modalOpen) return;
    const d = this.data || {};
    const pend = (d.settings || {}).pending || {};
    if (d.downloading && pend.tag) {
      const tag = String(pend.tag);
      const generation = ++this._downloadSeq;
      this.downloading = true;
      this.downloadTag = tag;
      this.downloadOperation = String(d.download_operation || "");
      this.openModal({ kind: "progress", title: `Downloading ${tag}…`,
        status: "download in progress", okLabel: "", operation: "download", tag });
      this.startPoll(tag, generation);
    }
  },

  /* ------------------------------------------------------------ data */

  async refresh(force = false) {
    const my = ++this._reqSeq;
    try {
      const data = API.expectObject(await API.get("/api/backend/versions"));
      // A slower, older response must not overwrite a newer refresh or render
      // stale release/download state over it.
      if (my !== this._reqSeq) return this.data;
      this.data = data;
    } catch (e) {
      if (my !== this._reqSeq) return this.data;
      if (force) UI.toast(`backend update check failed: ${e}`, "err");
      return this.data;
    }
    this.render();
    return this.data;
  },

  target() {
    // the channel's latest build: stable = pinned nightly, nightly = latest
    const d = this.data || {};
    const remote = d.remote || {};
    return (d.settings || {}).channel === "nightly"
      ? (remote.latest_nightly || null)
      : (remote.pinned_nightly || null);
  },

  /* -------------------------------------------- variant picker (#85) */

  // The variant list is whatever the target release actually ships for this
  // machine (platform + CPU arch), not a hard-coded table: llama.cpp renames
  // variants (cuda-13.3 → 13.4) and adds lines (macOS, arm64, Linux CUDA).
  renderVariants() {
    const sel = document.getElementById("be-variant");
    if (!sel) return;
    const d = this.data || {};
    const list = (d.variants || []).map((v) => ({ variant: v.variant, label: v.label || v.variant }));
    const stored = (d.settings || {}).variant || "";
    if (!list.length) return;   // no release data (offline) — keep the fallback options
    if (stored && !list.some((v) => v.variant === stored)) {
      list.push({ variant: stored, label: `${stored} — not in the latest build` });
    }
    // the stored config is authoritative: the select must show what the
    // backend actually has (a user change goes through setLlamaField, which
    // updates the stored value before the next render)
    const want = list.some((v) => v.variant === stored) ? stored : list[0].variant;
    sel.innerHTML = list.map((v) =>
      `<option value="${UI.esc(v.variant)}"${v.variant === want ? " selected" : ""}>${UI.esc(v.label)}</option>`).join("");
    sel.value = want;   // explicit: re-rendering must not depend on the browser
  },

  /* ----------------------------------------------------------- render */

  render() {
    const d = this.data;
    if (!d) return;
    this.renderVariants();
    const cur = d.current || {};
    const curEl = document.getElementById("be-current");
    let curHtml;
    if (cur.official) {
      curHtml = `<span class="chip chip-ok">official</span> `
        + `<b>${UI.esc(cur.tag)}</b> <span class="muted">· ${UI.esc(cur.version)}</span>`;
    } else if (cur.error) {
      curHtml = `<span class="chip chip-params">unknown</span> `
        + `<span class="muted">${UI.esc(cur.error)}</span>`;
    } else {
      curHtml = `<span class="chip chip-warn">custom build</span> `
        + `<b>${UI.esc(cur.version || "unknown")}</b> `
        + `<span class="muted">— updates stay manual, nothing is automated</span>`;
    }
    curEl.innerHTML = `<span class="be-current-label">Current</span>${curHtml}`;
    curEl.title = cur.folder || "";

    const status = document.getElementById("be-status");
    const lb = d.settings || {};
    const target = this.target();
    const parts = [];
    if (lb.last_check) parts.push(`last check ${this.when(lb.last_check)}`);
    if (d.downloading) parts.push("downloading…");
    if (d.remote_error) parts.push(`release check failed: ${d.remote_error}`);
    if (d.remote && target) {
      const pend = lb.pending;
      if (cur.official && pend && pend.state === "downloaded" && pend.tag === target) {
        parts.push(`${UI.esc(target)} downloaded — install it from “Update llama.cpp”`);
      } else if (cur.official && target === cur.tag) {
        parts.push(`up to date (${UI.esc(target)})`);
      } else if (cur.official) {
        parts.push(`${UI.esc(target)} available on the ${lb.channel} channel`);
      } else {
        parts.push(`${UI.esc(target)} available — install it from the picker`);
      }
      // stable is pinned by the latest stable release — surface the pin and
      // the latest nightly so the two never look like a stale check
      if (lb.channel === "stable" && d.remote.latest_nightly && d.remote.latest_nightly !== target) {
        parts.push(`pinned by ${UI.esc(d.remote.stable_tag)} · latest nightly: ${UI.esc(d.remote.latest_nightly)}`);
      }
    } else if (!d.remote_error) {
      parts.push("release info unavailable");
    }
    status.textContent = parts.length ? parts.join(" · ") : "Check for updates to get started.";
    // nothing to fetch when the channel target is the build already running
    // (or already downloaded — install it via the picker instead)
    const dl = document.getElementById("be-download");
    const pend2 = lb.pending;
    if (cur.official && target && target === cur.tag) {
      dl.disabled = true;
      dl.title = `up to date (${target})`;
    } else if (cur.official && target && pend2 && pend2.state === "downloaded" && pend2.tag === target) {
      dl.disabled = true;
      dl.title = `${target} is already downloaded — use “Update llama.cpp” to install it`;
    } else {
      dl.disabled = false;
      dl.title = "";
    }
    this.renderPick();
    this.checkGpu();  // GPU-offload sanity hint (#81) — cached probe server-side
  },

  when(iso) {
    try {
      return UI.timeAgo(new Date(iso).getTime() / 1000);
    } catch (_) {
      return iso;
    }
  },

  renderPick() {
    const d = this.data;
    if (!d) return;
    const pick = document.getElementById("be-pick");
    const list = document.getElementById("be-pick-list");
    const chev = `<span class="preset-pick-chev" aria-hidden="true">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"></path></svg>
    </span>`;
    const check = `<span class="preset-pick-check" aria-hidden="true">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"></path></svg>
    </span>`;
    const cur = d.current || {};
    const target = this.target();
    const downloadedTags = new Set((d.local || []).map((b) => b.tag));
    pick.innerHTML = `<span class="be-pick-main">
        <span class="be-pick-title">Version</span>
        <span class="muted small">${UI.esc(cur.official ? (cur.tag || "unknown") : (cur.version || "unknown"))}</span>
      </span>${chev}`;
    // picker items: the channel target (when different from current) first,
    // then the latest nightly in stable mode (so it can be grabbed without
    // switching channels), then every downloaded build (newest first — also
    // the rollback path)
    const items = [];
    const offerTag = (tag, title) => {
      const done = downloadedTags.has(tag);
      items.push({
        dir: done ? (d.local || []).find((b) => b.tag === tag).dir : "",
        tag,
        title,
        sub: done ? "downloaded · ready to install" : "not downloaded yet — this will download it first",
        current: false,
      });
    };
    if (target && (!cur.official || target !== cur.tag)) {
      offerTag(target, `${target} — ${d.settings && d.settings.channel === "nightly" ? "latest nightly" : "stable (pinned nightly)"}`);
    }
    const latest = (d.remote || {}).latest_nightly || null;
    if (target && latest && latest !== target && (!cur.official || latest !== cur.tag)) {
      offerTag(latest, `${latest} — latest nightly`);
    }
    // already offered above — don't list those local copies twice
    const offered = new Set(items.map((i) => i.tag));
    for (const b of d.local || []) {
      if (offered.has(b.tag)) continue;
      items.push({
        dir: b.dir, tag: b.tag,
        title: `${b.tag} — downloaded${b.variant ? ` · ${b.variant}` : ""}`,
        sub: b.installed_at ? `installed ${this.when(b.installed_at)}` : "",
        // version-based: the running build may live outside the storage
        // folder (same build, different path)
        current: cur.official && b.tag === cur.tag,
      });
    }
    if (!items.length) {
      list.innerHTML = `<div class="be-pick-empty muted small">
        Nothing to pick yet — run "Check for updates", then "Download".</div>`;
    } else {
      list.innerHTML = items.map((it) => `
        <div class="be-version" role="option" tabindex="0"
             data-dir="${UI.esc(it.dir)}" data-tag="${UI.esc(it.tag)}">
          <div class="preset-main">
            <div class="preset-line1">
              <h3 class="preset-name">${UI.esc(it.title)}</h3>
            </div>
            <div class="preset-sub">${UI.esc(it.sub)}</div>
          </div>
          ${it.current ? check : ""}
        </div>`).join("");
      list.querySelectorAll(".be-version").forEach((el) => {
        if (cur.official && el.dataset.tag === cur.tag) el.classList.add("selected");
      });
    }
  },

  openPick() {
    this.pickOpen = true;
    const pick = document.getElementById("be-pick");
    pick.classList.add("open");
    pick.setAttribute("aria-expanded", "true");
    document.getElementById("be-pick-list").classList.remove("hidden");
  },

  closePick() {
    if (!this.pickOpen) return;
    this.pickOpen = false;
    const pick = document.getElementById("be-pick");
    pick.classList.remove("open");
    pick.setAttribute("aria-expanded", "false");
    document.getElementById("be-pick-list").classList.add("hidden");
  },

  togglePick() {
    if (this.pickOpen) this.closePick();
    else this.openPick();
  },

  onPickItem(el) {
    this.closePick();
    const dir = el.dataset.dir || "";
    const tag = el.dataset.tag || "";
    const d = this.data || {};
    const cur = d.current || {};
    if (cur.official && tag === cur.tag) {
      UI.toast("that is the version you are already running");
      return;
    }
    if (!dir) {
      // the channel target is not downloaded yet → download, then the user
      // picks it again to install (installing stays a manual choice)
      this.confirmDownload(tag);
      return;
    }
    this.confirmApply(dir, tag);
  },

  /* ---------------------------------------------------------- actions */

  async setLlamaField(field, value) {
    try {
      const res = await API.post("/api/backend/config", { [field]: value });
      if (!res.ok) {
        UI.toast(res.error || "save failed", "err");
        this.refresh();
        return;
      }
      // keep the in-memory copies in sync so the main Save button can't
      // clobber the live change with a stale value
      if (this.data && this.data.settings) this.data.settings = res.settings;
      if (typeof Settings !== "undefined" && Settings.llamaBackend)
        Settings.llamaBackend = { ...Settings.llamaBackend, ...res.settings };
      this.render();
    } catch (e) {
      UI.toast(`save failed: ${e}`, "err");
      this.refresh();
    }
  },

  async check() {
    const b = document.getElementById("be-check");
    const label = b.textContent;
    b.disabled = true;
    b.textContent = "Checking…";
    try {
      const res = await API.post("/api/backend/check", undefined, 60000);
      if (res.ok) {
        await this.refresh();
        const t = this.target();
        if (res.error) UI.toast(`check: ${res.error}`, "err");
        else if (!res.current || !res.current.official)
          UI.toast("custom build detected — automation is off, check works manually", "ok");
        else if (t && t === res.current.tag) UI.toast(`✓ up to date (${t})`, "ok");
        else UI.toast(`${t || "a new build"} available`, "ok");
      } else {
        UI.toast(res.error || "check failed", "err");
      }
    } catch (e) {
      UI.toast(`check failed: ${e}`, "err");
    } finally {
      b.disabled = false;
      b.textContent = label;
    }
  },

  async download(tag = null) {
    const t = tag || this.target();
    if (!t) {
      UI.toast('no target build — run "Check for updates" first', "err");
      return;
    }
    this.confirmDownload(t, true);
  },

  confirmDownload(tag, fromButton = false) {
    const d = this.data || {};
    const variant = (d.settings || {}).variant || "cpu";
    // CUDA builds carry the NVIDIA runtime libraries in a separate asset
    // (Windows and Linux) — fetched only when the build can't see the GPU (#81)
    const cudaNote = variant.startsWith("cuda")
      ? " If the build can't see the GPU, the separate CUDA runtime libraries (~370 MB) are fetched too."
      : "";
    this.openModal({
      kind: "confirm",
      title: `Download ${tag}?`,
      status: `Downloads the ${variant} build for ${tag} into the storage folder.${cudaNote} It is NOT installed automatically — you choose when to install it from "Update llama.cpp".`,
      okLabel: "Download",
      operation: "download",
      tag,
      onDone: () => this.startDownload(tag, fromButton),
    });
  },

  async startDownload(tag, fromButton) {
    if (this.downloading || this.applying) {
      UI.toast("another backend operation is already active", "warn");
      return;
    }
    this.closeModal();
    const generation = ++this._downloadSeq;
    const operationId = `web-${Date.now().toString(36)}-${generation.toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
    this.downloadOperation = operationId;
    this.openModal({ kind: "progress", title: `Downloading ${tag}…`, status: "contacting the release server", okLabel: "",
      operation: "download", tag });
    this.downloading = true;
    this.downloadTag = tag;
    // The POST only proves the task STARTED (it returns immediately); the
    // outcome arrives as a one-shot WS broadcast. If that message is lost
    // (device sleep, background tab, network blip) the poll below converges
    // the modal instead of spinning forever (#59).
    this.startPoll(tag, generation);
    try {
      const res = await API.post("/api/backend/download", { tag, operation_id: operationId });
      if (!this.downloadActive(tag, generation, operationId)) return;
      if (!res || res.ok === false) {
        this.downloadFailed(tag, generation,
          (res && res.error) || "download could not start", "Download failed", operationId);
        return;
      }
      if (res.operation_id) this.downloadOperation = String(res.operation_id);
      // progress + completion arrive over the websocket (poll = fallback)
    } catch (e) {
      if (!this.downloadActive(tag, generation, operationId)) return;
      this.downloadFailed(tag, generation, `download could not start: ${e}`, "Download failed", operationId);
    }
  },

  /* ------------------------------------------------- download reconcile */

  startPoll(tag, downloadGeneration = this._downloadSeq) {
    this.stopPoll();
    const generation = ++this.pollGeneration;
    this.pollInFlight = null;
    this.pollT0 = Date.now();
    this.pollErrors = 0;
    this.pollTimer = setInterval(
      () => this.pollDownload(tag, generation, downloadGeneration), 5000);
  },

  stopPoll() {
    this.pollGeneration += 1;
    if (this.pollTimer) { clearInterval(this.pollTimer); this.pollTimer = null; }
  },

  // A timed-out dialog may be dismissed without aborting the backend task.
  // Restart only when reconciliation is actually stopped; ordinary progress
  // dismissal already has a live interval and must not reset its budget.
  resumePollAfterDismiss(tag, downloadGeneration = this._downloadSeq) {
    if (!this.downloadActive(tag, downloadGeneration) || this.pollTimer) return;
    this.startPoll(tag, downloadGeneration);
  },

  async pollDownload(tag, generation, downloadGeneration = this._downloadSeq) {
    if (generation !== this.pollGeneration
        || downloadGeneration !== this._downloadSeq || this.pollInFlight != null) return;
    const active = this.downloadActive(tag, downloadGeneration);
    if (!active || (this.modalKind && this.modalKind !== "progress")) {
      if (generation === this.pollGeneration) this.stopPoll();
      return;
    }
    this.pollInFlight = generation;
    const current = () => generation === this.pollGeneration
      && downloadGeneration === this._downloadSeq
      && this.downloadActive(tag, downloadGeneration);
    try {
      // The poll is the fallback for a lost WS message; when even it cannot
      // resolve, hand the user a closable state instead of spinning (#86).
      if (Date.now() - this.pollT0 > BE_POLL_MAX_MS) {
        if (!current()) return;
        this.stopPoll();
        if (this.downloadModalOpen(tag)) {
          this.openModal({
            kind: "progress",
            title: `${tag} — still downloading`,
            status: "Still running. You can close this dialog — the card keeps reporting the download and the build shows up in 'Update llama.cpp' when it is ready.",
            spinner: false,
            okLabel: "Close",
            operation: "download",
            tag,
            onDone: () => {
              this.closeModal(true);
              this.resumePollAfterDismiss(tag, downloadGeneration);
              this.refresh();
            },
          });
        } else {
          // Dismissal is not completion: keep reconciling in the background
          // instead of forgetting a task that may still be running.
          UI.toast(`${tag} is still downloading — reconciliation will continue`, "warn");
          this.resumePollAfterDismiss(tag, downloadGeneration);
          this.refresh();
        }
        return;
      }
      let d;
      try {
        const response = await API.get("/api/backend/versions");
        if (!current()) return;
        d = API.expectObject(response);
      } catch (e) {
        if (!current()) return;
        if (++this.pollErrors >= BE_POLL_MAX_ERRORS) {
          this.downloadFailed(tag, downloadGeneration,
            `the panel stopped answering (${e}) — the download may still be running; reload the page to see its state`);
        }
        return;
      }
      if (!current()) return;
      if (d.downloading === undefined) {
        if (++this.pollErrors >= BE_POLL_MAX_ERRORS) {
          this.downloadFailed(tag, downloadGeneration,
            "the panel did not answer the poll — the download may still be running; reload the page to see its state");
        }
        return;
      }
      this.pollErrors = 0;
      if (d.downloading) return;  // task still running — keep polling
      const pend = (d.settings || {}).pending || {};
      // success = persisted pending "downloaded" for this tag, or the build
      // dir now present in the storage folder (covers a manual download of a
      // tag that isn't the channel target — pending may carry a different tag)
      const local = Array.isArray(d.local) ? d.local : [];
      const done = (pend.state === "downloaded" && pend.tag === tag)
        || local.some((b) => b && b.tag === tag);
      if (!current()) return;
      if (done) this.downloadSucceeded(tag, downloadGeneration);
      else this.downloadFailed(tag, downloadGeneration,
        `the ${tag} download did not complete — try again (details in the panel log)`);
    } finally {
      if (this.pollInFlight === generation) this.pollInFlight = null;
    }
  },

  confirmApply(dir, tag) {
    const d = this.data || {};
    // serverState: global from app.js (classic script, same scope)
    const state = (typeof serverState !== "undefined" ? serverState : "stopped");
    const running = ["running", "starting", "restarting"].includes(state);
    this.openModal({
      kind: "confirm",
      title: `Update to ${tag}?`,
      status: running
        ? "The model server is running — it will be stopped, the new build installed, and the server restarted with the same preset."
        : "The new build will be installed and the configured path updated. Start the server whenever you're ready.",
      okLabel: "Update",
      operation: "apply",
      tag,
      onDone: () => this.startApply(dir, tag),
    });
  },

  async startApply(dir, tag) {
    if (this.downloading || this.applying) {
      UI.toast("another backend operation is already active", "warn");
      return;
    }
    this.closeModal();
    const my = ++this._applySeq;
    this.openModal({ kind: "progress", title: `Updating to ${tag}…`, status: "stopping the server, installing the build", okLabel: "",
      operation: "apply", tag });
    this.applying = true;
    try {
      const res = await API.post("/api/backend/apply", { dir }, 300000);
      if (my !== this._applySeq) return;
      if (!res || res.ok === false) {
        this.modalFail((res && res.error) || "update failed", "Backend update failed", "apply", tag);
        return;
      }
      let extra = "";
      if (res.external) extra = " The running external server keeps the old build until you restart it manually.";
      else if (res.restarted) extra = " The server was restarted with the same preset.";
      else if (res.error) { this.modalFail(res.error, "Backend update failed", "apply", tag); return; }
      else extra = " " + (res.note || "The configured path was updated.");
      this.openModal({
        kind: "progress",
        title: `Updated to ${tag}`,
        status: `llama-server is now ${tag}.${extra}${res.pruned ? ` Removed: ${res.pruned.join(", ")}.` : ""}`,
        spinner: false,
        okLabel: "Close",
        operation: "apply",
        tag,
        onDone: () => { this.closeModal(); this.refresh(); },
      });
      this.refresh();
    } catch (e) {
      if (my === this._applySeq) this.modalFail(`update failed: ${e}`, "Backend update failed", "apply", tag);
    } finally {
      if (my === this._applySeq) this.applying = false;
    }
  },

  async detect() {
    try {
      const res = await API.get("/api/backend/suggest");
      if (!res.ok) { UI.toast(res.error || "detect failed", "err"); return; }
      const sel = document.getElementById("be-variant");
      if (!res.variant) { UI.toast(`detect: ${res.reason}`, "warn"); return; }
      if (![...sel.options].some((o) => o.value === res.variant)) {
        // the suggestion is valid but not listed yet — add it, don't drop it
        const o = document.createElement("option");
        o.value = res.variant; o.textContent = res.variant;
        sel.appendChild(o);
      }
      sel.value = res.variant;
      this.setLlamaField("variant", res.variant);
      UI.toast(`suggested: ${res.variant} — ${res.reason}`, "ok");
    } catch (e) {
      UI.toast(`detect failed: ${e}`, "err");
    }
  },

  /* ----------------------------------------------- GPU check (issue #81) */

  // CUDA builds may be missing the NVIDIA runtime libraries — the server then
  // silently runs on the CPU. Cross-reference the build's own --list-devices
  // probe with nvidia-smi and offer a repair.
  async checkGpu(force = false) {
    const el = document.getElementById("be-gpu-hint");
    if (!el) return;
    el.innerHTML = "";
    el.classList.add("hidden");
    let g;
    // (#136) server-side worst case ≈ 30 s (--list-devices probe 25 s +
    // nvidia-smi 5 s) — the 20 s default would report a spurious failure
    // exactly on the slow AV-scanning machines this check exists for.
    try { g = await API.get(`/api/backend/gpu${force ? "?force=1" : ""}`, 35000); }
    catch (_) { return; }
    const probe = g.probe || {};
    const nv = g.nvidia_smi || {};
    const variant = g.variant || "";
    if (!g.exe) return;                    // nothing configured — nothing to probe
    if (probe.ok && probe.gpu) return;     // GPU visible — all good
    let lines;
    if (!probe.ok) {
      lines = [probe.error ? `GPU probe failed: ${probe.error}` : "GPU probe failed"];
    } else if (!nv.present) {
      lines = ["This build sees no GPU (llama-server --list-devices finds none; nvidia-smi is not available either)."];
    } else if (variant && !variant.startsWith("cuda")) {
      lines = [`This build sees no GPU — it is a ${variant} build, so it cannot offload even though nvidia-smi detects ${nv.count} GPU(s) (${(nv.names || []).join(", ")}). For GPU acceleration download a CUDA build (the "Detect" button suggests the variant that matches the driver).`];
    } else {
      lines = [`This build sees no GPU — nvidia-smi detects ${nv.count} GPU(s) (${(nv.names || []).join(", ")}) but llama-server --list-devices finds none. The CUDA runtime libraries (cublas, cublasLt, cudart) are usually missing from the build folder.`];
    }
    UI.banner(el, "warn", lines);
    const row = document.createElement("div");
    row.className = "be-gpu-actions";
    if (probe.ok && !probe.gpu) {
      if (g.managed_dir) {
        const rep = document.createElement("button");
        rep.type = "button";
        rep.className = "btn";
        rep.textContent = "Repair CUDA DLLs";
        rep.title = "Downloads the official CUDA runtime DLLs into this build — the main build is NOT re-downloaded";
        rep.addEventListener("click", () => this.repair(g.managed_dir, rep));
        row.appendChild(rep);
      }
      const rc = document.createElement("button");
      rc.type = "button";
      rc.className = "btn";
      rc.textContent = "Recheck";
      rc.title = "Re-run the --list-devices probe (bypasses the 60 s cache)";
      rc.addEventListener("click", () => this.checkGpu(true));
      row.appendChild(rc);
    }
    el.appendChild(row);
    el.classList.remove("hidden");
  },

  async repair(dir, btn) {
    if (btn) { btn.disabled = true; btn.textContent = "Repairing…"; }
    try {
      const res = await API.post("/api/backend/repair", { dir }, 1800000);
      if (res.ok) UI.toast(res.note || "repaired", "ok");
      else UI.toast(res.error || "repair failed", "err");
      this.refresh();
    } catch (e) {
      UI.toast(`repair failed: ${e}`, "err");
    } finally {
      if (btn && document.contains(btn)) {
        btn.disabled = false;
        btn.textContent = "Repair CUDA DLLs";
      }
    }
  },

  /* ---------------------------------------------------------- websock */

  onWs(msg) {
    if (!msg || typeof msg !== "object") return;
    const data = msg.data && typeof msg.data === "object" && !Array.isArray(msg.data) ? msg.data : {};
    if (msg.type === "llama.update.available") {
      UI.toast(`llama.cpp ${data.tag || ""} available`, "ok");
      if (document.getElementById("page-settings").classList.contains("hidden") === false)
        this.refresh();
      return;
    }
    if (msg.type === "llama.update.progress") {
      const p = data;
      const tag = String(p.tag || "");
      const operationId = String(p.operation_id || "");
      const pct = p.percent != null ? ` · ${p.percent}%` : "";
      const mb = p.total ? `${(p.done / 1048576).toFixed(0)} / ${(p.total / 1048576).toFixed(0)} MB` : "";
      const label = p.stage === "cuda-runtime" ? "CUDA runtime DLLs" : tag;
      const text = `downloading ${label} ${mb}${pct}`;
      const active = this.downloadActive(tag, this._downloadSeq, operationId);
      if (active) {
        const el = this.downloadModalOpen(tag)
          ? document.getElementById("be-modal-status")
          : document.getElementById("be-status");
        if (el) el.textContent = text;
      } else if (!this.downloading && !(this.modalOpen && this.modalOperation === "download")) {
        // Background auto-downloads and CUDA repair still update the card.
        const st = document.getElementById("be-status");
        if (st) st.textContent = text;
      }
      return;
    }
    if (msg.type !== "llama.update.failed" && msg.type !== "llama.update.downloaded") return;
    const tag = String(data.tag || "");
    const operationId = String(data.operation_id || "");
    const generation = this._downloadSeq;
    if (this.downloadActive(tag, generation, operationId)) {
      if (msg.type === "llama.update.failed") {
        this.downloadFailed(tag, generation,
          data.error ? `${tag ? tag + " — " : ""}${data.error}` : "download failed",
          "Download failed", operationId);
      } else {
        this.downloadSucceeded(tag, generation, operationId);
      }
      return;
    }
    // A terminal event for an old/dismissed operation must not reopen a
    // success modal or leave its reconciliation interval alive. If another
    // operation owns the UI, only its own events may stop the poll.
    if (this.downloading || (this.modalOpen && this.modalOperation === "download")) {
      if (!operationId || operationId === this.downloadOperation) {
        if (this.downloadTag === tag) this.stopPoll();
      }
      return;
    }
    // Background auto-downloads still get a toast and a fresh card snapshot.
    if (this.downloadTag === tag) this.stopPoll();
    if (msg.type === "llama.update.failed") {
      UI.toast(`llama.cpp ${tag} download failed: ${data.error || "see the panel log"}`, "err");
    } else {
      UI.toast(`llama.cpp ${tag} downloaded — pick it in "Update llama.cpp" to install`, "ok");
    }
    this.refresh();
  },

  /* ------------------------------------------------------------ modal */

  openModal({ kind, title, status, okLabel = "OK", onDone = null, spinner = null,
              operation = "", tag = "" }) {
    // Progress updates must not cancel the reconciliation poll that drives
    // them. Failure/confirmation modals supersede it instead.
    if (kind !== "progress") this.stopPoll();
    const my = ++this._modalSeq;
    this.modalOpen = true;
    this.modalKind = kind;
    this.modalOperation = operation;
    this.modalTag = tag;
    this.modalOnDone = onDone;
    const ov = document.getElementById("be-modal-overlay");
    document.getElementById("be-modal-title").textContent = title;
    const st = document.getElementById("be-modal-status");
    st.textContent = status;
    st.classList.toggle("be-modal-err", kind === "fail");
    // spinner defaults to "on while progressing" but is overridden per call —
    // the "downloaded" success state must NOT spin (it reads as still loading)
    const showSpinner = (spinner ?? (kind === "progress")) && !st.classList.contains("be-modal-err");
    document.getElementById("be-modal-spinner").hidden = !showSpinner;
    const ok = document.getElementById("be-modal-ok");
    ok.textContent = okLabel;
    ok.hidden = !okLabel;
    // Every modal is dismissible (#86): a confirm gets Cancel, an in-flight
    // progress modal gets Close — Close hides the dialog, it does NOT abort
    // the backend task.
    const cancel = document.getElementById("be-modal-cancel");
    const dismissible = kind === "confirm" || (kind === "progress" && !okLabel);
    cancel.hidden = !dismissible;
    cancel.textContent = kind === "confirm" ? "Cancel" : "Close";
    cancel.title = kind === "confirm"
      ? "Abort this action"
      : "Hide this dialog — the download keeps running and the card keeps its status";
    ov.classList.add("neutral");
    ov.hidden = false;
    (okLabel ? ok : cancel).focus();
    return my;
  },

  modalFail(msg, title = "Backend update failed", operation = "", tag = "") {
    return this.openModal({ kind: "fail", title, status: msg, okLabel: "Close",
      operation, tag, onDone: () => this.refresh() });
  },

  modalOk() {
    const my = this._modalSeq;
    const kind = this.modalKind;
    const fn = this.modalOnDone;
    this.modalOnDone = null;
    if (fn) fn();
    // Failure dialogs have no navigation callback of their own; close them
    // after refreshing instead of leaving a dead overlay open.  A callback
    // which opened another modal owns that modal now.
    if (kind === "fail" && my === this._modalSeq
        && this.modalOpen && this.modalKind === "fail") this.closeModal();
  },

  modalCancel() {
    const wasDownloading = this.downloading;
    const wasApplying = this.applying;
    // Only a download has a reconciliation poll to preserve. Apply progress
    // is a single request; dismissing it must not leave `applying` stuck on.
    const preserveTask = wasDownloading && Boolean(this.downloadTag) && !wasApplying;
    const resumeTag = preserveTask ? this.downloadTag : "";
    const downloadGeneration = this._downloadSeq;
    this.modalOnDone = null;
    this.closeModal(preserveTask);
    if (wasDownloading) {
      this.refresh();
      if (preserveTask && resumeTag) this.resumePollAfterDismiss(resumeTag, downloadGeneration);
    } else if (wasApplying) {
      this.refresh();
    }
  },

  closeModal(preserveTask = false) {
    this._modalSeq += 1;
    this.modalOnDone = null;
    if (!preserveTask) {
      this.stopPoll();
      this._applySeq += 1;
      this._downloadSeq += 1;
      this.downloading = false;
      this.applying = false;
      this.downloadTag = "";
      this.downloadOperation = "";
    }
    this.modalOpen = false;
    this.modalKind = "";
    this.modalOperation = "";
    this.modalTag = "";
    const ov = document.getElementById("be-modal-overlay");
    ov.hidden = true;
    ov.classList.remove("neutral");
  },
};
