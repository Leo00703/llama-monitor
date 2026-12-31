"""llama.cpp backend (llama-server build) updates: check / download / verify.

Unlike the app self-update (update.py — a git pull of the running panel),
swapping the backend is simple file work: the panel owns the llama-server
process, so the flow is stop → extract → verify `--version` → flip the
config → start. No running-exe lock dance is involved.

Release facts (ggml-org/llama.cpp, verified against b11304, 2026-10):
- since v0.2.0 releases are two-track: `vX.Y.Z` stable tags ship NO
  binaries, only a `nightly-tag.txt` asset containing the pinned nightly
  tag; `b[NNNN]` nightly tags ship the prebuilt archives for every master
  commit. So the *stable channel* downloads the pinned nightly zip.
- the asset lines are NOT stable: a release ships win/ubuntu/macos/android
  × x64/arm64/s390x × cpu/vulkan/cuda/rocm/openvino/sycl/opencl, and the
  toolkit versions inside the names move (win-cuda-13.3 → 13.4, ROCm,
  OpenVINO). Nothing here declares them — `parse_build_asset` reads them
  (#85). CUDA prebuilts exist for Windows AND Linux.
- Windows zips are flat (no wrapper folder): `llama-server.exe` sits at
  the zip root.
- `llama-server --version` prints to STDERR:
  `version: X.Y.Z-dev (build N, commit <sha>)` — official prebuilts report
  a real build number + commit; local/PR builds report `build 0, commit
  unknown`. That is the provenance signal (custom builds are never
  auto-updated).
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import hashlib
import inspect
import json
import logging
import math
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
import zlib
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Optional

import httpx

from .config import DATA_DIR, no_window_kwargs, spawn_argv

# See backend/process.py _spawn: unreferenced tasks can be GC'd
# mid-flight (#105).
_bg_tasks: set = set()

log = logging.getLogger("llama-monitor.backend")


def _spawn(coro) -> "asyncio.Future":
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task

GITHUB_REPO = "ggml-org/llama.cpp"
API_BASE = f"https://api.github.com/repos/{GITHUB_REPO}"
USER_AGENT = "llama-monitor"
MANIFEST_NAME = "llama-monitor.json"
RELEASE_CACHE_TTL = 1800.0  # s — 2 checks/day + manual checks stay well within the API limit


class UpdateError(Exception):
    """Backend update failure with a user-facing message."""


@dataclass
class BuildInfo:
    version: str
    build: int
    commit: str

    @property
    def official(self) -> bool:
        # local/PR builds report "build 0, commit unknown"
        return self.build > 0 and self.commit not in ("", "unknown")

    @property
    def tag(self) -> Optional[str]:
        return f"b{self.build}" if self.official else None


_BTAG_RE = re.compile(r"^b(\d+)$")
_VERSION_RE = re.compile(
    r"version:\s*([0-9A-Za-z.+\-]+)\s*\(build\s*(\d+),\s*commit\s*([0-9a-fA-F]+|unknown)\)"
)

# ----------------------------------------------------------------------
# release asset discovery (#85)
# ----------------------------------------------------------------------
# Variant names are PARSED from the release, never declared here: llama.cpp
# renames its prebuilts whenever a toolkit bumps (cuda-13.3 -> cuda-13.4 in
# 2026-09, ROCm/OpenVINO regularly) and adds whole new lines (macOS, arm64,
# Linux CUDA). The old static table broke the updater on someone else's
# release day. Grammar, verified against b11304 (35 assets):
#   llama-<tag>-bin-<platform>[-<backend>[-<version>]][-<arch>].<zip|tar.gz>
#   cudart-llama-[-<tag>-]bin-<platform>-cuda-<version>-<arch>.<...>
# The arch token position is NOT fixed — `win-cpu-x64` and
# `linux-arm64-snapdragon` both occur. Non-`-bin-` assets (llama-ui.tar.gz,
# llama-<tag>-xcframework.zip) never match.
_BUILD_ASSET_RE = re.compile(
    r"^llama-(?P<tag>b\d+|v[\d.]+(?:-[0-9A-Za-z.]+)?)-bin-(?P<rest>.+?)\.(?:zip|tar\.gz)$")
_CUDART_ASSET_RE = re.compile(
    r"^cudart-llama-(?:(?P<tag>b\d+|v[\d.]+)-)?bin-(?P<rest>.+?)\.(?:zip|tar\.gz)$")

_ARCH_TOKENS = {"x64", "arm64", "arm", "s390x", "ppc64", "ppc64le", "riscv64",
                "loongarch64", "wasm32"}
_PLATFORM_TOKENS = {"win": "win", "windows": "win", "ubuntu": "linux",
                    "linux": "linux", "macos": "macos", "android": "android"}
_BACKEND_LABELS = {"cpu": "CPU", "vulkan": "Vulkan", "cuda": "CUDA",
                   "rocm": "ROCm", "openvino": "OpenVINO", "sycl": "SYCL",
                   "opencl": "OpenCL", "snapdragon": "Snapdragon",
                   "metal": "Metal"}
# Picker order: the plain build first, then Vulkan, then CUDA, then the rest.
_BACKEND_RANK = {"cpu": 0, "vulkan": 1, "cuda": 2}


def local_platform() -> str:
    """Asset-name platform token for this machine: win | linux | macos."""
    if os.name == "nt":
        return "win"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def local_arch() -> str:
    """Asset-name arch token for this machine (x64 / arm64 / ...)."""
    m = (platform.machine() or "").lower()
    if m in ("amd64", "x86_64", "x64"):
        return "x64"
    if m in ("arm64", "aarch64", "arm"):
        return "arm64"
    return m or "x64"


def _variant_id(backend: str, version: str) -> str:
    return "cpu" if backend == "cpu" else (f"{backend}-{version}" if version else backend)


def _parse_rest(rest: str) -> Optional[dict[str, Any]]:
    """`<platform>[-<backend>[-<version>]][-<arch>]` -> the match parts.

    None when the name is not a server build for a known platform/arch."""
    toks = rest.split("-")
    plat = _PLATFORM_TOKENS.get(toks[0])
    if plat is None or len(toks) < 2:
        return None
    arch = next((t for t in toks[1:] if t in _ARCH_TOKENS), "")
    if not arch:
        return None
    middle = [t for t in toks[1:] if t != arch]
    backend = middle[0] if middle else "cpu"
    version = ".".join(middle[1:])
    major = int(version.split(".")[0]) if version[:1].isdigit() else 0
    return {
        "platform": plat, "arch": arch, "backend": backend,
        "version": version, "major": major,
        "variant": _variant_id(backend, version),
        "label": _backend_label(backend, version),
    }


def _backend_label(backend: str, version: str) -> str:
    base = _BACKEND_LABELS.get(backend, backend.capitalize())
    return f"{base} {version}" if version else base


def parse_build_asset(name: str) -> Optional[dict[str, Any]]:
    """Parsed `llama-<tag>-bin-...` asset, or None (not a server build)."""
    m = _BUILD_ASSET_RE.match(name)
    if not m:
        return None
    parts = _parse_rest(m.group("rest"))
    if parts is None:
        return None
    return {"name": name, "tag": m.group("tag"), "kind": "build", **parts}


def parse_cudart_asset(name: str) -> Optional[dict[str, Any]]:
    """Parsed CUDA-runtime companion asset. Its tag segment is optional: the
    Windows asset carries none (the DLLs depend only on the CUDA major), the
    Linux one always carries the build tag."""
    m = _CUDART_ASSET_RE.match(name)
    if not m:
        return None
    parts = _parse_rest(m.group("rest"))
    if parts is None:
        return None
    return {"name": name, "tag": m.group("tag") or "", "kind": "cudart", **parts}


_STABLE_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")


def is_valid_tag(tag: str) -> bool:
    """Shape check for a llama.cpp release tag: nightly (`b10566`) or stable
    (`v0.5.0`). Caller-supplied tags must pass this before being used in
    paths that later get rmtree'd (#97)."""
    t = (tag or "").strip()
    return bool(_BTAG_RE.match(t) or _STABLE_TAG_RE.match(t))


def is_valid_variant(variant: str) -> bool:
    """Shape check for a stored variant id (cpu / vulkan / cuda-13.4 /
    openvino-2026.4 / sycl-fp16 / ...). The set is open on purpose — it is
    whatever the release ships (#85), so it must not be an enum."""
    return bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9.]+){0,3}", variant or ""))


def variants_available(assets: list[dict], plat: Optional[str] = None,
                       arch: Optional[str] = None) -> list[dict[str, Any]]:
    """The variants a release asset list ships for one platform+arch."""
    plat = local_platform() if plat is None else plat
    arch = local_arch() if arch is None else arch
    out: dict[str, dict[str, Any]] = {}
    for a in assets:
        p = parse_build_asset(a.get("name") or "")
        if not p or p["platform"] != plat or p["arch"] != arch:
            continue
        out.setdefault(p["variant"], {
            "variant": p["variant"], "label": p["label"], "backend": p["backend"],
            "version": p["version"], "major": p["major"], "arch": p["arch"],
            "platform": p["platform"], "asset": p["name"],
            "size_bytes": a.get("size") or 0,
        })
    return sorted(out.values(),
                  key=lambda v: (_BACKEND_RANK.get(v["backend"], 3), -v["major"], v["variant"]))


def server_exe_name() -> str:
    return "llama-server.exe" if os.name == "nt" else "llama-server"


# run_version spawns a subprocess — noticeable on a saturated machine, and
# /api/backend/versions runs on EVERY page load. Cache the parsed result per
# (exe path, mtime) so a burst of page loads costs at most one spawn.
_PROV_TTL = 60.0
_prov_cache: dict[tuple[str, float], tuple[float, Optional["BuildInfo"]]] = {}


