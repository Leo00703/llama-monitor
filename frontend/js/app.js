"use strict";

/* llama-monitor — app shell: routing, topbar state, WebSocket log stream */

/* PWA: install the service worker (manifest + network-first shell cache).
   Failures are silent — on non-secure contexts (plain http on a LAN IP)
   browsers refuse registration and the panel simply isn't installable. */
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register(panelUrl("/sw.js"), { scope: panelUrl("/") }).catch(() => {});
}

const $ = (id) => document.getElementById(id);

const badge = $("status-badge");
const statusText = $("status-text");
const hostBadge = $("host-badge");
const errorLabel = $("error-label");
const versionLabel = $("version-label");
const logEl = $("log");
const autoscrollEl = $("autoscroll");
const btnStart = $("btn-start");
const btnStop = $("btn-stop");
const btnRestart = $("btn-restart");

const MAX_DOM_LINES = 2000;

let serverState = "stopped";
let busy = false;
let hostWasOnline = true; // (#77) one-shot toast on the online→offline edge
// last non-empty server version: re-applies (setBusy) carry it through so
// the top-bar label doesn't blink empty between an action and the next
// state event
let lastVersion = "";
let stateGeneration = 0;

const STATE_LABELS = {
  stopped: "stopped",
  starting: "starting",
  running: "running",
  restarting: "restarting",
  error: "error",
  external: "external",
};

/* ---------------------------------------------------------------- */
/* routing                                                           */
/* ---------------------------------------------------------------- */

const PAGES = ["dashboard", "generation", "presets", "models", "analytics", "settings"];

function showPage(name) {
  for (const p of PAGES) {
    $(`page-${p}`).classList.toggle("hidden", p !== name);
  }
  document.querySelectorAll(".nav-item").forEach((el) => {
    el.classList.toggle("active", el.dataset.page === name);
  });
  if (name === "generation") Generation.refresh();
  if (name === "models") Models.refresh();
  if (name === "analytics") Analytics.refresh();
}

document.querySelectorAll(".nav-item").forEach((el) => {
  el.addEventListener("click", () => { showPage(el.dataset.page); closeDrawer(); });
});

/* ---------------------------------------------------------------- */
/* sidebar (collapsible on desktop, off-canvas drawer on mobile)     */
/* ---------------------------------------------------------------- */

const sidebar = $("sidebar");
const btnSidebar = $("btn-sidebar");
const btnCollapse = $("btn-collapse");
const navOverlay = $("nav-overlay");
const mobileQuery = window.matchMedia("(max-width: 900px)");

function setSidebarCollapsed(collapsed) {
  sidebar.classList.toggle("collapsed", collapsed);
  btnCollapse.setAttribute("aria-expanded", String(!collapsed));
  btnCollapse.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
  btnCollapse.setAttribute("title", collapsed ? "Expand sidebar" : "Collapse sidebar");
  try { localStorage.setItem("lm.sidebar.collapsed", collapsed ? "1" : "0"); } catch (_) {}
}

function openDrawer() {
  sidebar.classList.add("open");
  navOverlay.classList.remove("hidden");
  document.body.classList.add("nav-locked");
  btnSidebar.setAttribute("aria-expanded", "true");
}

function closeDrawer() {
  if (!sidebar.classList.contains("open")) return;
  sidebar.classList.remove("open");
  navOverlay.classList.add("hidden");
  document.body.classList.remove("nav-locked");
  btnSidebar.setAttribute("aria-expanded", "false");
}

btnSidebar.addEventListener("click", () => {
  if (sidebar.classList.contains("open")) closeDrawer();
  else openDrawer();
});

btnCollapse.addEventListener("click", () => {
  setSidebarCollapsed(!sidebar.classList.contains("collapsed"));
});

navOverlay.addEventListener("click", closeDrawer);
$("btn-sidebar-close").addEventListener("click", closeDrawer);
window.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
mobileQuery.addEventListener("change", (e) => { if (!e.matches) closeDrawer(); });

try { if (localStorage.getItem("lm.sidebar.collapsed") === "1") setSidebarCollapsed(true); } catch (_) {}

/* ---------------------------------------------------------------- */
/* log rendering                                                     */
/* ---------------------------------------------------------------- */

/* rAF-coalesced autoscroll (#106 O7): reading scrollHeight after every
   append forces a synchronous layout — the WS-reconnect replay of the log
   buffer was one reflow PER line inside a single frame. One queued scroll
   per frame reads the final scrollHeight instead. */
let autoscrollQueued = false;
function queueAutoscroll() {
  if (autoscrollQueued || !autoscrollEl.checked) return;
  autoscrollQueued = true;
  requestAnimationFrame(() => {
    autoscrollQueued = false;
    if (autoscrollEl.checked) logEl.scrollTop = logEl.scrollHeight;
  });
}

