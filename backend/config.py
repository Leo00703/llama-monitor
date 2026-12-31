"""Application configuration, cross-platform via pathlib.

config.json and all persistent data (presets, analytics DB) live in a stable
per-user directory OUTSIDE the repository, so git operations (clone,
`git clean -fdx`, sync) can never wipe user data:

  Windows:  %APPDATA%/llama-monitor
  other:    $XDG_CONFIG_HOME/llama-monitor (default ~/.config/llama-monitor)

Override the location with the LLAMA_MONITOR_DATA environment variable.
Legacy data left in the repo (config.json, data/) is migrated automatically
on startup (idempotent, merge-based, never deletes data it cannot verify).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

log = logging.getLogger("llama-monitor.config")

# Bundle root: the repo in a source run, the PyInstaller extraction dir
# (_MEIPASS) in a frozen one — bundled resources (config.example.json,
# frontend/, assets/) live here in both cases.
_BUNDLE_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = _BUNDLE_ROOT / "config.example.json"


def _legacy_root() -> Path:
    """Where in-repo legacy data (config.json, data/) lives.

    A frozen single-file build executes from a temp extraction dir, so
    __file__ is useless for legacy lookup — the legacy files sit next to
    the exe (the repo root in the standard workflow), hence the exe folder.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return _BUNDLE_ROOT


LEGACY_CONFIG = _legacy_root() / "config.json"
LEGACY_DATA_DIR = _legacy_root() / "data"


def default_data_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "llama-monitor"


_override = os.environ.get("LLAMA_MONITOR_DATA", "").strip()
DATA_DIR = Path(_override).expanduser() if _override else default_data_dir()
CONFIG_PATH = DATA_DIR / "config.json"
PRESETS_DIR = DATA_DIR / "presets"


def ensure_private_dir(path: Path) -> None:
    """Create an app-data directory and keep it owner-only on POSIX."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        try:
            path.chmod(0o700)
        except OSError:
            log.warning("could not restrict application data directory permissions")


def write_text_private(path: Path, text: str) -> None:
    """Atomically-writeable temp file with owner-only POSIX permissions."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    if os.name != "nt":
        path.chmod(0o600)


def normalize_path_str(value: str) -> str:
    """Canonicalize a user-entered path string (issue #84).

    Strips surrounding whitespace, matched pairs of surrounding quotes
    (Explorer "Copy as path" and Finder "Copy Path" quote the clipboard),
    and trailing path separators — so a pasted ``"C:\\llama\\"`` is stored
    as ``C:\\llama`` instead of silently failing every existence check.
    ``~`` is left as written (the consumers expanduser()); drive roots
    (``C:\\``) keep their separator.
    """
    s = (value or "").strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    while len(s) > 1 and s[-1] in "/\\" and not re.fullmatch(r"[A-Za-z]:[/\\]", s):
        s = s[:-1]
    return s


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def _is_same_file(a: Path, b: Path) -> bool:
    """True when both paths name one and the same existing file.

    Identity (device+inode, and path casefolding where the platform has it)
    rather than content: bytes-comparing a file against itself is always
    "identical", which is what made #107 delete the live presets.
    """
    try:
        if os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(
            os.path.realpath(str(b))
        ):
            return True
    except OSError:
        pass
    try:
        sa, sb = a.stat(), b.stat()
        return sa.st_dev == sb.st_dev and sa.st_ino == sb.st_ino
    except OSError:
        return False


