"use strict";

/* Every request is timeout-bounded (default 20 s): an unbounded fetch is
   what turned a busy/slow panel into a frozen, unresponsive page (#57).
   Slow-by-design endpoints pass a longer timeout explicitly. */
const API_TIMEOUT = 20000;

/* Optional panel token (#92): stored once entered after the first 401,
   sent as X-Panel-Token on every call and as ?token= on the WebSocket
   (a browser WebSocket cannot set headers). */
const TOKEN_KEY = "lm.panel.token";

/* The panel can be mounted below an ASGI root_path.  The script URL is the
   most reliable source for that prefix; the document URL is a fallback for
   embedders which inline or relocate this file. */
const API_ROOT_PATH = (() => {
  const fromPathname = (pathname) => {
    if (pathname.endsWith("/index.html")) return pathname.slice(0, -"/index.html".length);
    if (pathname.endsWith("/")) return pathname.slice(0, -1);
    const last = pathname.slice(pathname.lastIndexOf("/") + 1);
    if (!last.includes(".")) return pathname;
    return pathname.slice(0, pathname.lastIndexOf("/") + 1).replace(/\/$/, "");
  };
  try {
    if (typeof document !== "undefined" && document.currentScript && document.currentScript.src) {
      const scriptUrl = new URL(document.currentScript.src, location.href);
      const marker = "/js/api.js";
      if (scriptUrl.pathname.endsWith(marker)) {
        return scriptUrl.pathname.slice(0, -marker.length);
      }
    }
    let pathname = "";
    if (typeof document !== "undefined" && document.baseURI) {
      pathname = new URL(document.baseURI, location.href).pathname;
    } else if (typeof location !== "undefined") {
      pathname = location.pathname || "";
    }
    if (pathname) return fromPathname(pathname);
  } catch (_) { /* use the origin-root fallback */ }
  return "";
})();

function panelUrl(path) {
  const value = String(path || "");
  if (!value.startsWith("/") || !API_ROOT_PATH) return value;
  return `${API_ROOT_PATH}${value}`;
}

function panelToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (_) { return ""; }
}

function authHeaders(base, credential = panelToken()) {
  const headers = { ...(base || {}) };
  if (credential) headers["X-Panel-Token"] = credential;
  return headers;
}

/* (#127) Remember a dismissed token prompt for the rest of the page
   session: /api/state polls every 10 s, and without this the dismissed
   dialog re-fired forever ("close this dialog to keep browsing
   read-only" actually has to mean that). Re-armed by any non-401
   response — the panel answering without the gate means a token is
   available (or no longer needed) again. */
let tokenPromptDismissed = false;
let tokenPromptCredential = "";

function unauthorizedError(path, credential = panelToken(), staleCredential = false) {
  const err = new Error(`401 unauthorized — panel token required (${path})`);
  err.unauthorized = true; // refreshState shows "locked" instead of "offline"
  err.auth = "unauthorized";
  err.credential = credential;
  err.staleCredential = staleCredential;
  return err;
}

/* A response is parsed as JSON when it is valid JSON (regardless of HTTP
   status — the token gate, request guard and proxy all return
   {"ok": false, "error": ...} on non-2xx and callers read that body); a
   non-JSON body (plain-text 500, reverse-proxy HTML error page, captive
   portal) becomes a clear "HTTP <code> <path>" error instead of the cryptic
   "Unexpected token '<'" SyntaxError from res.json() (#105). */
async function parseBody(res, path) {
  const text = await res.text();
  if (!text) {
    if (res.ok) return {};
    throw new Error(`HTTP ${res.status} ${res.statusText || ""} — empty response (${path})`.trim());
  }
  try {
    return JSON.parse(text);
  } catch (_) {
    const snippet = text.trim().slice(0, 120).replace(/\s+/g, " ");
    throw new Error(`HTTP ${res.status} ${res.statusText || ""} on ${path}: ${snippet}`.trim());
  }
}

