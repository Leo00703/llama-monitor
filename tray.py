"""llama-monitor system-tray launcher (Windows + macOS).

Embeds the FastAPI panel (uvicorn) in a daemon thread and shows a tray icon
(pystray) that mirrors server state and offers start / stop / restart /
preset switching / open-panel / update / quit. Windows: the classic system
tray, built into a single .exe with PyInstaller (build_exe.bat / CI).
macOS: a menu bar item via pystray's Cocoa backend (pyobjc-framework-Cocoa,
requirements-tray.txt with a darwin marker).
"""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import shutil
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

# The native/third-party runtime (ctypes, httpx, pystray, uvicorn, PIL and
# the backend package) is imported by _load_stack() below — with retries —
# instead of at module level: in a frozen onefile build those C extensions
# live in the freshly self-extracted %TEMP%\_MEI* folder, and a real-time
# antivirus scan can lock or quarantine DLLs for seconds right after
# extraction. A top-level import would then die with a raw traceback
# (a --noconsole build has no console to show it in); _load_stack()
# retries, and _bootstrap_failure() explains what happened and where to
# look instead (#64).

_BOOTSTRAP_RETRIES = 10
_BOOTSTRAP_RETRY_WAIT = 2.0

# (#150) `--smoke` boots only the panel — pystray/Pillow are tray-only deps
# (requirements-tray.txt), and the documented self-test must run in a
# panel-only venv. Raw argv peek: main() parses args only after the imports.
_SMOKE_ONLY = "--smoke" in sys.argv[1:]
_TRAY_ONLY_PACKAGES = {"pystray", "PIL"}


def _data_dir_fallback() -> Path:
    """Resolve the user data dir without importing backend.config (which
    may itself be the module that failed to import). Mirrors
    backend.config: LLAMA_MONITOR_DATA env var, then the platform default."""
    env = os.environ.get("LLAMA_MONITOR_DATA", "").strip()
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", str(Path.home()))) / "llama-monitor"
    return Path.home() / ".config" / "llama-monitor"


def _bootstrap_failure(exc: BaseException) -> int:
    """Last-resort startup handler: the native runtime could not be
    imported even after retries (#64).

    Uses pure-stdlib facilities only — the modules that failed here
    (ctypes, PIL, ...) are unusable, and a frozen --noconsole build has
    no console for a traceback to land in. Writes a diagnostic log
    (with the DLLs actually found in the self-extracted bundle), and
    outside --smoke shows a detached message box via powershell
    (always present on Windows, no native imports of its own).
    """
    import traceback

    _mp = getattr(sys, "_MEIPASS", None)
    meipass = Path(_mp) if _mp else None
    if meipass is not None and not meipass.exists():
        meipass = None
    if getattr(sys, "frozen", False):
        # next to the executable — the folder the user knows
        log_path = Path(sys.executable).resolve().parent / "llama-monitor-startup-error.log"
    else:
        log_path = _data_dir_fallback() / "startup-error.log"

    dlls = "  (not a frozen build)"
    if meipass is not None and meipass.is_dir():
        found = sorted(
            f"{p.name} ({p.stat().st_size} bytes)"
            for p in meipass.iterdir()
            if p.is_file() and p.suffix.lower() in (".dll", ".pyd")
        )
        dlls = "\n".join(f"  {f}" for f in found) or "  (none found)"
    pyi_env = ", ".join(
        f"{k}={v}" for k, v in sorted(os.environ.items()) if k.startswith("_PYI_")
    ) or "(none)"

    try:
        if not getattr(sys, "frozen", False):
            log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            "llama-monitor startup failure\n"
            f"time: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"python: {sys.version}\n"
            f"frozen: {getattr(sys, 'frozen', False)}\n"
            f"_MEIPASS: {meipass or '(dev mode)'}\n"
            f"TEMP: {os.environ.get('TEMP', '')}\n"
            f"env _PYI_*: {pyi_env}\n"
            f"error: {type(exc).__name__}: {exc}\n"
            "\ntraceback:\n"
            f"{traceback.format_exc()}\n"
            "\nDLLs present in the self-extracted bundle:\n"
            f"{dlls}\n",
            encoding="utf-8",
        )
    except OSError:
        pass

    if "--smoke" not in sys.argv:
        # A detached WinForms dialog (powershell 5.1 is on every Win10/11);
        # skipped in --smoke so CI never blocks on a dialog, and silently
        # dropped if powershell/subprocess are themselves unavailable.
        cause = exc if isinstance(exc, ModuleNotFoundError) else exc.__cause__
        if isinstance(cause, ModuleNotFoundError):
            # (#150) a genuinely missing package is a setup problem, not an
            # antivirus symptom — say so and give the one install command.
            base = ((getattr(cause, "name", "") or "?").split(".") or ["?"])[0]
            if base in _TRAY_ONLY_PACKAGES:
                fix = ("pip install -r requirements-tray.txt\n\n"
                       "pystray and Pillow are tray-only dependencies; the\n"
                       "panel itself and the --smoke self-test do not need them.")
            else:
                fix = "pip install -r requirements.txt"
            body = (
                f"llama-monitor could not start: the Python package '{base}'\n"
                f"is not installed in this Python environment.\n\n{fix}\n\n"
                f"Details: {log_path}"
            )
        elif os.name == "nt":
            body = (
                "A required runtime component could not be loaded.\n\n"
                "This usually means antivirus software quarantined or is still\n"
                "scanning the files the app extracts to the system temp folder,\n"
                "or the executable is incomplete.\n\n"
                "1. Wait a moment, then start llama-monitor again.\n"
                "2. If it keeps failing, add an antivirus exclusion for the\n"
                "   temp folder (or the app folder), then try again.\n"
                "3. Re-download the executable (git pull or the in-app update).\n\n"
                f"Details: {log_path}"
            )
        else:
            body = (
                "A required runtime component could not be loaded.\n\n"
                "1. Wait a moment, then start llama-monitor again.\n"
                "2. If it keeps failing, reinstall the app, or from a checkout\n"
                "   run: pip install -r requirements.txt\n\n"
                f"Details: {log_path}"
            )
        try:
            import subprocess
            if os.name == "nt":
                # (#145) real newlines inside a single-quoted PowerShell string
                # are legal; `n only expands in DOUBLE-quoted strings — the old
                # \n->`n replace made the dialog render literal backtick-n dots.
                ps = ("Add-Type -AssemblyName System.Windows.Forms; "
                      "[System.Windows.Forms.MessageBox]::Show('"
                      + body.replace("'", "''")
                      + "', 'llama-monitor - startup failed')")
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-Command", ps],
                    creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                                   | 0x0200),  # + CREATE_NEW_PROCESS_GROUP
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            elif sys.platform == "darwin":
                _osascript_dialog("llama-monitor — startup failed", body)
        except Exception:
            pass

    try:
        if sys.stderr:
            print(f"llama-monitor startup failure: {exc}\n"
                  f"details: {log_path}", file=sys.stderr)
    except Exception:
        pass
    return 1