def migrate_legacy_data() -> None:
    """Merge old in-repo config/data into DATA_DIR (the single source of truth).

    Idempotent and merge-based: every legacy file is handled on its own, so a
    pre-existing destination never blocks the rest of the migration. The
    destination always wins a name collision (the live data dir stays
    authoritative); a legacy file whose content is already present in the
    destination is dropped, and anything that cannot be merged automatically
    (config.json, analytics.db, conflicting presets) is left in place with a
    warning — this function never deletes data it cannot verify.
    """
    try:
        ensure_private_dir(DATA_DIR)
    except OSError as exc:
        raise RuntimeError(f"cannot create data directory {DATA_DIR}: {exc}") from exc

    if LEGACY_CONFIG.is_file():
        if CONFIG_PATH.exists():
            log.warning(
                "legacy config %s and live config %s both exist; both kept — "
                "merge manually if the legacy one holds values you need",
                LEGACY_CONFIG,
                CONFIG_PATH,
            )
        else:
            try:
                shutil.move(str(LEGACY_CONFIG), str(CONFIG_PATH))
                log.warning("migrated legacy config %s -> %s", LEGACY_CONFIG, CONFIG_PATH)
            except OSError as exc:
                log.error("could not migrate legacy config %s: %s", LEGACY_CONFIG, exc)

    if LEGACY_DATA_DIR.is_dir():
        presets_src = LEGACY_DATA_DIR / "presets"
        if presets_src.is_dir():
            PRESETS_DIR.mkdir(parents=True, exist_ok=True)
            moved = dropped = kept = 0
            for f in sorted(presets_src.iterdir()):
                if not f.is_file():
                    continue
                target = PRESETS_DIR / f.name
                if target.exists():
                    if _is_same_file(f, target):
                        continue  # source IS the live file (#107): never touch it
                    elif _same_file(f, target):
                        try:
                            f.unlink()  # exact duplicate of the live preset
                            dropped += 1
                        except OSError as exc:
                            log.error("could not drop duplicate legacy preset %s: %s", f, exc)
                    else:
                        kept += 1  # conflict: live preset wins, legacy kept
                    continue
                try:
                    shutil.move(str(f), str(target))
                    moved += 1
                except OSError as exc:
                    log.error("could not migrate legacy preset %s: %s", f, exc)
            if moved:
                log.warning("migrated %d legacy preset(s) -> %s", moved, PRESETS_DIR)
            if dropped:
                log.warning(
                    "dropped %d legacy preset(s) already present in %s", dropped, PRESETS_DIR
                )
            if kept:
                log.warning(
                    "%d legacy preset(s) in %s conflict with the live %s — live kept, "
                    "legacy copy left in place",
                    kept,
                    presets_src,
                    PRESETS_DIR,
                )
            try:
                presets_src.rmdir()  # only succeeds once empty
            except OSError:
                pass

        db_src = LEGACY_DATA_DIR / "analytics.db"
        db_dst = DATA_DIR / "analytics.db"
        if db_src.is_file():
            if db_dst.exists():
                log.warning(
                    "legacy %s and live %s both exist; both kept "
                    "(SQLite files are not merged automatically)",
                    db_src,
                    db_dst,
                )
            else:
                try:
                    shutil.move(str(db_src), str(db_dst))
                    log.warning("migrated legacy %s -> %s", db_src, db_dst)
                except OSError as exc:
                    log.error("could not migrate legacy %s: %s", db_src, exc)

        try:
            if LEGACY_DATA_DIR.is_dir() and not any(LEGACY_DATA_DIR.iterdir()):
                LEGACY_DATA_DIR.rmdir()
        except OSError:
            pass


migrate_legacy_data()


class PanelSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)
    # optional panel token (#92): when set, every /api (except /api/health),
    # /proxy and /ws request must carry it — X-Panel-Token header, or
    # ?token= on the WebSocket (browsers cannot set headers there).
    token: str = ""
    # optional TLS (empty = plain http): the paths point at a PEM cert and
    # its key. Needed for PWA installs on LAN / tailscale — browsers only
    # offer "install as app" on a secure context (https or localhost).
    tls_cert: str = ""
    tls_key: str = ""

    @field_validator("tls_cert", "tls_key", mode="before")
    @classmethod
    def _normalize_paths(cls, v):  # canonical stored value (#84)
        return normalize_path_str(v) if isinstance(v, str) else v

    @model_validator(mode="after")
    def _tls_pair(self):
        if bool(self.tls_cert.strip()) != bool(self.tls_key.strip()):
            raise ValueError("TLS certificate and key must be configured together")
        return self


class LlamaBackendPending(BaseModel):
    """A build that is available/downloaded but not yet applied."""

    tag: str = ""            # e.g. "b10588"
    variant: str = ""
    state: str = "available"  # available | downloaded


class LlamaBackendSettings(BaseModel):
    """llama.cpp backend (build) update settings — see backend_update.py."""

    channel: str = "stable"     # stable (pinned nightly) | nightly
    auto_download: bool = False
    variant: str = "cpu"        # open set, discovered from the release:
                                # cpu | vulkan | cuda-<ver> | rocm-… | sycl-…
    storage_dir: str = ""       # "" = sibling of the current build folder
    last_check: str = ""        # local ISO timestamp of the last check
    # Optional sha256 hex (or "sha256:<hex>") pinned by the user for the
    # downloaded build archive; a mismatch aborts the install (#96).
    # Empty = no pin (the download is only size-verified).
    expected_sha256: str = ""
    pending: Optional[LlamaBackendPending] = None

    @field_validator("storage_dir", mode="before")
    @classmethod
    def _normalize_paths(cls, v):  # canonical stored value (#84)
        return normalize_path_str(v) if isinstance(v, str) else v


class DashboardSettings(BaseModel):
    """Dashboard display settings."""

    usage_style: Literal["graph", "bar"] = "graph"