function request(path, init = {}, timeout = API_TIMEOUT, retried = false, credential = panelToken()) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeout);
  // Bind the whole attempt to the credential it actually sent.  In
  // particular, a late 401 from an old request must not prompt over (or
  // retry with) a credential which Settings has since replaced.
  return fetch(panelUrl(path), { ...init, headers: authHeaders(init.headers, credential), signal: ctrl.signal })
    .then((res) => {
      if (res.status === 401) {
        const staleCredential = panelToken() !== credential;
        const suppressed = tokenPromptDismissed && tokenPromptCredential === credential;
        // Never resolve the token gate's {"ok": false, ...} body as if it
        // were data (#127): callers rendered it (literal "undefined" status
        // badge, enabled buttons) or ran .map() on it. Throw so their
        // existing error paths take over.
        if (!staleCredential && retried) {
          // A replacement credential which was itself rejected is known-bad;
          // suppress another prompt until the credential changes or a
          // non-401 response re-arms it.
          tokenPromptDismissed = true;
          tokenPromptCredential = credential;
        }
        if (!staleCredential && !retried && !suppressed) {
          const typed = window.prompt(
            "This panel is token-protected (#92).\n\nEnter the panel token " +
            "(Settings → Panel token) or close this dialog to keep browsing read-only:");
          if (panelToken() !== credential) {
            throw unauthorizedError(path, credential, true);
          }
          if (typed !== null && typed.trim()) {
            const nextCredential = typed.trim();
            try { localStorage.setItem(TOKEN_KEY, nextCredential); } catch (_) { /* private mode */ }
            tokenPromptDismissed = false;
            return request(path, init, timeout, true, nextCredential);
          }
          tokenPromptDismissed = true; // closed / empty — stop interrupting this session
        }
        throw unauthorizedError(path, credential, staleCredential);
      }
      if (panelToken() === credential) {
        tokenPromptDismissed = false; // gate answered (authorized or open): re-arm the prompt
      }
      return parseBody(res, path);
    })
    .finally(() => clearTimeout(t));
}

function expectObject(data) {
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error("panel returned an invalid JSON object");
  }
  if (data.ok === false) {
    const err = new Error(data.error || "panel request failed");
    err.data = data;
    throw err;
  }
  return data;
}