function appendLogLine(line) {
  const div = document.createElement("div");
  if (line.startsWith("[panel]")) div.className = "panel-line";
  div.textContent = line;
  logEl.appendChild(div);
  while (logEl.children.length > MAX_DOM_LINES) logEl.removeChild(logEl.firstChild);
  if (autoscrollEl.checked) queueAutoscroll();
}

function renderLog(lines) {
  logEl.textContent = "";
  for (const line of lines) appendLogLine(line);
  logEl.scrollTop = logEl.scrollHeight;
}

/* ---------------------------------------------------------------- */
/* state / UI updates                                                */
/* ---------------------------------------------------------------- */

function setHost(online) {
  hostBadge.classList.toggle("offline", !online);
  hostBadge.title = online ? "host online" : "host unreachable";
}

function setErrorLabel(message) {
  const text = message || "";
  errorLabel.textContent = text;
  errorLabel.title = text;
  const topbar = document.querySelector(".topbar");
  if (topbar) topbar.classList.toggle("has-error", Boolean(text));
}

/* Splash (#58): hidden the moment the first state round-trip lands — REST
   probe or WS init — and on the offline path too, so a dead host surfaces
   its error instead of spinning. A CSS 10s safety net covers broken JS. */
function hideSplash() {
  const s = $("splash");
  if (!s || s.classList.contains("done")) return;
  s.classList.add("done");
  setTimeout(() => s.remove(), 600);
}

function applyState(state) {
  hideSplash();
  Dashboard.syncRunning(state); // dashboard card follows the running preset
  // (#127) a payload without a known state value (malformed WS event, old
  // shell in cache) used to render the literal "undefined" badge with all
  // action buttons enabled — keep the last known state instead
  if (!STATE_LABELS[state.state]) state = { ...state, state: serverState };
  serverState = state.state;
  const label = STATE_LABELS[serverState];
  statusText.textContent = label;
  badge.className = `badge badge-${serverState}`;
  setErrorLabel(state.error || "");
  if (state.version) lastVersion = state.version;
  versionLabel.textContent = state.version ? `llama-server ${state.version}` : "";

  const running = serverState === "running" || serverState === "external";
  const starting = serverState === "starting" || serverState === "restarting";
  btnStart.disabled = busy || running || starting;
  btnStop.disabled = busy || serverState === "stopped" || starting;
  btnRestart.disabled = busy || starting || serverState === "stopped";
  // (#185) after the #127 malformed-state fixup above, so state.state is
  // always a known label here
  Dashboard.syncServerUI(state);
  RouterCard.sync(state); // router card follows the running server (#196 p2)
}

async function refreshState() {
  const my = ++stateGeneration;
  try {
    const data = await API.get("/api/state", 5000); // lightweight probe: fail fast to "offline"
    if (my !== stateGeneration) return { ok: false, auth: "stale", stale: true };
    if (!data || typeof data !== "object" || Array.isArray(data) || data.ok === false) {
      const err = new Error((data && data.error) || "panel returned an invalid state response");
      err.invalidState = true;
      err.data = data;
      throw err;
    }
    const state = API.expectObject(data);
    applyState(state);
    setHost(true);
    hostWasOnline = true;
    return { ok: true, auth: "ok", state };
  } catch (e) {
    if (my !== stateGeneration || (e && e.staleCredential)) {
      return { ok: false, auth: "stale", stale: true, error: e };
    }
    hideSplash(); // unreachable or locked: show the panel + its error, no spin
    // (#127) the token gate answers 401 (api.js throws an unauthorized
    // error): the panel host IS reachable, it just wants a token — saying
    // "can't reach" would be wrong, and the old code rendered the 401
    // envelope as data: badge "undefined", buttons enabled
    if (e && e.unauthorized) {
      statusText.textContent = "locked";
      badge.className = "badge badge-error";
      setErrorLabel("panel token required — reload the page to enter it");
      setHost(true);
      btnStart.disabled = btnStop.disabled = btnRestart.disabled = true;
      return { ok: false, auth: "unauthorized", error: e };
    }
    if (e && e.invalidState) {
      // The host answered, but its payload is not a state object.  Keep the
      // last known server state rather than rendering an error envelope as
      // one, and do not misreport the host as unreachable.
      statusText.textContent = "error";
      badge.className = "badge badge-error";
      setErrorLabel(e.message);
      setHost(true);
      btnStart.disabled = btnStop.disabled = btnRestart.disabled = true;
      return { ok: false, auth: "invalid", error: e };
    }
    statusText.textContent = "offline";
    badge.className = "badge badge-error";
    setErrorLabel("");
    setHost(false);
    if (hostWasOnline) { // (#77) the badge alone is easy to miss — say it once
      hostWasOnline = false;
      UI.toast("can't reach the panel — retrying every 10 s", "err");
    }
    // unknown server state = unknown action validity (#127)
    btnStart.disabled = btnStop.disabled = btnRestart.disabled = true;
    return { ok: false, auth: "offline", error: e };
  }
}