async def run_version(exe: str) -> Optional[BuildInfo]:
    """Run `<exe> --version` (printed to stderr) and parse the version line.

    Cached per (exe, mtime) for _PROV_TTL seconds (see _prov_cache)."""
    if not exe:
        return None
    try:
        key = (os.path.realpath(exe), os.path.getmtime(exe))
        hit = _prov_cache.get(key)
        if hit is not None and time.monotonic() - hit[0] < _PROV_TTL:
            return hit[1]
    except OSError:
        key = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *spawn_argv(exe, "--version"),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            # runs on EVERY page load (Backend.init → /api/backend/versions):
            # without CREATE_NO_WINDOW a windowless build flashes a console
            # window on each load (Windows) — same reason as nvidia-smi (#57)
            **no_window_kwargs(),
        )
    except (OSError, ValueError):
        return None
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=20)
    except (asyncio.TimeoutError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
        return None
    m = _VERSION_RE.search(err.decode("utf-8", "replace"))
    info = BuildInfo(m.group(1), int(m.group(2)), m.group(3)) if m else None
    if key is not None:
        if len(_prov_cache) >= 8:
            _prov_cache.clear()  # small TTL cache; bound it, never let it grow
        _prov_cache[key] = (time.monotonic(), info)
    return info


# --list-devices output (common/arg.cpp common_print_available_devices):
#   Available devices:
#     CUDA0: NVIDIA GeForce RTX 5070 (8150 MiB, 7000 MiB free)
# or, when no non-CPU backend loads:
#   Available devices:
#     (none)
# With the CUDA runtime DLLs missing, ggml-cuda.dll fails to load SILENTLY
# (release builds) and the list is empty — so this is the build-proof
# functional check for a usable GPU (#81).
_PROBE_TTL = 60.0
_probe_cache: dict[tuple[str, float], tuple[float, dict]] = {}


def parse_devices(text: str) -> list[str]:
    """Non-CPU device lines from `--list-devices` output (empty = none)."""
    devices: list[str] = []
    in_list = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Available devices"):
            in_list = True
            continue
        if not in_list:
            continue
        if not s or s == "(none)":
            continue
        devices.append(s)
    return devices


async def probe_gpu(exe: str, timeout: float = 25.0, force: bool = False) -> dict:
    """Run `<exe> --list-devices` and report whether the server sees any
    non-CPU device.

    Returns {ok, gpu, devices, error}. Cached per (exe, mtime) for
    _PROBE_TTL seconds (GPU state changes on driver installs, which the
    user can force-recheck from the UI)."""
    res: dict[str, Any] = {"ok": False, "gpu": False, "devices": [], "error": ""}
    if not exe or not Path(exe).exists():
        res["error"] = "executable not found" if exe else "no executable configured"
        return res
    key = None
    if not force:
        try:
            key = (os.path.realpath(exe), os.path.getmtime(exe))
            hit = _probe_cache.get(key)
            if hit is not None and time.monotonic() - hit[0] < _PROBE_TTL:
                return dict(hit[1])
        except OSError:
            pass
    try:
        proc = await asyncio.create_subprocess_exec(
            *spawn_argv(exe, "--list-devices"),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **no_window_kwargs(),
        )
    except (OSError, ValueError):
        res["error"] = "could not launch llama-server --list-devices"
        return res
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (asyncio.TimeoutError, OSError):
        with contextlib.suppress(OSError):
            proc.kill()
        res["error"] = "llama-server --list-devices timed out"
        return res
    res["ok"] = True
    res["devices"] = parse_devices(out.decode("utf-8", "replace"))
    res["gpu"] = bool(res["devices"])
    if key is not None:
        if len(_probe_cache) >= 8:
            _probe_cache.clear()
        _probe_cache[key] = (time.monotonic(), res)
    return res


async def provenance(exe: str) -> dict[str, Any]:
    """Current build identity + provenance of the configured executable."""
    base: dict[str, Any] = {
        "exe": exe, "official": False, "known": False, "tag": None,
        "version": "", "build": 0, "commit": "", "folder": "", "error": None,
    }
    if not exe:
        base["error"] = "no llama-server executable configured"
        return base
    info = await run_version(exe)
    if info is None:
        base["error"] = "could not run 'llama-server --version'"
        return base
    base.update(
        version=info.version, build=info.build, commit=info.commit,
        official=info.official, tag=info.tag,
        folder=str(Path(exe).resolve().parent),
    )
    return base


# ----------------------------------------------------------------------
# release discovery (GitHub API)
# ----------------------------------------------------------------------

_rel_cache: dict[str, Any] = {"at": 0.0, "data": None}
_rel_lock = asyncio.Lock()
_rel_refreshing = False

# Per-tag asset lists (the release endpoint returns them). Seeded for free by
# the releases LIST call below, so /api/backend/versions (every page load) can
# answer "what does this release ship for this machine?" with no extra request.
_ASSETS_TTL = 900.0
_assets_cache: dict[str, tuple[float, list[dict]]] = {}


async def release_assets(client: httpx.AsyncClient, tag: str) -> list[dict]:
    """Raw asset list of one release tag (cached, `_ASSETS_TTL`)."""
    hit = _assets_cache.get(tag)
    if hit is not None and time.monotonic() - hit[0] < _ASSETS_TTL:
        return hit[1]
    # Only a real release document is cached. An error answer (rate limit
    # 403, 5xx, an HTML error page) used to be stored as "this release ships
    # nothing" for _ASSETS_TTL — every download then failed with a
    # misleading "no <variant> build for <tag>" until the entry expired.
    try:
        resp = await client.get(f"{API_BASE}/releases/tags/{tag}")
        resp.raise_for_status()
        rel = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("release lookup for %s failed: %s", tag, exc)
        return hit[1] if hit else []
    assets = rel.get("assets") if isinstance(rel, dict) else None
    if not isinstance(assets, list):
        log.warning("release lookup for %s: unexpected response shape", tag)
        return hit[1] if hit else []
    if len(_assets_cache) >= 8:
        _assets_cache.clear()
    _assets_cache[tag] = (time.monotonic(), assets)
    return assets


def cached_variants(tag: str) -> list[dict[str, Any]]:
    """Variants this machine can install from `tag`, from the cache only
    (never a network call — /api/backend/versions runs on every page load).
    Empty when that release's assets were never fetched."""
    hit = _assets_cache.get(tag)
    if hit is None:
        return []
    return variants_available(hit[1])


async def fetch_releases(force: bool = False, stale_ok: bool = False) -> dict[str, Any]:
    """Latest stable tag + its pinned nightly + the latest nightly (b-tag).

    Cached for RELEASE_CACHE_TTL seconds; `force` bypasses the cache
    (manual "Check now"). Raises httpx errors to the caller.

    stale_ok (used by /api/backend/versions, which every page load calls):
    a stale-but-present cache is returned IMMEDIATELY and refreshed in the
    background — a cold GitHub call (30 s timeout) must never hold up a page
    load. Manual checks use stale_ok=False and always await fresh data.
    """
    if (not force and _rel_cache["data"]
            and time.time() - _rel_cache["at"] < RELEASE_CACHE_TTL):
        return _rel_cache["data"]
    if not force and stale_ok and _rel_cache["data"] is not None:
        await _kick_background_refresh()
        return _rel_cache["data"]
    async with _rel_lock:
        if (not force and _rel_cache["data"]
                and time.time() - _rel_cache["at"] < RELEASE_CACHE_TTL):
            return _rel_cache["data"]
        data = await _fetch_releases_network()
    _rel_cache["at"] = time.time()
    _rel_cache["data"] = data
    return data


async def _fetch_releases_network() -> dict[str, Any]:
    """The actual GitHub calls (releases/latest + releases list)."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=30, headers=headers,
                                 follow_redirects=True) as client:
        # raise_for_status on the API calls: a rate-limit 403 / 5xx body is
        # valid JSON without the fields read below, so it used to produce an
        # all-empty result that fetch_releases() then CACHED for 30 min — a
        # background refresh during a rate limit replaced good release data
        # with "no builds known". Raising keeps the previous cache instead
        # (callers already handle httpx.HTTPError / ValueError).
        resp = await client.get(f"{API_BASE}/releases/latest")
        resp.raise_for_status()
        latest = resp.json()
        if not isinstance(latest, dict):
            raise ValueError("unexpected GitHub response for releases/latest")
        stable_tag = latest.get("tag_name") or ""
        pinned: Optional[str] = None
        for a in latest.get("assets") or []:
            if isinstance(a, dict) and a.get("name") == "nightly-tag.txt":
                txt_resp = await client.get(a["browser_download_url"])
                txt = txt_resp.text.strip() if txt_resp.status_code == 200 else ""
                if _BTAG_RE.match(txt):
                    pinned = txt
        resp = await client.get(f"{API_BASE}/releases", params={"per_page": 15})
        resp.raise_for_status()
        rels = resp.json()
        nightly: Optional[str] = None
        if isinstance(rels, list):
            # seed the asset cache for every release we already have in hand
            if len(_assets_cache) >= 8:
                _assets_cache.clear()
            for r in rels:
                if not isinstance(r, dict):
                    continue
                t = r.get("tag_name") or ""
                if _BTAG_RE.match(t):
                    _assets_cache[t] = (time.monotonic(), r.get("assets") or [])
                    if nightly is None:
                        nightly = t
        # The stable channel's pinned nightly is normally far older than the
        # releases list (v0.5.0 pins b11146 while the list holds b11280+), so
        # its asset list must be fetched too — otherwise the variant picker
        # would be empty for the DEFAULT channel (#85). One extra call per
        # release-cache refresh (30 min TTL), never per request.
        if pinned and pinned not in _assets_cache:
            try:
                resp_p = await client.get(f"{API_BASE}/releases/tags/{pinned}")
                rel_p = resp_p.json() if resp_p.status_code == 200 else None
                if isinstance(rel_p, dict) and isinstance(rel_p.get("assets"), list):
                    _assets_cache[pinned] = (time.monotonic(), rel_p["assets"])
            except (httpx.HTTPError, ValueError):
                pass
    return {
        "stable_tag": stable_tag,
        "pinned_nightly": pinned,
        "latest_nightly": nightly,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }


async def _kick_background_refresh() -> None:
    """Refresh the stale release cache in the background (one at a time).
    Failures keep the stale data; the next call retries."""
    global _rel_refreshing
    if _rel_refreshing:
        return
    _rel_refreshing = True

    async def _bg() -> None:
        global _rel_refreshing
        try:
            await fetch_releases(force=True)
        except Exception:
            pass
        finally:
            _rel_refreshing = False

    _spawn(_bg())


async def find_asset(client: httpx.AsyncClient, tag: str, variant: str) -> Optional[dict]:
    """Asset dict (name/size/browser_download_url) for (tag, variant) on THIS
    machine — matched by (platform, arch, variant) parsed from the asset name,
    so a toolkit rename (cuda-13.3 -> cuda-13.4) is a non-event (#85)."""
    assets = await release_assets(client, tag)
    plat, arch = local_platform(), local_arch()
    for a in assets:
        p = parse_build_asset(a.get("name") or "")
        if (p and p["tag"] == tag and p["platform"] == plat
                and p["arch"] == arch and p["variant"] == variant):
            return a
    return None


def companion_supported(variant: str) -> bool:
    """Does this variant have a separate CUDA-runtime asset on this platform?
    Windows and Linux both ship one (the build links the NVIDIA runtime
    dynamically); macOS has no CUDA line at all."""
    return variant.startswith("cuda") and local_platform() in ("win", "linux")


async def find_companion_asset(
    client: httpx.AsyncClient, tag: str, variant: str
) -> Optional[dict]:
    """Asset dict for the CUDA runtime libraries, or None.

    None is valid and NOT an error: a future release may merge the runtime
    into the main archive (the probe stays the gate, so the install flow just
    stops fetching the extra file).

    Matching is EXACT on the CUDA line (variant) and on platform+arch — a
    cublas64_12 runtime must never be paired with a cuda-13.x build. A tagged
    companion (Linux) must also belong to this exact build."""
    if not companion_supported(variant):
        return None
    assets = await release_assets(client, tag)
    plat, arch = local_platform(), local_arch()
    for a in assets:
        c = parse_cudart_asset(a.get("name") or "")
        if not c or c["platform"] != plat or c["arch"] != arch:
            continue
        if c["variant"] != variant:
            continue
        if c["tag"] and c["tag"] != tag:
            continue
        return a
    return None


# ----------------------------------------------------------------------
# download / extract / verify
# ----------------------------------------------------------------------

ProgressCb = Callable[[int, int], None]

_DOWNLOAD_CHUNK_SIZE = 256 * 1024
_DOWNLOAD_MAX_BYTES = 4 * 1024**3
_DOWNLOAD_TOTAL_TIMEOUT = 600.0


def _absolute_destination(path: Path) -> Path:
    raw = Path(os.fspath(path))
    if not raw.is_absolute():
        if PureWindowsPath(raw).drive:
            raise UpdateError("refusing a drive-relative destination path")
        raw = Path.cwd() / raw
    return raw


def _is_link_or_reparse(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or (
        os.name == "nt" and bool(getattr(st, "st_file_attributes", 0) & 0x400))


def _verify_directory(path: Path, create: bool = False) -> Optional[Path]:
    """Return an absolute directory path without following any symlink."""
    raw = _absolute_destination(path)

    def checked(current: Path):
        try:
            st = current.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise UpdateError("destination path is unavailable") from exc
        if _is_link_or_reparse(st) or not stat.S_ISDIR(st.st_mode):
            raise UpdateError("refusing a symlinked or non-directory destination ancestor")
        return st

    # Inspect the unnormalized path first: a symlink followed by `..` must
    # still be rejected even though normalization would hide that component.
    current = Path(raw.anchor)
    for part in raw.parts[1:]:
        if part == ".":
            continue
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise UpdateError("destination path is unavailable") from exc
        if _is_link_or_reparse(st) or not stat.S_ISDIR(st.st_mode):
            raise UpdateError("refusing a symlinked or non-directory destination ancestor")
    raw = Path(os.path.normpath(os.fspath(raw)))

    current = Path(raw.anchor)
    st = checked(current)
    if st is None:
        if not create:
            return None
        current.mkdir(parents=True, exist_ok=True)
        st = checked(current)
        if st is None:
            raise UpdateError("could not create destination directory")
    for part in raw.parts[1:]:
        if part == ".":
            continue
        current = current / part
        st = checked(current)
        if st is None:
            if not create:
                return None
            try:
                current.mkdir()
            except FileExistsError:
                pass
            st = checked(current)
            if st is None:
                raise UpdateError("could not create destination directory")
    return current


def _require_directory(path: Path, *, create: bool = False) -> Path:
    verified = _verify_directory(path, create=create)
    if verified is None:
        raise UpdateError("destination directory is unavailable")
    return verified


def _check_download_entry(path: Path) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise UpdateError("download destination is unavailable") from exc
    if not stat.S_ISREG(st.st_mode):
        raise UpdateError("refusing a symlinked or non-regular download destination")


def _open_part(path: Path):
    # Unlink first so a stale hard link cannot be truncated through another name.
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        return os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        raise


def _download_paths(dest: Path) -> tuple[Path, Path]:
    absolute = _absolute_destination(dest)
    parent = _require_directory(absolute.parent, create=True)
    absolute = parent / absolute.name
    tmp = parent / (absolute.name + ".part")
    _check_download_entry(absolute)
    _check_download_entry(tmp)
    return absolute, tmp


async def download_file(asset: dict, dest: Path,
                        progress: Optional[ProgressCb] = None,
                        expected_sha256: str = "",
                        max_bytes: Optional[int] = None,
                        timeout: Optional[float] = None) -> str:
    """Stream a release asset to dest; returns its sha256 hex.

    Atomic replace; .part removed on failure. (#96) The digest is computed
    while streaming and checked BEFORE anything is extracted or executed
    against: the declared asset size; the sha256 GitHub publishes for the
    asset (the release API's `digest` field, "sha256:<hex>" — present on
    llama.cpp assets, verified against b12418; skipped when a release
    carries none); and — when the caller passes it — the user-configured
    `expected_sha256` pin. `max_bytes` optionally lowers the byte ceiling;
    `timeout` is a total deadline rather than a per-socket-operation timeout.
    The API digest arrives over a different host and request than the archive
    bytes (api.github.com vs the release CDN), so it catches a corrupted or
    substituted download with no setup; the pin additionally survives a
    re-uploaded asset."""
    dest, tmp = _download_paths(dest)
    declared_value = asset.get("size")
    declared_known = declared_value is not None
    declared = 0 if declared_value is None else declared_value
    if isinstance(declared, bool) or not isinstance(declared, int) or declared < 0:
        raise UpdateError("invalid declared download size")
    configured = max_bytes
    if configured is None:
        configured = asset.get("max_bytes", asset.get("max_download_bytes"))
    if configured is not None and (
            isinstance(configured, bool) or not isinstance(configured, int)
            or configured <= 0):
        raise UpdateError("invalid download byte limit")
    cap = min(declared if declared_known else _DOWNLOAD_MAX_BYTES,
              _DOWNLOAD_MAX_BYTES)
    if configured is not None:
        cap = min(cap, configured)
    deadline = _DOWNLOAD_TOTAL_TIMEOUT if timeout is None else timeout
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        raise UpdateError("invalid download total deadline")
    try:
        deadline = float(deadline)
    except (OverflowError, ValueError):
        raise UpdateError("invalid download total deadline") from None
    if not math.isfinite(deadline) or deadline <= 0:
        raise UpdateError("invalid download total deadline")
    name = asset.get("name") or dest.name
    digest = hashlib.sha256()

    async def _run() -> str:
        total = declared
        done = 0
        last_tick = 0.0
        async with httpx.AsyncClient(timeout=httpx.Timeout(300, connect=20),
                                     follow_redirects=True) as client:
            async with client.stream("GET", asset["browser_download_url"]) as resp:
                if resp.status_code != 200:
                    raise UpdateError(f"download failed (HTTP {resp.status_code})")
                headers = getattr(resp, "headers", None) or {}
                length = headers.get("Content-Length", headers.get("content-length"))
                if length:
                    try:
                        length_value = int(length)
                    except ValueError:
                        pass
                    else:
                        if length_value > cap:
                            raise UpdateError(
                                f"{name}: download exceeds {cap} byte limit")
                with _open_part(tmp) as f:
                    async for chunk in resp.aiter_bytes(_DOWNLOAD_CHUNK_SIZE):
                        next_done = done + len(chunk)
                        if next_done > cap:
                            raise UpdateError(
                                f"{name}: download exceeds {cap} byte limit")
                        f.write(chunk)
                        digest.update(chunk)
                        done = next_done
                        now = time.time()
                        if progress and now - last_tick > 0.3:
                            last_tick = now
                            progress(done, total)
                if progress:  # fast (local) downloads may never hit the tick
                    progress(done, total)
        if declared_known and done != total:
            raise UpdateError(
                f"{name}: download size mismatch — got {done} bytes, "
                f"the asset declares {total}")
        sha = digest.hexdigest()
        published = str(asset.get("digest") or "").strip().lower()
        if published.startswith("sha256:") and sha != published[7:]:
            raise UpdateError(
                f"{name}: sha256 mismatch — downloaded {sha}, GitHub "
                f"publishes {published[7:]} for this asset; refusing to "
                "install a corrupted or substituted archive")
        expected = (expected_sha256 or "").strip().lower().removeprefix("sha256:")
        if expected and sha != expected:
            raise UpdateError(
                f"{name}: sha256 mismatch — downloaded {sha}, expected "
                f"{expected} (llama_backend.expected_sha256); refusing to "
                "install an archive that does not match the pinned digest")
        _require_directory(dest.parent)
        _check_download_entry(dest)
        _check_download_entry(tmp)
        tmp.replace(dest)
        return sha

    try:
        return await asyncio.wait_for(_run(), timeout=deadline)
    except BaseException as exc:
        # Never leave stale partials, including after timeout/cancellation.
        with contextlib.suppress(OSError):
            tmp.unlink()
        if isinstance(exc, asyncio.TimeoutError):
            raise UpdateError(
                f"{name}: download exceeded {deadline:g}s total deadline") from exc
        raise


# Shared archive limits; CUDA companions need headroom over their compressed size.
_TAR_MAX_MEMBERS = 10_000
_TAR_MAX_EXTRACTED_BYTES = 4 * 1024**3
_MAX_ARCHIVE_PATH_DEPTH = 128
_ZIP_MAX_CENTRAL_DIRECTORY_BYTES = 16 * 1024 * 1024
_MAX_LINK_DEPTH = 128
_MAX_LINK_RESOLUTION_STEPS = 100_000
_WINDOWS_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    + [f"COM{i}" for i in range(1, 10)]
    + [f"LPT{i}" for i in range(1, 10)]
    + [f"COM{i}" for i in "¹²³⁴⁵⁶⁷⁸⁹"]
    + [f"LPT{i}" for i in "¹²³⁴⁵⁶⁷⁸⁹"]
)


def _windows_component_is_unsafe(component: str) -> bool:
    if os.name != "nt":
        return False
    if ":" in component:
        return True
    # Windows ignores trailing dots/spaces and treats a device name followed
    # by an extension as the same device.  Be conservative about both forms.
    base = component.rstrip(" .").split(".", 1)[0].rstrip(" .").upper()
    return base in _WINDOWS_RESERVED_NAMES


def _archive_path(name: str, *, link: bool = False) -> PurePosixPath:
    label = "link target" if link else "member path"
    if not isinstance(name, str) or not name or "\x00" in name:
        raise UpdateError(f"unsafe archive {label} {name!r}: empty or invalid path")
    # Parse both separator forms ourselves.  PureWindowsPath would split a
    # harmless POSIX name such as ``a:b`` into a drive and a component.
    windows = PureWindowsPath(name)
    if (name.startswith(("/", "\\")) or windows.root
            or re.match(r"^[A-Za-z]:[/\\]", name)):
        raise UpdateError(f"unsafe archive {label} {name!r}: absolute path")
    if os.name == "nt" and windows.drive:
        raise UpdateError(
            f"unsafe archive {label} {name!r}: drive-qualified path")
    raw_parts = re.split(r"[/\\]", name)
    for part in raw_parts:
        if _windows_component_is_unsafe(part):
            raise UpdateError(
                f"unsafe archive {label} {name!r}: Windows-reserved or "
                "colon-containing component")
    if not link and ".." in raw_parts:
        raise UpdateError(
            f"unsafe archive {label} {name!r}: parent traversal")
    parts = [part for part in raw_parts if part not in ("", ".")]
    if len(parts) > _MAX_ARCHIVE_PATH_DEPTH:
        raise UpdateError(f"unsafe archive {label} {name!r}: path is too deep")
    if link and not parts:
        raise UpdateError(
            f"unsafe archive {label} {name!r}: empty normalized link target")
    # Relative link targets may contain ``..`` when their resolved destination
    # stays inside the extraction root; callers perform that containment check.
    return PurePosixPath(*parts)


def _link_target_parts(member: PurePosixPath, target: str, *,
                       hard: bool = False) -> tuple[list[str], tuple[str, ...]]:
    """Return raw and lexically resolved parts for an archive link target."""
    target_path = _archive_path(target, link=True)
    raw = list(target_path.parts)
    base = () if hard else member.parent.parts
    resolved = list(base)
    for part in raw:
        if part == "..":
            if not resolved:
                raise UpdateError(
                    f"unsafe archive link target {target!r}: escapes destination")
            resolved.pop()
        else:
            resolved.append(part)
    if not resolved:
        raise UpdateError(
            f"unsafe archive link target {target!r}: empty normalized target")
    if tuple(resolved) == member.parts:
        raise UpdateError(
            f"unsafe archive link target {target!r}: self-referential link")
    return raw, tuple(resolved)


def _is_within(root: Path, target: Path) -> bool:
    root_s = os.path.normcase(os.path.realpath(root))
    target_s = os.path.normcase(os.path.realpath(target))
    try:
        return os.path.commonpath((root_s, target_s)) == root_s
    except ValueError:
        return False


def _fresh_destination(dest: Path) -> tuple[Path, Path]:
    verified = _require_directory(dest, create=True)
    if verified == verified.parent:
        raise UpdateError("refusing a filesystem root as extraction destination")
    _require_directory(verified)
    staging = Path(tempfile.mkdtemp(
        prefix=".llama-monitor-extract-", dir=str(verified)))
    try:
        _require_directory(staging)
    except BaseException:
        _cleanup_staging(staging)
        raise
    return verified, staging


def _cleanup_staging(staging: Path) -> None:
    with contextlib.suppress(OSError):
        shutil.rmtree(staging)


def _verify_extracted_tree(root: Path) -> None:
    """Check the fresh tree without following links and bound its real size."""
    root = _require_directory(root)
    total_size = 0
    file_ids: set[tuple] = set()

    def visit(directory: Path, depth: int = 0) -> None:
        nonlocal total_size
        if depth > _MAX_ARCHIVE_PATH_DEPTH:
            raise UpdateError("extracted directory tree is too deep")
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                st = entry.stat(follow_symlinks=False)
                if _is_link_or_reparse(st):
                    # Windows must never receive a link/reparse output from an
                    # archive.  On POSIX the target is checked by the bounded
                    # no-follow resolver below, without following it here.
                    if os.name == "nt" or not stat.S_ISLNK(st.st_mode):
                        raise UpdateError(
                            "extracted link or reparse point is not supported on Windows"
                            if os.name == "nt" else
                            "extracted reparse point is not supported")
                    continue
                if not _is_within(root, path):
                    raise UpdateError("extracted member escapes destination")
                if stat.S_ISDIR(st.st_mode):
                    visit(path, depth + 1)
                elif stat.S_ISREG(st.st_mode):
                    # Windows can report (0, 0) for every file. Only deduplicate
                    # hard links when both IDs are meaningful; otherwise use the
                    # directory-entry path as a conservative, no-follow identity.
                    dev = getattr(st, "st_dev", 0)
                    ino = getattr(st, "st_ino", 0)
                    if dev and ino:
                        key: tuple = ("inode", dev, ino)
                    else:
                        key = ("path", os.path.normcase(os.path.abspath(path)))
                    if key not in file_ids:
                        file_ids.add(key)
                        total_size += st.st_size
                        if total_size > _TAR_MAX_EXTRACTED_BYTES:
                            raise UpdateError(
                                f"archive exceeds {_TAR_MAX_EXTRACTED_BYTES} bytes of extracted data")
                else:
                    raise UpdateError("unsupported extracted file type")

    visit(root)
    # Resolve links only after the no-follow walk has bounded the tree.  The
    # same root is used for both views so self and nested cycles are rejected
    # before the staging tree is merged anywhere.
    _validate_merge_links(root, root)


def _merge_entry(src: Path, dst: Path, *, apply: bool = True,
                 depth: int = 0) -> None:
    if depth > _MAX_ARCHIVE_PATH_DEPTH:
        raise UpdateError("destination directory tree is too deep")
    src_st = src.lstat()
    _require_directory(dst.parent)
    try:
        dst_st = dst.lstat()
    except FileNotFoundError:
        dst_st = None
    if os.name == "nt" and (
            _is_link_or_reparse(src_st)
            or (dst_st is not None and _is_link_or_reparse(dst_st))):
        raise UpdateError("refusing to merge a link or reparse point on Windows")
    if stat.S_ISDIR(src_st.st_mode):
        if dst_st is None:
            if apply:
                os.replace(src, dst)
            return
        if _is_link_or_reparse(dst_st) or not stat.S_ISDIR(dst_st.st_mode):
            raise UpdateError("refusing to merge over a non-directory destination")
        _require_directory(dst)
        with os.scandir(src) as entries:
            children = [Path(entry.path) for entry in entries]
        for child in children:
            _merge_entry(child, dst / child.name, apply=apply, depth=depth + 1)
        if apply:
            src.rmdir()
        return
    if dst_st is not None and stat.S_ISDIR(dst_st.st_mode):
        raise UpdateError("refusing to replace a destination directory with a file")
    # os.replace replaces a final symlink itself; it never follows that link.
    if apply:
        os.replace(src, dst)


def _validate_merge_links(staging: Path, dest: Path) -> None:
    """Resolve archive symlinks in the final, merged destination tree.

    Every lookup is component-by-component with ``lstat``.  A symlink is
    expanded as a graph edge, never followed by a filesystem walk, so cycles,
    escaping targets, and exponential nested-target expansion all fail closed.
    """
    links: list[tuple[tuple[str, ...], str]] = []
    step_budget = [_MAX_LINK_RESOLUTION_STEPS]

    def spend() -> None:
        step_budget[0] -= 1
        if step_budget[0] < 0:
            raise UpdateError("link target resolution is too complex")

    def collect(directory: Path, prefix: tuple[str, ...] = (),
                depth: int = 0) -> None:
        if depth > _MAX_ARCHIVE_PATH_DEPTH:
            raise UpdateError("extracted directory tree is too deep")
        with os.scandir(directory) as entries:
            for entry in entries:
                st = entry.stat(follow_symlinks=False)
                parts = prefix + (entry.name,)
                if _is_link_or_reparse(st):
                    if os.name == "nt" or not stat.S_ISLNK(st.st_mode):
                        raise UpdateError(
                            "extracted link or reparse point is not supported on Windows"
                            if os.name == "nt" else
                            "extracted reparse point is not supported")
                    try:
                        target = os.readlink(entry.path)
                    except OSError as exc:
                        raise UpdateError("archive link is unavailable") from exc
                    links.append((parts, target))
                elif stat.S_ISDIR(st.st_mode):
                    collect(Path(entry.path), parts, depth + 1)

    def lstat_at(root: Path, parts: tuple[str, ...]):
        # Check each ancestor before asking for the next one.  Thus no
        # lstat() call can accidentally walk through an untrusted link.
        if not parts:
            return root.lstat()
        current = root
        for index, part in enumerate(parts):
            current = current / part
            try:
                st = current.lstat()
            except FileNotFoundError:
                return None
            except OSError as exc:
                raise UpdateError("destination path is unavailable") from exc
            if index + 1 < len(parts):
                if _is_link_or_reparse(st) or not stat.S_ISDIR(st.st_mode):
                    raise UpdateError(
                        "refusing to resolve through a non-directory destination ancestor")
        return st

    def node_at(root: Path, parts: tuple[str, ...], st):
        if _is_link_or_reparse(st):
            if os.name == "nt" or not stat.S_ISLNK(st.st_mode):
                raise UpdateError(
                    "destination link or reparse point is not supported on Windows"
                    if os.name == "nt" else
                    "destination reparse point is not supported")
            try:
                return "symlink", os.readlink(root.joinpath(*parts))
            except OSError as exc:
                raise UpdateError("destination link is unavailable") from exc
        if stat.S_ISDIR(st.st_mode):
            return "dir", ""
        if stat.S_ISREG(st.st_mode):
            return "file", ""
        return "other", ""

    def final_node(parts: tuple[str, ...]):
        if not parts:
            return "dir", ""
        src_st = lstat_at(staging, parts)
        dst_st = lstat_at(dest, parts)
        if src_st is None:
            if dst_st is None:
                return None
            return node_at(dest, parts, dst_st)
        if dst_st is None:
            return node_at(staging, parts, src_st)
        src_dir = stat.S_ISDIR(src_st.st_mode) and not _is_link_or_reparse(src_st)
        dst_dir = stat.S_ISDIR(dst_st.st_mode) and not _is_link_or_reparse(dst_st)
        if src_dir and dst_dir:
            return "dir", ""
        if src_dir or dst_dir:
            raise UpdateError("refusing to merge over a non-directory destination")
        # A non-directory source replaces the destination entry itself; it
        # never follows a destination symlink at that final component.
        return node_at(staging, parts, src_st)

    def target_parts(target: str) -> list[str]:
        path = _archive_path(target, link=True)
        if not path.parts:
            raise UpdateError("unsafe link target: empty normalized target")
        return list(path.parts)

    def check_target(link_parts: tuple[str, ...], raw: list[str]) -> None:
        resolved = list(link_parts[:-1])
        for part in raw:
            if part == "..":
                if not resolved:
                    raise UpdateError("link target escapes destination")
                resolved.pop()
            else:
                resolved.append(part)
        if not resolved:
            raise UpdateError("link target has an empty normalized destination")
        if tuple(resolved) == link_parts:
            raise UpdateError("link target is self-referential")

    def resolve(parts: list[str],
                active: frozenset[tuple[str, ...]] = frozenset()) -> tuple[str, ...]:
        spend()
        pending = deque(parts)
        resolved: list[str] = []
        while pending:
            spend()
            part = pending.popleft()
            if part in ("", "."):
                continue
            if part == "..":
                if not resolved:
                    raise UpdateError("link target escapes destination")
                current = final_node(tuple(resolved))
                if current is not None and current[0] != "dir":
                    raise UpdateError("link target traverses a non-directory")
                resolved.pop()
                continue
            resolved.append(part)
            prefix = tuple(resolved)
            node = final_node(prefix)
            if node is None:
                # A missing directory cannot contain a later symlink. Keep
                # walking lexically so a following ``..`` is still handled.
                continue
            kind, target = node
            if kind == "symlink":
                if prefix in active or len(active) >= _MAX_LINK_DEPTH:
                    raise UpdateError(
                        "link target contains a symlink cycle or is too deep")
                raw = target_parts(target)
                check_target(prefix, raw)
                target_path = resolve(
                    list(prefix[:-1]) + raw, active | {prefix})
                if not target_path:
                    raise UpdateError("link target has an empty normalized destination")
                resolved = list(target_path)
                if pending:
                    current = final_node(tuple(resolved))
                    if current is not None and current[0] != "dir":
                        raise UpdateError("link target traverses a non-directory")
                continue
            if kind == "other":
                raise UpdateError("link target has an unsupported file type")
            if kind != "dir" and pending:
                raise UpdateError("link target traverses a non-directory")
        return tuple(resolved)

    staging = _require_directory(staging)
    dest = _require_directory(dest)
    collect(staging)
    # A shared budget bounds total work as well as recursion depth: nested
    # targets cannot expand exponentially even when no individual cycle exists.
    for parts, target in links:
        raw = target_parts(target)
        check_target(parts, raw)
        resolve(list(parts[:-1]) + raw)


def _merge_staging(staging: Path, dest: Path) -> None:
    _require_directory(dest)
    _validate_merge_links(staging, dest)
    with os.scandir(staging) as entries:
        sources = [Path(entry.path) for entry in entries]
    for src in sources:
        if src.parent == staging and src.name == staging.name:
            raise UpdateError("archive collides with the extraction staging directory")
        _merge_entry(src, dest / src.name, apply=False)
    for src in sources:
        _merge_entry(src, dest / src.name)
    staging.rmdir()


def _tar_path(name: str, member: tarfile.TarInfo, *, link: bool = False) -> PurePosixPath:
    # Kept as a small compatibility wrapper for the earlier tar-only helper.
    return _archive_path(name, link=link)


def _tar_is_sparse(member: tarfile.TarInfo) -> bool:
    pax = getattr(member, "pax_headers", None) or {}
    pax_keys = (
        key.decode("ascii", "ignore") if isinstance(key, bytes) else str(key)
        for key in pax
    )
    return (
        member.type == tarfile.GNUTYPE_SPARSE
        or getattr(member, "sparse", None) is not None
        or any(key.startswith("GNU.sparse.") for key in pax_keys)
    )


def _validate_tar_member(member: tarfile.TarInfo, dest: Path) -> None:
    path = _tar_path(member.name, member)
    if _tar_is_sparse(member):
        raise UpdateError(f"unsafe tar member {member.name!r}: sparse members are not supported")
    if not (member.isreg() or member.isdir() or member.issym() or member.islnk()):
        raise UpdateError(f"unsafe tar member {member.name!r}: unsupported file type")
    if not path.parts and not member.isdir():
        raise UpdateError(f"unsafe tar member {member.name!r}: invalid path")
    if isinstance(member.size, bool) or not isinstance(member.size, int) or member.size < 0:
        raise UpdateError(f"unsafe tar member {member.name!r}: invalid size")
    if member.issym() and os.name == "nt":
        raise UpdateError("tar symlink members are not supported on Windows")
    if member.issym() or member.islnk():
        # Tar hard-link targets are archive-root relative, unlike symlink
        # targets, which are relative to the link's parent directory.  Resolve
        # lexically here; the no-follow resolver checks the actual tree later.
        _, resolved = _link_target_parts(
            path, member.linkname, hard=member.islnk())
        target_path = dest.joinpath(*resolved)
        if not _is_within(dest, target_path):
            raise UpdateError(f"unsafe tar link target {member.linkname!r}: escapes destination")
    # When the standard filter is available, run it before writing anything as
    # well as during extraction. The manual fallback below performs the same
    # path and link checks without requiring data_filter on older Python.
    filter_func = getattr(tarfile, "data_filter", None)
    if callable(filter_func):
        try:
            filter_func(member, str(dest))
        except (tarfile.TarError, OSError, ValueError) as exc:
            raise UpdateError(f"unsafe tar member {member.name!r}: {exc}") from exc


def _tar_members(t: tarfile.TarFile, dest: Path) -> list[tarfile.TarInfo]:
    members: list[tarfile.TarInfo] = []
    total_size = 0
    seen: dict[str, str] = {}
    for member in t:
        if len(members) >= _TAR_MAX_MEMBERS:
            raise UpdateError(f"tar archive has more than {_TAR_MAX_MEMBERS} members")
        _validate_tar_member(member, dest)
        path = _archive_path(member.name)
        kind = ("dir" if member.isdir() else
                "link" if member.issym() or member.islnk() else "file")
        key = os.path.normcase("/".join(path.parts)) if path.parts else "."
        previous = seen.get(key)
        if previous is not None and (previous != "dir" or kind != "dir"):
            raise UpdateError(f"duplicate or conflicting TAR member {member.name!r}")
        seen[key] = kind
        # Declared sizes also bound extraction before any file is written.
        total_size += member.size
        if total_size > _TAR_MAX_EXTRACTED_BYTES:
            raise UpdateError(
                f"tar archive exceeds {_TAR_MAX_EXTRACTED_BYTES} bytes of extracted data")
        members.append(member)
    non_dirs = {key for key, kind in seen.items() if kind != "dir"}
    for key in seen:
        parts = key.split("/")
        for end in range(1, len(parts)):
            if "/".join(parts[:end]) in non_dirs:
                raise UpdateError(
                    f"TAR member {key!r} traverses a non-directory archive member")
    return members


_ZIP_EOCD_SIGNATURE = b"PK\x05\x06"
_ZIP_CENTRAL_SIGNATURE = b"PK\x01\x02"
_ZIP64_EOCD_SIGNATURE = b"PK\x06\x06"
_ZIP64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_ZIP_EOCD_SIZE = 22
_ZIP_CENTRAL_HEADER_SIZE = 46
_ZIP64_EOCD_SIZE = 56
_ZIP64_LOCATOR_SIZE = 20
_DECODE_EXTRA_WITH_CRC = (
    "filename_crc" in inspect.signature(zipfile.ZipInfo._decodeExtra).parameters
)


def _zip_read_exact(fp, size: int, offset: int) -> bytes:
    fp.seek(offset)
    data = fp.read(size)
    if len(data) != size:
        raise UpdateError("truncated ZIP central directory")
    return data


def _zip_directory_metadata(fp) -> dict[str, Any]:
    """Read EOCD/ZIP64 bounds and scan records without allocating entries."""
    fp.seek(0, os.SEEK_END)
    file_size = fp.tell()
    tail_size = min(file_size, _ZIP_EOCD_SIZE + 65_535)
    tail_start = file_size - tail_size
    fp.seek(tail_start)
    tail = fp.read(tail_size)
    index = tail.rfind(_ZIP_EOCD_SIGNATURE)
    fields = None
    while index >= 0:
        if index + _ZIP_EOCD_SIZE <= len(tail):
            candidate = struct.unpack_from("<4s4H2LH", tail, index)
            if index + _ZIP_EOCD_SIZE + candidate[7] == len(tail):
                fields = candidate
                break
        index = tail.rfind(_ZIP_EOCD_SIGNATURE, 0, index)
    if fields is None:
        raise UpdateError("invalid ZIP end of central directory")
    eocd_pos = tail_start + index
    comment = tail[index + _ZIP_EOCD_SIZE:index + _ZIP_EOCD_SIZE + fields[7]]

    (_, disk, cd_disk, entries_disk, entries_total,
     cd_size, cd_offset, _) = fields
    standard_entries_disk, standard_entries_total = entries_disk, entries_total
    zip64 = False
    central_end = eocd_pos
    locator_pos = eocd_pos - _ZIP64_LOCATOR_SIZE
    if locator_pos >= 0:
        locator = _zip_read_exact(fp, _ZIP64_LOCATOR_SIZE, locator_pos)
        if locator[:4] == _ZIP64_LOCATOR_SIGNATURE:
            zip64 = True
            _, locator_disk, _, disks = struct.unpack("<4sIQI", locator)
            if locator_disk != 0 or disks != 1:
                raise UpdateError("multi-disk ZIP archives are not supported")
            zip64_pos = locator_pos - _ZIP64_EOCD_SIZE
            if zip64_pos < 0:
                raise UpdateError("truncated ZIP64 end record")
            record = _zip_read_exact(fp, _ZIP64_EOCD_SIZE, zip64_pos)
            if record[:4] != _ZIP64_EOCD_SIGNATURE:
                raise UpdateError("invalid ZIP64 end record")
            (signature, record_size, _, _, record_disk, record_cd_disk,
             records_disk, records_total, zip64_cd_size,
             zip64_cd_offset) = struct.unpack("<4sQ2H2I4Q", record)
            if signature != _ZIP64_EOCD_SIGNATURE or record_size != 44:
                raise UpdateError("unsupported ZIP64 end record")
            if record_disk != 0 or record_cd_disk != 0 or records_disk != records_total:
                raise UpdateError("multi-disk ZIP archives are not supported")
            entries_total = records_total
            cd_size = zip64_cd_size
            cd_offset = zip64_cd_offset
            central_end = zip64_pos
    elif (disk == 0xFFFF or cd_disk == 0xFFFF
          or entries_disk == 0xFFFF or entries_total == 0xFFFF
          or cd_size == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF):
        raise UpdateError("ZIP64 end record is missing")

    if disk != 0 or cd_disk != 0:
        raise UpdateError("multi-disk ZIP archives are not supported")
    if not zip64 and entries_disk != entries_total:
        raise UpdateError("ZIP central directory entry count mismatch")
    if zip64 and (
            (standard_entries_disk == 0xFFFF)
            != (standard_entries_total == 0xFFFF)
            or (standard_entries_disk != 0xFFFF
                and standard_entries_disk != standard_entries_total)):
        raise UpdateError("inconsistent ZIP64 entry counts")
    if entries_total > _TAR_MAX_MEMBERS:
        raise UpdateError(f"ZIP archive has more than {_TAR_MAX_MEMBERS} members")
    if cd_size > _ZIP_MAX_CENTRAL_DIRECTORY_BYTES:
        raise UpdateError("ZIP central directory exceeds the size limit")

    central_start = central_end - cd_size
    concat = central_start - cd_offset
    if central_start < 0 or concat < 0 or central_end > file_size:
        raise UpdateError("invalid ZIP central directory bounds")
    end = central_start + cd_size
    pos = central_start
    count = 0
    while pos < end:
        if count >= _TAR_MAX_MEMBERS or end - pos < _ZIP_CENTRAL_HEADER_SIZE:
            raise UpdateError("invalid ZIP central directory entry count")
        header = _zip_read_exact(fp, _ZIP_CENTRAL_HEADER_SIZE, pos)
        if header[:4] != _ZIP_CENTRAL_SIGNATURE:
            raise UpdateError("invalid ZIP central directory signature")
        name_len, extra_len, comment_len = struct.unpack_from("<HHH", header, 28)
        record_size = _ZIP_CENTRAL_HEADER_SIZE + name_len + extra_len + comment_len
        if record_size > end - pos:
            raise UpdateError("truncated ZIP central directory entry")
        pos += record_size
        count += 1
    if pos != end or count != entries_total:
        raise UpdateError("ZIP central directory entry count mismatch")
    return {
        "count": count, "size": cd_size, "start": central_start,
        "concat": concat, "comment": comment, "file_size": file_size,
    }


def _check_zip_central_directory_file(fp) -> tuple[int, int, int]:
    metadata = _zip_directory_metadata(fp)
    return metadata["count"], metadata["size"], metadata["start"]


def _check_zip_central_directory(archive: Path) -> tuple[int, int, int]:
    with archive.open("rb") as fp:
        return _check_zip_central_directory_file(fp)


class _BoundedZipFile(zipfile.ZipFile):
    """ZipFile reader whose central-directory allocations are pre-bounded."""

    def _RealGetContents(self) -> None:
        metadata = _zip_directory_metadata(self.fp)
        self.start_dir = metadata["start"]
        self._comment = metadata["comment"]
        # The metadata scan has already bounded both dimensions.  This read is
        # therefore at most 16 MiB, and no ZipInfo exists yet.
        data = _zip_read_exact(self.fp, metadata["size"], metadata["start"])
        pos = 0
        for _ in range(metadata["count"]):
            if len(data) - pos < _ZIP_CENTRAL_HEADER_SIZE:
                raise UpdateError("truncated ZIP central directory entry")
            centdir = struct.unpack_from("<4s4B4HL2L5H2L", data, pos)
            if centdir[0] != _ZIP_CENTRAL_SIGNATURE:
                raise UpdateError("invalid ZIP central directory signature")
            name_len, extra_len, comment_len = centdir[12:15]
            record_size = _ZIP_CENTRAL_HEADER_SIZE + name_len + extra_len + comment_len
            if record_size > len(data) - pos:
                raise UpdateError("truncated ZIP central directory entry")
            name_start = pos + _ZIP_CENTRAL_HEADER_SIZE
            extra_start = name_start + name_len
            comment_start = extra_start + extra_len
            raw_name = data[name_start:extra_start]
            filename = raw_name.decode("utf-8" if centdir[5] & 0x800 else "cp437")
            info = zipfile.ZipInfo(filename)
            info.extra = data[extra_start:comment_start]
            info.comment = data[comment_start:comment_start + comment_len]
            (info.create_version, info.create_system, info.extract_version,
             info.reserved, info.flag_bits, info.compress_type, raw_time,
             raw_date, info.CRC, info.compress_size, info.file_size) = centdir[1:12]
            info.volume, info.internal_attr, info.external_attr = centdir[15:18]
            info.header_offset = centdir[18]
            info._raw_time = raw_time
            info.date_time = ((raw_date >> 9) + 1980, (raw_date >> 5) & 0xF,
                              raw_date & 0x1F, raw_time >> 11,
                              (raw_time >> 5) & 0x3F, (raw_time & 0x1F) * 2)
            if info.extract_version > zipfile.MAX_EXTRACT_VERSION:
                raise UpdateError("unsupported ZIP member version")
            if centdir[15] != 0:
                raise UpdateError("multi-disk ZIP archives are not supported")
            # ZIP64 extra fields can replace the relative local-header offset;
            # add the prepended-data adjustment exactly once afterwards.
            if _DECODE_EXTRA_WITH_CRC:
                info._decodeExtra(zlib.crc32(raw_name))
            else:
                info._decodeExtra()
            info.header_offset += metadata["concat"]
            if (info.header_offset < 0
                    or info.header_offset + 30 > metadata["file_size"]
                    or info.compress_size < 0
                    or info.compress_size > metadata["file_size"]):
                raise UpdateError("invalid ZIP member bounds")
            self.filelist.append(info)
            self.NameToInfo[info.filename] = info
            pos += record_size
        if pos != len(data) or len(self.filelist) != metadata["count"]:
            raise UpdateError("ZIP central directory entry count mismatch")


def _zip_kind(info: zipfile.ZipInfo) -> str:
    mode = (info.external_attr >> 16) & 0xFFFF
    file_type = stat.S_IFMT(mode)
    if info.is_dir():
        if file_type not in (0, stat.S_IFDIR, stat.S_IFREG):
            raise UpdateError(f"unsafe ZIP member {info.filename!r}: invalid directory type")
        return "dir"
    # A zero type is normal for DOS-created ZIPs; any explicit non-regular
    # type (especially symlinks, devices, and FIFOs) is rejected.
    if file_type not in (0, stat.S_IFREG):
        raise UpdateError(f"unsafe ZIP member {info.filename!r}: unsupported file type")
    return "file"


def _zip_members(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = z.infolist()
    if len(infos) > _TAR_MAX_MEMBERS:
        raise UpdateError(f"ZIP archive has more than {_TAR_MAX_MEMBERS} members")
    total_size = 0
    seen: dict[str, str] = {}
    for info in infos:
        path = _archive_path(info.filename)
        kind = _zip_kind(info)
        if not path.parts and kind != "dir":
            raise UpdateError(f"unsafe ZIP member {info.filename!r}: invalid path")
        size = info.file_size
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise UpdateError(f"unsafe ZIP member {info.filename!r}: invalid size")
        total_size += size
        if total_size > _TAR_MAX_EXTRACTED_BYTES:
            raise UpdateError(
                f"ZIP archive exceeds {_TAR_MAX_EXTRACTED_BYTES} bytes of extracted data")
        key = os.path.normcase("/".join(path.parts)) if path.parts else "."
        previous = seen.get(key)
        if previous is not None and (previous == "file" or kind == "file"):
            raise UpdateError(f"duplicate or conflicting ZIP member {info.filename!r}")
        seen[key] = kind
    return infos


def _zip_target(root: Path, info: zipfile.ZipInfo) -> tuple[Path, str]:
    path = _archive_path(info.filename)
    kind = _zip_kind(info)
    if not path.parts:
        if kind != "dir":
            raise UpdateError(f"unsafe ZIP member {info.filename!r}: invalid path")
        return root, kind
    target = root.joinpath(*path.parts)
    if not _is_within(root, target):
        raise UpdateError(f"unsafe ZIP member {info.filename!r}: escapes destination")
    return target, kind


def _extract_zip(z: zipfile.ZipFile, infos: list[zipfile.ZipInfo],
                 staging: Path) -> None:
    total_size = 0
    for info in infos:
        target, kind = _zip_target(staging, info)
        if kind == "dir":
            _require_directory(target, create=True)
            continue
        _require_directory(target.parent, create=True)
        written = 0
        with z.open(info, "r") as source:
            with open(target, "xb") as out:
                while True:
                    chunk = source.read(_DOWNLOAD_CHUNK_SIZE)
                    if not chunk:
                        break
                    if written + len(chunk) > info.file_size:
                        raise UpdateError(
                            f"ZIP member {info.filename!r} exceeds its declared size")
                    if total_size + len(chunk) > _TAR_MAX_EXTRACTED_BYTES:
                        raise UpdateError("ZIP archive exceeds the extracted-size limit")
                    out.write(chunk)
                    written += len(chunk)
                    total_size += len(chunk)
        if written != info.file_size:
            raise UpdateError(f"ZIP member {info.filename!r} has a size mismatch")


def _tar_target(root: Path, member: tarfile.TarInfo) -> Path:
    path = _tar_path(member.name, member)
    if not path.parts:
        if member.isdir():
            return root
        raise UpdateError(f"unsafe tar member {member.name!r}: invalid path")
    target = root.joinpath(*path.parts)
    if not _is_within(root, target):
        raise UpdateError(f"unsafe tar member {member.name!r}: escapes destination")
    return target


def _open_new_file(path: Path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        return os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        raise


def _extract_tar_manual(t: tarfile.TarFile, members: list[tarfile.TarInfo],
                        staging: Path) -> None:
    """Bounded extraction for Python without tarfile.data_filter.

    Regular files and directories are written first, then links. Every path is
    checked with lstat()/no-follow opens, and sparse members were rejected by
    _tar_members before this function is called. There is deliberately no
    unfiltered extractall fallback.
    """
    total_size = 0

    def make_directory(member: tarfile.TarInfo) -> None:
        _require_directory(_tar_target(staging, member), create=True)

    def make_file(member: tarfile.TarInfo) -> None:
        nonlocal total_size
        target = _tar_target(staging, member)
        _require_directory(target.parent, create=True)
        written = 0
        try:
            source = t.extractfile(member)
            if source is None:
                raise UpdateError(f"tar member {member.name!r} has no file data")
            with source:
                with _open_new_file(target) as out:
                    while True:
                        chunk = source.read(_DOWNLOAD_CHUNK_SIZE)
                        if not chunk:
                            break
                        if written + len(chunk) > member.size:
                            raise UpdateError(
                                f"tar member {member.name!r} exceeds its declared size")
                        if total_size + len(chunk) > _TAR_MAX_EXTRACTED_BYTES:
                            raise UpdateError("tar archive exceeds the extracted-size limit")
                        out.write(chunk)
                        written += len(chunk)
                        total_size += len(chunk)
        except UpdateError:
            raise
        except (OSError, tarfile.TarError, ValueError) as exc:
            raise UpdateError(f"could not extract tar member {member.name!r}: {exc}") from exc
        if written != member.size:
            raise UpdateError(f"tar member {member.name!r} has a size mismatch")
        mode = member.mode if isinstance(member.mode, int) and member.mode >= 0 else 0o644
        mode = (mode & 0o755) | 0o600
        if not mode & 0o100:
            mode &= ~0o111
        with contextlib.suppress(OSError):
            if os.chmod in os.supports_follow_symlinks:
                os.chmod(target, mode, follow_symlinks=False)
            else:
                os.chmod(target, mode)

    def make_link(member: tarfile.TarInfo) -> None:
        target = _tar_target(staging, member)
        _require_directory(target.parent, create=True)
        try:
            member_path = _tar_path(member.name, member)
            _, resolved = _link_target_parts(
                member_path, member.linkname, hard=member.islnk())
            if member.issym():
                if os.name == "nt":
                    raise UpdateError("tar symlink members are not supported on Windows")
                os.symlink(member.linkname, target)
            else:
                # Hard-link targets are archive-root relative.  Use the
                # normalized parts so a lexical ``..`` cannot redirect the
                # source lookup through a link.
                source = staging.joinpath(*resolved)
                if not _is_within(staging, source):
                    raise UpdateError(
                        f"unsafe tar hard link {member.name!r}: target escapes destination")
                _require_directory(source.parent)
                source_st = source.lstat()
                if _is_link_or_reparse(source_st) or not stat.S_ISREG(source_st.st_mode):
                    raise UpdateError(
                        f"unsafe tar hard link {member.name!r}: target is not a regular file")
                os.link(source, target, follow_symlinks=False)
        except UpdateError:
            raise
        except (OSError, ValueError) as exc:
            raise UpdateError(f"could not create tar link {member.name!r}: {exc}") from exc

    # Links are deferred so forward hard links have their target available and
    # a link cannot redirect a regular-file write during this pass.
    for member in members:
        if member.isdir():
            make_directory(member)
        elif member.isreg():
            make_file(member)
    for member in members:
        if member.issym() or member.islnk():
            make_link(member)


def extract_archive(archive: Path, dest: Path) -> None:
    is_zip = archive.suffix == ".zip"
    is_tar = archive.name.endswith(".tar.gz")
    if not is_zip and not is_tar:
        raise UpdateError(f"unsupported archive: {archive.name}")
    verified, staging = _fresh_destination(dest)
    try:
        if is_zip:
            with archive.open("rb") as raw:
                with _BoundedZipFile(raw) as z:
                    infos = _zip_members(z)
                    _extract_zip(z, infos, staging)
        else:
            with tarfile.open(archive, "r:gz") as t:
                members = _tar_members(t, staging)
                filter_func = getattr(tarfile, "data_filter", None)
                has_links = any(m.issym() or m.islnk() for m in members)
                if callable(filter_func) and not has_links:
                    t.extractall(staging, members=members, filter=filter_func)
                else:
                    # Link-bearing archives always use the bounded no-follow
                    # extractor, even when data_filter exists: hard-link
                    # targets must be checked as regular files before os.link.
                    # Capability, not version, selects the filter for the
                    # link-free case; never use an unfiltered extractall.
                    _extract_tar_manual(t, members, staging)
        _verify_extracted_tree(staging)
        _merge_staging(staging, verified)
    except (zipfile.BadZipFile, tarfile.TarError, RuntimeError, OSError, KeyError,
            ValueError, EOFError, struct.error) as exc:
        raise UpdateError(f"could not safely extract archive: {exc}") from exc
    finally:
        _cleanup_staging(staging)
    if os.name != "nt":
        # Release archives are not guaranteed to keep the executable bit.
        _require_directory(verified)
        exe = verified / server_exe_name()
        try:
            st = exe.lstat()
        except OSError:
            st = None
        if st is not None and stat.S_ISREG(st.st_mode):
            with contextlib.suppress(OSError):
                if os.chmod in os.supports_follow_symlinks:
                    os.chmod(exe, 0o755, follow_symlinks=False)
                else:
                    os.chmod(exe, 0o755)


async def verify_build(build_dir: Path, expected_tag: str) -> dict[str, Any]:
    """Run `--version` inside the extracted build; the flip needs a match.

    Only ever called after download_file's size/sha256 checks — a freshly
    downloaded binary is never executed before those sanity checks (#96)."""
    exe = build_dir / server_exe_name()
    if not exe.exists():
        return {"ok": False, "error": f"{exe.name} not found in the extracted build"}
    info = await run_version(str(exe))
    if info is None:
        return {"ok": False, "error": "could not run --version on the new build"}
    if not info.official:
        return {"ok": False, "error": "extracted build reports no official build number"}
    if expected_tag and info.tag != expected_tag:
        return {"ok": False, "error": (
            f"version mismatch: expected {expected_tag}, "
            f"got {info.tag or info.version}")}
    return {"ok": True, "info": info}


def read_manifest(build_dir: Path) -> Optional[dict]:
    """The panel manifest in a build dir, or None (not panel-managed / bad)."""
    p = build_dir / MANIFEST_NAME
    if not p.exists():
        return None
    try:
        m = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return m if isinstance(m, dict) else None


def write_manifest(build_dir: Path, tag: str, variant: str,
                   url: str, size: int, sha256: str = "") -> None:
    manifest = {
        "tag": tag,
        "variant": variant,
        "source_url": url,
        "size_bytes": size,
        "sha256": sha256,  # digest of the downloaded archive, computed at
                           # download time (#96) — provenance + re-verify
        "installed_at": datetime.now().isoformat(timespec="seconds"),
    }
    (build_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


# The CUDA prebuilt does NOT contain the NVIDIA runtime libraries (they are
# separately licensed): they ship in the companion asset above. Without them
# the CUDA backend cannot load and — silently, in release builds — the server
# runs CPU-only (#81). The globs tolerate the CUDA major suffix
# (cublas64_12.dll vs cublas64_13.dll, libcublas.so.12 vs .so.13).
_CUDA_LIB_PATTERNS: dict[str, tuple[str, ...]] = {
    "win": ("cublas64*.dll", "cublasLt64*.dll", "cudart64*.dll"),
    "linux": ("libcublas.so*", "libcublasLt.so*", "libcudart.so*"),
}


def cuda_lib_patterns() -> tuple[str, ...]:
    return _CUDA_LIB_PATTERNS.get(local_platform(), ())


def missing_cuda_dlls(build_dir: Path) -> list[str]:
    """The CUDA runtime library globs still absent from the build folder
    (empty when the folder is self-sufficient). macOS has no CUDA line."""
    patterns = cuda_lib_patterns()
    if not patterns:
        return []
    try:
        names = {p.name for p in build_dir.iterdir() if p.is_file()}
    except OSError:
        return list(patterns)
    missing = []
    for pat in patterns:
        if not any(fnmatch.fnmatch(name, pat) for name in names):
            missing.append(pat)
    return missing


def record_cuda_runtime(build_dir: Path, url: str, size_bytes: int,
                        sha256: str = "") -> None:
    """Record the installed companion CUDA-runtime asset in the panel
    manifest (diagnostics + repair). No-op when the manifest does not
    exist yet (the install flow writes it right before calling this)."""
    p = build_dir / MANIFEST_NAME
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(m, dict):
        return
    m["cuda_runtime"] = {
        "url": url,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "installed_at": datetime.now().isoformat(timespec="seconds"),
    }
    with contextlib.suppress(OSError):
        p.write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")


def resolve_storage(config) -> Path:
    """Where downloaded builds live: the configured folder, else the
    sibling of the current build folder (its parent), else the data dir.

    (#118) The official Windows zip is FLAT (llama-server.exe at the zip
    root), so the canonical "extract into C:\\llama\\" layout makes the
    sibling rule compute the DRIVE ROOT — builds, downloads and the
    local_builds/prune walks would then hit C:\\ (or /) and downloads fail
    on permissions. When the computed storage is a filesystem root (or the
    exe's own folder, the inverted shape of the same problem), fall back to
    the data-dir default used without an exe.
    """
    lb = getattr(config, "llama_backend", None)
    custom = (lb.storage_dir or "").strip() if lb else ""
    if custom:
        return Path(custom).expanduser()
    exe = config.resolved_exe()
    if exe:
        exe_dir = Path(exe).resolve().parent
        storage = exe_dir.parent
        if storage == storage.parent or storage == exe_dir:
            return DATA_DIR / "llama-builds"
        return storage
    return DATA_DIR / "llama-builds"


def local_builds(storage: Path) -> list[dict[str, Any]]:
    """Panel-managed builds (dirs with a manifest), newest first."""
    out: list[dict[str, Any]] = []
    if not storage.is_dir():
        return out
    for d in sorted(storage.iterdir()):
        if not d.is_dir():
            continue
        manifest: dict = {}
        mp = d / MANIFEST_NAME
        if mp.exists():
            try:
                manifest = json.loads(mp.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                pass
        if not manifest:
            continue  # not a panel-managed build — leave it alone
        out.append({
            "dir": str(d),
            "name": d.name,
            "tag": manifest.get("tag") or "",
            "variant": manifest.get("variant") or "",
            "installed_at": manifest.get("installed_at") or "",
            "size_bytes": manifest.get("size_bytes") or 0,
            "has_server": (d / server_exe_name()).exists(),
        })
    # same-second installs tie on installed_at — the (zero-padded) tag is
    # then the newer-build discriminator
    out.sort(key=lambda b: (b["installed_at"] or "", b["tag"]), reverse=True)
    return out


def prune(storage: Path, keep: set[str]) -> list[str]:
    """Delete panel-managed build dirs whose name is not in `keep`."""
    deleted: list[str] = []
    if not storage.is_dir():
        return deleted
    for d in storage.iterdir():
        if not d.is_dir() or d.name in keep:
            continue
        if not (d / MANIFEST_NAME).exists():
            continue
        try:
            shutil.rmtree(d)
            deleted.append(d.name)
        except OSError:
            log.warning("could not prune build dir %s", d)
    return deleted


def free_bytes(path: Path) -> Optional[int]:
    try:
        return shutil.disk_usage(str(path)).free
    except OSError:
        return None


# Every file the panel's downloader creates in the storage folder carries
# this prefix, so cleanup can tell its own downloads apart from the user's
# (#101). The old sweep deleted any *.part and any release-shaped zip —
# which ate browser partials and hand-downloaded archives when the storage
# folder overlapped a download folder (data loss).
PANEL_DL_PREFIX = "llama-monitor-"


def panel_download_path(storage: Path, asset_name: str) -> Path:
    """Where a release asset (build or CUDA-runtime companion) is
    downloaded inside the storage folder — panel-prefixed (#101)."""
    return storage / (PANEL_DL_PREFIX + asset_name)


def _is_panel_download(name: str) -> bool:
    if not name.startswith(PANEL_DL_PREFIX):
        return False
    return name.endswith((".part", ".zip", ".tar.gz"))


def cleanup_partials(storage: Path) -> None:
    """Drop interrupted-download partials and orphan panel-downloaded
    release archives at startup — only files carrying PANEL_DL_PREFIX,
    i.e. ones the panel itself created (#101). User/browser files in the
    same folder are never touched."""
    if not storage.is_dir():
        return
    for f in storage.iterdir():
        if not f.is_file():
            continue
        if _is_panel_download(f.name):
            try:
                f.unlink()
            except OSError:
                pass


def _ver_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version or "")) or (0,)


# Driver major -> highest CUDA major the installed driver can run. NVIDIA's
# minor-version compatibility means a driver built for CUDA 13.0 runs every
# 13.x build, so only the MAJOR is compared (verified mapping: 525 -> 12.0,
# 550 -> 12.4, 570 -> 12.8, 580 -> 13.0).
_DRIVER_CUDA_MAJOR = ((580, 13), (525, 12))


def nvidia_driver_version() -> Optional[str]:
    """Driver version from nvidia-smi, or None (no NVIDIA driver / no tool)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5, check=False,
            **no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return out.stdout.strip().splitlines()[0].strip()


def cuda_major_for_driver(driver: str) -> int:
    m = re.match(r"(\d+)", driver or "")
    if not m:
        return 0
    major = int(m.group(1))
    for driver_min, cuda_major in _DRIVER_CUDA_MAJOR:
        if major >= driver_min:
            return cuda_major
    return 0


def pick_suggested_variant(available: list[dict], driver: Optional[str],
                          plat: str, arch: str) -> dict[str, str]:
    """The suggestion decision, pure so it can be tested against a synthetic
    asset list. Always a SUGGESTION — the user makes the final call.

    `available` is variants_available() output for the target release."""
    if plat == "macos":
        # llama.cpp ships no separate Metal prebuilt: the macos build IS the
        # Metal build.
        return {"variant": "cpu", "reason": f"macOS {arch} build (CPU + Metal)"}
    if not available:
        return {"variant": "", "reason": "could not list this release's builds"}
    cpu = next((v for v in available if v["variant"] == "cpu"), None)
    if driver is None:
        v = cpu or available[0]
        return {"variant": v["variant"],
                "reason": "no nvidia-smi (no NVIDIA GPU driver)"}
    ceiling = cuda_major_for_driver(driver)
    fits = [v for v in available
            if v["backend"] == "cuda" and v["major"] and v["major"] <= ceiling]
    if fits:
        best = max(fits, key=lambda v: (v["major"], _ver_tuple(v["version"])))
        return {"variant": best["variant"],
                "reason": f"NVIDIA driver {driver} (CUDA {best['version']})"}
    shipped = ", ".join(v["variant"] for v in available if v["backend"] == "cuda")
    v = cpu or available[0]
    return {"variant": v["variant"], "reason": (
        f"NVIDIA driver {driver} runs at most CUDA {ceiling or 'unknown'}; "
        f"this release ships {shipped or 'no CUDA build'}")}


async def suggest_variant(tag: Optional[str] = None) -> dict[str, str]:
    """Heuristic suggestion from THIS machine + what the target release
    actually ships (#85) — never a hard-coded variant name."""
    plat, arch = local_platform(), local_arch()
    available: list[dict] = cached_variants(tag) if tag else []
    if tag and not available:
        headers = {"User-Agent": USER_AGENT}
        try:
            async with httpx.AsyncClient(timeout=30, headers=headers,
                                         follow_redirects=True) as client:
                available = variants_available(
                    await release_assets(client, tag))
        except httpx.HTTPError as exc:
            log.warning("variant suggestion: asset list for %s failed: %s", tag, exc)
    driver = None if plat == "macos" else await asyncio.to_thread(nvidia_driver_version)
    return pick_suggested_variant(available, driver, plat, arch)


# ----------------------------------------------------------------------
# schedule
# ----------------------------------------------------------------------

def check_due(lb) -> bool:
    """True when a scheduled check is due: last check >12 h old, or a
    12 h slot boundary (00:00 / 12:00 local) was crossed since then."""
    last = (lb.last_check or "").strip()
    if not last:
        return True
    try:
        last_dt = datetime.fromisoformat(last)
    except ValueError:
        return True
    now = datetime.now()
    if (now - last_dt).total_seconds() > 12 * 3600:
        return True
    return now.hour // 12 != last_dt.hour // 12
