"""llama-server child-process management: start/stop/restart, state machine,
live stdout/stderr capture broadcast over WebSockets."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import copy
import logging
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
from enum import Enum
from typing import Any, Callable, Optional

import psutil

from .config import (
    local_upstream_host,
    loopback_bind,
    no_window_kwargs,
    parse_nonnegative_int,
    spawn_argv,
    validate_local_host,
)
from .metrics import run_nvidia_smi

log = logging.getLogger("llama-monitor.process")

# create_task alone keeps only a weak reference — an unheld task can be
# GC'd mid-flight ("Task was destroyed but it is pending", #105). These
# two reader/monitor tasks dying silently would stop log capture, so the
# set keeps a strong reference until each task is done.
_bg_tasks: set = set()


def _spawn(coro) -> "asyncio.Future":
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


_SECRET_FLAG = "--api-key"


def _redact_secrets(tokens: list[str]) -> list[str]:
    """(#114) Mask secret flag values for any log line. The log ring is
    replayed to every connecting client and broadcast on /ws/logs, and the
    panel is open on the LAN by default (#92), so the launch command with
    the preset's --api-key was a credential readable by any browser."""
    out: list[str] = []
    redact_next = False
    for tok in tokens:
        if redact_next:
            out.append("***")
            redact_next = False
        elif tok == _SECRET_FLAG:
            out.append(tok)
            redact_next = True
        elif tok.startswith(_SECRET_FLAG + "="):
            out.append(f"{_SECRET_FLAG}=***")
        else:
            out.append(tok)
    return out


_NETWORK_VALUE_FLAGS = ("--port", "-p", "--host", "--hostname", "--api-key")


def _is_network_flag_token(token: str) -> bool:
    return any(token == name or token.startswith(name + "=")
               for name in _NETWORK_VALUE_FLAGS)


def _last_flag_value(args: list[str], *names: str) -> Optional[str]:
    """Return the last value of any of `names` in an argv list.

    llama.cpp's argument parser is last-occurrence-wins. Keeping that rule
    here matters for security-sensitive values: an earlier --host, --port or
    --api-key must not win merely because it appeared first in `extra_flags`.
    A separate value that is itself another network flag is treated as a
    missing value; other dash-prefixed values (notably API keys) remain valid.
    """
    value: Optional[str] = None
    found = False
    for i, arg in enumerate(args):
        for name in names:
            if arg == name:
                if i + 1 >= len(args) or _is_network_flag_token(args[i + 1]):
                    raise ValueError(f"{name} requires a value")
                value = args[i + 1]
                found = True
                break
            prefix = name + "="
            if arg.startswith(prefix):
                value = arg[len(prefix):]
                found = True
                break
    return value if found else None


LOG_BUFFER_SIZE = 4000
# (#77) The WS "init" payload carries the recent log to every (re)connecting
# client — on a lossy link (tailnet) right after a long generation the full
# 4000-line buffer is a multi-MB blob before the client's first useful sync.
# The log card shows recent history, so the init sends only the tail.
WS_INIT_LOG_LIMIT = 1000
STOP_TIMEOUT = 10.0
KILL_TIMEOUT = 5.0
# (#108) Ctrl-Break is never delivered to panel-spawned children on Windows
# (CREATE_NO_WINDOW children + the frozen tray has no console), so the
# "graceful" wait is capped short there instead of burning STOP_TIMEOUT.
WIN_BREAK_GRACE = 2.0
# (#112) readiness monitoring: a NIC-bound server (--host <LAN address>)
# never opens loopback — the monitor probes the bound host too, notes slow
# loads, and only gives up when the process is alive yet has logged nothing
# for READINESS_IDLE_TIMEOUT seconds (a loading model keeps emitting
# progress lines, so a slow-but-live load is never killed).
READINESS_NOTE_AFTER = 60.0
READINESS_IDLE_TIMEOUT = 180.0
# StreamReader buffer bound for the child's stdout pipe (#98).
LOG_STREAM_LIMIT = 8 * 1024 * 1024
# Per-line cap for the log capture: a longer line is truncated before it
# reaches the ring buffer / WS / log hooks. The ring holds 4000 lines and
# every line is replayed to each connecting client and scanned by the
# print_timing regexes, so the cap bounds memory (4000 x 16 KiB = 64 MiB
# worst case, vs 32 GiB at the old 8 MiB cap) and keeps the hooks cheap.
# 16 KiB is far beyond any structured llama-server line; only verbose
# prompt/body dumps hit it.
LOG_LINE_LIMIT = 16 * 1024

# Most-specific-first: when the server dies, the first matching pattern in the
# recent log tail explains WHY (e.g. the OOM line behind a model-load failure).
_FATAL_PATTERNS = (
    "out of memory",
    "failed to allocate",
    "failed to initialize",
    "failed to create",
    "failed to load",
    "exiting due to",
)
_TS_PREFIX = re.compile(r"^\d+\.\d+\.\d+\.\d+\s+")
_MOD_PREFIX = re.compile(r"^[A-Z]\s+\S+:\s*")

# When set (update relaunch handoff), panel exit leaves the llama-server
# child running: the relaunched panel adopts it as an external server, so
# an in-flight inference survives the update and the old process exits
# without the stop-timeout waits.
_linger_server = False


def set_linger_server(linger: bool = True) -> None:
    global _linger_server
    _linger_server = linger


class ServerState(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    ERROR = "error"
    EXTERNAL = "external"


class LlamaServerManager:
    """Owns the llama-server child process and streams its output.

    State transitions:
      stopped -> starting -> running -> stopped
                                     -> error (unexpected exit / start failure)
      stopped -> external (a llama-server is already running, or the port is
                    occupied by a process not started by the panel)
    """

    def __init__(self, get_config: Callable[[], Any]) -> None:
        self._get_config = get_config
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._state = ServerState.STOPPED
        self._error = ""
        self._version = ""
        self._log: collections.deque[str] = collections.deque(maxlen=LOG_BUFFER_SIZE)
        self._log_hooks: list[Callable[[str], None]] = []
        self._listeners: set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()
        self._launch_args: list[str] = []
        self._launch_snapshot: Optional[dict[str, Any]] = None
        self._stop_requested = False
        self._port: Optional[int] = None
        self._preset_id: Optional[str] = None
        # pid of an adopted external llama-server (#95): stop() targets it
        # directly — the socket probe can miss it (and must not be the only
        # clue, so a foreign process can never be substituted for it).
        self._external_pid: Optional[int] = None
        self._external_create_time: Optional[float] = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    async def on_startup(self) -> None:
        self._version = await self._detect_version()
        await self._detect_external()
        self._publish_state()

    async def redetect_version(self) -> None:
        """Re-probe the configured exe (e.g. after the build updater
        swapped it) and refresh the state broadcast."""
        self._version = await self._detect_version()
        self._publish_state()

    async def shutdown(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            if _linger_server:
                log.info(
                    "panel exit: leaving llama-server running (pid %s) — the relaunched panel adopts it",
                    self._proc.pid,
                )
                return
            await self.stop()

    # ------------------------------------------------------------------
    # control
    # ------------------------------------------------------------------

    async def start(
        self, args: list[str], launch: Optional[dict[str, Any]] = None
    ) -> dict:
        async with self._lock:
            if self._state in (ServerState.STARTING, ServerState.RUNNING,
                               ServerState.RESTARTING, ServerState.EXTERNAL):
                return {"ok": False, "error": f"server is {self._state.value}"}
            self._launch_snapshot = None

            cfg = self._get_config()
            exe = cfg.resolved_exe()
            if not exe:
                raw = cfg.llama_server_exe
                if raw:
                    try:
                        spawn_argv(raw)
                    except (TypeError, ValueError) as exc:
                        msg = str(exc)
                    else:
                        msg = (
                            f"llama-server executable not found: {raw} "
                            "(fix llama_server_exe in Settings)"
                        )
                else:
                    msg = "llama-server executable not configured (see Settings)"
                self._set_error_state(msg)
                return {"ok": False, "error": msg}

            try:
                # Validate before logging or probing so control characters
                # cannot inject a log line or reach a process launcher.
                command = spawn_argv(exe, *args)
                port = self._port_from_args(args) or self._get_config().default_server_port
                bind_host = self._host_from_args(args) or "127.0.0.1"
                host = validate_local_host(bind_host)
                api_key = self._api_key_from_args(args)
            except (TypeError, ValueError) as exc:
                self._set_error_state(str(exc))
                return {"ok": False, "error": str(exc)}
            # off the event loop: net_connections is a full-system scan
            # (#106 O5). _llama_server_port is a single-pid name/cmdline query
            # (the #187 socket-table resolution lives in _find_external_server,
            # which _detect_external already runs off the loop) — stays inline.
            pid = await asyncio.to_thread(self._pid_on_port, port)
            if pid is None:
                # psutil can miss a listener on macOS/Windows. Fall back to
                # the process scan, restricted to the requested port, before
                # spawning a duplicate that is guaranteed to fail to bind.
                found = await asyncio.to_thread(self._find_external_server, port)
                if found is not None:
                    pid = found[0]
            if pid is not None:
                # If the occupant is a llama-server on exactly that port, adopt
                # it as an external server (the user can Stop it from the
                # panel); otherwise refuse (#68).
                create_time = self._process_create_time(pid)
                if self._llama_server_port(pid) is not None and create_time is not None:
                    self._state = ServerState.EXTERNAL
                    self._port = port
                    self._external_pid = pid
                    self._external_create_time = create_time
                    self._preset_id = None
                    self._launch_args = []
                    self._launch_snapshot = self._external_launch_snapshot(pid, port)
                    self._error = f"port {port} is occupied by pid {pid} (not started by this panel)"
                    self._publish_log(
                        f"[panel] external server on port {port} (pid {pid}) — marked "
                        "external; use Stop to release the port"
                    )
                    self._publish_state()
                    return {"ok": True, "state": ServerState.EXTERNAL.value, "pid": pid}
                msg = f"port {port} is already in use"
                self._set_error_state(msg)
                return {"ok": False, "error": msg}

            self._stop_requested = False
            self._error = ""
            self._launch_snapshot = None
            self._state = ServerState.STARTING
            self._publish_state()
            cmd = " ".join([exe, *_redact_secrets(args)])  # (#114) no keys in logs
            self._publish_log(f"[panel] starting: {cmd}")
            log.info("starting: %s", cmd)
            try:
                self._proc = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    limit=LOG_STREAM_LIMIT,  # defensive: _read_output avoids
                    # readline() (its limit trap killed capture permanently —
                    # #98), but keep the buffer bounded anyway
                    **self._spawn_kwargs(),
                )
            except (OSError, ValueError) as exc:
                msg = f"failed to start process: {exc}"
                if getattr(exc, "winerror", None) == 5:
                    msg += (" — Windows refused to run this file: check that "
                            "llama_server_exe points to a real executable "
                            "(batch files are not supported) and that antivirus "
                            "is not blocking it")
                elif sys.platform == "darwin" and getattr(exc, "errno", None) in (1, 13):
                    # macOS refuses execution of files without the execute bit
                    # (EACCES) and of files quarantined by Gatekeeper (browser
                    # downloads carry com.apple.quarantine; exec fails with
                    # EPERM — the "developer cannot be verified" case).
                    msg += (
                        f" — macOS refused to run this file: check it has the "
                        f"execute bit (chmod +x {exe}) and, if it came from a "
                        "browser download, remove the quarantine attribute "
                        f"(xattr -d com.apple.quarantine {exe})"
                    )
                self._publish_log(f"[panel] {msg}")
                self._set_error_state(msg)
                return {"ok": False, "error": msg}

            self._launch_args = list(args)
            self._port = port
            self._external_pid = None
            self._external_create_time = None
            snapshot = copy.deepcopy(launch) if launch is not None else {}
            # The argv is authoritative for connection details. Semantic
            # preset fields can be edited or have flags dropped by --help;
            # generation defaults remain frozen for this process instead.
            snapshot.update({"host": host, "port": port, "api_key": api_key})
            self._launch_snapshot = snapshot
            pid = self._proc.pid
            _spawn(self._read_output(self._proc))
            _spawn(self._run_monitor(self._proc, port, host))
            return {"ok": True, "state": self._state.value, "pid": pid}

    async def stop(self) -> dict:
        async with self._lock:
            proc = self._proc
            if proc is not None and proc.returncode is None:
                self._stop_requested = True
                self._publish_log("[panel] stopping server...")
                # (#108) Snapshot the process tree BEFORE anything dies: when
                # the tracked pid is a .bat/.cmd wrapper, killing the wrapper
                # reparents llama-server and it becomes undiscoverable after.
                tree = self._tree_pids(proc.pid)
                self._terminate(proc)
                # (#108) Ctrl-Break is never delivered to the panel's children
                # (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP; the frozen
                # tray has no console at all), so on Windows don't burn the
                # full STOP_TIMEOUT waiting for a signal that cannot arrive.
                grace = WIN_BREAK_GRACE if os.name == "nt" else STOP_TIMEOUT
                try:
                    await asyncio.wait_for(proc.wait(), timeout=grace)
                except asyncio.TimeoutError:
                    self._publish_log(
                        "[panel] graceful stop did not take, killing process tree")
                # Reaching here does not prove the tree is dead: the tracked
                # pid may have died (or been hard-terminated) while wrapper
                # children keep holding the port.
                self._kill_pids(tree)
                survivors = [] if await self._await_gone(tree, KILL_TIMEOUT) \
                    else self._alive(tree)
                self._proc = None
                self._port = None
                self._external_pid = None
                self._external_create_time = None
                self._preset_id = None
                self._launch_snapshot = None
                if survivors:
                    # (#108) Report honestly instead of a guaranteed STOPPED:
                    # a survivor still holds the port/VRAM. The next start()
                    # re-finds the port owner and adopts it (llama-server) or
                    # refuses it (#95), so the state self-heals from there.
                    desc = ", ".join(
                        f"{p} ({self._process_name(p)})" for p in survivors)
                    self._state = ServerState.ERROR
                    self._error = f"process refused to stop: {desc}"
                    self._publish_log(f"[panel] {self._error}")
                    self._publish_state()
                    return {"ok": False, "error": self._error,
                            "state": self._state.value}
                self._state = ServerState.STOPPED
                self._error = ""
                self._publish_log("[panel] server stopped")
                self._publish_state()
                return {"ok": True, "state": self._state.value}

            # No child process: maybe an external server occupies the port
            # (current_port() — the port it was detected/adopted on, #68).
            port = self.current_port() or self._get_config().default_server_port
            pid = self._external_pid
            create_time = self._external_create_time
            identity_changed = False
            if pid is not None:
                if not psutil.pid_exists(pid) or not self._process_matches(pid, create_time):
                    # The adopted process exited or its PID was reused. Never
                    # fall through to a socket scan and kill a replacement.
                    identity_changed = True
                elif self._llama_server_port(pid) is None:
                    identity_changed = True
            if identity_changed:
                owner = await asyncio.to_thread(self._pid_on_port, port)
                if owner is not None:
                    msg = (f"external server identity changed for pid {pid}; "
                           "refusing to stop the current port owner")
                    self._publish_log(f"[panel] {msg}")
                    self._error = msg
                    self._publish_state()
                    return {"ok": False, "error": msg, "state": self._state.value}
                pid = None
                create_time = None
            elif pid is None:
                # Full-system scan off the loop (#106 O5), used only when no
                # adopted identity exists. Capture its creation time before
                # any signal is sent so PID reuse cannot redirect the kill.
                pid = await asyncio.to_thread(self._pid_on_port, port)
                create_time = self._process_create_time(pid) if pid is not None else None
            if pid is not None:
                if create_time is None or not self._process_matches(pid, create_time):
                    msg = (f"external server identity could not be verified for pid {pid}; "
                           "refusing to stop it")
                    self._publish_log(f"[panel] {msg}")
                    self._error = msg
                    self._publish_state()
                    return {"ok": False, "error": msg, "state": self._state.value}
                if self._llama_server_port(pid) is None:
                    # (#95) The panel may only kill llama-server — never
                    # whatever else happens to own the port.
                    msg = self._not_llama_server_msg(port, pid)
                    self._publish_log(f"[panel] {msg}")
                    self._error = msg
                    self._publish_state()
                    return {"ok": False, "error": msg}
                self._publish_log(f"[panel] stopping external server (pid {pid})")
                # Revalidate immediately before the signal, then wait by
                # identity: a reused PID is already gone for our purposes and
                # must never be killed by the escalation path.
                if not self._process_matches(pid, create_time):
                    msg = f"external server pid {pid} changed before stop; refusing to signal it"
                    self._error = msg
                    self._publish_log(f"[panel] {msg}")
                    self._publish_state()
                    return {"ok": False, "error": msg, "state": self._state.value}
                self._terminate_pid(pid)
                gone = await self._await_identity_gone(pid, create_time, STOP_TIMEOUT)
                if not gone:
                    self._publish_log("[panel] external server did not exit, killing")
                    if self._process_matches(pid, create_time):
                        self._kill_pids([pid])
                    gone = await self._await_identity_gone(pid, create_time, KILL_TIMEOUT)
                if not gone:
                    # Keep the verified identity so a retry cannot target a
                    # replacement process after this one eventually exits.
                    self._state = ServerState.ERROR
                    self._error = f"external server (pid {pid}) refused to stop"
                    self._publish_log(f"[panel] {self._error}")
                    self._publish_state()
                    return {"ok": False, "error": self._error,
                            "state": self._state.value}
                self._port = None
                self._external_pid = None
                self._external_create_time = None
                self._preset_id = None
                self._launch_snapshot = None
                self._state = ServerState.STOPPED
                self._error = ""
                self._publish_log("[panel] external server stopped")
                self._publish_state()
                return {"ok": True, "state": self._state.value}

            self._port = None
            self._external_pid = None
            self._external_create_time = None
            self._preset_id = None
            self._launch_snapshot = None
            self._state = ServerState.STOPPED
            self._error = ""
            self._publish_state()
            return {"ok": True, "state": self._state.value}

    async def restart(
        self, args: Optional[list[str]] = None,
        launch: Optional[dict[str, Any]] = None,
    ) -> dict:
        """Stop (if running) and start again. Falls back to last launch args.

        With no explicit launch, preserve the semantic snapshot and its preset
        association across stop(). An explicit launch (including raw argv) is
        a new generation and the API layer assigns its preset ID.
        """
        use_args = args if args is not None else self._launch_args
        if not use_args:
            return {"ok": False, "error": "no launch arguments to restart with"}
        preserve_preset = launch is None
        previous_preset_id = self._preset_id
        # stop() clears the live snapshot; preserve the semantic launch for
        # generation defaults unless the caller supplied a new one.
        if preserve_preset:
            launch = self.launch_snapshot
        res = await self.stop()
        if not res.get("ok"):
            # (#108) The old server is still holding the port — starting a
            # second one over it would only mask the real failure.
            return res
        result = await self.start(use_args, launch=launch)
        if (preserve_preset and result.get("ok")
                and result.get("state") in ("starting", "running")):
            self._preset_id = previous_preset_id
        return result

    # ------------------------------------------------------------------
    # introspection
    # ------------------------------------------------------------------

    def snapshot(self) -> dict:
        up = self._state in (ServerState.RUNNING, ServerState.EXTERNAL)
        # the panel OWNS the child only while it spawned and it is alive —
        # _launch_args outlives stop(), so host/no_ui must be gated on this
        # or a stale --no-ui would mislabel a later adopted external server
        own = self._proc is not None and self._proc.returncode is None
        return {
            "state": self._state.value,
            "pid": self._proc.pid if own else None,
            "version": self._version,
            "error": self._error,
            "preset_id": self._preset_id,
            # (#185) reach info for the dashboard's "Chat UI" link — the
            # built-in Llama Chat is served at the server's root URL. An
            # adopted external server reports host None / no_ui False (its
            # args are unknown): best effort, the link may simply fail.
            "server_port": self.current_port() if up else None,
            "server_host": self._bound_host(self._launch_args) if up and own else None,
            "server_no_ui": bool(up and own and any(
                t in ("--no-ui", "--no-webui") for t in self._launch_args)),
        }

    def set_preset_id(self, preset_id: Optional[str]) -> None:
        """Remember which preset was used to launch the current server."""
        self._preset_id = preset_id

    @property
    def launch_snapshot(self) -> Optional[dict[str, Any]]:
        if self._state == ServerState.EXTERNAL:
            # Only the argv snapshot captured at adoption is authoritative.
            # In particular, do not turn an unreadable host into loopback or
            # drop the explicit refusal flag before the proxy sees it.
            snapshot = self._launch_snapshot or {}
            connected = snapshot.get("connection_error") is False
            return {
                "host": snapshot.get("host") if connected else None,
                "port": snapshot.get("port") or self.current_port(),
                "api_key": snapshot.get("api_key", "") if connected else "",
                "generation": {},
                "connection_error": not connected,
                "models_dir": snapshot.get("models_dir", "") if connected else "",
                "models_preset": snapshot.get("models_preset", "") if connected else "",
                "models_autoload": snapshot.get("models_autoload", True) if connected else True,
            }
        return copy.deepcopy(self._launch_snapshot) if self._launch_snapshot is not None else None

    @property
    def owns_child(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def preset_id(self) -> Optional[str]:
        return self._preset_id

    @property
    def launch_args(self) -> list[str]:
        return list(self._launch_args)

    def current_port(self) -> Optional[int]:
        """Port of the active server (panel-started or external), or None."""
        if self._port is not None:
            return self._port
        if self._state == ServerState.EXTERNAL:
            return self._get_config().default_server_port
        return None

    def log_history(self) -> list[str]:
        return list(self._log)

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self._listeners.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._listeners.discard(queue)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def add_log_hook(self, hook: Callable[[str], None]) -> None:
        """Register a sync callback invoked for every log line (e.g. the
        print_timing parser). Hook exceptions are swallowed: they must never
        break log streaming."""
        self._log_hooks.append(hook)

    def _publish_log(self, line: str) -> None:
        self._log.append(line)
        for hook in self._log_hooks:
            with contextlib.suppress(Exception):
                hook(line)
        self._broadcast({"type": "log", "line": line})

    def note(self, line: str) -> None:
        """Publish a panel-generated line to the log view.
        (The log card is visible in dev AND frozen builds — stdout is
        devnull in the tray exe, so plain logging would be invisible.)"""
        self._publish_log(line)

    def _publish_state(self) -> None:
        self._broadcast({"type": "state", **self.snapshot()})

    @property
    def has_listeners(self) -> bool:
        """True while at least one WebSocket client is connected."""
        return bool(self._listeners)

    def broadcast(self, event: dict) -> None:
        """Send an event to every WebSocket listener (public entry point)."""
        for queue in list(self._listeners):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    _broadcast = broadcast

    def _set_error_state(self, message: str) -> None:
        self._state = ServerState.ERROR
        self._error = message
        self._publish_log(f"[panel] error: {message}")
        self._publish_state()

    def _external_launch_snapshot(self, pid: int, port: int) -> dict[str, Any]:
        """Capture connection details from an adopted process's actual argv.

        No semantic preset is consulted. If the process details cannot be read
        or validated, the snapshot explicitly refuses upstream connections;
        it must never silently turn an unknown address into loopback with a
        preset credential.
        """
        snapshot: dict[str, Any] = {
            "host": None, "port": port, "api_key": "", "generation": {},
            "connection_error": True,
        }
        try:
            cmdline = psutil.Process(pid).cmdline()
            if not cmdline:
                return snapshot
            argv_port = self._port_from_args(cmdline)
            if argv_port is not None and argv_port != port:
                # A socket owner and explicit argv disagree. Do not choose a
                # third possibility or attach credentials to either endpoint.
                return snapshot
            candidate = self._host_from_args(cmdline)
            if candidate:
                numeric = local_upstream_host(candidate)
                if numeric is None:
                    return snapshot
                host = numeric
            else:
                host = "127.0.0.1"
            api_key = self._api_key_from_args(cmdline)
            if any(c in api_key for c in ("\0", "\r", "\n")):
                return snapshot
            models_dir = _last_flag_value(cmdline, "--models-dir") or ""
            models_preset = _last_flag_value(cmdline, "--models-preset") or ""
            snapshot.update({
                "host": host,
                "api_key": api_key,
                "models_dir": models_dir,
                "models_preset": models_preset,
                "models_autoload": "--no-models-autoload" not in cmdline,
                "connection_error": False,
            })
        except (psutil.Error, OSError, TypeError, ValueError):
            return snapshot
        return snapshot

    async def _detect_external(self) -> None:
        """If a server is already running, mark it external instead of erroring.

        Prefers a process scan — finds a llama-server on ANY port (even before
        it is listening); falls back to the legacy probe of default_server_port
        (any process on the port). (#68)

        The psutil full scans run in a worker thread (#106 O5): process_iter
        + net_connections cost hundreds of ms on Windows. The state/log
        publishing stays on the event loop — the WS fan-out uses
        asyncio.Queue, which is not thread-safe."""
        found = await asyncio.to_thread(self._find_external_server)
        if found is not None:
            pid, port = found
            create_time = self._process_create_time(pid)
            if create_time is None:
                self._publish_log("[panel] external server exited during detection")
                return
            self._state = ServerState.EXTERNAL
            self._port = port
            self._external_pid = pid
            self._external_create_time = create_time
            self._preset_id = None
            self._launch_args = []
            self._launch_snapshot = self._external_launch_snapshot(pid, port)
            self._error = f"port {port} is occupied by pid {pid} (not started by this panel)"
            self._publish_log(f"[panel] detected external server on port {port} (pid {pid})")
            return
        port = self._get_config().default_server_port
        pid = await asyncio.to_thread(self._pid_on_port, port)
        if pid is not None and (self._proc is None or self._proc.returncode is not None):
            if self._llama_server_port(pid) is None:
                # (#95) The any-process fallback must not adopt (and thereby
                # make Stop target) some unrelated service on the port.
                self._publish_log(
                    f"[panel] port {port} is held by {self._process_name(pid)} "
                    f"(pid {pid}) — not a llama-server, not adopting it")
                return
            create_time = self._process_create_time(pid)
            if create_time is None:
                self._publish_log("[panel] external server exited during detection")
                return
            self._state = ServerState.EXTERNAL
            self._port = port
            self._external_pid = pid
            self._external_create_time = create_time
            self._preset_id = None
            self._launch_args = []
            self._launch_snapshot = self._external_launch_snapshot(pid, port)
            self._error = f"port {port} is occupied by pid {pid} (not started by this panel)"
            self._publish_log(f"[panel] detected external server on port {port} (pid {pid})")

    async def _read_output(self, proc: asyncio.subprocess.Process) -> None:
        # Line splitting on raw read() chunks instead of readline(): a line
        # longer than the StreamReader limit makes readline() raise
        # LimitOverrunError forever (the over-long line stays at the head of
        # the buffer), which used to kill this task and silence the panel log
        # for the rest of the server's lifetime (#98). read() has no limit.
        #
        # The unterminated tail (`carry`) is bounded too: output that never
        # sends a newline (a `\r`-redrawn progress bar, binary noise) used to
        # grow it without limit, and every chunk re-scanned the whole tail.
        # Past LOG_LINE_LIMIT the head is published once (truncated) and the
        # rest of that line is dropped until its newline arrives.
        assert proc.stdout is not None
        carry = b""
        dropping = False  # inside an over-long line whose head was published
        while True:
            chunk = await proc.stdout.read(64 * 1024)
            if not chunk:
                break
            parts = chunk.split(b"\n")
            parts[0] = carry + parts[0]
            carry = parts.pop()  # unterminated tail (b"" when chunk ends in \n)
            for line in parts:
                if dropping:
                    dropping = False  # the over-long line ends here
                else:
                    self._publish_log_line(line)
            if dropping:
                carry = b""
            elif len(carry) > LOG_LINE_LIMIT:
                self._publish_log_line(carry)
                carry = b""
                dropping = True
        if carry and not dropping:
            self._publish_log_line(carry)

    def _publish_log_line(self, line: bytes) -> None:
        # a `\r`-redrawn progress line: keep only its final state
        line = line.rstrip(b"\r")
        if b"\r" in line:
            line = line.rsplit(b"\r", 1)[1]
        if len(line) > LOG_LINE_LIMIT:
            self._publish_log(line[:LOG_LINE_LIMIT].decode(errors="replace")
                              + " [panel: over-long log line truncated]")
        elif line:
            self._publish_log(line.decode(errors="replace"))

    async def _run_monitor(self, proc: asyncio.subprocess.Process,
                           port: int, host: str) -> None:
        """Wait until the server accepts connections, then watch for exit.

        (#112) The readiness probe dials every host the server could be
        listening on — a `--host <LAN address>` bind never opens loopback,
        which left the state stuck in STARTING forever. Give up only if the
        process is alive, the port stays closed AND the server has logged
        nothing for READINESS_IDLE_TIMEOUT s (a loading model keeps
        printing progress lines, so slow loads are never false-positived).
        """
        hosts = self._probe_hosts(host)
        ready = False
        started = time.monotonic()
        logged_at = started
        last_logs = len(self._log)
        noted = False
        while proc.returncode is None and not ready and not self._stop_requested:
            await asyncio.sleep(0.4)
            now = time.monotonic()
            logs = len(self._log)
            if logs != last_logs:  # a loading model keeps printing progress
                logged_at = now
                last_logs = logs
            if await self._port_open(port, hosts):
                ready = True
            elif not noted and now - started >= READINESS_NOTE_AFTER:
                noted = True
                self._publish_log(
                    f"[panel] port {port} not open on {host} yet — model "
                    "loading can take minutes, still watching")
                last_logs = logs  # the panel's own note is not server activity
            elif now - logged_at >= READINESS_IDLE_TIMEOUT:
                waited = int(now - started)
                self._set_error_state(
                    f"server did not open port {port} on {host} within "
                    f"{waited}s and has logged nothing since — is the "
                    "preset's host/port correct for this machine?")
                # (#108 lesson) the wedged server may be a CHILD of a
                # wrapper — snapshot the tree before killing it
                tree = self._tree_pids(proc.pid)
                self._terminate(proc)
                self._kill_pids(tree)
                break
        if self._proc is not proc:
            # (#167) generation guard: a newer start() has already replaced
            # self._proc (or stop() cleared it) — this monitor is reaping the
            # PREVIOUS generation. The current owner drives the state now;
            # clearing _port/_external_pid/_preset_id here would clobber the
            # new server and flag it stopped/crashed (psutil can observe the
            # old pid gone before this monitor's proc.wait() resumes).
            return
        if ready and proc.returncode is None:
            self._state = ServerState.RUNNING
            self._error = ""
            self._publish_log("[panel] server is up and accepting connections")
            self._publish_state()
        code = await proc.wait()
        if self._proc is not proc:
            # (#167) the wait() above may have yielded past a newer
            # start()/stop() — re-check before touching any state.
            return
        self._port = None
        self._external_pid = None
        self._external_create_time = None
        self._preset_id = None
        self._launch_snapshot = None
        if self._stop_requested or code in (0, None):
            if self._state not in (ServerState.STOPPED,):
                self._state = ServerState.STOPPED
                self._error = ""
                self._publish_state()
        else:
            if self._state != ServerState.ERROR:
                gatekeeper = self._gatekeeper_kill_message(code, ready)
                if gatekeeper:
                    self._set_error_state(gatekeeper)
                    return
                hint = self._fatal_hint()
                self._error = f"process exited with code {code}" + (f" — {hint}" if hint else "")
                self._publish_log(f"[panel] server exited unexpectedly (code {code})" + (f": {hint}" if hint else ""))
                self._state = ServerState.ERROR
                self._publish_state()

    def _gatekeeper_kill_message(self, code: int, ready: bool) -> str:
        """Message when macOS SIGKILLed the child before it could serve — the
        classic Gatekeeper outcome for a quarantined binary (browser downloads
        carry com.apple.quarantine): the dialog is dismissed and the kernel
        kills the process before llama-server can start, so there is no server
        output to hint at the cause (returncode -9 = killed by SIGKILL)."""
        if ready or sys.platform != "darwin" or code != -9:
            return ""
        exe = self._get_config().resolved_exe()
        return (
            "macOS killed llama-server right after launch (SIGKILL) — usually "
            "Gatekeeper blocking a quarantined binary. If this file came from a "
            "browser download, remove the quarantine attribute and start again: "
            f"xattr -d com.apple.quarantine {exe}"
        )

    def _fatal_hint(self, tail: int = 60) -> str:
        """Best-effort: the most specific fatal line in the recent log tail,
        so the error banner shows the cause (e.g. CUDA OOM), not just the
        exit code. Tail-only scan: a server that died hours after a healthy
        start shouldn't surface an old one-off warning."""
        recent = list(self._log)[-tail:]
        for pat in _FATAL_PATTERNS:
            for line in reversed(recent):
                if pat in line.lower():
                    line = _TS_PREFIX.sub("", line.strip())
                    # drop the leading "E <module>: " so the banner shows the
                    # message, e.g. "cudaMalloc failed: out of memory"
                    line = _MOD_PREFIX.sub("", line)
                    return line[:200]
        return ""

    @staticmethod
    def _spawn_kwargs() -> dict:
        kwargs = no_window_kwargs()
        if os.name == "nt":
            kwargs["creationflags"] |= subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        return kwargs

    @staticmethod
    def _terminate(proc: asyncio.subprocess.Process) -> None:
        if os.name == "nt":
            with contextlib.suppress(OSError, ProcessLookupError):
                os.kill(proc.pid, signal.CTRL_BREAK_EVENT)
                return
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()

    @staticmethod
    def _tree_pids(pid: int) -> list[int]:
        """Snapshot pid + its whole descendant tree, children first, the
        tracked pid last — taken BEFORE anything dies (#108): killing a
        .bat/.cmd wrapper reparents llama-server, and after that it can
        never be found again."""
        try:
            parent = psutil.Process(pid)
            kids = [c.pid for c in parent.children(recursive=True)]
        except psutil.Error:
            return [pid]
        return kids + [pid]

    @staticmethod
    def _kill_pids(pids: list[int]) -> None:
        for pid in pids:
            with contextlib.suppress(psutil.Error, ProcessLookupError):
                psutil.Process(pid).kill()

    @staticmethod
    def _alive(pids: list[int]) -> list[int]:
        return [p for p in pids if psutil.pid_exists(p)]

    async def _await_gone(self, pids: list[int], timeout: float) -> bool:
        """True when every pid in the snapshot exited within timeout."""
        deadline = asyncio.get_running_loop().time() + timeout
        while self._alive(pids):
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(0.1)
        return True

    @staticmethod
    def _process_create_time(pid: int) -> Optional[float]:
        try:
            return float(psutil.Process(pid).create_time())
        except (psutil.Error, OSError, TypeError, ValueError):
            return None

    @staticmethod
    def _process_matches(pid: int, create_time: Optional[float]) -> bool:
        """Whether `pid` still names the process originally inspected."""
        if create_time is None:
            return False
        try:
            return math.isclose(
                psutil.Process(pid).create_time(), create_time,
                rel_tol=0.0, abs_tol=0.001)
        except (psutil.Error, OSError, TypeError, ValueError):
            return False

    async def _await_identity_gone(self, pid: int, create_time: float,
                                   timeout: float) -> bool:
        """Wait for the original process, never a reused PID."""
        deadline = asyncio.get_running_loop().time() + timeout
        while self._process_matches(pid, create_time):
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(0.1)
        return True

    @staticmethod
    def _terminate_pid(pid: int) -> None:
        if os.name == "nt":
            with contextlib.suppress(OSError, ProcessLookupError):
                os.kill(pid, signal.CTRL_BREAK_EVENT)
                return
        with contextlib.suppress(ProcessLookupError, psutil.Error):
            psutil.Process(pid).terminate()

    @staticmethod
    def _port_from_args(args: list[str]) -> Optional[int]:
        value = _last_flag_value(args, "--port", "-p")
        if value is None:
            return None
        port = parse_nonnegative_int(value)
        if port is None:
            raise ValueError(f"invalid server port: {value!r}")
        if not 1 <= port <= 65535:
            raise ValueError(f"server port out of range: {port}")
        return port

    @staticmethod
    def _host_from_args(args: list[str]) -> Optional[str]:
        return _last_flag_value(args, "--host", "--hostname")

    @staticmethod
    def _api_key_from_args(args: list[str]) -> str:
        # argv, not the editable preset, is authoritative for the running
        # process. In particular, extra_flags may override the semantic key.
        return _last_flag_value(args, "--api-key") or ""

    @staticmethod
    def _bound_host(args: list[str]) -> Optional[str]:
        """The host a launch binds to (#185), using the same last-flag rule
        as the actual connection snapshot."""
        return LlamaServerManager._host_from_args(args)

    @staticmethod
    def _probe_hosts(host: str) -> list[str]:
        """Probe loopback plus a validated numeric bound address (#112).

        A hostname is never passed to the socket after a separate DNS
        validation: resolution and connection would otherwise be vulnerable
        to a rebinding change between those operations.
        """
        if loopback_bind(host):
            return ["127.0.0.1"]
        try:
            numeric = validate_local_host(host)
        except (TypeError, ValueError):
            return ["127.0.0.1"]
        if loopback_bind(numeric):
            return ["127.0.0.1"]
        return ["127.0.0.1", numeric]

    @staticmethod
    def _process_name(pid: int) -> str:
        try:
            return psutil.Process(pid).name()
        except (psutil.Error, OSError):
            return "unknown process"

    def _not_llama_server_msg(self, port: int, pid: int) -> str:
        return (f"port {port} is held by {self._process_name(pid)} (pid {pid}) "
                "— not a llama-server, refusing to stop it")

    @staticmethod
    def _llama_server_port(pid: int) -> Optional[int]:
        """The port of a llama-server process, or None if the pid is not one.

        The explicit --port flag, else llama.cpp's default port — 9931 since
        b11521 (was 8080; #187). Deliberately no socket scan here: the inline
        call sites use the None-check as a name test, and net_connections is
        a full-system scan (#106 O5); real-port resolution for adoption lives
        in _find_external_server, which runs off the event loop."""
        try:
            p = psutil.Process(pid)
            name = (p.name() or "").lower()
            if name.endswith(".exe"):
                name = name[:-4]
            if name != "llama-server":
                return None
            cmdline = p.cmdline()
        except (psutil.Error, OSError):
            return None
        try:
            value = _last_flag_value(cmdline, "--port", "-p")
            if value is None:
                return 9931  # llama.cpp default port since b11521 (#187)
            port = parse_nonnegative_int(value)
            return port if port is not None and 0 <= port <= 65535 else 9931
        except (TypeError, ValueError):
            # This method is also the process-name check. Keep recognizing a
            # llama-server with a malformed command line; the socket-table
            # resolution in _find_external_server can still find its port.
            return 9931

    @staticmethod
    def _cmdline_port(pid: int) -> Optional[int]:
        """The explicit --port value of a process cmdline, or None when the
        flag is absent / does not parse / the pid is gone. Callers have
        already name-checked the pid (llama-server)."""
        try:
            cmdline = psutil.Process(pid).cmdline()
            value = _last_flag_value(cmdline, "--port", "-p")
            if value is None:
                return None
            port = parse_nonnegative_int(value)
            return port if port is not None and 0 <= port <= 65535 else None
        except (psutil.Error, OSError, TypeError, ValueError):
            return None

    @staticmethod
    def _listening_port(pid: int) -> Optional[int]:
        """Best-effort: the TCP port this pid listens on (#187). FULL-SYSTEM
        net_connections scan — call only off the event loop (#106 O5). psutil
        can miss listeners (#95 quirk), so None is not fatal: the caller
        keeps its constant fallback. First LISTEN match wins (a dual-stack
        bind reports the same port twice)."""
        try:
            for conn in psutil.net_connections(kind="inet"):
                if (conn.pid == pid and conn.status == psutil.CONN_LISTEN
                        and conn.laddr is not None):
                    return conn.laddr.port
        except (psutil.Error, OSError):
            pass
        return None

    @classmethod
    def _find_external_server(cls, requested_port: Optional[int] = None) -> Optional[tuple[int, int]]:
        """(pid, port) of a running llama-server, optionally on one port."""
        for p in psutil.process_iter(["name"]):
            try:
                name = (p.info.get("name") or "").lower()
                if name.endswith(".exe"):
                    name = name[:-4]
                if name != "llama-server":
                    continue
                if cls._llama_server_port(p.pid) is None:
                    continue  # died / renamed between the scan and this query
                # (#187) No explicit --port (a manual launch may rely on the
                # upstream default or an env var like LLAMA_ARG_PORT): resolve
                # the real listening port from the socket table — this whole
                # scan runs off the event loop — else fall back to 9931.
                # (`not port` also treats a literal `--port 0` as unset.)
                port = cls._cmdline_port(p.pid)
                if not port:
                    port = cls._listening_port(p.pid) or 9931
                if requested_port is not None and port != requested_port:
                    continue
                return p.pid, port
            except (psutil.Error, OSError):
                continue
        return None

    @staticmethod
    def _pid_on_port(port: int) -> Optional[int]:
        try:
            for conn in psutil.net_connections(kind="inet"):
                if (conn.laddr is not None and conn.laddr.port == port
                        and conn.status == psutil.CONN_LISTEN and conn.pid):
                    return conn.pid
        except (psutil.Error, OSError):
            pass
        return None

    @staticmethod
    async def _port_open(port: int, hosts: list[str]) -> bool:
        """(#112) any of `hosts` accepting = open (loopback covers
        wildcard/loopback binds; the bound address covers a NIC bind)."""
        def check() -> bool:
            for host in hosts:
                with contextlib.suppress(OSError):
                    with socket.create_connection((host, port), timeout=0.5):
                        return True
            return False

        return await asyncio.to_thread(check)

    async def _detect_version(self) -> str:
        exe = self._get_config().resolved_exe()
        if not exe:
            return ""
        try:
            proc = await asyncio.create_subprocess_exec(
                *spawn_argv(exe, "--version"),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                **self._spawn_kwargs(),
            )
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
            except asyncio.TimeoutError:
                # kill on timeout — an orphaned --version would accumulate
                # per version probe (#69)
                proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
                raise
            lines = [ln for ln in out.decode(errors="replace").splitlines() if ln.strip()]
            return lines[0] if lines else ""
        except (OSError, ValueError, asyncio.TimeoutError):
            return ""
