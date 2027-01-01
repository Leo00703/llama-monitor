"""FastAPI application: REST API, WebSockets, static frontend serving."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import secrets
import shutil
import socket
import threading
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, quote, urlparse

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field, ValidationError

import httpx

from .analytics import (
    AnalyticsStore,
    BUCKETS,
    LiveLogStats,
    PowerSampler,
    PrintTimingTracker,
    RANGES,
)
from .config import (
    DATA_DIR,
    PRESETS_DIR,
    AppConfig,
    LlamaBackendPending,
    LlamaBackendSettings,
    load_config,
    save_config,
    validate_local_host,
)
from . import backend_update
from .browse import browse_directory, validate_paths
from .flags import build_args, parse_help, validate_settings
from .metrics import MetricsCollector, run_nvidia_smi
from .models import list_models
from .process import LlamaServerManager, WS_INIT_LOG_LIMIT
from .presets import PresetStore
from .proxy import (
    INJECT_PATHS,
    ProxyOffline,
    ProxyResponseTooLarge,
    ServerProxy,
    read_bounded_bytes,
)
from .schema import LaunchSettings, Preset, SPEC_TYPES
from . import update as app_update

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
log = logging.getLogger("llama-monitor")

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
METRICS_INTERVAL = 1.5

# Shell files (html/js/css) must ALWAYS revalidate (etag) — never served
# stale from the browser's disk cache. Without explicit Cache-Control Chrome
# applies heuristic freshness and, after a deploy, can serve the NEW index.html
# together with OLD js/css (mixed shell: new markup the old scripts don't
# know about — e.g. the loading screen stranded on screen, #58). Fonts/icons
# are content-stable and safe to cache hard; the SW cache version bump
# covers the offline shell.
class _CacheAwareStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        ctype = response.headers.get("content-type", "")
        # key on content-type: the "/" navigation resolves to index.html
        # with no extension in the request path. .webmanifest must revalidate
        # too — a year-immutable manifest means manifest edits never reach
        # installed PWAs (#105). sw.js is .js, already no-cache.
        if (ctype.startswith("text/html")
                or path.lower().endswith((".js", ".css", ".webmanifest"))):
            response.headers["cache-control"] = "no-cache"
        else:
            response.headers["cache-control"] = "public, max-age=31536000, immutable"
        return response

# Set by the tray launcher (set_restart_hook) to relaunch the app after an
# update is pulled. None in dev/uvicorn mode: the pull still works, the
# restart is reported as manual. Called with deferred=True when the
# bootstrap bat (not the hook) performs the relaunch — the hook must then
# only shut the process down.
RESTART_HOOK: Optional[Callable[..., None]] = None


def set_restart_hook(hook: Optional[Callable[..., None]]) -> None:
    global RESTART_HOOK
    RESTART_HOOK = hook


_updater_stop = threading.Event()

# See backend/process.py _spawn: unreferenced tasks can be GC'd
# mid-flight (#105).
_bg_tasks: set = set()


def _spawn(coro) -> "asyncio.Future":
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


def _update_loop(manager: LlamaServerManager, loop: asyncio.AbstractEventLoop,
                 config: AppConfig) -> None:
    """Periodically fetch the git origin and toast about new commits.

    The interval is read from the live config on every pass (settings can
    change it at runtime); 0 disables the background checks.
    """
    last_notified: Optional[str] = None
    time.sleep(15.0)  # don't slow down startup with a possibly slow fetch
    while not _updater_stop.wait(1.0):
        try:
            minutes = int(config.update_check_minutes)
        except (TypeError, ValueError):
            minutes = 0
        if minutes <= 0:
            continue
        try:
            res = app_update.check(force=True)
        except Exception:
            log.exception("background update check failed")
            res = None
        if res and res.get("repo") and res.get("behind", 0) > 0:
            latest = (res.get("latest") or {}).get("sha") or ""
            if latest and latest != last_notified:
                last_notified = latest
                loop.call_soon_threadsafe(
                    manager.broadcast, {"type": "update.available", "data": res})
        _updater_stop.wait(max(minutes, 1) * 60.0)


async def _rmtree_async(path: Path) -> None:
    """(#116) Delete a build tree (hundreds of files, up to a few GB) off
    the event loop — sync rmtree froze the panel (WS + every route) for
    seconds on the install/rollback cleanup paths."""
    await asyncio.to_thread(shutil.rmtree, path, ignore_errors=True)


async def _metrics_loop(collector: MetricsCollector, manager: LlamaServerManager,
                        power: PowerSampler, tracker: PrintTimingTracker,
                        live_log: LiveLogStats, config: AppConfig,
                        store, analytics: AnalyticsStore) -> None:
    """Poll system + inference metrics and push them to WebSocket listeners."""
    # seeded so the first tick prunes: monotonic() is uptime-based, so a
    # bare 0.0 seed would delay it on a freshly booted machine
    last_prune = time.monotonic() - 86400.0
    while True:
        await asyncio.sleep(METRICS_INTERVAL)
        # (#115) The whole tick is guarded, not just collector.snapshot():
        # store.get reads the preset JSON every tick (AV lock / concurrent
        # preset-delete can raise OSError), and the enrich/broadcast tail
        # was unguarded — one raise used to kill the loop permanently and
        # the dashboard froze on its last sample, silently. Degrading one
        # sample instead is the whole point; CancelledError still escapes.
        try:
            # failed_requests retention (#106 O2) — deliberately BEFORE the
            # listener skip: the failure backlog accumulates exactly while
            # nobody is watching (server offline, panel unattended).
            if time.monotonic() - last_prune >= 86400.0:
                last_prune = time.monotonic()
                try:
                    n = await asyncio.to_thread(analytics.prune_failed)
                    if n > 0:
                        log.info("retention: pruned %d failed request rows", n)
                except Exception:
                    log.exception("analytics retention failed")
            # Nobody is looking: skip the whole sample (nvidia-smi subprocess,
            # psutil, /metrics + /slots polling). The panel is often left
            # running unattended; energy sampling degrades to None for that
            # window, which only affects generations made without the panel UI.
            if not manager.has_listeners:
                continue
            data = await collector.snapshot(manager.current_port())
            total_w = sum(g["power_w"] for g in data.get("gpus", []) if g.get("power_w") is not None)
            # CPU package power joins the energy total where the OS exposes it
            # (Linux RAPL/AMD hwmon; None on Windows — see CpuSensors)
            cpu_w = (data.get("cpu_sensors") or {}).get("power_w")
            if cpu_w is not None:
                total_w += cpu_w
            power.add(float(data.get("ts") or time.time()), total_w if total_w > 0 else None)
            _enrich_inference(data, tracker, live_log)
            tracker.tick()
            data["usage_style"] = config.dashboard.usage_style  # live mode switch
            inf = data.get("inference")
            if inf and inf.get("n_slots"):
                # Slots the known preset wants (-1 = auto is never a mismatch).
                # The UI compares it with the running server's live slot count
                # and hints when the preset's setting has not been applied yet
                # (needs a restart).
                pid = manager.preset_id or config.active_preset_id
                preset = store.get(pid) if pid else None
                if preset is not None:
                    if preset.launch.slots > 0:
                        data["preset_slots"] = preset.launch.slots
                    # GPU-offload sanity check (#81): the preset asks for GPU
                    # layers, the model finished loading, but the startup log
                    # never reported an offload — the CUDA backend most likely
                    # failed to load (Windows: missing runtime DLLs) and every
                    # inference silently runs on the CPU. Only for servers the
                    # panel started itself (manager.preset_id): their logs are
                    # the ones we can parse.
                    if (manager.preset_id is not None
                            and preset.launch.n_gpu_layers > 0
                            and live_log.loaded_weights
                            and not live_log.gpu_offload):
                        data["gpu_offload_missing"] = True
            manager.broadcast({"type": "metrics", "data": data})
        except Exception:  # one bad tick must never freeze the dashboard forever
            log.exception("metrics tick failed (continuing)")


# A log rate older than this is stale, not live (progress lines come about
# once a second / every 3s; allow slack for a slow server).
_LIVE_LOG_STALE = 10.0

# Last live measurement shown while a request is running; kept across ticks
# until a newer one arrives so the card never clears to "—" mid-generation.
_last_live: dict = {"rc": 0, "prompt": None, "gen": None}


def _enrich_inference(data: dict, tracker: PrintTimingTracker,
                      live_log: Optional[LiveLogStats] = None) -> None:
    """Show real per-request speeds when idle; live speeds when busy.

    While a slot is busy the live gauge prefers the server's own progress
    lines from the log (newer builds print them, see LiveLogStats) — they
    are immune to /slots and /metrics shape changes — and falls back to
    /slots token progress (n_decoded / n_prompt_tokens deltas, see
    MetricsCollector), then to /metrics counter deltas for older builds.
    Recent llama.cpp updates its /metrics token counters only when a request
    completes, so the deltas are only a last resort. Once idle we show the
    exact tok/s parsed from the print_timing block of the last completed
    request (``tracker.latest``). External servers emit no log lines, so
    ``latest`` stays None and the delta values are kept. A delta of exactly 0
    (no tokens moved in the window) is not a speed measurement — it is
    nulled so the UI renders "—" instead of a misleading 0.0.
    """
    inf = data.get("inference")
    if not isinstance(inf, dict) or not inf.get("ok"):
        return
    for key in ("prompt_tps", "gen_tps"):
        if inf.get(key) == 0:
            inf[key] = None
    latest = tracker.latest
    busy = any(s.get("busy") for s in inf.get("slots") or [])
    if not busy and latest is not None:
        if latest.get("prompt_tps") is not None:
            inf["prompt_tps"] = round(latest["prompt_tps"], 2)
        if latest.get("gen_tps") is not None:
            inf["gen_tps"] = round(latest["gen_tps"], 2)
    inf["last_seq"] = latest.get("seq") if latest else None
    inf["last_prompt_tps"] = round(latest["prompt_tps"], 2) if latest and latest.get("prompt_tps") is not None else None
    inf["last_gen_tps"] = round(latest["gen_tps"], 2) if latest and latest.get("gen_tps") is not None else None
    inf["draft_proposed"] = latest.get("draft_proposed") if latest else None
    inf["draft_accepted"] = latest.get("draft_accepted") if latest else None
    if busy and live_log is not None:
        # The server's own live measurements override the /slots and
        # /metrics deltas while they are fresh.
        now = time.monotonic()
        if live_log.reset_count != _last_live["rc"]:
            # Request boundary ("stop processing" or stop/restart):
            # never carry values across requests.
            _last_live["rc"] = live_log.reset_count
            _last_live["prompt"] = None
            _last_live["gen"] = None
        if live_log.prompt_tps is not None and now - live_log.prompt_ts < _LIVE_LOG_STALE:
            _last_live["prompt"] = round(live_log.prompt_tps, 2)
            inf["prompt_tps"] = _last_live["prompt"]
        if live_log.gen_tps is not None and now - live_log.gen_ts < _LIVE_LOG_STALE:
            _last_live["gen"] = round(live_log.gen_tps, 2)
            inf["gen_tps"] = _last_live["gen"]
        # Sticky: while busy, keep the last shown value instead of
        # clearing to "—" when this tick has no fresh measurement.
        if inf.get("prompt_tps") is None and _last_live["prompt"] is not None:
            inf["prompt_tps"] = _last_live["prompt"]
        if inf.get("gen_tps") is None and _last_live["gen"] is not None:
            inf["gen_tps"] = _last_live["gen"]


class StartRequest(BaseModel):
    args: list[str] = Field(default_factory=list)
    preset_id: str = ""


class PresetRequest(BaseModel):
    # None = leave the stored name alone (PUT with only launch/generation
    # must never rename, #103); create falls back to the default name.
    name: Optional[str] = None
    launch: Optional[LaunchSettings] = None
    generation: Optional[dict[str, Any]] = None


class RouterModelRequest(BaseModel):
    # POST /api/router/load|unload body — the server-side contract is
    # {"model": <id>} (#196 phase 2)
    model: str


class RouterDownloadRequest(BaseModel):
    # POST /api/router/download body — the server-side contract is
    # {"model": <id>, "sidecars": [...]}; sidecars omitted = the server's
    # default (["mmproj"]) (#196 phase 3)
    model: str
    sidecars: Optional[list[str]] = None


def _model_from_args(args: list[str]) -> str:
    """Model path from raw launch args (-m/--model), for preset-less starts."""
    for i, a in enumerate(args):
        if a in ("-m", "--model") and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--model="):
            return a.split("=", 1)[1]
    return ""


SLOW_REQUEST_SECONDS = 5.0
MAX_PROXY_BODY_BYTES = 32 * 1024 * 1024
# Keep credential failures distinct from origin/transport rejections: the
# frontend uses 1008 to refresh a credential, while other closes reconnect.
_WS_AUTH_CLOSE_CODE = 1008
_WS_AUTH_CLOSE_REASON = "panel authentication required"
_WS_REJECT_CLOSE_CODE = 1001
# wait between scheduled llama.cpp release checks after a failed one (be_loop)
BE_CHECK_RETRY_SECONDS = 900.0


class SlowRequestLogger(BaseHTTPMiddleware):
    """Surface slow requests in the panel's own log view (#77).

    The log card is the only diagnostic visible in BOTH dev and frozen
    builds (stdout is devnull in the tray exe), so the next "panel hangs
    during inference" report should name the offending endpoint instead of
    requiring a server-side capture that the user can't see.
    """

    def __init__(self, app, manager) -> None:
        super().__init__(app)
        self.manager = manager

    async def dispatch(self, request, call_next):
        start = time.monotonic()
        response = await call_next(request)
        elapsed = time.monotonic() - start
        # /proxy/ streams generations for minutes by design
        if elapsed > SLOW_REQUEST_SECONDS and not request.url.path.startswith("/proxy/"):
            self.manager.note(
                f"[panel] slow request: {request.method} {request.url.path} took {elapsed:.1f}s"
            )
        return response


class PanelTokenGate:
    """Optional shared-secret panel auth (#92).

    Enforced only while `panel.token` is set: every /api/* (except
    /api/health), /proxy/* and /ws/* request must present the token via
    the X-Panel-Token header — or ?token= for the WebSocket, since a
    browser WebSocket cannot set headers. Pure ASGI (not
    BaseHTTPMiddleware) so the WebSocket scope can be rejected too.
    Static files stay open: they carry no data and are the bootstrap the
    token prompt needs.
    """

    def __init__(self, app, get_config) -> None:
        self.app = app
        self.get_config = get_config

    async def __call__(self, scope, receive, send) -> None:
        token = (self.get_config().panel.token or "").strip()
        if token and scope["type"] in ("http", "websocket") \
                and _protected_path(_normalized_route_path(scope)):
            if scope["type"] == "websocket":
                given = (parse_qs(scope.get("query_string", b"").decode("latin-1"))
                         .get("token") or [""])[0].encode("utf-8")
            else:
                headers = {k.lower(): v for k, v in scope.get("headers", [])}
                given = headers.get(b"x-panel-token", b"")
            # Compare BYTES (#110): compare_digest(str, str) raises TypeError
            # on any non-ASCII char — a unicode token 500'd every protected
            # request, and any non-ASCII header byte was an attacker-visible
            # 500. UTF-8 both sides: the HTTP header path yields raw wire
            # bytes (browsers send the UTF-8 encoding of the value), the WS
            # path is percent-encoded UTF-8 (encodeURIComponent), and parse_qs
            # has already decoded it back. A mismatch is a clean 401/close.
            if not secrets.compare_digest(given, token.encode("utf-8")):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close",
                                "code": _WS_AUTH_CLOSE_CODE,
                                "reason": _WS_AUTH_CLOSE_REASON})
                else:
                    body = json.dumps(
                        {"ok": False, "error": "panel token required"}).encode()
                    await send({"type": "http.response.start", "status": 401,
                                "headers": [(b"content-type", b"application/json"),
                                            (b"content-length",
                                             str(len(body)).encode())]})
                    await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def _is_loopback_host(host: str) -> bool:
    host = (host or "").strip().lower()
    if host in ("", "localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    # (#117) when the panel listens on `::`, uvicorn reports IPv4 clients as
    # IPv4-mapped IPv6 (::ffff:127.0.0.1) — still this machine, still loopback
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _protected_path(path: str) -> bool:
    """The endpoints both panel guards (token #92, host/origin #93) cover."""
    return ((path.startswith("/api/") and path != "/api/health")
            or path.startswith("/proxy/") or path.startswith("/ws/"))


def _normalized_route_path(scope) -> str:
    """Return the route-relative path, including for a prefixed ASGI root."""
    path = scope.get("path", "") or ""
    root_path = scope.get("root_path", "") or ""
    if root_path and root_path != "/":
        root = "/" + root_path.strip("/")
        if root != "/":
            if path == root:
                return "/"
            prefix = root + "/"
            if path.startswith(prefix):
                return path[len(root):] or "/"
    return path or "/"


def _split_host_port(value: str) -> tuple[str, Optional[int]]:
    """(host, port) of a Host header value; port is None when not given."""
    v = (value or "").strip().lower()
    if v.startswith("["):  # [::1]:8000
        host, _, rest = v[1:].partition("]")
        return host, (int(rest[1:]) if rest[:1] == ":" and rest[1:].isdigit() else None)
    if v.count(":") == 1:  # host:port (hostname or IPv4)
        host, _, port = v.partition(":")
        return host, (int(port) if port.isdigit() else None)
    return v, None


def _host_without_port(value: str) -> str:
    return _split_host_port(value)[0]


_DEFAULT_PORTS = {"http": 80, "ws": 80, "https": 443, "wss": 443}


class PanelRequestGuard:
    """Host + Origin request guard (#93).

    Blocks DNS rebinding (an attacker domain resolved to this machine's
    address) and cross-site abuse — CSRF on the bodyless state-changing
    POSTs and foreign-origin WebSocket subscriptions, which stream logs
    with full launch commands. The Host header must name this machine
    (loopback, an IP literal, the machine name, .local/.ts.net, or the
    configured panel host — never lock a LAN install out), and a browser
    Origin, when present, must be same-origin — host AND port: another web
    app on this machine (a dev server on localhost:5500 previewing an
    untrusted page, a second service on the same LAN address) is a
    different origin and used to pass on the hostname alone. Browsers also
    label every request with Sec-Fetch-Site; anything but same-origin /
    none (typed URL, bookmark) is refused, which covers the cross-site
    GETs that carry no Origin header at all. Non-browser clients (curl,
    the tray, OpenAI SDKs) send none of these headers and pass through.
    """

    def __init__(self, app, get_config) -> None:
        self.app = app
        self.get_config = get_config
        self.machine = {socket.gethostname().lower()}
        try:
            self.machine.add(socket.getfqdn().lower())
        except OSError:
            pass

    def _host_ok(self, host: str) -> bool:
        if not host or host in self.machine or "." not in host:
            # dotless names are LAN short names: an attacker cannot delegate
            # a single-label domain to rebind it to this machine
            return True
        if host == "localhost" or host.endswith((".localhost", ".ts.net", ".local")):
            return True
        try:  # IP literal: the route to it is already the network boundary
            ipaddress.ip_address(host)
            return True
        except ValueError:
            pass
        cfg = (self.get_config().panel.host or "").strip().lower()
        return cfg not in ("", "0.0.0.0", "::") and host == cfg

    @staticmethod
    def _origin_ok(origin_host: str, host: str,
                   origin_port: Optional[int] = None,
                   host_port: Optional[int] = None) -> bool:
        # localhost vs 127.0.0.1 — both already local-only
        same_host = (origin_host == host
                     or (_is_loopback_host(origin_host) and _is_loopback_host(host)))
        if not same_host:
            return False
        if origin_port is None:
            return True  # caller did not resolve a port (hostname-only check)
        if host_port is None:
            # Host without a port = the browser is talking to a default port
            # (panel on 80/443, or a Host-preserving TLS proxy in front), so
            # a same-origin Origin carries a default port too.
            return origin_port in (80, 443)
        return origin_port == host_port

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket") \
                and _protected_path(_normalized_route_path(scope)):
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            host, host_port = _split_host_port(
                headers.get(b"host", b"").decode("latin-1"))
            reason = ""
            if not self._host_ok(host):
                reason = "invalid host"
            elif headers.get(b"sec-fetch-site", b"").strip().lower() in (
                    b"cross-site", b"same-site"):
                # the browser itself says another origin initiated this
                reason = "cross-origin request blocked"
            else:
                origin = headers.get(b"origin", b"").decode("latin-1").strip()
                if origin:
                    try:
                        parsed = urlparse(origin)
                        oh = parsed.hostname or ""
                        op = parsed.port or _DEFAULT_PORTS.get(parsed.scheme.lower())
                    except ValueError:
                        oh, op = "", None
                    # Origin present but unparseable/"null" (opaque origin):
                    # never a same-origin browser request -> block
                    if not oh or op is None or not self._origin_ok(
                            oh.lower(), host, op, host_port):
                        reason = "cross-origin request blocked"
            if reason:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close",
                                "code": _WS_REJECT_CLOSE_CODE,
                                "reason": reason})
                else:
                    body = json.dumps({"ok": False, "error": reason}).encode()
                    await send({"type": "http.response.start", "status": 403,
                                "headers": [(b"content-type", b"application/json"),
                                            (b"content-length",
                                             str(len(body)).encode())]})
                    await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


class PanelTransportGuard:
    """Never serve a TLS-configured panel over a plaintext ASGI transport.

    ``python -m uvicorn backend.main:app`` does not read PanelSettings, so
    certificate paths alone cannot protect that launch path. This outer
    middleware makes the saved TLS setting authoritative even there; the
    config-aware ``python -m backend`` launcher additionally enables TLS.
    """

    def __init__(self, app, get_config) -> None:
        self.app = app
        self.get_config = get_config

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket"):
            tls_configured = bool(self.get_config().panel.tls_cert.strip())
            scheme = scope.get("scheme", "")
            secure = scheme == "https" or (
                scope["type"] == "websocket" and scheme == "wss")
            client = scope.get("client") or (None, None)
            client_host = str(client[0] or "").split("%", 1)[0].strip("[]")
            remote_client = bool(client_host) and not _is_loopback_host(client_host)
            # A direct uvicorn command can override panel.host. Reject a
            # remote plaintext client even if the saved bind was loopback;
            # a TLS-terminating reverse proxy remains a supported HTTPS case.
            if not secure and (tls_configured or remote_client):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close",
                                "code": _WS_REJECT_CLOSE_CODE,
                                "reason": "HTTPS is required for this panel connection"})
                else:
                    body = json.dumps({
                        "ok": False,
                        "error": "HTTPS is required for this panel connection",
                    }).encode()
                    await send({
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                        ],
                    })
                    await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    config: AppConfig = load_config()
    if (not _is_loopback_host(config.panel.host)
            and not (config.panel.tls_cert.strip() and config.panel.tls_key.strip())):
        raise RuntimeError(
            "non-loopback panel binding requires both panel.tls_cert and panel.tls_key; "
            "refusing to expose the panel token over plaintext HTTP"
        )
    manager = LlamaServerManager(lambda: config)
    # Accepted log sockets are tracked directly so credential rotation does
    # not depend on a queue event surviving a full or stalled listener queue.
    _log_sockets: dict[WebSocket, tuple[Optional[asyncio.Task], int]] = {}
    _auth_generation = 0
    store = PresetStore(PRESETS_DIR)
    analytics = AnalyticsStore(DATA_DIR / "analytics.db")
    # the per-request energy window is clamped to 1 day (see _complete_request)
    # — the ring must hold at least that many samples or long requests lose
    # their head (the high-power prompt phase) and the estimate under-counts
    power = PowerSampler(max_samples=int(86400 / METRICS_INTERVAL) + 60)

    def _submit_db_write(fn: Callable[[], None]) -> None:
        """Run a sqlite write off the event loop (#106 O2): the connect +
        commit used to run inline per completed request, freezing the loop
        (WS frames + the SSE proxy) for its duration. Write order is
        irrelevant — every row carries its own ts. Exceptions are logged in
        the done callback, never raised back into the log-hook path."""
        try:
            fut = asyncio.get_running_loop().run_in_executor(None, fn)
        except RuntimeError:  # caller not on a loop thread — write inline
            fn()
            return

        def _done(f: "asyncio.Future") -> None:
            exc = f.exception()
            if exc is not None:
                log.exception("analytics write failed", exc_info=exc)

        fut.add_done_callback(_done)

    def _model_for_request() -> str:
        """Best-effort model name for the currently launched server."""
        pid = manager.preset_id
        preset = store.get(pid) if pid else None
        model = preset.launch.model if preset and preset.launch.model else (preset.name if preset else "")
        if not model:
            model = _model_from_args(manager.launch_args)
        return model

    def _complete_request(rec: dict) -> None:
        """Persist one completed request (from a parsed print_timing block)."""
        try:
            now = time.time()
            total_ms = rec.get("total_ms") or 0.0
            start = max(now - total_ms / 1000.0, now - 86400.0)
            gpu_wh = power.energy_wh(start, now)
            energy_wh = gpu_wh
            if config.energy_overhead_w > 0:
                energy_wh = (gpu_wh or 0.0) + config.energy_overhead_w * (total_ms / 1000.0) / 3600.0
            pid = manager.preset_id
            preset = store.get(pid) if pid else None
            model = _model_for_request()
            # the sqlite write runs off the event loop (#106 O2) — the
            # power ring / store / manager reads stay on it (the ring is
            # loop-thread-only state)
            _submit_db_write(
                lambda: analytics.record(
                    ts=now,
                    preset_id=pid or "",
                    preset_name=preset.name if preset else "",
                    model=model,
                    rec=rec,
                    energy_wh=energy_wh,
                ))
        except Exception:
            log.exception("failed to record generation request")

    def _record_failure(status: int, path: str) -> None:
        """Count a failed generation attempt (offline server / upstream error)."""
        try:
            ts = time.time()
            model = _model_for_request()
            _submit_db_write(
                lambda: analytics.record_failure(
                    ts=ts, model=model, status=status, path=path))
        except Exception:
            log.exception("failed to record failed request")

    tracker = PrintTimingTracker(_complete_request)
    live_log = LiveLogStats()
    manager.add_log_hook(tracker.feed)
    manager.add_log_hook(live_log.feed)
    # Seed the sticky last-request speeds from the analytics DB so the
    # inference card doesn't read "no data" until the next request completes.
    _last = analytics.latest_record()
    if _last is not None:
        # seq=-1 (not 0): the frontend only refreshes the draft row when
        # last_seq changes from its initial 0, so a 0 seed would hide the
        # seeded draft rate. Live requests start at seq=1, so -1 never
        # collides with a real one.
        tracker.latest = {
            "seq": -1,
            "prompt_tps": _last.get("prompt_tps"),
            "gen_tps": _last.get("gen_tps"),
            "draft_proposed": _last.get("draft_proposed"),
            "draft_accepted": _last.get("draft_accepted"),
        }

    def _launch_for(preset_id: Optional[str]) -> Optional[dict[str, Any]]:
        if not preset_id:
            return None
        preset = store.get(preset_id)
        return preset.launch.model_dump() if preset else None

    def _current_launch() -> Optional[dict[str, Any]]:
        # A panel-owned process keeps the exact launch snapshot it was
        # started with. Editing a preset afterwards must not change the
        # upstream host, API key, or generation defaults mid-stream.
        snapshot = manager.launch_snapshot
        if snapshot is not None:
            return snapshot
        if manager.snapshot()["state"] == "external":
            # Unknown external argv must never fall back to the active
            # preset's credentials or connection details.
            return {"host": None, "connection_error": True,
                    "api_key": "", "generation": {}}
        return _launch_for(manager.preset_id or config.active_preset_id)

    proxy = ServerProxy(
        get_port=manager.current_port,
        get_launch=_current_launch,
    )
    # After the proxy: the /metrics + /slots polls must carry the preset's
    # API key too, or every poll 401s under --api-key (#99).
    collector = MetricsCollector(get_auth=proxy.auth_header,
                                 get_base_url=proxy.base_url)

    _key_warn_at = [0.0]

    async def _warn_key_withheld() -> None:
        # once per 10 min: the panel log is where the owner sees this
        now = time.monotonic()
        if now - _key_warn_at[0] < 600:
            return
        _key_warn_at[0] = now
        manager.note(
            "[panel] NOTE: the llama-server API key was NOT forwarded to a "
            "remote /proxy caller — with a non-loopback bind it is only "
            "injected when a panel token protects the proxy. Set a token in "
            "Settings, or have callers pass their own Authorization header."
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        log.info("llama-monitor panel starting")
        await manager.on_startup()
        log.info("panel ready (state=%s)", manager.snapshot()["state"])
        loop = asyncio.get_running_loop()
        task = _spawn(
            _metrics_loop(collector, manager, power, tracker, live_log, config,
                          store, analytics))
        sse_task = _spawn(_router_sse_supervisor())

        async def _warm_help() -> None:
            # Prime the `llama-server --help` cache off the request path —
            # the first /api/spec/types otherwise spawns the (CUDA-loaded)
            # exe and blocks the first Presets page load for a few seconds.
            try:
                exe = config.resolved_exe()
                if exe:
                    await parse_help(exe)
            except Exception:
                log.exception("--help warmup failed")

        _spawn(_warm_help())
        updater = threading.Thread(
            target=_update_loop, args=(manager, loop, config),
            daemon=True, name="update-checker")
        updater.start()
        backend_thread = threading.Thread(
            target=be_loop, args=(loop,),
            daemon=True, name="backend-checker")
        backend_thread.start()
        # leftover of an interrupted download (A9: re-download, no resume)
        try:
            backend_update.cleanup_partials(be_storage())
        except OSError:
            pass
        # calibration data of the removed Memory-estimate card (#52)
        (DATA_DIR / "memory-baselines.json").unlink(missing_ok=True)
        yield
        _updater_stop.set()
        task.cancel()
        sse_task.cancel()
        await manager.shutdown()

    app = FastAPI(title="llama-monitor", version="0.4.0", lifespan=lifespan)

    # The panel is often reached over Tailscale/WAN: gzip the shell
    # (243 KB -> 81 KB on first view). Streamed bodies (proxy SSE) are
    # compressed chunk-by-chunk, not buffered.
    app.add_middleware(GZipMiddleware, minimum_size=200)

    # (#77) When the panel is slow, say WHICH request was slow: the log
    # card is the only place visible in both dev and frozen builds, and the
    # next "panel hangs during inference" report should name the endpoint.
    app.add_middleware(SlowRequestLogger, manager=manager)

    # (#92) Registered last-but-one: the token check runs before any
    # route or the static mount sees the request.
    app.add_middleware(PanelTokenGate, get_config=lambda: config)
    # (#93) Reject rebinding/foreign-origin requests before the token gate
    # even spends a compare_digest on them.
    app.add_middleware(PanelRequestGuard, get_config=lambda: config)
    # Outermost transport check: a direct uvicorn launch cannot bypass TLS.
    app.add_middleware(PanelTransportGuard, get_config=lambda: config)
    if config.panel.token.strip():
        manager.note("[panel] panel token enforced on /api, /proxy and /ws")
    elif not _is_loopback_host(config.panel.host):
        manager.note(
            "[panel] WARNING: listening on a non-loopback address without a "
            "panel token — anyone who can reach this port can drive the "
            "panel (incl. launching programs). Set a token in Settings."
        )

    # ------------------------------------------------------------------
    # launch preparation (presets -> validated, version-checked flags)
    # ------------------------------------------------------------------

    async def prepare_launch(preset_id: str) -> dict:
        """Resolve a preset into launch args. Returns {ok, args, warnings, errors}."""
        preset = store.get(preset_id)
        if preset is None:
            return {"ok": False, "args": [], "warnings": [], "errors": [f"preset '{preset_id}' not found"]}
        try:
            validate_local_host(preset.launch.host)
        except ValueError as exc:
            return {"ok": False, "args": [], "warnings": [], "errors": [str(exc)]}

        models_root = config.model_root()
        # GPU count for setting validation (tensor-split / main-gpu range).
        # None = nvidia-smi absent → count 0 = "unknown", checks stay off.
        gpus = await asyncio.to_thread(run_nvidia_smi)
        gpu_count = len(gpus or [])
        warnings, errors = validate_settings(preset.launch, gpu_count=gpu_count,
                                             models_root=models_root)
        if errors:
            return {"ok": False, "args": [], "warnings": warnings, "errors": errors}

        exe = config.resolved_exe()
        supported: set[str] = set()
        spec_types: set[str] = set()
        if exe is None:
            warnings.append("llama-server executable not configured — flag version check skipped")
        else:
            supported, spec_types = await parse_help(exe)

        # spec types the installed build doesn't document would make
        # llama-server abort at startup — block with a clear message
        # (spec_type may be a comma list, #55 — check every type in it)
        if spec_types:
            unknown = [t for t in preset.launch.spec.types if t not in spec_types]
            if unknown:
                return {
                    "ok": False,
                    "args": [],
                    "warnings": warnings,
                    "errors": [
                        f"spec type(s) {', '.join(unknown)} are not documented by this "
                        "llama-server build — update llama-server first"
                    ],
                }

        args, flag_warnings = build_args(
            preset.launch,
            models_root=models_root,
            supported=supported or None,
        )
        warnings.extend(flag_warnings)
        # exe is included so the frontend can build a copy-paste-ready
        # command (first line = full llama-server path)
        return {"ok": True, "args": args, "exe": str(exe) if exe else None,
                "warnings": warnings, "errors": []}

    @app.post("/api/presets/{preset_id}/preview")
    async def preset_preview(preset_id: str) -> dict:
        return await prepare_launch(preset_id)

    # ------------------------------------------------------------------
    # llama.cpp backend updates (check / download / apply — see
    # backend_update.py). Unlike the app self-update this is pure file
    # work: stop → extract → verify --version → flip config → start.
    # ------------------------------------------------------------------

    be_downloading = False  # single-flight download guard
    be_download_sequence = 0
    be_active_download_operation = ""

    def be_storage() -> Path:
        return backend_update.resolve_storage(config)

    async def be_current() -> dict:
        return await backend_update.provenance(config.resolved_exe() or "")

    def be_target_tag(rel: dict) -> Optional[str]:
        return (rel.get("pinned_nightly") if config.llama_backend.channel
                == "stable" else rel.get("latest_nightly"))

    async def be_run_check(manual: bool = False) -> dict:
        """One update check: compare the channel's latest build with the
        current one, set `pending`, and (if enabled) start the download.

        Automation (notify + auto-download) only for official prebuilts —
        manual actions from the card stay available for custom builds.
        """
        nonlocal be_downloading
        try:
            rel = await backend_update.fetch_releases(force=manual)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            return {"ok": False, "error": f"release check failed: {exc}"}
        lb = config.llama_backend
        lb.last_check = datetime.now().isoformat(timespec="seconds")
        current = await be_current()
        save_config(config)
        target = be_target_tag(rel)
        res: dict[str, Any] = {
            "ok": True, "remote": rel, "current": current, "target": target,
            "automation": current["official"],
        }
        if not target:
            res["error"] = "could not determine the latest build — try again later"
            return res
        # Seed the target release's asset list so the Settings variant picker
        # can show what this build actually ships for this machine (#85). One
        # extra GitHub call per check (≤ 2/day + manual): /api/backend/versions
        # then answers from the cache with no network at all.
        try:
            headers = {"User-Agent": backend_update.USER_AGENT}
            async with httpx.AsyncClient(timeout=30, headers=headers,
                                         follow_redirects=True) as client:
                await backend_update.release_assets(client, target)
        except (httpx.HTTPError, OSError, ValueError):
            pass
        res["variants"] = backend_update.cached_variants(target)
        if not current["official"]:
            return res
        if target == current["tag"]:
            if lb.pending is not None:
                lb.pending = None
                save_config(config)
            res["pending"] = None
            return res
        pending = lb.pending or LlamaBackendPending()
        changed = pending.tag != target or pending.state != "available"
        pending.tag, pending.variant, pending.state = target, lb.variant, "available"
        lb.pending = pending
        save_config(config)
        res["pending"] = pending
        if changed:
            manager.broadcast({
                "type": "llama.update.available",
                "data": {
                    "tag": target, "channel": lb.channel,
                    "current": current["tag"],
                    "stable_tag": rel.get("stable_tag"),
                },
            })
        if lb.auto_download and not be_downloading:
            _start_be_download(target, lb.variant)
        return res

    def _start_be_download(tag: str, variant: str,
                           operation_id: str = "") -> Optional[str]:
        """Reserve and start one download, returning its correlation ID.

        The reservation happens synchronously, before the first await, so two
        POSTs cannot both spawn a task while the first one is being scheduled.
        """
        nonlocal be_downloading, be_download_sequence, be_active_download_operation
        if be_downloading:
            return None
        if not operation_id:
            be_download_sequence += 1
            operation_id = f"backend-{be_download_sequence}"
        be_downloading = True
        be_active_download_operation = operation_id
        try:
            task = _spawn(be_download(tag, variant, operation_id))
        except BaseException:
            be_downloading = False
            be_active_download_operation = ""
            raise

        def _done(t: asyncio.Task) -> None:
            nonlocal be_downloading, be_active_download_operation
            # Also clean up if the task is cancelled before its coroutine
            # gets a chance to enter be_download's try/finally block.
            if be_active_download_operation == operation_id:
                be_downloading = False
                be_active_download_operation = ""
            if t.cancelled():
                manager.broadcast({"type": "llama.update.failed",
                                   "data": {"tag": tag, "operation_id": operation_id,
                                            "error": "download cancelled"}})
                return
            exc = t.exception()
            if exc is not None:
                log.exception("backend download task crashed", exc_info=exc)
                manager.broadcast({"type": "llama.update.failed",
                                   "data": {"tag": tag, "operation_id": operation_id,
                                            "error": f"{type(exc).__name__}: {exc}"}})

        task.add_done_callback(_done)
        return operation_id

    async def be_download(tag: str, variant: str, operation_id: str) -> dict:
        """Download + extract + verify a build into the storage folder.

        The client started this task from a POST that already returned —
        every failure path must broadcast `llama.update.failed`, or the
        client's progress modal spins forever (it only hears the one-shot
        `downloaded`/`failed` WS messages, #59)."""
        nonlocal be_downloading, be_active_download_operation
        # _start_be_download reserved this operation before scheduling it.
        t0 = time.time()
        zip_path: Path | None = None
        # set once the build folder is (re)created by this run; removed again
        # on any failure before the install is complete, so a crash between
        # extraction and the CUDA-runtime step never leaves a folder that the
        # picker offers as "downloaded · ready to install"
        build_dir: Path | None = None
        installed = False

        def fail(msg: str) -> dict:
            manager.broadcast({"type": "llama.update.failed",
                               "data": {"tag": tag, "operation_id": operation_id,
                                        "error": msg}})
            return {"ok": False, "error": msg}

        try:
            # The scheduled auto-download passes config.llama_backend.variant
            # straight in (POST /api/config does not shape-check it), and both
            # values become path components of a folder this function
            # rmtree's — validate here, not only in the HTTP route (#97).
            if not backend_update.is_valid_tag(tag):
                return fail(f"invalid build tag: {tag!r}")
            if not backend_update.is_valid_variant(variant):
                return fail(f"invalid variant: {variant!r}")
            storage = be_storage()
            storage.mkdir(parents=True, exist_ok=True)
            # (#118) Never rmtree + re-extract over the build folder of the
            # ACTIVE server (re-download of the tag+variant currently
            # running): Windows's ignore_errors sweep guts the tree around
            # the mapped exe/DLLs and the fresh extract then promotes a
            # mixed old/new build; POSIX unlinks the running binary outright.
            # Same contract as be_apply: stop the server first.
            cur_exe = config.resolved_exe()
            if cur_exe and manager.snapshot()["state"] in (
                    "running", "starting", "restarting", "external"):
                try:
                    cur = Path(cur_exe).resolve()
                    live_build = (storage / f"llama-{tag}-{variant}").resolve()
                except (OSError, RuntimeError):
                    cur = live_build = None
                if cur is not None and live_build is not None \
                        and (cur == live_build or live_build in cur.parents):
                    return fail(
                        "refusing to re-download into the build folder the "
                        f"server is currently using ({live_build}) — stop "
                        "the server first, then download again")
            headers = {"User-Agent": backend_update.USER_AGENT}
            async with httpx.AsyncClient(timeout=30, headers=headers,
                                         follow_redirects=True) as client:
                asset = await backend_update.find_asset(client, tag, variant)
                # CUDA builds ship the NVIDIA runtime libraries (cublas/
                # cublasLt/cudart) in a SEPARATE asset on Windows AND Linux —
                # see the CUDA section below; None for other variants/platforms.
                companion = await backend_update.find_companion_asset(
                    client, tag, variant)
            if asset is None:
                # actionable, not a dead end: name the variants this release
                # really ships for this machine (#85)
                avail = ", ".join(v["variant"]
                                  for v in backend_update.cached_variants(tag))
                return fail(f"no {variant} build for {tag} on this machine"
                            + (f" — this release ships: {avail}" if avail else ""))
            # A6: free space for the zip(s) + the extracted copy/copies.
            # The CUDA companion (zip + ~480 MB of extracted DLLs) is
            # accounted for up front so the install can't fail halfway (#81).
            free = backend_update.free_bytes(storage)
            needed = (asset.get("size") or 0) * 2
            if companion is not None:
                needed += (companion.get("size") or 0) * 2
            if free is not None and free < needed:
                return fail(
                    f"not enough free space in {storage}: need ~"
                    f"{needed / 1048576:.0f} MB, have {free / 1048576:.0f} MB")
            zip_path = backend_update.panel_download_path(storage, asset["name"])

            def progress(done: int, total: int) -> None:
                manager.broadcast({"type": "llama.update.progress", "data": {
                    "tag": tag, "operation_id": operation_id,
                    "done": done, "total": total,
                    "percent": round(done * 100 / total) if total else 0,
                }})

            sha256 = await backend_update.download_file(
                asset, zip_path, progress,
                config.llama_backend.expected_sha256.strip())
            build_dir = storage / f"llama-{tag}-{variant}"
            if build_dir.exists():
                await _rmtree_async(build_dir)
            await asyncio.to_thread(backend_update.extract_archive,
                                    zip_path, build_dir)
            ver = await backend_update.verify_build(build_dir, tag)
            if not ver["ok"]:
                await _rmtree_async(build_dir)
                zip_path.unlink(missing_ok=True)
                return fail(ver["error"])
            backend_update.write_manifest(
                build_dir, tag, variant, asset["browser_download_url"],
                asset.get("size") or 0, sha256)
            # the archive has served its purpose — the extracted build dir +
            # manifest is the managed artifact; keeping the ~100-200 MB zip
            # would accumulate one per version in the storage folder (#51)
            zip_path.unlink(missing_ok=True)
            # --- CUDA runtime libraries (#81, #85) -------------------------
            # The official CUDA archive does NOT contain the proprietary
            # NVIDIA runtime libraries — without them the CUDA backend fails
            # to load SILENTLY (release builds) and every inference runs
            # on the CPU. The --list-devices probe decides whether they
            # are needed on THIS machine: a CUDA Toolkit on the PATH (or
            # the libs already in the folder) satisfies the loader, so the
            # ~370 MB companion asset is fetched only when the GPU is
            # genuinely invisible.
            if backend_update.companion_supported(variant):
                exe_path = build_dir / backend_update.server_exe_name()
                # 60 s: a freshly extracted exe is often scanned by AV on
                # first launch — a tight timeout would misread that as "no
                # GPU" and trigger the 370 MB companion download for nothing
                gpu = await backend_update.probe_gpu(
                    str(exe_path), timeout=60.0)
                if not gpu["gpu"] and companion is not None:
                    czip = backend_update.panel_download_path(storage, companion["name"])
                    cfree = backend_update.free_bytes(storage)
                    cneed = (companion.get("size") or 0) * 2
                    if cfree is not None and cfree < cneed:
                        await _rmtree_async(build_dir)
                        return fail(
                            f"not enough free space for the CUDA runtime "
                            f"DLLs: need ~{cneed / 1048576:.0f} MB, have "
                            f"{cfree / 1048576:.0f} MB")

                    def progress_cuda(done: int, total: int) -> None:
                        manager.broadcast({"type": "llama.update.progress",
                                           "data": {
                                               "tag": tag,
                                               "operation_id": operation_id,
                                               "stage": "cuda-runtime",
                                               "done": done,
                                               "total": total,
                                               "percent": (
                                                   round(done * 100 / total)
                                                   if total else 0),
                                           }})

                    csha256 = await backend_update.download_file(
                        companion, czip, progress_cuda)
                    await asyncio.to_thread(backend_update.extract_archive,
                                            czip, build_dir)
                    czip.unlink(missing_ok=True)
                    backend_update.record_cuda_runtime(
                        build_dir, companion["browser_download_url"],
                        companion.get("size") or 0, csha256)
                    gpu = await backend_update.probe_gpu(
                        str(exe_path), force=True, timeout=60.0)
                if not gpu["gpu"]:
                    missing = backend_update.missing_cuda_dlls(build_dir)
                    detail = (f" (missing in the build folder: "
                              f"{', '.join(missing)})" if missing else "")
                    await _rmtree_async(build_dir)
                    return fail(
                        f"CUDA runtime not active after install{detail} — "
                        "the server lists no GPU device (llama-server "
                        "--list-devices). Check the NVIDIA driver "
                        "(nvidia-smi) and the selected variant, then "
                        "re-download; the DLLs may also be available via a "
                        "CUDA Toolkit on the PATH")
            installed = True
            config.llama_backend.pending = LlamaBackendPending(
                tag=tag, variant=variant, state="downloaded")
            save_config(config)
            manager.broadcast({"type": "llama.update.downloaded",
                               "data": {"tag": tag, "operation_id": operation_id,
                                        "dir": str(build_dir)}})
            return {"ok": True, "dir": str(build_dir),
                    "seconds": round(time.time() - t0, 1)}
        except Exception as exc:
            log.exception("backend download failed")
            # drop the archive too: the release is always re-downloadable,
            # and keeping it reproduces the per-version accumulation (#51)
            if zip_path is not None:
                zip_path.unlink(missing_ok=True)
            if build_dir is not None and not installed:
                await _rmtree_async(build_dir)
            return fail(str(exc))
        finally:
            if be_active_download_operation == operation_id:
                be_downloading = False
                be_active_download_operation = ""

    async def be_apply(body: dict) -> dict:
        """Flip the configured executable to a downloaded build: stop the
        panel-managed server (if running), flip the config, restart with
        the same preset. External servers keep running on the old build
        until restarted manually."""
        d = (body or {}).get("dir")
        # (#126) same sweep as backend_download: a non-string would reach
        # Path() and raise TypeError (uncaught by the OSError/RuntimeError
        # guard below) -> raw 500 instead of the ok:false envelope.
        if not isinstance(d, str) or not d:
            return {"ok": False, "error": "missing build dir"}
        try:
            target_dir = Path(d).expanduser().resolve()
        except (OSError, RuntimeError):
            return {"ok": False, "error": "invalid build dir"}
        storage = be_storage().resolve()
        try:
            target_dir.relative_to(storage)
        except ValueError:
            return {"ok": False,
                    "error": f"build dir is not inside the storage folder ({storage})"}
        exe_name = backend_update.server_exe_name()
        if not (target_dir / exe_name).exists():
            return {"ok": False, "error": f"no {exe_name} in that build folder"}

        state = manager.snapshot()["state"]
        external = state == "external"
        owned_child = manager.owns_child and state in (
            "starting", "running", "restarting")
        # stop() clears the live association. Only an owned child may restore
        # it; an adopted external server must never inherit preset credentials.
        preset_id = manager.preset_id if owned_child else None
        if owned_child:
            stop = await manager.stop()
            if not stop.get("ok"):
                return {"ok": False,
                        "error": f"could not stop the server: {stop.get('error') or 'stop failed'}"}

        config.llama_server_exe = str(target_dir / exe_name)
        # a freshly installed build is no longer "pending"
        pend = config.llama_backend.pending
        mp = target_dir / backend_update.MANIFEST_NAME
        if pend and pend.tag and mp.exists():
            try:
                if json.loads(mp.read_text(encoding="utf-8")).get("tag") == pend.tag:
                    config.llama_backend.pending = None
            except (json.JSONDecodeError, OSError):
                pass
        save_config(config)
        await manager.redetect_version()  # topbar must show the new build
        res: dict[str, Any] = {"ok": True, "exe": config.llama_server_exe,
                               "external": external}
        if external:
            res["note"] = ("the running external server keeps the old build "
                           "until it is restarted manually")
        elif preset_id:
            preset = store.get(preset_id)
            launch_snapshot = preset.launch.model_dump() if preset else None
            prepared = await prepare_launch(preset_id)
            if prepared["ok"]:
                start = await manager.start(prepared["args"], launch=launch_snapshot)
                if start.get("ok"):
                    proxy.invalidate_props_cache()
                    if (start.get("state") in ("starting", "running")
                            and manager.owns_child):
                        manager.set_preset_id(preset_id)
                        res["restarted"] = True
                    else:
                        res["restarted"] = False
                        if start.get("state") == "external":
                            res["external"] = True
                            res["note"] = (
                                "the running external server keeps the old build "
                                "until it is restarted manually")
                else:
                    res["restarted"] = False
                    res["error"] = (f"config flipped, but restart failed: "
                                    f"{start.get('error') or 'start failed'}")
            else:
                res["restarted"] = False
                res["error"] = ("config flipped, but restart failed: "
                                + "; ".join(prepared["errors"]))
        else:
            res["restarted"] = False
            res["note"] = "config flipped — start the server when ready"

        # retention: keep the new current build + the most recently
        # installed managed build (the previous one — the rollback target),
        # whatever folder the old current lived in
        keep = {target_dir.name}
        for b in await asyncio.to_thread(backend_update.local_builds, storage):
            if b["name"] != target_dir.name:
                keep.add(b["name"])
                break
        deleted = await asyncio.to_thread(backend_update.prune, storage, keep)
        if deleted:
            res["pruned"] = deleted
        return res

    def be_loop(loop: asyncio.AbstractEventLoop) -> None:
        """Twice-daily (00:00 / 12:00 local) build check + startup catch-up."""
        time.sleep(25.0)  # don't slow down startup with a network call
        # A failed check never updates last_check, so check_due() stays true
        # and the loop used to retry every 60 s — while offline that is noise,
        # while GitHub is rate-limiting (60 unauthenticated calls/h) it keeps
        # the limit exhausted. Back off between failed attempts instead.
        retry_at = 0.0
        while not _updater_stop.wait(60.0):
            try:
                if time.monotonic() < retry_at:
                    continue
                if backend_update.check_due(config.llama_backend):
                    fut = asyncio.run_coroutine_threadsafe(
                        be_run_check(manual=False), loop)
                    try:
                        res = fut.result(timeout=180)
                        failed = not (isinstance(res, dict) and res.get("ok"))
                    except Exception:
                        log.exception("scheduled backend check failed")
                        failed = True
                    if failed:
                        retry_at = time.monotonic() + BE_CHECK_RETRY_SECONDS
            except Exception:
                log.exception("backend check loop error")

    @app.get("/api/backend/suggest")
    async def backend_suggest() -> dict:
        # the suggestion is release-aware (#85): which CUDA line does the
        # target build actually ship, and can this driver run it?
        try:
            tag = be_target_tag(await backend_update.fetch_releases(stale_ok=True))
        except (httpx.HTTPError, OSError, ValueError):
            tag = None
        return {"ok": True, **(await backend_update.suggest_variant(tag))}

    @app.get("/api/backend/versions")
    async def backend_versions() -> dict:
        current = await be_current()
        try:
            # stale_ok: this endpoint runs on EVERY page load, so a cold/stale
            # GitHub call must never hold it up — serve the cached copy and
            # refresh in the background. Manual checks use force=True instead.
            remote = await backend_update.fetch_releases(stale_ok=True)
            remote_error: Optional[str] = None
        except (httpx.HTTPError, OSError, ValueError) as exc:
            remote, remote_error = None, str(exc)
        storage = be_storage()
        return {
            "ok": True,
            "current": current,
            "remote": remote,
            "remote_error": remote_error,
            "storage": str(storage),
            "local": backend_update.local_builds(storage),
            "settings": config.llama_backend.model_dump(),
            "downloading": be_downloading,
            "download_operation": be_active_download_operation,
            # what the target build ships for THIS machine (cache only, no
            # network) — feeds the Settings variant picker (#85)
            "variants": backend_update.cached_variants(
                be_target_tag(remote) if remote else ""),
        }

    @app.post("/api/backend/check")
    async def backend_check() -> dict:
        return await be_run_check(manual=True)

    @app.post("/api/backend/download")
    async def backend_download(body: dict[str, Any] | None = None) -> dict:
        body = body or {}
        # (#126) type-check before .strip(): a truthy non-string JSON value
        # ({"tag": 123}) used to raise AttributeError -> unhandled 500.
        # Non-string falls back exactly like the falsy cases used to, so the
        # existing `if not tag:` / is_valid_tag_* paths produce the ok:false
        # envelope like every other failure in this route.
        raw_tag = body.get("tag")
        tag = raw_tag.strip() if isinstance(raw_tag, str) else ""
        raw_variant = body.get("variant")
        variant = (raw_variant.strip() if isinstance(raw_variant, str)
                   else config.llama_backend.variant)
        raw_operation = body.get("operation_id")
        if raw_operation is None:
            operation_id = ""
        elif (not isinstance(raw_operation, str) or not raw_operation
              or len(raw_operation) > 128
              or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."
                     for c in raw_operation)):
            return {"ok": False, "error": "invalid download operation id"}
        else:
            operation_id = raw_operation
        if not tag:
            # no explicit tag: use the channel's latest (fresh check)
            res = await be_run_check(manual=True)
            if not res.get("ok"):
                return res
            tag = res.get("target") or ""
            if not tag:
                return {"ok": False, "error": "no target build found"}
        # (#97) tag/variant flow into `storage / f"llama-{tag}-{variant}"`
        # which install failures rmtree — shape-check them before anything
        # is built from them, whatever find_asset matches later.
        if not backend_update.is_valid_tag(tag):
            return {"ok": False, "error": f"invalid build tag: {tag!r}"}
        if not backend_update.is_valid_variant(variant):
            return {"ok": False, "error": f"invalid variant: {variant!r}"}
        if be_downloading:
            return {"ok": False, "error": "a download is already in progress"}
        started_operation = _start_be_download(tag, variant, operation_id)
        if started_operation is None:
            return {"ok": False, "error": "a download is already in progress"}
        return {"ok": True, "started": True, "tag": tag, "variant": variant,
                "operation_id": started_operation}

    @app.post("/api/backend/apply")
    async def backend_apply(body: dict[str, Any] | None = None) -> dict:
        return await be_apply(body or {})

    @app.get("/api/backend/gpu")
    async def backend_gpu(force: bool = False) -> dict:
        """Does the configured llama-server see a GPU? Cross-references the
        build's own `--list-devices` probe with nvidia-smi (Settings hint,
        #81). `force` bypasses the 60 s probe cache ("Recheck")."""
        exe = config.resolved_exe() or ""
        probe = await backend_update.probe_gpu(exe, force=force)
        gpus = await asyncio.to_thread(run_nvidia_smi)
        nvidia = gpus is not None
        # repair is only meaningful for panel-managed builds (manifest
        # inside the storage folder) — the UI shows the button accordingly
        managed_dir: Optional[str] = None
        variant = ""
        if exe:
            storage = be_storage().resolve()
            try:
                folder = Path(exe).expanduser().resolve().parent
                manifest = backend_update.read_manifest(folder)
                if manifest:
                    variant = manifest.get("variant") or ""
                    folder.relative_to(storage)
                    managed_dir = str(folder)
            except (OSError, ValueError, RuntimeError):
                pass
        return {
            "ok": True,
            "exe": exe,
            "probe": probe,
            "nvidia_smi": {
                "present": nvidia,
                "count": len(gpus or []),
                "names": [g.get("name") for g in (gpus or [])],
            },
            "managed_dir": managed_dir,
            "variant": variant,
        }

    async def be_repair(body: dict) -> dict:
        """Fetch the separate CUDA runtime DLLs into an existing Windows
        CUDA build — for installs made before the companion download
        existed (#81). The main build zip is NOT re-downloaded."""
        nonlocal be_downloading
        if be_downloading:
            return {"ok": False, "error": "a download is already in progress"}
        d = (body or {}).get("dir")
        # (#126) same sweep as backend_download: a non-string would reach
        # Path() and raise TypeError (uncaught by the OSError/RuntimeError
        # guard below) -> raw 500 instead of the ok:false envelope.
        if not isinstance(d, str) or not d:
            return {"ok": False, "error": "missing build dir"}
        try:
            build_dir = Path(d).expanduser().resolve()
        except (OSError, RuntimeError):
            return {"ok": False, "error": "invalid build dir"}
        storage = be_storage().resolve()
        try:
            build_dir.relative_to(storage)
        except ValueError:
            return {"ok": False,
                    "error": f"build dir is not inside the storage folder ({storage})"}
        manifest = backend_update.read_manifest(build_dir)
        if not manifest:
            return {"ok": False,
                    "error": "no panel manifest in that folder — it is not a panel-managed build"}
        tag = manifest.get("tag") or ""
        variant = manifest.get("variant") or ""
        if not tag or not variant.startswith("cuda"):
            return {"ok": False,
                    "error": f"build {tag or '?'} is a '{variant or '?'}' build — the CUDA runtime DLLs don't apply"}
        if not backend_update.companion_supported(variant):
            return {"ok": False, "error": (
                f"build {tag or '?'} is a '{variant or '?'}' build on this "
                "platform — there is no separate CUDA runtime asset to fetch")}
        exe = build_dir / backend_update.server_exe_name()
        if not exe.exists():
            return {"ok": False, "error": f"no {exe.name} in that build folder"}
        be_downloading = True
        czip: Optional[Path] = None
        try:
            headers = {"User-Agent": backend_update.USER_AGENT}
            async with httpx.AsyncClient(timeout=30, headers=headers,
                                         follow_redirects=True) as client:
                gpu = await backend_update.probe_gpu(str(exe), force=True)
                if gpu["gpu"]:
                    return {"ok": True, "changed": False,
                            "note": "the server already sees the GPU — nothing to repair"}
                companion = await backend_update.find_companion_asset(
                    client, tag, variant)
                if companion is None:
                    missing = backend_update.missing_cuda_dlls(build_dir)
                    detail = (f" (missing in the build folder: "
                              f"{', '.join(missing)})" if missing else "")
                    return {"ok": False, "error": (
                        f"no CUDA runtime asset found for {tag}{detail} — "
                        "the DLLs may already ship inside the build; check "
                        "the NVIDIA driver (nvidia-smi) and the variant")}
                free = backend_update.free_bytes(storage)
                need = (companion.get("size") or 0) * 2
                if free is not None and free < need:
                    return {"ok": False, "error": (
                        f"not enough free space for the CUDA runtime DLLs: "
                        f"need ~{need / 1048576:.0f} MB, have "
                        f"{free / 1048576:.0f} MB")}
                czip = backend_update.panel_download_path(storage, companion["name"])

                def progress(done: int, total: int) -> None:
                    manager.broadcast({"type": "llama.update.progress",
                                       "data": {
                                           "tag": tag,
                                           "stage": "cuda-runtime",
                                           "done": done,
                                           "total": total,
                                           "percent": (
                                               round(done * 100 / total)
                                               if total else 0),
                                       }})

                csha256 = await backend_update.download_file(companion, czip, progress)
            await asyncio.to_thread(backend_update.extract_archive, czip, build_dir)
            czip.unlink(missing_ok=True)
            backend_update.record_cuda_runtime(
                build_dir, companion["browser_download_url"],
                companion.get("size") or 0, csha256)
            gpu = await backend_update.probe_gpu(str(exe), force=True)
        except Exception as exc:
            log.exception("CUDA runtime repair failed")
            if czip is not None:
                czip.unlink(missing_ok=True)
            return {"ok": False, "error": str(exc)}
        finally:
            be_downloading = False
        if gpu["gpu"]:
            return {"ok": True, "changed": True,
                    "note": "CUDA runtime DLLs installed — the server now sees: "
                            + "; ".join(gpu["devices"][:2])}
        missing = backend_update.missing_cuda_dlls(build_dir)
        detail = (f" (missing in the build folder: {', '.join(missing)})"
                  if missing else "")
        return {"ok": False, "error": (
            f"CUDA runtime installed but the server still sees no GPU{detail} — "
            "check the NVIDIA driver (nvidia-smi) and the variant (driver "
            "≥ 580 needs the CUDA 13.3 build)")}

    @app.post("/api/backend/repair")
    async def backend_repair(body: dict[str, Any] | None = None) -> dict:
        return await be_repair(body or {})

    @app.post("/api/backend/config")
    async def backend_set_config(body: dict[str, Any]) -> dict:
        fields = LlamaBackendSettings.model_fields
        merged = {k: v for k, v in (body or {}).items() if k in fields}
        try:
            new = LlamaBackendSettings.model_validate(
                {**config.llama_backend.model_dump(), **merged})
        except ValidationError as exc:
            return {"ok": False, "error": str(exc)}
        if new.channel not in ("stable", "nightly"):
            return {"ok": False, "error": "channel must be 'stable' or 'nightly'"}
        if not backend_update.is_valid_variant(new.variant):
            return {"ok": False, "error": f"unknown variant '{new.variant}'"}
        config.llama_backend = new
        save_config(config)
        return {"ok": True, "settings": config.llama_backend.model_dump()}

    # ------------------------------------------------------------------
    # REST: process control
    # ------------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True}

    def _router_info(snap: dict) -> dict:
        """Return router state from the live launch, never a mutable preset."""
        if snap["state"] not in ("running", "external"):
            return {"router": False, "router_autoload": True}
        if manager.owns_child:
            args = manager.launch_args
            router = any(
                t in ("--models-dir", "--models-preset")
                or t.startswith(("--models-dir=", "--models-preset="))
                for t in args
            )
            return {"router": router,
                    "router_autoload": "--no-models-autoload" not in args}
        # External argv is captured at adoption when available. If it is not,
        # report an unknown/non-router server rather than trusting a preset.
        launch = manager.launch_snapshot or {}
        if launch.get("connection_error"):
            return {"router": False, "router_autoload": True}
        return {"router": bool(str(launch.get("models_dir") or "").strip()
                               or str(launch.get("models_preset") or "").strip()),
                "router_autoload": bool(launch.get("models_autoload", True))}

    @app.get("/api/state")
    async def state() -> dict:
        # active_preset_id folded in for the tray poller (#106 O6): polling
        # /api/config every 2 s on top of /api/state doubled the idle HTTP
        # traffic. snapshot()'s preset_id is the preset of the CURRENT
        # server — empty while stopped, exactly when the tray menu needs
        # the configured active one.
        snap = manager.snapshot()
        return {**snap,
                "active_preset_id": config.active_preset_id,
                **_router_info(snap)}

    @app.post("/api/server/start")
    async def server_start(body: StartRequest) -> dict:
        launch_snapshot = None
        if body.preset_id:
            preset = store.get(body.preset_id)
            if preset is not None:
                launch_snapshot = preset.launch.model_dump()
            prepared = await prepare_launch(body.preset_id)
            if not prepared["ok"]:
                return prepared
            args = prepared["args"]
            response_extra = {"warnings": prepared["warnings"]}
        else:
            args = body.args
            # Raw argv has no semantic generation defaults. The manager adds
            # the host/port/API key parsed from these actual arguments.
            launch_snapshot = {}
            response_extra = {}
        result = await manager.start(args, launch=launch_snapshot)
        if result.get("ok"):
            if (result.get("state") in ("starting", "running")
                    and manager.owns_child):
                manager.set_preset_id(body.preset_id or None)
            else:
                # An adopted external server's argv is unknown; never attach
                # the requested preset's credentials to it.
                manager.set_preset_id(None)
            proxy.invalidate_props_cache()
        result.update(response_extra)
        return result

    @app.post("/api/server/stop")
    async def server_stop() -> dict:
        result = await manager.stop()
        tracker.reset()
        live_log.invalidate()
        return result

    @app.post("/api/server/restart")
    async def server_restart(body: StartRequest | None = None) -> dict:
        explicit_launch = bool(body and (body.preset_id or body.args))
        launch_snapshot = None
        if body and body.preset_id:
            preset = store.get(body.preset_id)
            launch_snapshot = preset.launch.model_dump() if preset is not None else None
            prepared = await prepare_launch(body.preset_id)
            if not prepared["ok"]:
                return prepared
            args = prepared["args"]
            response_extra = {"warnings": prepared["warnings"]}
        elif body and body.args:
            args = body.args
            launch_snapshot = {}  # raw argv has no semantic preset defaults
            response_extra = {}
        else:
            # No body/argv means a plain restart: manager.restart reuses the
            # previous argv, semantic snapshot, and preset ID.
            args = None
            response_extra = {}
        result = await manager.restart(
            args, launch=launch_snapshot if explicit_launch else None)
        tracker.reset()
        live_log.invalidate()
        if result.get("ok"):
            if result.get("state") not in ("starting", "running"):
                manager.set_preset_id(None)
            elif body and body.preset_id and manager.owns_child:
                manager.set_preset_id(body.preset_id)
            elif body and body.args:
                manager.set_preset_id(None)
            # A plain restart keeps the ID restored by manager.restart().
            proxy.invalidate_props_cache()
        result.update(response_extra)
        return result

    # ------------------------------------------------------------------
    # REST: router mode (#196 phase 2) — forwards the server's /models*
    # management API. Under /api/* the token gate + request guard cover
    # them; proxy.request injects the server's API key (#99) and skips
    # generation injection (these paths are not in INJECT_PATHS).
    # ------------------------------------------------------------------

    async def _router_call(method: str, path: str,
                           body: Optional[dict[str, Any]] = None,
                           query: str = "") -> JSONResponse:
        try:
            status, _headers, content = await proxy.request(
                method, path, body, query=query)
        except ProxyOffline as exc:
            return JSONResponse({"ok": False,
                                 "error": f"llama-server offline: {exc}"},
                                status_code=503)
        except httpx.HTTPError as exc:
            return JSONResponse({"ok": False,
                                 "error": f"llama-server connection error: {exc}"},
                                status_code=502)
        if 200 <= status < 300:
            try:
                # Router endpoints have used different JSON shapes over time
                # (notably {"data": [...]} for /models). Preserve the upstream
                # payload; only malformed JSON is a panel error.
                return JSONResponse(json.loads(content or b"null"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                return JSONResponse({"ok": False,
                                     "error": "server answered non-JSON"},
                                    status_code=502)
        # the server's error bodies are {"error": {"code", "message", "type"}}
        # — surface the message, not the raw JSON. A build without the
        # router API answers 404 — the card shows a "server too old" note
        # instead of a generic error.
        msg = ""
        try:
            parsed = json.loads(content or b"null")
            err = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err, dict):
                msg = str(err.get("message") or "")
            elif isinstance(err, str):
                msg = err
        except (ValueError, UnicodeDecodeError, RecursionError):
            pass
        if not msg:
            msg = content[:200].decode("utf-8", "replace").strip()
        return JSONResponse(
            {"ok": False, "old_server": status == 404,
             "error": msg or f"server answered HTTP {status}"},
            status_code=status)

    @app.get("/api/router/models")
    async def router_models(reload: bool = False) -> JSONResponse:
        return await _router_call("GET", "models",
                                  query="reload=1" if reload else "")

    @app.post("/api/router/load")
    async def router_load(body: RouterModelRequest) -> JSONResponse:
        return await _router_call("POST", "models/load", {"model": body.model})

    @app.post("/api/router/unload")
    async def router_unload(body: RouterModelRequest) -> JSONResponse:
        # wait=1 (#34351, #196 addendum): the response lands once the
        # model's process has exited — an immediate Load cannot then hit
        # the --models-max limit
        return await _router_call("POST", "models/unload",
                                  {"model": body.model}, query="wait=1")

    @app.post("/api/router/download")
    async def router_download(body: RouterDownloadRequest) -> JSONResponse:
        # POST /models starts a NON-BLOCKING download; progress arrives on
        # the /models/sse bridge below (#196 phase 3). Resume of an
        # incomplete download = posting the same model again.
        payload: dict[str, Any] = {"model": body.model}
        if body.sidecars:
            payload["sidecars"] = body.sidecars
        return await _router_call("POST", "models", payload)

    @app.delete("/api/router/models")
    async def router_model_delete(model: str,
                                  sidecar: str = "") -> JSONResponse:
        # DELETE /models?model=... — cache entries only; the server refuses
        # preset entries (the card hides Delete via the list's can_remove)
        query = f"model={quote(model)}"
        if sidecar:
            query += f"&sidecar={quote(sidecar)}"
        return await _router_call("DELETE", "models", query=query)

    # ------------------------------------------------------------------
    # router SSE bridge (#196 phase 3): the server's GET /models/sse is
    # relayed into the WS plumbing as {"type": "router.event", "data": ...}
    # while the running server is a router. Frames are "data: <json>\n\n"
    # (model_status / download_progress / download_finished /
    # download_failed / model_remove / model_memory / models_reload); the
    # server replays its last event to each new client, so a reconnect
    # never misses a transition. The supervisor task owns the connection
    # lifecycle (connect on router-up, drop on stop, backoff on errors —
    # a 404 means the build has no /models/sse and the card's "server too
    # old" note already covers the UI). Auth is read per connect (#99 key
    # rotation); broadcasts stay on the loop thread (Queue is not
    # thread-safe).
    # ------------------------------------------------------------------

    ROUTER_SSE_TICK = 2.0        # supervisor wake-up / retry floor
    ROUTER_SSE_BACKOFF_MAX = 30.0

    async def _router_sse_supervisor() -> None:
        reader: Optional[asyncio.Task] = None
        client: Optional[httpx.AsyncClient] = None
        resp: Optional[httpx.Response] = None
        backoff = ROUTER_SSE_TICK
        retry_at = 0.0

        async def cleanup() -> None:
            nonlocal reader, client, resp
            if reader is not None:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            if resp is not None:
                with suppress(Exception):
                    await resp.aclose()
            if client is not None:
                with suppress(Exception):
                    await client.aclose()
            reader = client = resp = None

        try:
            while True:
                if reader is not None and reader.done():
                    clean = False
                    try:
                        clean = bool(reader.result())
                    except (asyncio.CancelledError, Exception):
                        clean = False
                    await cleanup()
                    if clean:
                        backoff = ROUTER_SSE_TICK
                        retry_at = 0.0
                    else:
                        backoff = min(max(backoff * 2, ROUTER_SSE_TICK * 2),
                                      ROUTER_SSE_BACKOFF_MAX)
                        retry_at = time.monotonic() + backoff

                try:
                    want = _router_info(manager.snapshot())["router"]
                    base = proxy.base_url()
                except Exception:
                    want, base = False, None
                if not want or not base:
                    await cleanup()
                    backoff = ROUTER_SSE_TICK
                    retry_at = 0.0
                    await asyncio.sleep(ROUTER_SSE_TICK)
                    continue
                if reader is not None:
                    # The connection is healthy; poll for its termination
                    # without letting a previous backoff delay shutdown.
                    await asyncio.sleep(ROUTER_SSE_TICK)
                    continue

                now = time.monotonic()
                if now < retry_at:
                    await asyncio.sleep(min(ROUTER_SSE_TICK, retry_at - now))
                    continue
                try:
                    client = httpx.AsyncClient(
                        timeout=httpx.Timeout(None, connect=10.0))
                    resp = await client.send(
                        client.build_request(
                            "GET", f"{base}/models/sse",
                            headers=proxy.auth_header()),
                        stream=True)
                    if resp.status_code != 200:
                        # 404 = build without the SSE endpoint: back off long;
                        # other HTTP failures use the bounded exponential path.
                        backoff = (60.0 if resp.status_code == 404 else
                                   min(max(backoff * 2, ROUTER_SSE_TICK * 2),
                                       ROUTER_SSE_BACKOFF_MAX))
                        retry_at = time.monotonic() + backoff
                        await cleanup()
                        continue
                    reader = _spawn(_router_sse_read(resp, client))
                except (httpx.HTTPError, OSError):
                    backoff = min(max(backoff * 2, ROUTER_SSE_TICK * 2),
                                  ROUTER_SSE_BACKOFF_MAX)
                    retry_at = time.monotonic() + backoff
                    await cleanup()
                await asyncio.sleep(ROUTER_SSE_TICK)
        finally:
            await cleanup()

    @staticmethod
    async def _router_sse_read(resp: httpx.Response,
                               client: httpx.AsyncClient) -> bool:
        """Relay SSE frames; return False when the stream failed."""
        clean = False
        try:
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                try:
                    payload = json.loads(line[len("data:"):].strip())
                except (ValueError, UnicodeDecodeError, RecursionError):
                    continue
                if isinstance(payload, dict):
                    manager.broadcast({"type": "router.event",
                                       "data": payload})
            clean = True
        except (httpx.HTTPError, asyncio.IncompleteReadError):
            pass
        finally:
            with suppress(Exception):
                await resp.aclose()
            with suppress(Exception):
                await client.aclose()
        return clean

    async def _revoke_log_sockets() -> None:
        """Cancel and close old-authorization sockets, not just queued events."""
        revoked_generation = _auth_generation
        sessions = [
            (ws, task)
            for ws, (task, generation) in _log_sockets.items()
            if generation != revoked_generation
        ]
        # Interrupt queue waits and blocked sends before awaiting any close;
        # one stalled socket must not prevent the others from being revoked.
        for _ws, task in sessions:
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        for ws, _task in sessions:
            try:
                await ws.close(code=_WS_AUTH_CLOSE_CODE,
                               reason=_WS_AUTH_CLOSE_REASON)
            except Exception:
                # A peer may already have disconnected; revoke the others.
                pass

    # ------------------------------------------------------------------
    # REST: config
    # ------------------------------------------------------------------

    @app.get("/api/config")
    async def get_config() -> dict:
        return {**config.model_dump(), "data_dir": str(DATA_DIR)}

    @app.post("/api/config")
    async def post_config(body: dict[str, Any]) -> dict:
        nonlocal _auth_generation
        # Nested settings objects (panel, dashboard, llama_backend) merge
        # key-by-key over the stored values, like the top level does: a
        # client that posts {"panel": {"host", "port"}} — an API script, or a
        # browser tab still running a shell from before a field existed —
        # must not reset the keys it did not send. Full replacement silently
        # cleared panel.token (auth off) and the TLS paths that way; same
        # class of wipe as #50 / #129 / #130.
        if not isinstance(body, dict):
            return {"ok": False, "error": "config must be a JSON object"}
        current = config.model_dump()
        merged = dict(body)
        for name, value in body.items():
            if isinstance(value, dict) and isinstance(current.get(name), dict):
                merged[name] = {**current[name], **value}
        try:
            new_config = AppConfig.model_validate(merged)
        except ValidationError as exc:
            return {"ok": False, "error": str(exc)}
        # (#110) A non-ASCII token breaks the browser's own fetch (header
        # values must be latin-1), so it is never sendable — reject at save.
        # Enforced here, not as a Pydantic validator: one on the model would
        # also fire on config LOAD and refuse to boot for a user whose
        # on-disk token is already non-ASCII.
        if any(ord(c) > 126 or ord(c) < 33
               for c in new_config.panel.token or ""):
            return {"ok": False, "error":
                    "panel token must be printable ASCII (no spaces) — "
                    "browsers cannot send non-ASCII header values"}
        if (not _is_loopback_host(new_config.panel.host)
                and not (new_config.panel.tls_cert.strip()
                         and new_config.panel.tls_key.strip())):
            return {"ok": False, "error":
                    "non-loopback panel binding requires both TLS certificate and key"}
        token_changed = new_config.panel.token != config.panel.token
        # Merge only the keys present in the body: partial clients (e.g. the
        # settings page, which never sends active_preset_id) must not reset
        # fields they didn't submit — a full-replace wiped the active preset.
        for name in new_config.model_fields:
            if name not in body:
                continue
            setattr(config, name, getattr(new_config, name))
        save_config(config)
        if token_changed:
            # Existing WS handshakes were authorized with the old token.
            # Keep the queue notification as a fallback, but also cancel and
            # close tracked sockets directly: a full queue can drop this event.
            _auth_generation += 1
            manager.broadcast({"type": "auth.changed"})
            await _revoke_log_sockets()
        return {"ok": True, "config": config.model_dump()}

    # ------------------------------------------------------------------
    # REST: path pickers — folder listing + field validation (#84)
    # ------------------------------------------------------------------

    @app.get("/api/browse")
    async def api_browse(path: str = "", kind: str = "dir", show_all: bool = False) -> dict:
        return await asyncio.to_thread(browse_directory, path, kind, show_all)

    @app.post("/api/validate-paths")
    async def api_validate_paths(body: dict[str, Any]) -> dict:
        try:
            return await validate_paths(body)
        except Exception as exc:  # the hints must never break the settings page
            log.exception("path validation failed")
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # REST: presets
    # ------------------------------------------------------------------

    @app.get("/api/presets")
    async def presets_list() -> dict:
        # (#124) `broken`: files present but unreadable — the Presets page
        # renders them as deletable red rows instead of losing them silently
        return {"presets": store.list(), "active_id": config.active_preset_id,
                "broken": store.broken()}

    @app.get("/api/presets/{preset_id}")
    async def presets_get(preset_id: str) -> dict:
        preset = store.get(preset_id)
        if preset is None:
            return {"ok": False, "error": "not found"}
        return {"ok": True, "preset": preset.model_dump()}

    @app.post("/api/presets")
    async def presets_create(body: PresetRequest) -> dict:
        launch = body.launch or LaunchSettings()
        try:
            validate_local_host(launch.host)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        preset = store.create(body.name or "New preset", launch)
        if body.generation is not None:
            preset.launch.generation = body.generation
            store.update(preset.id, generation=body.generation)
        if not config.active_preset_id:
            config.active_preset_id = preset.id
            save_config(config)
        return {"ok": True, "preset": preset.model_dump()}

    @app.put("/api/presets/{preset_id}")
    async def presets_update(preset_id: str, body: PresetRequest) -> dict:
        if body.launch is not None:
            try:
                validate_local_host(body.launch.host)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        preset = store.update(
            preset_id,
            name=body.name,
            launch=body.launch,
            generation=body.generation,
        )
        if preset is None:
            return {"ok": False, "error": "not found"}
        return {"ok": True, "preset": preset.model_dump()}

    @app.post("/api/presets/{preset_id}/duplicate")
    async def presets_duplicate(preset_id: str, name: str = "") -> dict:
        preset = store.duplicate(preset_id, name or None)
        if preset is None:
            return {"ok": False, "error": "not found"}
        return {"ok": True, "preset": preset.model_dump()}

    @app.delete("/api/presets/{preset_id}")
    async def presets_delete(preset_id: str) -> dict:
        deleted = store.delete(preset_id)
        if config.active_preset_id == preset_id:
            config.active_preset_id = ""
            save_config(config)
        return {"ok": deleted}

    @app.post("/api/presets/{preset_id}/activate")
    async def presets_activate(preset_id: str) -> dict:
        if store.get(preset_id) is None:
            return {"ok": False, "error": "not found"}
        config.active_preset_id = preset_id
        save_config(config)
        return {"ok": True, "active_id": config.active_preset_id}

    # ------------------------------------------------------------------
    # REST: models browser
    # ------------------------------------------------------------------

    @app.get("/api/models")
    async def models_list() -> dict:
        root = config.model_root()
        if root is None:
            return {"models": [], "root": ""}
        models = await asyncio.to_thread(list_models, root)
        return {"models": models, "root": str(root)}

    # ------------------------------------------------------------------
    # REST: generation defaults
    # ------------------------------------------------------------------

    @app.get("/api/spec/types")
    async def spec_types() -> dict:
        """All selectable spec types plus the subset the installed build
        documents (from `llama-server --help`). Empty `supported` means
        unknown — the UI treats that as no gating."""
        exe = config.resolved_exe()
        supported: set[str] = set()
        if exe is not None:
            _, supported = await parse_help(exe)
        return {"ok": True, "all": SPEC_TYPES, "supported": sorted(supported)}

    @app.get("/api/generation/defaults")
    async def generation_defaults(preset_id: str = "") -> dict:
        pid = preset_id or (manager.preset_id or config.active_preset_id)
        preset = store.get(pid) if pid else None
        saved = dict(preset.launch.generation) if preset and preset.launch.generation else {}
        params = await proxy.server_params()
        return {
            "ok": True,
            "server_online": proxy.base_url() is not None,
            "server_defaults": params,
            "saved": saved,
            "preset_id": preset.id if preset else (pid or ""),
            "preset_name": preset.name if preset else "",
        }

    @app.put("/api/presets/{preset_id}/generation")
    async def presets_update_generation(preset_id: str, body: dict[str, Any]) -> dict:
        generation = body.get("generation")
        if generation is None:
            generation = {}
        if not isinstance(generation, dict):
            return {"ok": False, "error": "generation must be an object"}
        # (#130) read-modify-write merge: the generation page sends only the
        # fields it rendered, and full replacement silently deleted stored
        # keys the form does not show — the n_predict dual-write, hand-edited
        # or future-build parameters. A null value = explicit field clear;
        # `clear: true` (the page's Reset) is the only full wipe. Same class
        # of full-replace wipe as #50.
        if body.get("clear") is True:
            merged: dict[str, Any] = {}
        else:
            existing = store.get(preset_id)
            if existing is None:
                return {"ok": False, "error": "not found"}
            merged = dict(existing.launch.generation or {})
            for key, value in generation.items():
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = value
        preset = store.update(preset_id, generation=merged)
        if preset is None:
            return {"ok": False, "error": "not found"}
        return {"ok": True, "generation": preset.launch.generation}

    # ------------------------------------------------------------------
    # REST: analytics (per-request history + energy cost)
    # ------------------------------------------------------------------

    def _price() -> float:
        try:
            return max(float(config.energy_price_eur_kwh), 0.0)
        except (TypeError, ValueError):
            return 0.0

    # Plain (sync) defs on purpose: every analytics read is a blocking
    # sqlite scan + Python-side aggregation; as `async def` they ran inline
    # on the event loop — a large "all" range froze the WebSockets and the
    # SSE proxy with it. FastAPI dispatches sync handlers to the threadpool
    # (#106 O1).
    @app.get("/api/analytics/summary")
    def analytics_summary(range: str = "week") -> dict:
        if range not in RANGES:
            return {"ok": False, "error": f"range must be one of {', '.join(RANGES)}"}
        return {"ok": True, "summary": analytics.summary(range, _price())}

    @app.get("/api/analytics/timeseries")
    def analytics_timeseries(range: str = "week", bucket: str = "") -> dict:
        if range not in RANGES:
            return {"ok": False, "error": f"range must be one of {', '.join(RANGES)}"}
        if bucket and bucket not in BUCKETS:
            return {"ok": False, "error": f"bucket must be one of {', '.join(BUCKETS)}"}
        return {"ok": True, **analytics.timeseries(range, _price(), bucket or None)}

    @app.get("/api/analytics/models")
    def analytics_models(range: str = "week") -> dict:
        if range not in RANGES:
            return {"ok": False, "error": f"range must be one of {', '.join(RANGES)}"}
        return {"ok": True, "models": analytics.models(range, _price())}

    @app.get("/api/analytics/records")
    def analytics_records(range: str = "week", limit: int = 100) -> dict:
        if range not in RANGES:
            return {"ok": False, "error": f"range must be one of {', '.join(RANGES)}"}
        limit = max(1, min(int(limit), 500))
        return {"ok": True, "records": analytics.records(range, limit)}

    @app.get("/api/analytics/export")
    def analytics_export(range: str = "week") -> Response:
        if range not in RANGES:
            return JSONResponse({"error": f"range must be one of {', '.join(RANGES)}"}, status_code=400)
        return Response(
            content=analytics.export_csv(range),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=llama-monitor-analytics-{range}.csv"},
        )

    # ------------------------------------------------------------------
    # proxy to the running llama-server
    # ------------------------------------------------------------------

    @app.api_route("/proxy/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def llama_proxy(path: str, request: Request) -> Response:
        # (#94) The preset's llama-server API key is a machine-owner secret.
        # It is injected only when the caller already proved panel access:
        # a panel token is configured (so this /proxy call is gated by it),
        # or the caller is on this machine (loopback). An open remote caller
        # (no token) never sees the key — the server's 401 tells them so.
        token_on = bool(config.panel.token.strip())
        caller = request.client.host if request.client else ""
        inject_key = token_on or (caller != "" and _is_loopback_host(caller))
        if not inject_key:
            await _warn_key_withheld()
        body: Optional[dict[str, Any]] = None
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            chunks = []
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_PROXY_BODY_BYTES:
                    return JSONResponse({"error": "request body too large"}, status_code=413)
                chunks.append(chunk)
            raw = b"".join(chunks)
            if raw:
                try:
                    body = json.loads(raw)
                except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
                    if path.lstrip("/") in INJECT_PATHS:
                        _record_failure(400, path)
                    return JSONResponse({"error": "invalid JSON body"}, status_code=400)
                # (#117) a valid-but-non-object body on a generation path
                # (e.g. `[1,2]`) reached _injected's dict(body) -> ValueError
                # -> raw 500 with no failure record; reject it as 400 now.
                if path.lstrip("/") in INJECT_PATHS and not isinstance(body, dict):
                    _record_failure(400, path)
                    return JSONResponse({"error": "request body must be a JSON object"},
                                        status_code=400)
        headers = dict(request.headers.items())
        query = request.url.query
        is_generation = path.lstrip("/") in INJECT_PATHS

        if proxy.base_url() is None:
            if is_generation:
                _record_failure(503, path)
            return JSONResponse({"error": "llama-server is not running"}, status_code=503)

        try:
            if isinstance(body, dict) and body.get("stream") is True:
                # (#100) the upstream request is sent BEFORE the response is
                # built: status + headers are mirrored, and a non-2xx takes
                # the same path (and analytics failure count) as the
                # non-streaming branch instead of hiding inside a 200 SSE.
                status, out_headers, body_iter = await proxy.stream(
                    request.method, path, body, headers, query, inject_key)
                if status >= 400:
                    content = await read_bounded_bytes(body_iter)
                    if is_generation:
                        _record_failure(status, path)
                    return Response(content=content, status_code=status,
                                    headers=out_headers)
                return StreamingResponse(
                    body_iter,
                    media_type="text/event-stream",
                    headers={**out_headers,
                             "Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"},
                )
            status, out_headers, content = await proxy.request(
                request.method, path, body, headers, query, inject_key)
            if is_generation and status >= 400:
                _record_failure(status, path)
            return Response(content=content, status_code=status, headers=out_headers)
        except ProxyResponseTooLarge as exc:
            if is_generation:
                _record_failure(413, path)
            return JSONResponse({"error": str(exc)}, status_code=413)
        except ProxyOffline as exc:
            if is_generation:
                _record_failure(503, path)
            return JSONResponse({"error": f"llama-server offline: {exc}"}, status_code=503)
        except httpx.HTTPError as exc:
            # (#117) the server accepted the connection and THEN died
            # (ReadError / RemoteProtocolError mid-request — a crash or
            # restart during a proxied generation): mirror as 502 and count
            # the failure, instead of a raw FastAPI 500 that left
            # failed_requests blind.
            log.warning("proxy upstream error on %s: %s: %s",
                        path, type(exc).__name__, exc)
            if is_generation:
                _record_failure(502, path)
            return JSONResponse(
                {"error": f"llama-server connection error: {exc}"},
                status_code=502)

    # ------------------------------------------------------------------
    # REST: app self-update (git pull + tray relaunch, see update.py)
    # ------------------------------------------------------------------

    @app.get("/api/update/check")
    async def update_check(force: bool = False) -> dict:
        return await asyncio.to_thread(app_update.check, force)

    @app.post("/api/update/apply")
    async def update_apply() -> dict:
        res = await asyncio.to_thread(app_update.apply_update)
        if not res.get("ok"):
            return res
        if RESTART_HOOK is None:
            return {
                **res, "restarting": False,
                "note": "update pulled — restart the dev server manually",
            }
        # The hook spawns the relaunched launcher (direct update) or only
        # shuts this process down (deferred: the bootstrap helper merges
        # after exit and relaunches the app itself). Either way the response
        # can be lost in the shutdown race, so the frontend recovers by
        # polling /api/health and reloading.
        try:
            if res.get("deferred"):
                RESTART_HOOK(deferred=True)
            else:
                RESTART_HOOK()
        except Exception:
            log.exception("restart hook failed")
            return {"ok": False, "error": "restart failed — try again"}
        return {**res, "restarting": True}

    @app.get("/api/update/result")
    async def update_result() -> dict:
        # One-shot outcome of a deferred update from the previous launch
        # (None when there is nothing to report).
        return {"result": await asyncio.to_thread(app_update.consume_update_result)}

    # ------------------------------------------------------------------
    # WebSockets
    # ------------------------------------------------------------------

    @app.websocket("/ws/logs")
    async def ws_logs(ws: WebSocket) -> None:
        token_at_connect = config.panel.token
        generation_at_connect = _auth_generation
        queue = manager.subscribe()
        task = asyncio.current_task()
        if task is not None:
            _log_sockets[ws] = (task, generation_at_connect)

        def auth_changed() -> bool:
            return (generation_at_connect != _auth_generation
                    or config.panel.token != token_at_connect)

        try:
            if auth_changed():
                await ws.close(code=_WS_AUTH_CLOSE_CODE,
                               reason=_WS_AUTH_CLOSE_REASON)
                return
            await ws.accept()
            if auth_changed():
                await ws.close(code=_WS_AUTH_CLOSE_CODE,
                               reason=_WS_AUTH_CLOSE_REASON)
                return
            await ws.send_json({
                "type": "init",
                "lines": manager.log_history()[-WS_INIT_LOG_LIMIT:],
                "state": manager.snapshot(),
            })
            while True:
                event = await queue.get()
                if event.get("type") == "auth.changed" or auth_changed():
                    await ws.close(code=_WS_AUTH_CLOSE_CODE,
                                   reason=_WS_AUTH_CLOSE_REASON)
                    break
                await ws.send_json(event)
        except (WebSocketDisconnect, RuntimeError):
            pass
        except asyncio.CancelledError:
            if auth_changed():
                return
            raise
        finally:
            if task is not None and _log_sockets.get(ws, (None, None))[0] is task:
                _log_sockets.pop(ws, None)
            manager.unsubscribe(queue)

    # ------------------------------------------------------------------
    # static frontend
    # ------------------------------------------------------------------

    app.mount("/", _CacheAwareStaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