def _load_panel_stack() -> None:
    """Panel runtime: config/backend/uvicorn/httpx (requirements.txt)."""
    import httpx as _httpx
    import uvicorn as _uvicorn
    from backend.config import (
        DATA_DIR as _DATA_DIR,
        AppConfig as _AppConfig,
        load_config as _load_config,
        no_window_kwargs as _no_window_kwargs,
        onefile_relaunch_env as _onefile_relaunch_env,
    )
    from backend.main import (
        create_app as _create_app,
        set_restart_hook as _set_restart_hook,
    )
    from backend.process import set_linger_server as _set_linger_server
    globals().update({
        "httpx": _httpx,
        "uvicorn": _uvicorn,
        "DATA_DIR": _DATA_DIR,
        "AppConfig": _AppConfig,
        "load_config": _load_config,
        "no_window_kwargs": _no_window_kwargs,
        "onefile_relaunch_env": _onefile_relaunch_env,
        "create_app": _create_app,
        "set_restart_hook": _set_restart_hook,
        "set_linger_server": _set_linger_server,
    })


def _load_tray_stack() -> None:
    """Tray-only runtime: pystray/PIL + the native helpers (#150 split)."""
    import ctypes as _ctypes
    import pystray as _pystray
    import subprocess as _subprocess
    from PIL import Image as _Image, ImageDraw as _ImageDraw
    globals().update({
        "ctypes": _ctypes,
        "pystray": _pystray,
        "subprocess": _subprocess,
        "Image": _Image,
        "ImageDraw": _ImageDraw,
    })


def _load_stack() -> None:
    """Import the native/third-party runtime and bind it as module globals.

    Retries with a short wait: right after a onefile self-extraction the
    antivirus may still be holding the fresh DLLs, and a failed
    C-extension import is usually transient and succeeds a couple of
    seconds later (#64).

    ModuleNotFoundError is NOT that case — a genuinely absent package does
    not appear after a wait — so it fails fast with the real cause (#150).
    A missing tray-only package explains itself with the one install
    command instead of the antivirus wording.
    """
    last_exc: Optional[BaseException] = None
    for attempt in range(1, _BOOTSTRAP_RETRIES + 1):
        try:
            _load_panel_stack()
            if not _SMOKE_ONLY:
                _load_tray_stack()
        except ModuleNotFoundError as exc:
            base = (exc.name or "").split(".")[0]
            if base in _TRAY_ONLY_PACKAGES:
                raise RuntimeError(
                    f"the Python package '{base}' is missing — the tray launcher needs "
                    f"pip install -r requirements-tray.txt (the panel itself and --smoke "
                    f"do not need it)") from exc
            raise
        except Exception as exc:  # transient DLL locks etc. (#64)
            last_exc = exc
            if attempt < _BOOTSTRAP_RETRIES:
                time.sleep(_BOOTSTRAP_RETRY_WAIT)
            continue
        return
    raise last_exc


try:
    _load_stack()
except Exception as _bootstrap_exc:
    sys.exit(_bootstrap_failure(_bootstrap_exc))

