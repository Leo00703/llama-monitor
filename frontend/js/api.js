"use strict";

/* Every request is timeout-bounded (default 20 s): an unbounded fetch is
   what turned a busy/slow panel into a frozen, unresponsive page (#57).
   Slow-by-design endpoints pass a longer timeout explicitly. */
const API_TIMEOUT = 20000;

/* Optional panel token (#92): stored once entered after the first 401,
   sent as X-Panel-Token on every call and as ?token= on the WebSocket
   (a browser WebSocket cannot set headers). */
const TOKEN_KEY = "lm.panel.token";

function panelToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (_) { return ""; }
}

function authHeaders(base) {
  const headers = { ...(base || {}) };
  const t = panelToken();
  if (t) headers["X-Panel-Token"] = t;
  return headers;
}

/* (#127) Remember a dismissed token prompt for the rest of the page
   session: /api/state polls every 10 s, and without this the dismissed
   dialog re-fired forever ("close this dialog to keep browsing
   read-only" actually has to mean that). Re-armed by any non-401
   response — the panel answering without the gate means a token is
   available (or no longer needed) again. */
let tokenPromptDismissed = false;

function unauthorizedError(path) {
  const err = new Error(`401 unauthorized — panel token required (${path})`);
  err.unauthorized = true; // refreshState shows "locked" instead of "offline"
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

function request(path, init = {}, timeout = API_TIMEOUT, retried = false) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeout);
  return fetch(path, { ...init, headers: authHeaders(init.headers), signal: ctrl.signal })
    .then((res) => {
      if (res.status === 401) {
        // Never resolve the token gate's {"ok": false, ...} body as if it
        // were data (#127): callers rendered it (literal "undefined" status
        // badge, enabled buttons) or ran .map() on it. Throw so their
        // existing error paths take over.
        if (!retried && !tokenPromptDismissed) {
          const typed = window.prompt(
            "This panel is token-protected (#92).\n\nEnter the panel token " +
            "(Settings → Panel token) or close this dialog to keep browsing read-only:");
          if (typed !== null && typed.trim()) {
            try { localStorage.setItem(TOKEN_KEY, typed.trim()); } catch (_) { /* private mode */ }
            return request(path, init, timeout, true);
          }
          tokenPromptDismissed = true; // closed / empty — stop interrupting this session
        }
        throw unauthorizedError(path);
      }
      tokenPromptDismissed = false; // gate answered (authorized or open): re-arm the prompt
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
    const t = setTimeout(() => ctrl.abort(), timeout);
    try {
      const res = await fetch(path, { headers: authHeaders({ Accept: "*/*" }), signal: ctrl.signal });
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
    let openedAt = 0;

    // A 1008 can mean that the token was rotated or rejected. Let the normal
    // REST 401 path ask for a replacement credential, then reconnect only
    // when the stored credential changes; never retry a known-bad token in a
    // tight loop. The timer also notices a token saved from Settings later.
    function retryWithCredential(rejectedToken) {
      if (closed) return;
      if (timer) { clearTimeout(timer); timer = null; }
      if (panelToken() !== rejectedToken) {
        delay = 1500;
        timer = setTimeout(open, 0);
        return;
      }
      timer = setTimeout(() => retryWithCredential(rejectedToken), delay);
      delay = Math.min(delay * 2, 30000);
    }

    function refreshCredential() {
      if (typeof refreshState === "function") return refreshState();
      // Standalone embedders may not load the app shell's REST state poller.
      // Offer the same credential-entry escape hatch without changing the
      // normal app path (which already handles 401 and prompt dismissal).
      if (typeof window !== "undefined" && typeof window.prompt === "function") {
        const typed = window.prompt("The panel rejected this WebSocket credential.\n\nEnter a new panel token, or close this dialog:");
        if (typed !== null) {
          try {
            if (typed.trim()) localStorage.setItem(TOKEN_KEY, typed.trim());
            else localStorage.removeItem(TOKEN_KEY);
          } catch (_) { /* private mode */ }
        }
      }
      return null;
    }

    function open() {
      if (closed) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const tok = panelToken();
      openedAt = 0;
      ws = new WebSocket(`${proto}://${location.host}${path}${tok ? `?token=${encodeURIComponent(tok)}` : ""}`);
      ws.onopen = () => { openedAt = Date.now(); };
      ws.onmessage = (e) => {
        let event;
        try { event = JSON.parse(e.data); } catch (_) { return; }
        if (!event || typeof event !== "object") return;
        try { onEvent(event); } catch (err) { console.error("WebSocket event handler failed", err); }
      };
      ws.onclose = (event) => {
        ws = null;
        if (!closed) {
          // Only a connection that stayed up for a while resets backoff;
          // accept-then-close loops must not get a fresh 1.5 s delay each time.
          if (openedAt && Date.now() - openedAt >= 5000) delay = 1500;
          // 1008 is an authentication/origin rejection, not a transient
          // network failure. Use the REST credential prompt and wait for a
          // changed token rather than permanently disabling the socket or
          // retrying the same rejected credential indefinitely.
          if (event.code === 1008) {
            if (timer) { clearTimeout(timer); timer = null; }
            try {
              Promise.resolve(refreshCredential())
                .then(() => retryWithCredential(tok), () => retryWithCredential(tok));
            } catch (_) {
              retryWithCredential(tok);
            }
            return;
          }
          timer = setTimeout(open, delay);
          delay = Math.min(delay * 2, 30000);
        }
      };
      ws.onerror = () => { if (ws) ws.close(); };
    }

    open();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      if (ws) ws.close();
    };
  },
};