function setBusy(b) {
  busy = b;
  btnStart.disabled = b || btnStart.disabled;
  btnStop.disabled = b || btnStop.disabled;
  btnRestart.disabled = b || btnRestart.disabled;
  if (!b) {
    // only carry the version while a server is actually up — after a stop
    // the label must stay empty (there is no running version to show)
    const alive = serverState === "running" || serverState === "external" ||
      serverState === "starting" || serverState === "restarting";
    applyState({ state: serverState, error: errorLabel.textContent, version: alive ? lastVersion : "" });
  }
}

/* ---------------------------------------------------------------- */
/* actions (preset-driven)                                           */
/* ---------------------------------------------------------------- */

function selectedPresetId() {
  return Dashboard.selectedId;
}

function requirePreset() {
  if (!selectedPresetId()) {
    UI.toast("create a preset first (Presets page)", "err");
    showPage("presets");
    return false;
  }
  return true;
}

async function doStart() {
  if (!requirePreset()) return;
  setBusy(true);
  try {
    const res = await API.post("/api/server/start", { preset_id: selectedPresetId() }, 90000);
    if (res.warnings && res.warnings.length) {
      showPage("dashboard");
      Dashboard.showLaunchResult(res);
    }
    if (!res.ok) {
      appendLogLine(`[panel] start failed: ${res.errors ? res.errors.join("; ") : res.error}`);
      applyState({ state: "error", error: res.error || (res.errors || []).join("; "), version: lastVersion });
    }
  } catch (e) {
    appendLogLine(`[panel] start failed: ${e}`);
  } finally {
    setBusy(false);
    refreshState();
    Dashboard.refreshPresets();
  }
}

async function doStop() {
  setBusy(true);
  try {
    await API.post("/api/server/stop", undefined, 60000);
  } catch (e) {
    appendLogLine(`[panel] stop failed: ${e}`);
  } finally {
    setBusy(false);
    refreshState();
  }
}

async function doRestart() {
  if (!requirePreset()) return;
  setBusy(true);
  try {
    const res = await API.post("/api/server/restart", { preset_id: selectedPresetId() }, 90000);
    if (res.warnings && res.warnings.length) {
      showPage("dashboard");
      Dashboard.showLaunchResult(res);
    }
    if (!res.ok) appendLogLine(`[panel] restart failed: ${res.error || (res.errors || []).join("; ")}`);
  } catch (e) {
    appendLogLine(`[panel] restart failed: ${e}`);
  } finally {
    setBusy(false);
    refreshState();
    Dashboard.refreshPresets();
  }
}

/* ---------------------------------------------------------------- */
/* websocket                                                         */
/* ---------------------------------------------------------------- */

API.connect("/ws/logs", (event) => {
  if (event.type === "init") {
    renderLog(event.lines || []);
    stateGeneration += 1; // a newer WS state supersedes an in-flight REST poll
    applyState(event.state || {});
    setHost(true);
    // (re)connect after an outage: the server may have moved while we were
    // away — re-pull the REST-loaded lists so cards aren't stale/empty (#57)
    Dashboard.refreshPresets();
    if (!$("page-models").classList.contains("hidden")) Models.refresh();
  } else if (event.type === "log") {
    appendLogLine(event.line);
  } else if (event.type === "state") {
    stateGeneration += 1; // do not let an older REST response overwrite it
    applyState(event);
    if (!$("page-generation").classList.contains("hidden")) Generation.refresh();
  } else if (event.type === "metrics") {
    Metrics.update(event.data);
  } else if (event.type === "router.event") {
    RouterCard.onEvent(event.data || {});
  } else if (event.type === "update.available") {
    Update.maybeShow(event.data);
  } else if (event.type === "llama.update.available" ||
             event.type === "llama.update.progress" ||
             event.type === "llama.update.downloaded" ||
             event.type === "llama.update.failed") {
    Backend.onWs(event);
  }
});

/* ---------------------------------------------------------------- */
/* wiring                                                            */
/* ---------------------------------------------------------------- */

btnStart.addEventListener("click", doStart);
btnStop.addEventListener("click", doStop);
btnRestart.addEventListener("click", doRestart);

$("btn-toggle-log").addEventListener("click", () => {
  const card = $("btn-toggle-log").closest(".log-card");
  const collapsed = card.classList.toggle("collapsed");
  $("btn-toggle-log").textContent = collapsed ? "Show" : "Hide";
});

$("btn-copy-log").addEventListener("click", async () => {
  const lines = logEl.children.length;
  if (!lines) { UI.toast("log is empty", "err"); return; }
  const ok = await UI.copyText(logEl.innerText);
  UI.toast(ok ? `copied ${lines} log lines` : "clipboard copy failed", ok ? "ok" : "err");
});

Dashboard.init();
RouterCard.init();
Models.init();
Generation.init();
Presets.init();
Settings.init();
Backend.init();
Analytics.init();
Metrics.init();
Update.init();

refreshState();
setInterval(refreshState, 10000);