class AppConfig(BaseModel):
    """Live configuration, persisted to config.json (machine specific)."""

    llama_server_exe: str = ""
    models_root: str = ""
    # 9931 = llama.cpp's default server port since b11521 (was 8080; #187).
    # Existing saved configs keep their stored value — only the field default
    # for a config that lacks the key changes.
    default_server_port: int = Field(9931, ge=1, le=65535)
    panel: PanelSettings = Field(default_factory=PanelSettings)
    active_preset_id: str = ""
    energy_price_eur_kwh: float = 0.20
    energy_overhead_w: float = 0.0
    update_check_minutes: int = Field(default=5, ge=0, le=1440)  # 0 = off
    dashboard: DashboardSettings = Field(default_factory=DashboardSettings)
    llama_backend: LlamaBackendSettings = Field(default_factory=LlamaBackendSettings)

    @field_validator("llama_server_exe", "models_root", mode="before")
    @classmethod
    def _normalize_paths(cls, v):  # canonical stored value (#84)
        return normalize_path_str(v) if isinstance(v, str) else v

    def model_root(self) -> Optional[Path]:
        """Resolved models root directory, or None if unset."""
        if not self.models_root.strip():
            return None
        return Path(self.models_root).expanduser()

    def resolved_exe(self) -> Optional[str]:
        """Resolve the llama-server executable path (PATH lookup supported)."""
        exe = self.llama_server_exe.strip()
        if not exe:
            return None
        return resolve_exe_path(exe)


def resolve_exe_path(exe: str) -> Optional[str]:
    """Resolve an executable path, tolerating a directory that *contains* it.

    Users often paste the folder an extracted llama.cpp build lives in
    (e.g. ``C:\\llama-b10448-...\\``) instead of the server exe inside it.
    Windows' CreateProcess cannot launch a directory (it fails with WinError
    5, "access denied"), so we resolve to the exe within it — both the
    Windows (``llama-server.exe``) and the Linux/macOS (``llama-server``)
    names.

    Values reaching here are already normalized by the AppConfig validator;
    the extra normalize covers callers feeding a raw string (defense in
    depth, #84).
    """
    exe = normalize_path_str(exe)
    path = Path(exe).expanduser()
    if path.is_dir():
        for name in ("llama-server.exe", "llama-server"):
            candidate = path / name
            if candidate.exists():
                log.warning(
                    "llama_server_exe points at a directory; using %s", candidate
                )
                return str(candidate)
        log.error(
            "llama_server_exe points at a directory without llama-server: %s",
            path,
        )
        return None
    if path.exists():
        return str(path)
    if "/" not in exe and "\\" not in exe:
        return shutil.which(exe)
    return None


def _ps_single_quote(value: str) -> str:
    """Quote data for a fixed PowerShell -Command script."""
    if "\0" in value:
        raise ValueError("NUL is not valid in a launch path or argument")
    return "'" + value.replace("'", "''") + "'"


def spawn_argv(exe: str, *args: str) -> list[str]:
    """Build the argv used to launch the server executable.

    Windows' CreateProcess cannot execute .bat/.cmd files directly. A fixed
    PowerShell launcher receives the batch path and argv as quoted data and
    splats the resulting array; untrusted values are never interpolated into
    a cmd.exe command line, where `&` and other metacharacters could run a
    second command. Plain executables are returned unchanged.
    """
    if os.name == "nt" and exe.lower().endswith((".bat", ".cmd")):
        payload = json.dumps(list(args), ensure_ascii=True)
        script = (
            f"$bat = {_ps_single_quote(exe)}; "
            f"$argv = @(ConvertFrom-Json -InputObject {_ps_single_quote(payload)}); "
            "& $bat @argv; exit $LASTEXITCODE"
        )
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]
    return [exe, *args]


