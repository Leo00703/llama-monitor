/* llama-monitor service worker — PWA installability + offline shell.
 *
 * Strategy: network-first for everything on this origin, cache fallback —
 * but the network fetch is BOUNDED by a timeout. Unbounded is what froze
 * navigation (#57): while the panel is busy (e.g. mid-generation on a
 * saturated machine) a slow GET / kept the browser on the old page with
 * the loading bar and nothing interactive, because this fetch never
 * settled. With a bound, navigation always commits in a few seconds;
 * when the network is just slow, the cached shell loads and the app's
 * own REST/WS re-sync fills in the live data as it arrives.
 *
 * The cache is only a fallback (airplane mode / flaky LAN), never a
 * source of truth — so a panel update is picked up on the next load and
 * the installed app can never be stuck on stale JS.
 *
 * /api/*, /ws*, /v1/* and /proxy/* are NEVER touched by the service worker:
 * live data (health, metrics, logs, proxied inference) always goes to
 * the network, and the app's own WS auto-reconnect handles outages.
 */
"use strict";

/* Bump the version whenever the shell must be re-cached from scratch.
   v2 (#58 era): the v1 cache could hold a MIXED shell (new index.html + old
   js/css after a deploy, since the browser disk cache had no explicit
   Cache-Control). The backend now sends no-cache on shell files; this bump
   wipes any stale v1 cache that is already out there.
   v3 (#77): the v2 precache was all-or-nothing and unbounded — one failed
   `cache.addAll` fetch (busy host, flaky link) rejected the whole install
   and the device was left WITHOUT any of the timeout bounds above.
    v4 (#105): manifest.webmanifest was served immutable for a year, so a
    PWA's cached manifest never revalidated; the backend now sends it
    no-cache — this bump wipes caches still holding the old entry.
     v5 (#184/#185): preset form gains the --lazy-mode field + load-mode
     "auto", the dashboard gains the Chat UI button — wipes precaches still
     holding the old shell.
     v6/v7 (#187/#189): port defaults + the dflash2/lilicorr spec types.
     v8 (#198): the KV cache type selects drop the invalid q8_1/i8 options
     (llama-server aborts on them) for the verified set.
     v9 (#190): the preset form gains the draft-model resource controls
     (--spec-draft-ngl / -device / -type-k/v / -sampling / -n-ubatch).
     v10 (#191): the preset form gains the MoE offload + expert-cache
     fields (--cpu-moe / --n-cpu-ffn / --moe-cache-*).
     v11 (#192): the preset form gains the --fit tuning fields
     (--fit-ctx / --fit-target).
     v12 (#193): the preset form gains the Reasoning / thinking fieldset
     (--reasoning / -effort / -budget / -budget-message / -format).
     v13 (#197): the preset form gains the LoRA adapter fields
     (--lora / --lora-init-without-apply). */
const CACHE = "llama-monitor-v13";
const SHELL = [
  "/",
  "/css/style.css",
  "/manifest.webmanifest",
  "/favicon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/fonts/geist-mono-latin.woff2",
  /* every script — the offline shell must boot the app, not just the HTML */
  "/js/api.js",
  "/js/ui.js",
  "/js/metrics.js",
  "/js/pages/dashboard.js",
  "/js/pages/models.js",
  "/js/pages/generation.js",
  "/js/pages/presets.js",
  "/js/pages/settings.js",
  "/js/pages/analytics.js",
  "/js/backend.js",
  "/js/update.js",
  "/js/app.js",
];

/* Precache every entry independently, each bounded by a timeout. A single
   failed entry (busy host mid-inference, flaky link) must never reject the
   install — an uninstalled SW leaves the page with NO bounds at all, which
   is what froze navigation on the phone (#77). Missing entries fill in via
   the fetch handler's `cache.put` on the first real visit. */
const PRECACHE_TIMEOUT = 8000;

async function precache(cache) {
  await Promise.allSettled(
    SHELL.map(async (url) => {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), PRECACHE_TIMEOUT);
      try {
        const res = await fetch(url, { signal: ctrl.signal });
        if (res.ok) await cache.put(url, res);
      } catch (_) { /* keep going — one entry failing is not fatal */ }
      finally { clearTimeout(t); }
    })
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => precache(cache)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

/* Hard bounds on how long we wait for the network before the cache wins.
   Navigation gets a bit more grace than sub-resources. */
const NAV_TIMEOUT = 4000;
const RES_TIMEOUT = 3000;

function timedFetch(req, ms, init) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), ms);
  return fetch(req, { ...init, signal: ctrl.signal }).finally(() => clearTimeout(t));
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const p = url.pathname;
  if (p.startsWith("/api/") || p.startsWith("/ws") || p.startsWith("/v1/") || p.startsWith("/proxy/")) return;

  const timeout = req.mode === "navigate" ? NAV_TIMEOUT : RES_TIMEOUT;
  // Shell files must never be served stale from the browser's HTTP disk
  // cache (heuristic freshness): revalidate on every load — an etag
  // round-trip that is free on a LAN. Offline the revalidation fails and
  // the SW cache below wins, exactly as before.
  const cacheMode = req.mode === "navigate" ? { cache: "reload" } : { cache: "no-cache" };
  event.respondWith(
    timedFetch(req, timeout, cacheMode)
      .then((res) => {
        if (res.ok) {
          const clone = res.clone();
          caches.open(CACHE).then((cache) => cache.put(req, clone));
        }
        return res;
      })
      .catch(async () => {
        const hit = await caches.match(req);
        if (hit) return hit;
        if (req.mode === "navigate") return caches.match("/");
        return Response.error();
      })
  );
});