# Named for the historical exe (llama-monitor-tray.exe); the exe was renamed
# to llama-monitor.exe but the name is kept so old + new builds still count
# as one instance (a renamed mutex would let both run and fight over the port).
MUTEX_NAME = "Local\\llama-monitor-tray"
POLL_INTERVAL = 2.0
# (#146) consecutive dead polls (~20 s) before the tray says "panel unreachable"
POLL_FAIL_ALERT = 10
# WM_APP band (#142): the tray posts this to the pystray window to marshal
# icon/title/menu mutations onto the message-loop thread (see apply_state)
WM_APP_TRAY_UI = 0x8001
HEALTH_TIMEOUT = 30.0
TRAY_SIZE = 64
ERROR_ALREADY_EXISTS = 183

STATE_META = {
    "running": ("Running", (34, 197, 94)),
    "external": ("External server", (34, 197, 94)),
    "starting": ("Starting", (234, 179, 8)),
    "restarting": ("Restarting", (234, 179, 8)),
    "error": ("Error", (239, 68, 68)),
    "stopped": ("Stopped", (156, 163, 175)),
}

log = logging.getLogger("llama-monitor.tray")

_state = {"state": "stopped", "label": "Starting…", "error": ""}
_preset_id = ""
_server_port: Optional[int] = None
_presets_cache: list = []
_router = False      # the running server is a multi-model router (#196 p2)
_router_loaded = 0   # …and how many models it has loaded right now
_mark: Optional[Image.Image] = None
_dot_cache: dict = {}
_icon: Optional[pystray.Icon] = None
_mutex = None
_instance_lock = None  # open flock() fd (posix single-instance)
_stop = threading.Event()
_config_ref: Optional[AppConfig] = None
_panel_browser_url = ""


def resource_dir() -> Path:
    """Directory that holds bundled resources (frontend, config.example.json, assets)."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def local_host(config: AppConfig) -> str:
    host = (config.panel.host or "127.0.0.1").strip()
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    return host


def panel_url(config: AppConfig) -> str:
    # https when TLS is configured: PWA installs need a secure context,
    # and https on localhost / tailscale works without extra setup
    scheme = "https" if config.panel.tls_cert.strip() and config.panel.tls_key.strip() else "http"
    host = local_host(config)
    if ":" in host:
        host = f"[{host.strip('[]')}]"
    return f"{scheme}://{host}:{config.panel.port}"


TLS_CA_ENV = "LLAMA_MONITOR_TLS_CA"


def _panel_verify(url: str):
    """Return httpx's verify setting without ever disabling TLS checks.

    System CAs are the default.  ``LLAMA_MONITOR_TLS_CA`` is an explicit
    opt-in for a private CA or a self-signed certificate PEM; it is passed to
    httpx as a CA bundle, never as ``verify=False``.  Environment proxies are
    disabled separately on every token-bearing request.
    """
    if not url.lower().startswith("https:"):
        return True
    ca = os.environ.get(TLS_CA_ENV, "").strip()
    return str(Path(ca).expanduser()) if ca else True


def _check_panel_transport(url: str) -> None:
    """Refuse plaintext non-loopback panel requests before sending headers."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("invalid panel URL")
    if scheme == "http":
        host = parsed.hostname.strip("[]").split("%", 1)[0]
        loopback = host.lower() == "localhost"
        if not loopback:
            try:
                ip = ipaddress.ip_address(host)
                if ip.version == 6 and ip.ipv4_mapped is not None:
                    ip = ip.ipv4_mapped
                loopback = ip.is_loopback
            except ValueError:
                loopback = False
        if not loopback:
            raise ValueError("non-loopback panel access requires HTTPS")


# the tray authenticates with the token from the on-disk config (#92)
_panel_token: str = ""


def _panel_headers() -> dict[str, str]:
    return {"X-Panel-Token": _panel_token} if _panel_token else {}


def _panel_get(url: str, path: str, timeout: float):
    # The top-level helper creates an httpx.Client; keep environment proxies
    # out of requests carrying the panel token.
    _check_panel_transport(url)
    return httpx.get(f"{url}{path}", timeout=timeout, verify=_panel_verify(url),
                     trust_env=False, headers=_panel_headers())


def _panel_post(url: str, path: str, timeout: float, **kwargs):
    _check_panel_transport(url)
    return httpx.post(f"{url}{path}", timeout=timeout, verify=_panel_verify(url),
                      trust_env=False, headers=_panel_headers(), **kwargs)


def load_mark() -> Image.Image:
    global _mark
    if _mark is None:
        path = resource_dir() / "assets" / "tray" / "mark-white.png"
        _mark = Image.open(path).convert("RGBA")
    return _mark


def dot_image(color) -> Image.Image:
    """The mark with a small status dot in the corner, cached per colour."""
    size = TRAY_SIZE
    # macOS: pystray's Cocoa backend resizes the icon to the FULL menu bar
    # thickness, so full-bleed art towers over the neighbours. Draw the mark
    # at ~3/4 with transparent padding instead; after pystray's scale the
    # glyph lands at menu-bar size (#203). Windows keeps full bleed.
    glyph = int(size * 0.75) if sys.platform == "darwin" else size
    off = (size - glyph) // 2
    key = (tuple(color), size, glyph)
    if key in _dot_cache:
        return _dot_cache[key]
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(load_mark().resize((glyph, glyph), Image.Resampling.LANCZOS),
              (off, off))
    draw = ImageDraw.Draw(img)
    # ring/core sized off the glyph (#215): glyph//8 read as a few px on the
    # menu bar — glyph//6 keeps the dot legible without eating the mark
    r = max(3, glyph // 6)
    cx = off + glyph - r - 1
    cy = off + glyph - r  # owner: sit a pixel lower than the old ring
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(0, 0, 0, 255))
    r2 = max(2, r - 2)
    draw.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=(*color, 255))
    _dot_cache[key] = img
    return img