const API = {
  expectObject,
  get: (path, timeout) => request(path, { headers: { Accept: "application/json" } }, timeout),
  getWithCredential: (path, credential, timeout) =>
    request(path, { headers: { Accept: "application/json" } }, timeout, false, credential),

  post(path, body, timeout) {
    return request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    }, timeout);
  },

  put(path, body, timeout) {
    return request(path, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }, timeout);
  },

  del: (path, timeout) => request(path, { method: "DELETE" }, timeout),

  /* File download (#128): window.location navigation cannot carry the
     X-Panel-Token header, so a token-protected panel rendered the 401 JSON
     as a page and never downloaded. Fetch through authHeaders() (same token
     as every API call) into a Blob, then trigger a "save as" via an object
     URL. Errors (401 JSON, 400 bad range, ...) reject so callers can toast. */
  async download(path, timeout = API_TIMEOUT) {
    const ctrl = new AbortController();
    const credential = panelToken();
    const t = setTimeout(() => ctrl.abort(), timeout);
    try {
      const res = await fetch(panelUrl(path), {
        headers: authHeaders({ Accept: "*/*" }, credential), signal: ctrl.signal,
      });
      if (res.status === 401) {
        throw unauthorizedError(path, credential, panelToken() !== credential);
      }
      if (!res.ok) {
        let msg = `HTTP ${res.status}`;
        try { const j = await res.json(); if (j && j.error) msg = j.error; } catch (_) { /* non-JSON */ }
        throw new Error(msg);
      }
      // Keep the abort signal alive through body consumption: headers can
      // arrive while a slow CSV or error body is still streaming.
      const blob = await res.blob();
      const cd = res.headers.get("Content-Disposition") || "";
      const m = /filename="?([^";]+)"?/i.exec(cd);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = m ? m[1] : "download";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      clearTimeout(t);
    }
  },

  /**
   * Connect to a WebSocket with automatic reconnect.
   * @param {string} path e.g. "/ws/logs"
   * @param {(event: object) => void} onEvent
   * @returns {() => void} disconnect function
   */
  connect(path, onEvent) {
    let ws = null;
    let closed = false;
    let timer = null;
    let delay = 1500; // backoff after repeated failures (server down, device sleep)
    let generation = 0;
    let authGeneration = 0;

    function currentGeneration(my) {
      return !closed && my === generation;
    }

    function currentSocket(socket, my) {
      return currentGeneration(my) && ws === socket;
    }

    function schedule(fn, ms, my = generation) {
      if (!currentGeneration(my)) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        timer = null;
        if (currentGeneration(my)) fn();
      }, ms);
    }

    function removeCredential(expected) {
      if (panelToken() !== expected) return false;
      try { localStorage.removeItem(TOKEN_KEY); } catch (_) { /* private mode */ }
      return true;
    }

    function normalizeAuthOutcome(outcome) {
      if (outcome === true) return { ok: true, auth: "ok" };
      if (outcome && typeof outcome === "object") {
        return { ...outcome, ok: outcome.ok === true,
          auth: outcome.auth || (outcome.ok ? "ok" : "unknown") };
      }
      return { ok: false, auth: "unauthorized" };
    }

    function probeConfig(rejectedToken) {
      let pending;
      try {
        pending = typeof API.getWithCredential === "function"
          ? API.getWithCredential("/api/config", rejectedToken)
          : API.get("/api/config");
      } catch (e) {
        return Promise.resolve({ ok: false, auth: "offline", error: e });
      }
      return Promise.resolve(pending).then((cfg) => {
        if (!cfg || typeof cfg !== "object" || Array.isArray(cfg) || cfg.ok === false
            || !cfg.panel || typeof cfg.panel.token !== "string") {
          return { ok: false, auth: "unknown" };
        }
        if (!cfg.panel.token) {
          // A successful config read with an empty server token proves that
          // authentication was removed.  Do not leave the old browser
          // credential behind to reject a future re-enabled gate.  An
          // untagged 1008 with no credential is not an auth-rotation signal.
          const wasCurrent = panelToken() === rejectedToken;
          if (rejectedToken && wasCurrent) {
            removeCredential(rejectedToken);
            return { ok: true, auth: "cleared" };
          }
          return { ok: true, auth: wasCurrent ? "ok" : "changed" };
        }
        return { ok: true, auth: panelToken() === rejectedToken ? "ok" : "changed" };
      }, (e) => ({
        ok: false,
        auth: e && e.unauthorized ? (e.staleCredential ? "stale" : "unauthorized") : "offline",
        error: e,
      }));
    }

    function refreshCredential(rejectedToken) {
      const my = ++authGeneration;
      const finish = (outcome) => {
        if (closed || my !== authGeneration) return { ok: false, auth: "stale" };
        const normalized = normalizeAuthOutcome(outcome);
        if (normalized.auth === "cleared") return { ok: true, auth: "cleared" };
        if (panelToken() !== rejectedToken) return { ok: true, auth: "changed" };
        return normalized;
      };
      if (typeof refreshState === "function") {
        let pending;
        try { pending = refreshState(); } catch (e) { pending = Promise.reject(e); }
        return Promise.resolve(pending).then((outcome) => {
          const normalized = normalizeAuthOutcome(outcome);
          if (!normalized.ok) return finish(normalized);
          if (rejectedToken && (normalized.auth === "open" || normalized.auth === "unauthenticated")) {
            if (panelToken() === rejectedToken) removeCredential(rejectedToken);
            return finish({ ok: true, auth: "cleared" });
          }
          if (panelToken() !== rejectedToken) return finish({ ok: true, auth: "changed" });
          // A state response can succeed either because the rejected token is
          // still valid or because the server removed authentication.  The
          // config read distinguishes those cases and is bound to the same
          // credential as the rejected socket.
          return probeConfig(rejectedToken).then(finish, (e) =>
            finish({ ok: false, auth: "offline", error: e }));
        }, (e) => finish({ ok: false, auth: "offline", error: e }));
      }
      // Standalone embedders may not load the app shell's REST state poller.
      if (typeof window !== "undefined" && typeof window.prompt === "function") {
        const typed = window.prompt("The panel rejected this WebSocket credential.\n\nEnter a new panel token, or close this dialog:");
        if (typed !== null) {
          try {
            if (typed.trim()) localStorage.setItem(TOKEN_KEY, typed.trim());
            else localStorage.removeItem(TOKEN_KEY);
          } catch (_) { /* private mode */ }
        }
      }
      const current = panelToken();
      return current === rejectedToken
        ? { ok: false, auth: "unauthorized" }
        : { ok: true, auth: current ? "changed" : "cleared" };
    }

    function retryWithCredential(rejectedToken, outcome, my) {
      if (!currentGeneration(my)) return;
      const normalized = normalizeAuthOutcome(outcome);
      const changed = panelToken() !== rejectedToken;
      if (changed || ["changed", "cleared", "open", "unauthenticated"].includes(normalized.auth)) {
        delay = 1500;
        schedule(open, 0, my);
        return;
      }
      // "ok" means the credential was accepted by REST but the socket was
      // rejected (often an origin/transport policy).  Back off before one
      // reconnect instead of spinning.  Other outcomes re-probe: a later
      // token save or server-side auth removal must still be noticed.
      const reconnect = normalized.ok && normalized.auth === "ok";
      schedule(() => {
        if (!currentGeneration(my)) return;
        if (panelToken() !== rejectedToken || reconnect) {
          delay = reconnect ? delay : 1500;
          open();
          return;
        }
        let pending;
        try { pending = refreshCredential(rejectedToken); } catch (e) { pending = Promise.reject(e); }
        Promise.resolve(pending).then((next) =>
          retryWithCredential(rejectedToken, next, my), () =>
          retryWithCredential(rejectedToken, { ok: false, auth: "offline" }, my));
      }, delay, my);
      delay = Math.min(delay * 2, 30000);
    }

    function open() {
      if (closed) return;
      if (timer) { clearTimeout(timer); timer = null; }
      const my = ++generation;
      const previous = ws;
      ws = null;
      if (previous) {
        try { previous.close(); } catch (_) { /* already closed */ }
      }
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const tok = panelToken();
      const base = `${proto}://${location.host}${panelUrl(path)}`;
      const url = base + (tok ? `${base.includes("?") ? "&" : "?"}token=${encodeURIComponent(tok)}` : "");
      let socket;
      try { socket = new WebSocket(url); } catch (_) {
        schedule(open, delay, my);
        delay = Math.min(delay * 2, 30000);
        return;
      }
      ws = socket;
      let openedAt = 0;
      socket.onopen = () => {
        if (currentSocket(socket, my)) openedAt = Date.now();
      };
      socket.onmessage = (e) => {
        if (!currentSocket(socket, my)) return;
        let event;
        try { event = JSON.parse(e.data); } catch (_) { return; }
        if (!event || typeof event !== "object" || Array.isArray(event)) return;
        if (event.type === "auth.changed") {
          // Older servers may deliver the notification before closing the
          // socket themselves.  Revoke this generation in either case.
          try { socket.close(1008, "panel credential changed"); } catch (_) { /* already closed */ }
          return;
        }
        try { onEvent(event); } catch (err) { console.error("WebSocket event handler failed", err); }
      };
      socket.onclose = (event) => {
        if (!currentSocket(socket, my)) return;
        ws = null;
        // Only a connection that stayed up for a while resets backoff;
        // accept-then-close loops must not get a fresh 1.5 s delay each time.
        if (openedAt && Date.now() - openedAt >= 5000) delay = 1500;
        if (event && event.code === 1008) {
          let pending;
          try { pending = refreshCredential(tok); } catch (e) { pending = Promise.reject(e); }
          Promise.resolve(pending).then((outcome) =>
            retryWithCredential(tok, outcome, my), () =>
            retryWithCredential(tok, { ok: false, auth: "offline" }, my));
          return;
        }
        schedule(open, delay, my);
        delay = Math.min(delay * 2, 30000);
      };
      socket.onerror = () => {
        if (!currentSocket(socket, my)) return;
        try { socket.close(); } catch (_) { /* already closed */ }
      };
    }

    open();
    return () => {
      closed = true;
      generation += 1;
      authGeneration += 1;
      if (timer) { clearTimeout(timer); timer = null; }
      const socket = ws;
      ws = null;
      if (socket) {
        try { socket.close(); } catch (_) { /* already closed */ }
      }
    };
  },
};