def no_window_kwargs() -> dict:
    """Spawn kwargs that keep console-app children (llama-server, nvidia-smi,
    ...) from flashing a console window when the panel runs windowless
    (frozen --noconsole build) on Windows. Harmless empty dict elsewhere."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def loopback_bind(bind: str | None) -> bool:
    """True when a server bound to `bind` is reachable on 127.0.0.1.

    (#112) Empty/loopback/wildcard binds are; a server bound to a specific
    NIC address is NOT — its loopback port never opens, so the panel's
    readiness probe and its internal HTTP calls must dial the bound host.
    """
    h = (bind or "").strip().strip("[]")
    return (not h or h in ("0.0.0.0", "::", "localhost", "::1")
            or h.startswith("127."))


def server_client_host(bind: str | None) -> str:
    """Host the panel dials to reach a server bound to `bind` (#112);
    URL-safe (bare IPv6 gets bracketed)."""
    if loopback_bind(bind):
        return "127.0.0.1"
    h = (bind or "").strip().strip("[]")
    return f"[{h}]" if ":" in h else h


def _canonical_ip(value: str):
    value = value.strip().strip("[]").split("%", 1)[0]
    ip = ipaddress.ip_address(value)
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


@lru_cache(maxsize=1)
def _local_interface_ips() -> frozenset[str]:
    """Canonical addresses assigned to this machine's network interfaces."""
    import psutil

    found: set[str] = set()
    try:
        interfaces = psutil.net_if_addrs()
    except (OSError, psutil.Error):
        return frozenset()
    for addresses in interfaces.values():
        for address in addresses:
            try:
                found.add(str(_canonical_ip(address.address)))
            except (ValueError, AttributeError):
                continue
    return frozenset(found)


def _is_local_ip(ip) -> bool:
    return bool(ip.is_loopback or ip.is_unspecified or str(ip) in _local_interface_ips())


def is_local_host(host: str) -> bool:
    """Whether a bind/proxy host can only refer to this machine.

    Wildcard and loopback binds are allowed. A specific NIC address or a
    hostname is allowed only when every resolved address belongs to a local
    interface; private/remote addresses are not trusted by heuristic.
    """
    if not isinstance(host, str):
        return False
    value = host.strip()
    if not value or value.lower() == "localhost" or value in ("0.0.0.0", "::"):
        return True
    if any(c in value for c in ("/", "@", "?", "#")) or "://" in value:
        return False
    if value.startswith("[") and not value.endswith("]"):
        return False
    try:
        return _is_local_ip(_canonical_ip(value))
    except ValueError:
        pass
    # Hostnames are accepted only when they resolve exclusively locally.
    if ":" in value or any(c.isspace() for c in value):
        return False
    try:
        infos = socket.getaddrinfo(value, None, type=socket.SOCK_STREAM)
    except (OSError, socket.gaierror):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            if not _is_local_ip(_canonical_ip(info[4][0])):
                return False
        except (ValueError, IndexError, TypeError):
            return False
    return True


def validate_local_host(host: str) -> str:
    if not is_local_host(host):
        raise ValueError(
            "server host must be loopback, a wildcard bind, or a local interface address"
        )
    return host


def onefile_relaunch_env() -> dict[str, str]:
    """Environment for (re)launching the frozen onefile exe.

    PyInstaller >= 6.22 infers the onefile role (launcher vs application
    child) purely from the inherited ``_PYI_*`` variables and validates
    that a child's parent process is the same executable — so a running
    frozen app must never pass its own environment to a fresh copy of
    itself, or the new instance dies with "Security validation failure:
    parent process has different executable!". Strip the ``_PYI_*``
    variables and set the documented PYINSTALLER_RESET_ENVIRONMENT escape
    hatch (unconditional environment reset in the bootloader).
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_")}
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


# Windows-shaped placeholders from older config.example.json revisions: on a
# non-Windows install they can never be a real path, so they are swapped for
# the neutral seed values (bare exe name resolved via PATH, ~-expanded root).
_LEGACY_PLACEHOLDERS = {
    "llama_server_exe": ("c:/path/to/llama-server.exe", "llama-server"),
    "models_root": ("c:/path/to/models", "~/models"),
}


def load_config() -> AppConfig:
    """Load config.json, seeding it from the example file on first run."""
    if not CONFIG_PATH.exists():
        if EXAMPLE_PATH.exists():
            shutil.copyfile(EXAMPLE_PATH, CONFIG_PATH)
        else:
            return AppConfig()
    try:
        cfg = AppConfig.model_validate(json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise RuntimeError(f"config.json is invalid: {exc}") from exc
    if os.name != "nt":
        changed = False
        for key, (old, new) in _LEGACY_PLACEHOLDERS.items():
            if str(getattr(cfg, key)).strip().lower() == old:
                setattr(cfg, key, new)
                changed = True
        if changed:
            save_config(cfg)
    return cfg


_save_lock = threading.Lock()


def save_config(cfg: AppConfig) -> None:
    """Atomically persist the configuration to config.json.

    (#111) Callers span the threadpool (sync routes) AND the event loop
    (be_* async paths) of one process, so the write+replace is serialized
    by a module lock; the unique tmp name additionally keeps two writer
    processes from clobbering each other's in-flight temp file.
    """
    payload = json.dumps(cfg.model_dump(), indent=2) + "\n"
    tmp = CONFIG_PATH.with_name(
        f"config.json.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    with _save_lock:
        try:
            write_text_private(tmp, payload)
            # Windows: an open destination handle without share-delete
            # (Defender scanning the fresh rename, an editor, another
            # Python >= 3.13 reader) makes the replace fail with Access
            # denied; such holds are short, so retry briefly before failing.
            for attempt in range(5):
                try:
                    tmp.replace(CONFIG_PATH)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            # no-op after a successful replace (tmp was moved); cleans up
            # the partial after a failed write/replace instead of leaking
            tmp.unlink(missing_ok=True)