def tray_title(state: str, label: str, error: str = "") -> str:
    title = f"llama-monitor — {label}"
    if state == "error" and error:
        e = error.strip()
        if len(e) > 200:
            e = e[:197] + "…"
        title += f": {e}"
    return title


def apply_state(icon: pystray.Icon, state: str, error: str = "") -> None:
    """Record the new state and refresh icon/tooltip/menu.

    #142: pystray 0.19 has no thread marshaling — on Windows these mutations
    must run on the icon's message-loop thread, because _update_menu() does
    DestroyMenu() on the very HMENU TrackPopupMenuEx() blocks in, and the
    poller changes state exactly while the user watches the menu open. The
    win32 backend dispatches custom messages through _message_handlers, so
    the poller posts a WM_APP and the real work happens on the loop thread
    (queued behind any open popup; applied as soon as it closes)."""
    label, color = STATE_META.get(state, STATE_META["stopped"])
    _state.update({"state": state, "label": label, "error": error or ""})
    if not _post_ui(icon):
        _apply_ui_now(icon)


def _post_ui(icon: pystray.Icon) -> bool:
    """Marshal a UI refresh onto the icon's UI thread. Returns False when the
    icon must be mutated inline (backends without a status-bar queue assert).

    win32: PostMessageW onto the message loop (#142 — the popup-menu race).
    darwin: performSelectorOnMainThread — BoardServices asserts its run-loop
    queue (NSStatusItem setMenu/setStatusImage from a foreign thread traps
    the process with SIGTRAP), so the hop is a hard requirement (#203)."""
    if os.name != "nt":
        if sys.platform == "darwin":
            return _post_ui_cocoa(icon)
        return False
    hwnd = getattr(icon, "_hwnd", None)
    if not hwnd:
        return False
    ctypes.windll.user32.PostMessageW(hwnd, WM_APP_TRAY_UI, 0, 0)
    return True


_cocoa_drainer = None


def _post_ui_cocoa(icon: pystray.Icon) -> bool:
    from Foundation import NSObject

    global _cocoa_drainer
    if _cocoa_drainer is None:
        class _Drainer(NSObject):
            # pyobjc turns EVERY underscore in a method name into a colon in
            # the selector (lm_drain_ -> "lm:drain:"): one underscore == one
            # argument == selector "drain:"
            def drain_(self, payload):
                _apply_ui_now(payload)

        _cocoa_drainer = _Drainer.alloc().init()
    try:
        _cocoa_drainer.performSelectorOnMainThread_withObject_waitUntilDone_(
            "drain:", icon, False)
        return True
    except Exception:
        # inline mutation of the status item from a foreign thread traps the
        # process on Cocoa — never fall back to it; the next poll re-posts
        log.exception("cocoa UI marshal failed — skipping this refresh")
        return True


def _apply_ui_now(icon: pystray.Icon) -> None:
    """The actual icon/title/menu mutations. Only ever call this on the
    icon's message-loop thread (win32) or inline on a backend without the
    popup-menu race."""
    state = _state["state"]
    error = _state["error"]
    label, color = STATE_META.get(state, STATE_META["stopped"])
    icon.icon = dot_image(color)
    icon.title = tray_title(state, label, error)
    icon.update_menu()


def _drain_ui(icon: pystray.Icon) -> int:
    """Message-loop-thread handler for WM_APP_TRAY_UI (#142)."""
    _apply_ui_now(icon)
    return 0


def start_panel(config: AppConfig) -> tuple[threading.Thread, uvicorn.Server]:
    app = create_app()
    ssl_kwargs = {}
    if bool(config.panel.tls_cert.strip()) != bool(config.panel.tls_key.strip()):
        raise ValueError("panel TLS certificate and key must be configured together")
    if config.panel.tls_cert.strip():
        ssl_kwargs = {
            "ssl_certfile": config.panel.tls_cert,
            "ssl_keyfile": config.panel.tls_key,
        }
    cfg = uvicorn.Config(
        app,
        host=config.panel.host or "127.0.0.1",
        port=config.panel.port,
        log_level="warning",
        lifespan="on",
        **ssl_kwargs,
    )
    server = uvicorn.Server(cfg)

    def _run() -> None:
        try:
            server.run()
        except BaseException:
            log.exception("uvicorn server thread crashed")
            raise

    thread = threading.Thread(target=_run, name="uvicorn", daemon=True)
    thread.start()
    return thread, server


def wait_health(url: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not _stop.is_set():
        try:
            if _panel_get(url, "/api/health", 2.0).json().get("ok"):
                return True
        except (httpx.HTTPError, OSError, ValueError):
            pass
        time.sleep(0.4)
    return False


def poll_loop(config: AppConfig, icon: pystray.Icon) -> None:
    global _preset_id, _panel_token, _server_port, _router, _router_loaded
    # (#166) the poll URL is pinned to the one the panel actually BOUND at
    # boot: uvicorn binds at startup and nothing re-binds while it runs, so
    # following a Settings-saved panel.host/port/TLS change to the dead new
    # address reported a healthy panel "unreachable" and made "Open panel"
    # open a dead URL. Token is the only field the panel reads live per
    # request (#92 gate / #146 rotation) — that one is re-read every poll;
    # host/port/TLS apply on the next launch (README says so).
    base = panel_url(config)
    last = object()
    fails = 0
    # menu support data (status row + preset submenu): a throttled
    # /api/presets read — every 30 s and right after any state change —
    # never per poll (#106 O6 banned the per-poll extra GET; 1/15th of that)
    last_presets = 0.0
    force_presets = False
    # same throttle for the router model count (#196 p2): only while the
    # server is a router, never per poll
    last_router = 0.0
    while not _stop.is_set():
        # (#146) re-read config.json every poll for the token: a rotation
        # must not leave the tray on the boot token (a stale token made a
        # 401 JSON parse as the "stopped" state on a running server). A
        # small local file read is fine — #106 O6 only banned the extra
        # GET /api/config.
        try:
            _panel_token = load_config().panel.token.strip()
        except Exception:
            pass  # keep the last good token
        try:
            # one call per poll (#106 O6): /api/state carries
            # active_preset_id — the old second GET /api/config every 2 s
            # forever was pure idle traffic.
            resp = _panel_get(base, "/api/state", 3.0)
            if resp.status_code in (401, 403):
                # (#146) a gated answer must never masquerade as "stopped" —
                # show the gate's own message; the config re-read above makes
                # this self-heal once the on-disk token matches again.
                try:
                    detail = str(resp.json().get("error") or "")
                except ValueError:
                    detail = ""
                key = ("__gated__", detail)
                if key != last:
                    apply_state(
                        icon, "error",
                        detail or "panel rejected the tray token — restart llama-monitor")
                    last = key
                fails = 0
            else:
                state = resp.json()
                preset_id = state.get("active_preset_id") or ""
                # the error text is part of the key: a changed error while the
                # state stays "error" must refresh the tooltip
                key = (state.get("state"), preset_id, state.get("error") or "")
                if key != last:
                    _preset_id = preset_id
                    apply_state(icon, state.get("state") or "stopped",
                                state.get("error") or "")
                    last = key
                    force_presets = True  # status row + submenu right away
                _server_port = state.get("server_port")
                _router = bool(state.get("router"))
                fails = 0
        except (httpx.HTTPError, OSError, ValueError):
            # (#146) silence forever was a lying zombie: after ~20 s of dead
            # polls say so explicitly instead of freezing the last state.
            fails += 1
            if fails == POLL_FAIL_ALERT:
                key = ("__unreachable__", base)
                if key != last:
                    apply_state(icon, "error",
                                f"panel unreachable at {base} — restart llama-monitor")
                    last = key
                _notify("Panel unreachable",
                        f"no answer from {base} for {fails * int(POLL_INTERVAL)} s — "
                        "the panel process may have died; restart llama-monitor "
                        "(host/port/TLS changes in Settings apply on the next launch)")
        force = force_presets
        force_presets = False
        if force or time.monotonic() - last_presets >= 30:
            last_presets = time.monotonic()
            _refresh_presets(base)
        if _router and (force or time.monotonic() - last_router >= 30):
            last_router = time.monotonic()
            _refresh_router(base)
        _stop.wait(POLL_INTERVAL)


def _refresh_presets(base: str) -> None:
    """Menu support cache: preset id/name/model for the status row and the
    "start with preset" submenu. Best-effort — a failed read keeps the last
    good list (the menu stays usable while the panel is briefly unreachable)."""
    global _presets_cache
    try:
        items = _panel_get(base, "/api/presets", 3.0).json().get("presets")
    except (httpx.HTTPError, OSError, ValueError):
        return
    if isinstance(items, list):
        _presets_cache = [
            {"id": p.get("id") or "", "name": p.get("name") or p.get("id") or "?",
             "model": p.get("model") or ""}
            for p in items if isinstance(p, dict) and p.get("id")
        ]


def _refresh_router(base: str) -> None:
    """Loaded-model count for the router status row (#196 p2). Best-effort —
    a failed read (or a build without the /models API) keeps the last good
    count, like _refresh_presets."""
    global _router_loaded
    try:
        data = _panel_get(base, "/api/router/models", 3.0).json().get("data")
    except (httpx.HTTPError, OSError, ValueError):
        return
    if isinstance(data, list):
        _router_loaded = sum(
            1 for m in data
            if isinstance(m, dict)
            and (m.get("status") or {}).get("value") == "loaded")


def _active_model() -> str:
    """Basename of the active/current preset's model, for the status row."""
    for p in _presets_cache:
        if p["id"] == _preset_id and p["model"]:
            return p["model"].replace("\\", "/").rsplit("/", 1)[-1]
    return ""


def _menu_items() -> list:
    # full parity set (#203): status row (state · model · port), the server
    # controls, the preset submenu, open panel, update, quit
    state = _state["state"]
    running = state not in ("stopped", "error")
    row = _state["label"]
    # router mode replaces the model name with the loaded count (#196 p2)
    model = f"router · {_router_loaded} loaded" if _router else _active_model()
    if model:
        row += f" · {model}"
    if _server_port:
        row += f" · :{_server_port}"
    items = [
        pystray.MenuItem(f"llama-monitor — {row}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open panel", open_panel, default=True),
    ]
    if running:
        items.append(pystray.MenuItem("Stop server", stop_server))
        items.append(pystray.MenuItem("Restart server", restart_server,
                                      enabled=bool(_preset_id)))
    else:
        items.append(pystray.MenuItem("Start server", start_server,
                                      enabled=bool(_preset_id)))
    preset_items = [
        # *args, NOT a default param: pystray sizes the call from
        # co_argcount, which counts defaulted params — `lambda pid=…` would
        # be wrapped as action(icon) and the Icon would override the default
        # (#214). With only *args the 0-arg wrapper wins and the default
        # binding survives.
        pystray.MenuItem(p["name"],
                         lambda *_a, pid=p["id"]: start_with_preset(pid))
        for p in _presets_cache
    ] or [pystray.MenuItem("No presets — add one in the panel", None,
                           enabled=False)]
    items.append(pystray.MenuItem("Start with preset", pystray.Menu(*preset_items)))
    items.append(pystray.Menu.SEPARATOR)
    items.append(pystray.MenuItem("Update…", open_update))
    items.append(pystray.MenuItem("Quit", quit_app))
    return items


def open_panel() -> None:
    def _open() -> None:
        try:
            webbrowser.open(_panel_browser_url)
        except Exception:
            log.exception("failed to open panel in browser")

    threading.Thread(target=_open, daemon=True).start()


def _server_action(path: str, preset_id: str = "", timeout: float = 120.0) -> None:
    """POST a server-control endpoint off the icon thread.

    #143: the old 10 s cap expired during the server-side cold path
    (prepare_launch's nvidia-smi probe + the first uncached
    `llama-server --help` under an AV scan) while the server came up anyway.
    The web shell gives start 90 s; stop has a 10 s graceful + 5 s
    force-kill escalation budget server-side. A timeout here does not mean
    the action failed — the panel is still working on it and poll_loop will
    reflect the real state."""
    def _run() -> None:
        base = panel_url(_config_ref)
        try:
            res = _panel_post(base, path,
                              json={"args": [], "preset_id": preset_id},
                              timeout=timeout)
            _report_action(res)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            log.exception("server control failed")
            _notify("Action failed",
                    f"{exc} — the action may still be in progress; check the panel")

    threading.Thread(target=_run, daemon=True).start()


def start_server() -> None:
    if not _preset_id:
        _notify("No preset selected",
                "Select an active preset in the panel first.")
        return
    _server_action("/api/server/start", _preset_id)


def stop_server() -> None:
    _server_action("/api/server/stop", timeout=30.0)


def restart_server() -> None:
    if not _preset_id:
        _notify("No preset selected",
                "Select an active preset in the panel first.")
        return
    _server_action("/api/server/restart", _preset_id)


def start_with_preset(preset_id: str) -> None:
    """Submenu action: switch the server to a given preset — restart when
    one is running (the endpoint re-prepares the launch), start when not."""
    path = ("/api/server/restart"
            if _state["state"] not in ("stopped", "error")
            else "/api/server/start")
    _server_action(path, preset_id)


def open_update() -> None:
    def _open() -> None:
        try:
            webbrowser.open(_panel_browser_url)
        except Exception:
            log.exception("failed to open panel in browser")
        _notify("Updates",
                "Check Settings → App version & updates in the panel.")

    threading.Thread(target=_open, daemon=True).start()


def _report_action(res) -> None:
    """Surface the start/stop outcome (#143).

    Every server-side refusal is HTTP 200 with an {ok:false} envelope —
    port occupied / #95 "refusing to stop it" / preset deleted / flag
    validation errors. Discarding the body made those silently do nothing.
    """
    try:
        body = res.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("ok"):
        return  # success — poll_loop updates the icon state
    if isinstance(body, dict):
        detail = body.get("error") or "; ".join(
            str(e) for e in body.get("errors") or [])
    else:
        detail = ""
    _notify("Action failed", detail or f"the panel returned HTTP {res.status_code}")


def _notify(title: str, message: str) -> None:
    if _icon is not None:
        try:
            _icon.notify(message, title)
        except Exception:
            log.exception("tray notification failed")


def quit_app() -> None:
    _stop.set()
    if _icon is not None:
        _icon.stop()


def acquire_single_instance() -> bool:
    global _mutex
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        return kernel32.GetLastError() != ERROR_ALREADY_EXISTS
    return _acquire_posix_lock()


def _acquire_posix_lock() -> bool:
    """Single instance on macOS/Linux: an flock() on a lock file in the data
    dir (the win32 mutex has no cross-platform equivalent). The fd is held
    for the process lifetime; the kernel releases it on clean exit and on
    crash, so a dead instance never blocks the next launch."""
    import fcntl
    global _instance_lock
    fd = None
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(DATA_DIR / "tray.lock"), os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if fd is not None:
            os.close(fd)
        return False
    _instance_lock = fd
    return True


def _message_box(title: str, text: str) -> None:
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    elif sys.platform == "darwin":
        _osascript_dialog(title, text)
    else:
        log.warning("%s: %s", title, text)


def _osascript_dialog(title: str, text: str) -> None:
    """Detached macOS dialog — osascript ships with every Mac and needs no
    native imports of its own (the same contract as powershell on Windows)."""
    import subprocess as _sp

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    script = (f'display dialog "{esc(text)}" with title "{esc(title)}" '
              f'buttons {{"OK"}} default button 1')
    try:
        _sp.Popen(["osascript", "-e", script],
                  stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
    except Exception:
        log.exception("osascript dialog failed")


def _restart_app(deferred: bool = False) -> None:
    """Quit cleanly after an update (the relaunch handoff).

    deferred=False: spawn the relaunched launcher (direct update — it
    retries the single-instance mutex and waits for this panel to release
    its port). deferred=True: the update-bootstrap ps1 performs the merge
    AFTER this process exits and relaunches the app itself — spawn nothing,
    just shut down. In both cases the llama-server child is left running
    (set_linger_server): the relaunched panel adopts it as an external
    server, so an in-flight inference survives the update and this process
    exits without the stop-timeout waits. Deferred updates have already
    spawned their bootstrap helper; direct updates enable linger only after
    the relaunch spawn succeeds.
    """
    if deferred:
        set_linger_server()
        log.info("update: deferred bootstrap relaunch — exiting without spawning")
        _stop.set()
        if _icon is not None:
            _icon.stop()
        return
    log.info("update: relaunching the launcher")
    try:
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--restarting"]
        else:
            cmd = [sys.executable, str(Path(__file__).resolve()), "--restarting"]
        kwargs = dict(no_window_kwargs())
        if os.name == "nt":
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.DETACHED_PROCESS
        # The frozen app's env carries onefile _PYI_* role vars — a fresh
        # copy of the exe must start as a top-level launcher (see
        # onefile_relaunch_env()).
        kwargs["env"] = onefile_relaunch_env()
        subprocess.Popen(cmd, **kwargs)
    except Exception:
        log.exception("update: failed to spawn the relaunch process — staying up")
        return
    # Do not linger when the relaunch could not be spawned: this process stays
    # up and must retain normal server shutdown behavior.
    set_linger_server()
    _stop.set()
    if _icon is not None:
        _icon.stop()


def _cleanup_stale_mei_dirs() -> None:
    """Remove leftover llama-monitor PyInstaller onefile extraction dirs
    (_MEI*) older than a day — a stuck bootloader parent force-killed by the
    update helper (the "Failed to remove temporary directory" dialog, #34)
    or a crash leaves its ~25MB folder behind. Best-effort.

    #104 targeting — the old sweep deleted ANY old _MEI* (other PyInstaller
    apps' folders, and a >24h-running instance's own extraction):
    - scoped to llama-monitor extractions (our frontend payload);
    - liveness probe = unlink of the extraction's python DLL: Windows
      refuses to DELETE a mapped image (renaming the containing folder does
      NOT fail, so a rename probe cannot work) — AccessDenied means the
      folder is in use: skip it, deleting nothing;
    - the 24h mtime floor stays: fresh extractions — this process's own
      included, it is minutes old at startup — are never candidates, and
      run_tray calls this only after the single-instance claim, so a live
      llama-monitor instance is never touched.
    """
    if os.name != "nt":
        return
    try:
        temp = Path(os.environ.get("TEMP") or os.environ.get("TMP") or "")
        if not temp.is_dir():
            return
        cutoff = time.time() - 86400
        for d in temp.glob("_MEI*"):
            try:
                if not d.is_dir() or d.stat().st_mtime >= cutoff:
                    continue
                if not ((d / "frontend" / "index.html").is_file()
                        and (d / "frontend" / "js" / "app.js").is_file()):
                    continue  # another PyInstaller app's folder — never touch
                dlls = sorted(d.glob("python*.dll"))
                if not dlls:
                    continue  # not a recognisable extraction — leave alone
                dlls[0].unlink()  # AccessDenied while something maps it
                shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    except Exception:
        log.exception("stale _MEI cleanup failed")


def _install_stdout_stderr() -> None:
    # In a --noconsole frozen build sys.stdout/sys.stderr are None. uvicorn's
    # default logging config builds StreamHandlers off sys.stderr, so the first
    # log emit would raise in the (daemon) uvicorn thread and kill the panel.
    # Point both at the null device so those handlers have a valid sink.
    if getattr(sys, "frozen", False) and sys.stdout is None and sys.stderr is None:
        sink = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = sink
        sys.stderr = sink


def setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(DATA_DIR / "launcher.log", encoding="utf-8")
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def shutdown_panel(thread: threading.Thread, server: uvicorn.Server) -> None:
    server.should_exit = True
    thread.join(timeout=20)
    if thread.is_alive():
        server.force_exit = True
        thread.join(timeout=10)


def run_smoke() -> int:
    """Headless self-test used by CI: boot the panel, hit /api/health, exit."""
    global _panel_token
    setup_logging()
    try:
        config = load_config()
    except RuntimeError as exc:
        print(f"smoke FAIL: {exc}")
        return 1
    _panel_token = config.panel.token.strip()
    url = panel_url(config)
    log.info("smoke: starting panel on %s", url)
    panel_thread, server = start_panel(config)
    if wait_health(url, HEALTH_TIMEOUT):
        print(f"smoke OK: panel healthy at {url}")
    else:
        print(f"smoke FAIL: panel not healthy at {url}")
        shutdown_panel(panel_thread, server)
        return 1
    shutdown_panel(panel_thread, server)
    print("smoke OK: panel shut down cleanly")
    return 0


def run_tray(restarting: bool = False) -> int:
    global _icon, _config_ref, _panel_browser_url, _preset_id, _panel_token
    _install_stdout_stderr()
    setup_logging()
    if restarting:
        log.info("restart handoff: waiting for the previous instance to exit")
        deadline = time.time() + 60.0
        acquired = False
        while time.time() < deadline:
            if acquire_single_instance():
                acquired = True
                break
            time.sleep(0.5)
        if not acquired:
            _message_box("llama-monitor", "The previous instance did not release its lock in time.")
            return 1
    elif not acquire_single_instance():
        # A live instance owns the mutex: open its dashboard instead of a
        # popup (#82) — the browser focuses an already-open tab. The probe
        # stays bounded: a frozen first launch can still be extracting
        # under Defender, so wait at most ~10 s.
        url = ""
        try:
            url = panel_url(load_config())
        except RuntimeError:
            pass
        if url and wait_health(url, 10.0):
            webbrowser.open(url)
            return 0
        if url:
            _message_box(
                "llama-monitor",
                "llama-monitor is already starting up — try again in a moment.")
        else:
            _message_box("llama-monitor",
                         "llama-monitor is already running (see system tray).")
        return 0

    # Only after the single-instance claim (#104): never sweep _MEI* folders
    # while another llama-monitor instance owns the machine.
    _cleanup_stale_mei_dirs()

    try:
        config = load_config()
    except RuntimeError as exc:
        _message_box("llama-monitor", f"Could not read configuration:\n{exc}")
        return 1

    _config_ref = config
    _panel_token = config.panel.token.strip()
    _panel_browser_url = panel_url(config)
    url = panel_url(config)

    set_restart_hook(_restart_app)

    if restarting:
        # The old process releases its port before its mutex (the panel
        # shuts down before the process exits); wait for the port to be
        # free before binding our own.
        deadline = time.time() + 60.0
        while time.time() < deadline:
            try:
                _panel_get(url, "/api/health", 1.0)
            except (httpx.HTTPError, OSError, ValueError):
                break
            time.sleep(0.5)

    log.info("starting panel on %s", url)
    thread, server = start_panel(config)
    if not wait_health(url, HEALTH_TIMEOUT):
        shutdown_panel(thread, server)
        _message_box(
            "llama-monitor",
            f"The panel could not start on {url}.\n"
            "The port may be in use by another instance.",
        )
        return 1

    try:
        initial = _panel_get(url, "/api/state", 3.0).json()
    except (httpx.HTTPError, OSError, ValueError):
        initial = {"state": "stopped"}
    # active_preset_id is folded into /api/state (#106 O6: the tray must never
    # GET /api/config) — same read as the poller (#153).
    _preset_id = initial.get("active_preset_id") or ""
    _server_port = initial.get("server_port")
    _refresh_presets(url)  # status row + submenu ready before the first open

    label, color = STATE_META.get(initial.get("state"), STATE_META["stopped"])
    _state.update(
        {"state": initial.get("state", "stopped"), "label": label,
         "error": initial.get("error") or ""}
    )

    icon = pystray.Icon(
        "llama-monitor",
        dot_image(color),
        tray_title(initial.get("state", "stopped"), label, initial.get("error") or ""),
        pystray.Menu(_menu_items),
    )
    _icon = icon

    # pystray win32 dispatches every window message through this table
    # (_win32._dispatcher) — registering a WM_APP handler gives apply_state a
    # thread-safe hop onto the message-loop thread (#142).
    handlers = getattr(icon, "_message_handlers", None)
    if handlers is not None:
        handlers[WM_APP_TRAY_UI] = lambda w, l: _drain_ui(icon)

    poller = threading.Thread(
        target=poll_loop, args=(config, icon), name="tray-poller", daemon=True
    )
    poller.start()

    icon.run()

    log.info("tray loop exited, shutting down panel")
    _stop.set()
    shutdown_panel(thread, server)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="llama-monitor tray launcher")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="headless self-test: boot the panel, check health, exit",
    )
    parser.add_argument(
        "--restarting",
        action="store_true",
        help="internal: relaunched after an update — wait for the previous instance",
    )
    args = parser.parse_args()

    if args.smoke:
        return run_smoke()

    if os.name != "nt" and sys.platform != "darwin":
        print("The tray launcher is only available on Windows and macOS.")
        return 2

    return run_tray(restarting=args.restarting)


if __name__ == "__main__":
    sys.exit(main())
