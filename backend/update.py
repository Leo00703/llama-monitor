"""App self-update from the git repository.

The whole app (code + bundled tray exe) is distributed as the git repo, so an
update is a fast-forward pull of the remote default branch in the repo root,
followed by a tray relaunch. This module only talks to git; the restart
handoff lives in tray.py (registered via ``set_restart_hook`` in main.py).
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .config import DATA_DIR, no_window_kwargs, onefile_relaunch_env

log = logging.getLogger("llama-monitor")

CHECK_TTL = 60.0        # seconds; /api/update/check reuses results within this
FETCH_TIMEOUT = 300.0   # updates download the bundled exe (~25MB) on slow lines
MAX_COMMITS = 10        # commit subjects surfaced to the UI
BOOTSTRAP_WAIT_SECONDS = 90  # max wait for the old process to exit (helper)

_lock = threading.Lock()      # guards _cache only — never held across git
_exec_lock = threading.Lock()  # one check (git fetch) at a time (#105)
_apply_lock = threading.Lock()  # serializes apply and result consumption
_cache: dict[str, Any] = {"ts": 0.0, "data": None}


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def repo_root() -> Optional[Path]:
    """The git checkout the app runs from (exe folder / dev checkout)."""
    if _frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _git(root: Path, *args: str, timeout: float = 60.0,
         raw: bool = False) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
            **no_window_kwargs(),
        )
        # raw=True: verbatim stdout — callers with whitespace-significant
        # output (-z formats) must not lose the leading space of the first
        # line to .strip()
        out = proc.stdout if raw else proc.stdout.strip()
        return proc.returncode, out, proc.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 128, "", f"git {args[0] if args else ''} failed: {exc}"


class _GitQueryError(RuntimeError):
    """A required Git query failed; continuing could discard local work."""


def _git_required(root: Path, *args: str, timeout: float = 60.0,
                  raw: bool = False) -> str:
    """Run a Git query that must succeed before an update can proceed."""
    rc, out, err = _git(root, *args, timeout=timeout, raw=raw)
    if rc != 0:
        command = args[0] if args else ""
        detail = err or out.strip() or "unknown error"
        raise _GitQueryError(f"git {command} failed: {detail}")
    return out


_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")


def _normalize_sha(value: str, label: str) -> str:
    sha = (value or "").strip().lower()
    if not _SHA_RE.fullmatch(sha):
        raise _GitQueryError(f"git returned an invalid {label} revision")
    return sha


def _full_revision(root: Path, ref: str) -> str:
    """Return a full commit id, failing closed on empty or malformed output."""
    return _normalize_sha(
        _git_required(root, "rev-parse", "--verify", ref), ref)


def _is_worktree(root: Optional[Path]) -> bool:
    if root is None or not root.exists():
        return False
    rc, out, _ = _git(root, "rev-parse", "--is-inside-work-tree")
    return rc == 0 and out == "true"


def _remote_ref(root: Path) -> Optional[str]:
    """Remote-tracking ref of the remote default branch (origin/HEAD)."""
    rc, _, _ = _git(root, "rev-parse", "--verify", "refs/remotes/origin/HEAD")
    if rc == 0:
        return "origin/HEAD"
    rc, sym, _ = _git(root, "symbolic-ref", "refs/remotes/origin/HEAD")
    if rc == 0 and sym.startswith("refs/remotes/origin/"):
        return sym[len("refs/remotes/"):]
    return None


def _read_buildinfo() -> Optional[dict[str, Any]]:
    """Build info baked into the frozen exe by CI (GITHUB_SHA + date)."""
    if _frozen():
        base = getattr(sys, "_MEIPASS", None)
        path = Path(base) / "backend" / "_buildinfo.json" if base else None
    else:
        path = Path(__file__).resolve().parent / "_buildinfo.json"
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sha = str(data.get("sha") or "").strip()
    if not sha:
        return None
    return {"sha": sha[:9], "date": str(data.get("date") or ""), "source": "build"}


def current_version(_required: bool = False) -> dict[str, Any]:
    """Version of the RUNNING app: the frozen exe reports the commit it was
    built from; a dev checkout reports its live git HEAD. Update checks use
    ``_required`` to reject failed Git queries instead of using the fallback.
    """
    if _frozen():
        info = _read_buildinfo()
        if info:
            return info
    root = repo_root()
    if _is_worktree(root):
        assert root is not None
        if _required:
            sha = _git_required(root, "rev-parse", "--short=9", "HEAD")
            if not sha:
                raise _GitQueryError("git rev-parse returned an empty HEAD ref")
            date = _git_required(root, "log", "-1", "--format=%cI", "HEAD")
            return {"sha": sha, "date": date or "", "source": "git"}
        rc, sha, _ = _git(root, "rev-parse", "--short=9", "HEAD")
        if rc == 0 and sha:
            rc, date, _ = _git(root, "log", "-1", "--format=%cI", "HEAD")
            return {"sha": sha, "date": date or "", "source": "git"}
    return _read_buildinfo() or {"sha": "unknown", "date": "", "source": "none"}


def _check_now() -> dict[str, Any]:
    root = repo_root()
    out: dict[str, Any] = {
        "ok": True,
        "git": True,
        "repo": False,
        "origin": "",
        "current": current_version(_required=True),
        "latest": None,
        "behind": 0,
        "ahead": 0,
        # Unknown until `git status` succeeds; never claim a clean tree on an
        # earlier Git error. Null is falsy for the existing frontend, while
        # the error/ok fields keep apply fail-closed.
        "dirty": None,
        "commits": [],
        "error": None,
        "checked_at": time.time(),
    }
    if root is None or not root.exists():
        out["ok"] = False
        out["error"] = f"no repo found at {root}"
        return out
    if not _is_worktree(root):
        out["ok"] = False
        out["error"] = f"not a git checkout: {root}"
        return out
    out["repo"] = True
    rc, origin, _ = _git(root, "config", "--get", "remote.origin.url")
    out["origin"] = origin if rc == 0 else ""
    if not out["origin"]:
        out["ok"] = False
        out["error"] = "no origin remote configured"
        return out
    rc, _, err = _git(root, "fetch", "origin", "--quiet", "--prune", timeout=FETCH_TIMEOUT)
    if rc != 0:
        out["ok"] = False
        out["error"] = f"git fetch failed: {err or 'network error?'}"
        return out
    ref = _remote_ref(root)
    if ref is None:
        out["ok"] = False
        out["error"] = "could not determine the remote default branch"
        return out
    latest_sha = _git_required(root, "rev-parse", "--short=9", ref)
    if not latest_sha:
        raise _GitQueryError(f"git rev-parse returned an empty {ref} ref")
    latest_date = _git_required(root, "log", "-1", "--format=%cI", ref)
    out["latest"] = {"sha": latest_sha, "date": latest_date or ""}
    behind = _git_required(root, "rev-list", "--count", f"HEAD..{ref}")
    if not behind.isdigit():
        raise _GitQueryError(f"git rev-list returned an invalid behind count: {behind!r}")
    out["behind"] = int(behind)
    ahead = _git_required(root, "rev-list", "--count", f"{ref}..HEAD")
    if not ahead.isdigit():
        raise _GitQueryError(f"git rev-list returned an invalid ahead count: {ahead!r}")
    out["ahead"] = int(ahead)
    if out["behind"] > 0:
        log_out = _git_required(root, "log", "--format=%h%x1f%s", f"HEAD..{ref}")
        for line in log_out.splitlines()[:MAX_COMMITS]:
            sha, _, subject = line.partition("\x1f")
            if sha:
                out["commits"].append({"sha": sha, "subject": subject})
    dirty_lines = _dirty_lines(root)
    out["dirty"] = bool(dirty_lines)
    out["dirty_paths"] = dirty_lines[:8]
    return out


def _dirty_lines(root: Path, *, include_untracked: bool = False,
                 include_ignored: bool = False) -> list[str]:
    """Return changed paths from a required, NUL-delimited Git status query.

    The default remains tracked-only for the existing fast-forward check.
    Deferred updates opt into untracked and ignored entries so an ignored file
    cannot be silently overwritten while the helper waits for the old app.

    (#122) -z avoids quoted/whitespace path parsing.  Rename and copy entries
    carry one additional NUL field containing the source path.
    """
    args = [
        "status", "--porcelain=v1", "-z",
        "--untracked-files=all" if include_untracked else "--untracked-files=no",
    ]
    if include_ignored:
        args.append("--ignored")
    out = _git_required(root, *args, raw=True)
    paths: list[str] = []
    fields = out.split("\0")
    skip_next = False
    for field in fields:
        if not field:
            continue  # trailing NUL
        if skip_next:  # rename/copy source path (no status prefix)
            skip_next = False
            continue
        if len(field) < 3 or field[2:3] != " ":
            raise _GitQueryError("git status returned an invalid porcelain entry")
        if field.startswith("??") and not include_untracked:
            continue
        if field.startswith("!!") and not include_ignored:
            continue
        paths.append(field[3:])
        if field[0] in ("R", "C") or field[1] in ("R", "C"):
            skip_next = True
    if skip_next:
        raise _GitQueryError("git status returned an incomplete rename entry")
    return paths


def check(force: bool = False) -> dict[str, Any]:
    """Compare HEAD with the remote; results cached for CHECK_TTL seconds.

    The fetch (up to FETCH_TIMEOUT s) runs under _exec_lock, never under
    _lock — so a slow git never blocks the cache read in /api/update/check
    nor the _invalidate after an apply. Waiters double-check the cache
    under _lock once the in-flight fetch lands (#105)."""
    with _lock:
        if (
            not force
            and _cache["data"] is not None
            and time.time() - _cache["ts"] < CHECK_TTL
        ):
            return _cache["data"]
    # Release _lock before the slow git fetch; _exec_lock serialises actual
    # fetches. A waiter that finds the cache freshly written after acquiring
    # _exec_lock skips a redundant fetch.
    #
    # A non-forced caller (a page load) that finds a fetch already in flight
    # answers from the last result instead of queueing behind it: each
    # queued caller parks one worker of the shared threadpool for up to
    # FETCH_TIMEOUT s, and that pool also runs the metrics samplers.
    if not force and not _exec_lock.acquire(blocking=False):
        with _lock:
            if _cache["data"] is not None:
                return _cache["data"]
    elif not force:
        _exec_lock.release()
    with _exec_lock:
        if (
            not force
            and _cache["data"] is not None
            and time.time() - _cache["ts"] < CHECK_TTL
        ):
            return _cache["data"]
        try:
            data = _check_now()
        except Exception as exc:  # a check must never take the panel down
            log.exception("update check failed")
            data = {
                "ok": False, "git": True, "repo": False, "origin": "",
                "current": current_version(), "latest": None, "behind": 0,
                "ahead": 0, "dirty": None, "dirty_paths": [], "commits": [],
                "error": str(exc), "checked_at": time.time(),
            }
        with _lock:
            _cache["ts"] = time.time()
            _cache["data"] = data
        return data


def _invalidate() -> None:
    with _lock:
        _cache["ts"] = 0.0
        _cache["data"] = None


# ---------------------------------------------------------------------------
# Deferred update (frozen Windows): the bootstrap helper
#
# Windows locks a running exe, so `git merge` cannot replace
# llama-monitor.exe while this process is alive — and every CI refresh
# commit ships a new exe. The merge therefore runs in a helper that is NOT
# the app: this process stages it (fetch + PowerShell script below), exits,
# and the helper waits for the PID to die, merges, and relaunches the app
# (success or failure, so the user always gets a running panel + a result
# toast). PowerShell (not .bat): `tasklist`/`timeout` silently die in a
# detached console-less process, while PowerShell and git work fine there.
# ---------------------------------------------------------------------------


def _result_path() -> Path:
    return DATA_DIR / "update-result.txt"


def _ps_str(value: str) -> str:
    """Quote a value for a double-quoted PowerShell string literal."""
    # backtick first — it is PS's escape char, and the doubles it introduces
    # must not be re-escaped by the `"` / `$` steps (#105)
    return value.replace("`", "``").replace('"', '`"').replace("$", "`$")


def _write_bootstrap_ps1(
    root: Path, app_path: Path, old_pid: int, result_path: Path, ref: str,
    expected_sha: str = "", expected_head: str = ""
) -> Path:
    """Write the update bootstrap script (run detached by _start_deferred)."""
    ps = (
        "$ErrorActionPreference = 'Continue'\r\n"
        f"$oldPid = {old_pid}\r\n"
        f"$repo = \"{_ps_str(str(root))}\"\r\n"
        f"$app = \"{_ps_str(str(app_path))}\"\r\n"
        f"$result = \"{_ps_str(str(result_path))}\"\r\n"
        f"$ref = \"{_ps_str(ref)}\"\r\n"
        f"$expectedSha = \"{_ps_str(expected_sha)}\"\r\n"
        f"$expectedHead = \"{_ps_str(expected_head)}\"\r\n"
        f"$waitMax = {BOOTSTRAP_WAIT_SECONDS}\r\n"
        "while ($waitMax -gt 0) {\r\n"
        "  $p = Get-Process -Id $oldPid -ErrorAction SilentlyContinue\r\n"
        "  if (-not $p) { break }\r\n"
        "  $waitMax -= 1\r\n"
        "  Start-Sleep -Seconds 1\r\n"
        "}\r\n"
        # A onefile exe runs as TWO processes (parent bootstrap + app child,\r\n"
        # both with Path == $app); the parent keeps the exe image mapped\r\n"
        # until it exits, and git cannot replace a mapped exe. Wait until\r\n"
        # nothing runs from $app AND the file opens exclusively (the\r\n"
        # definitive test that git can replace it). Merging while it is\r\n"
        # locked leaves a PARTIAL merge (frontend/* written, exe not) and a\r\n"
        # dirty tree - so on timeout report the failure and skip the merge.\r\n"
        "$exeFree = $false\r\n"
        "function Test-ExeFree {\r\n"
        "  $live = $false\r\n"
        "  foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) {\r\n"
        "    try { if ($p.Path -eq $app) { $live = $true; break } } catch {}\r\n"
        "  }\r\n"
        "  if ($live) { return $false }\r\n"
        "  try {\r\n"
        "    $h = [System.IO.File]::Open($app, 'Open', 'ReadWrite', 'None')\r\n"
        "    $h.Close()\r\n"
        "    return $true\r\n"
        "  } catch { return $false }\r\n"
        "}\r\n"
        "$grace = 10\r\n"
        "while ($grace -gt 0) {\r\n"
        "  if (Test-ExeFree) { $exeFree = $true; break }\r\n"
        "  $grace -= 1\r\n"
        "  Start-Sleep -Seconds 1\r\n"
        "}\r\n"
        # The parent may be STUCK instead of gone: if Windows cannot delete\r\n"
        # its _MEI* temp dir (antivirus scan, locked file) the bootloader\r\n"
        # sits on a 'Failed to remove temporary directory' dialog and the\r\n"
        # exe stays mapped forever - unattended (remote) updates can never\r\n"
        # complete. The app child is already gone (loop 1); a HEALTHY running\r\n"
        # instance always has its app child alive, so an exe process WITHOUT\r\n"
        # a live child is the stuck bootloader parent - safe to force-kill\r\n"
        # (the dialog dies with it).\r\n"
        "$killedNote = ''\r\n"
        "if (-not $exeFree) {\r\n"
        "  $stuck = @()\r\n"
        "  foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) {\r\n"
        "    try {\r\n"
        "      if ($p.Path -eq $app) {\r\n"
        "        $kids = Get-CimInstance Win32_Process -Filter \"ParentProcessId = $($p.Id)\" -ErrorAction SilentlyContinue\r\n"
        "        if (-not $kids) { $stuck += $p }\r\n"
        "      }\r\n"
        "    } catch {}\r\n"
        "  }\r\n"
        "  if ($stuck.Count -gt 0) {\r\n"
        "    $killedNote = 'note: force-killed stuck launcher process(es) ' + (($stuck | ForEach-Object { $_.Id }) -join ', ') + ' that blocked the exe (e.g. temp-dir cleanup dialog)'\r\n"
        "    foreach ($p in $stuck) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }\r\n"
        "    $retry = 30\r\n"
        "    while ($retry -gt 0) {\r\n"
        "      if (Test-ExeFree) { $exeFree = $true; break }\r\n"
        "      $retry -= 1\r\n"
        "      Start-Sleep -Seconds 1\r\n"
        "    }\r\n"
        "  }\r\n"
        "}\r\n"
        "if (-not $exeFree) {\r\n"
        "  'RESULT:fail' | Out-File -LiteralPath $result -Append -Encoding utf8\r\n"
        "  if ($killedNote) { $killedNote | Out-File -LiteralPath $result -Append -Encoding utf8 }\r\n"
        "  'error: llama-monitor.exe is still locked (a previous instance is still running) - quit it and retry the update' | Out-File -LiteralPath $result -Append -Encoding utf8\r\n"
        "  Remove-Item -LiteralPath $PSCommandPath -ErrorAction SilentlyContinue\r\n"
        "  exit 0\r\n"
        "}\r\n"
        "'pending' | Set-Content -LiteralPath $result -Encoding utf8\r\n"
        "if ($killedNote) { $killedNote | Out-File -LiteralPath $result -Append -Encoding utf8 }\r\n"
        "function Invoke-RequiredGit {\r\n"
        "  param([string[]]$Arguments)\r\n"
        "  $output = @(& git -C $repo @Arguments 2>&1)\r\n"
        "  $exit = $LASTEXITCODE\r\n"
        "  if ($null -eq $exit -or $exit -ne 0) {\r\n"
        "    throw \"git $($Arguments[0]) failed\"\r\n"
        "  }\r\n"
        "  return $output\r\n"
        "}\r\n"
        "function ConvertTo-GitSha {\r\n"
        "  param([string[]]$Value)\r\n"
        "  $text = ([string]($Value -join \"`n\")).Trim()\r\n"
        "  if ($text -notmatch '^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$') {\r\n"
        "    throw 'git returned an invalid revision'\r\n"
        "  }\r\n"
        "  return $text.ToLowerInvariant()\r\n"
        "}\r\n"
        "$updateError = $null\r\n"
        "$headAfter = ''\r\n"
        "$gitOut = @()\r\n"
        "try {\r\n"
        "  if (-not (Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {\r\n"
        "    throw 'git is unavailable'\r\n"
        "  }\r\n"
        "  $expectedShaValue = ConvertTo-GitSha -Value $expectedSha\r\n"
        "  $expectedHeadValue = ConvertTo-GitSha -Value $expectedHead\r\n"
        "  $headOutput = @(Invoke-RequiredGit -Arguments @('rev-parse', '--verify', 'HEAD'))\r\n"
        "  $currentHead = ConvertTo-GitSha -Value $headOutput\r\n"
        "  if ($currentHead -ne $expectedHeadValue) { throw 'HEAD changed since the update was staged' }\r\n"
        "  $remoteOutput = @(Invoke-RequiredGit -Arguments @('rev-parse', '--verify', $ref))\r\n"
        "  $remoteSha = ConvertTo-GitSha -Value $remoteOutput\r\n"
        "  if ($remoteSha -ne $expectedShaValue) { throw 'remote revision changed since the update was staged' }\r\n"
        "  $aheadOutput = @(Invoke-RequiredGit -Arguments @('rev-list', '--count', \"${ref}..HEAD\"))\r\n"
        "  $aheadText = ([string]($aheadOutput -join \"`n\")).Trim()\r\n"
        "  if ($aheadText -notmatch '^\\d+$') { throw 'git returned an invalid ahead count' }\r\n"
        "  if ([int]$aheadText -ne 0) { throw 'local commits are ahead of the remote' }\r\n"
        "  # This is deliberately the last Git query before the merge.  Any\r\n"
        "  # status entry, including untracked or ignored files, aborts safely.\r\n"
        "  $statusOutput = @(Invoke-RequiredGit -Arguments @('status', '--porcelain=v1', '--untracked-files=all', '--ignored'))\r\n"
        "  if ($statusOutput.Count -gt 0) { throw 'repository has local, untracked, or ignored files' }\r\n"
        "  $gitOut = @(& git -C $repo merge --ff-only $expectedShaValue --quiet 2>&1)\r\n"
        "  $mergeExit = $LASTEXITCODE\r\n"
        "  if ($null -eq $mergeExit -or $mergeExit -ne 0) { throw 'git merge failed' }\r\n"
        "  $afterOutput = @(Invoke-RequiredGit -Arguments @('rev-parse', '--verify', 'HEAD'))\r\n"
        "  $headAfter = ConvertTo-GitSha -Value $afterOutput\r\n"
        "  if ($headAfter -ne $expectedShaValue) { throw 'merged HEAD does not match the expected revision' }\r\n"
        "  $postStatusOutput = @(Invoke-RequiredGit -Arguments @('status', '--porcelain=v1', '--untracked-files=all', '--ignored'))\r\n"
        "  if ($postStatusOutput.Count -gt 0) { throw 'repository is not clean after the merge' }\r\n"
        "} catch {\r\n"
        "  $updateError = $_.Exception.Message\r\n"
        "}\r\n"
        "if ($null -ne $updateError) {\r\n"
        "  if ($gitOut.Count -gt 0) { $gitOut | Out-File -LiteralPath $result -Append -Encoding utf8 }\r\n"
        "  'RESULT:fail' | Out-File -LiteralPath $result -Append -Encoding utf8\r\n"
        "  \"error: $updateError\" | Out-File -LiteralPath $result -Append -Encoding utf8\r\n"
        "} else {\r\n"
        "  'RESULT:ok' | Out-File -LiteralPath $result -Append -Encoding utf8\r\n"
        "  \"SHA:$headAfter\" | Out-File -LiteralPath $result -Append -Encoding utf8\r\n"
        "}\r\n"
        "# The old app's env carries PyInstaller onefile role vars (_PYI_*);\r\n"
        "# PyInstaller >= 6.22 would treat the relaunched exe as a spoofed\r\n"
        "# onefile child and refuse to start (security validation). Strip\r\n"
        "# them and force the documented environment reset.\r\n"
        "Remove-Item Env:_PYI_* -ErrorAction SilentlyContinue\r\n"
        "$env:PYINSTALLER_RESET_ENVIRONMENT = '1'\r\n"
        "try { Start-Process -FilePath $app } catch {}\r\n"
        "Remove-Item -LiteralPath $PSCommandPath -ErrorAction SilentlyContinue\r\n"
    )
    ps_path = DATA_DIR / "update-bootstrap.ps1"
    # utf-8-sig (BOM): powershell 5.1 reads BOM-less .ps1 files as ANSI, so a
    # non-ASCII path in the script would garble or break the update; the BOM
    # makes it parse as UTF-8. Plain "ascii" crashed on non-ASCII paths (#67).
    ps_path.write_text(ps, encoding="utf-8-sig")
    return ps_path


def _start_deferred(
    root: Path, ref: str, app_path: Path, old_pid: int,
    expected_sha: str = "", expected_head: str = ""
) -> dict[str, Any]:
    """Stage the bootstrap helper and launch it detached; caller must exit."""
    # Capture both ends of the expected fast-forward before the helper waits.
    # The helper checks them again immediately before merging.
    if not expected_head:
        expected_head = _full_revision(root, "HEAD")
    if not expected_sha:
        expected_sha = _full_revision(root, ref)
    expected_head = _normalize_sha(expected_head, "expected HEAD")
    expected_sha = _normalize_sha(expected_sha, "expected remote")
    result_path = _result_path()
    ps_path = _write_bootstrap_ps1(
        root, app_path, old_pid, result_path, ref,
        expected_sha=expected_sha, expected_head=expected_head)
    kwargs = dict(no_window_kwargs())
    if os.name == "nt":
        # NO_WINDOW + NEW_PROCESS_GROUP, NOT DETACHED_PROCESS: empirically a
        # powershell launched DETACHED dies silently at startup on Windows
        # (verified: no script execution, rc 0, no output).
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
    kwargs.update(close_fds=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Never hand the frozen app's environment (which carries the onefile
    # _PYI_* role vars) to the helper — see onefile_relaunch_env().
    kwargs["env"] = onefile_relaunch_env()
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(ps_path)],
            **kwargs,
        )
    except OSError as exc:
        return {"ok": False, "error": f"failed to start the update helper: {exc}"}
    log.info("update: deferred bootstrap started (%s, old pid %s)", ps_path, old_pid)
    return {"ok": True, "ref": ref, "deferred": True}


def consume_update_result() -> Optional[dict[str, Any]]:
    """Consume a deferred result without racing an apply operation."""
    with _apply_lock:
        return _consume_update_result()


def _consume_update_result() -> Optional[dict[str, Any]]:
    """One-shot outcome of a deferred bootstrap update, if pending.

    The helper writes ``<data-dir>/update-result.txt`` (``pending``, the git
    output, then ``RESULT:ok`` + ``SHA:`` or ``RESULT:fail``); this reads and
    deletes it. Returns ``None`` when there is nothing to report.
    """
    path = _result_path()
    try:
        if not path.exists():
            return None
        # utf-8-sig: PowerShell 5.1 writes a UTF-8 BOM with -Encoding utf8
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    try:
        path.unlink()
    except OSError:
        pass
    result_records: list[str] = []
    sha_values: list[str] = []
    git_lines: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s in ("RESULT:ok", "RESULT:fail"):
            result_records.append(s)
        elif s.startswith("RESULT:"):
            return {"ok": False, "error": "the update result contains an invalid terminal record"}
        elif s.startswith("SHA:"):
            sha_values.append(s[4:].strip())
        elif s and s != "pending":
            git_lines.append(s)
    if not result_records:
        return {
            "ok": False,
            "error": "the update was interrupted before it finished — check "
                     "`git status` in the repo folder and run `git pull` manually",
        }
    if len(result_records) != 1 or len(sha_values) > 1:
        return {"ok": False, "error": "the update result contains conflicting terminal records"}
    if result_records[0] == "RESULT:ok":
        if len(sha_values) != 1 or not _SHA_RE.fullmatch(sha_values[0]):
            return {"ok": False, "error": "the update result did not include a valid commit revision"}
        return {"ok": True, "sha": sha_values[0].lower()}
    err = next(
        (
            l
            for l in git_lines
            if l.startswith("fatal") or "error" in l.lower()
        ),
        git_lines[-1] if git_lines else "git merge failed",
    )
    return {"ok": False, "error": err[:300]}


def apply_update() -> dict[str, Any]:
    """Fast-forward pull of the remote default branch.

    Refuses a dirty tree or local divergence. Automatic hard reset is never
    attempted; a dirty frozen-Windows checkout requires manual recovery.
    Frozen on Windows the merge is deferred to the bootstrap helper (the
    running exe is locked by Windows until this process exits; the helper
    merges and relaunches the app).
    """
    with _apply_lock:
        try:
            return _apply_update()
        except _GitQueryError as exc:
            return {"ok": False, "error": str(exc)}


def _apply_update() -> dict[str, Any]:
    root = repo_root()
    if not _is_worktree(root):
        return {"ok": False, "error": "app is not running from a git checkout"}
    assert root is not None
    rc, _, err = _git(root, "fetch", "origin", "--quiet", "--prune", timeout=FETCH_TIMEOUT)
    if rc != 0:
        return {"ok": False, "error": f"git fetch failed: {err or 'network error?'}"}
    ref = _remote_ref(root)
    if ref is None:
        return {"ok": False, "error": "could not determine the remote default branch"}
    deferred = _frozen() and os.name == "nt"
    dirty = _dirty_lines(
        root, include_untracked=deferred, include_ignored=deferred)
    if dirty:
        if not deferred:
            return {"ok": False, "error": "the repo has local changes — "
                                          "commit or revert them first: "
                                          + ", ".join(dirty[:5])
                                          + "  (git status shows the details)"}
        return {"ok": False, "error": "the repo has local changes; automatic "
                                      "recovery is disabled. Inspect `git status`, "
                                      "commit or revert local changes, and manually "
                                      "recover any interrupted update before retrying: "
                                      + ", ".join(dirty[:5])
                                      + "  (git status shows the details)"}
    ahead = _git_required(root, "rev-list", "--count", f"{ref}..HEAD")
    if not ahead.isdigit():
        raise _GitQueryError(f"git rev-list returned an invalid ahead count: {ahead!r}")
    if int(ahead) > 0:
        return {"ok": False, "error": "local commits are ahead of the remote — push them first"}
    # Frozen on Windows: the running exe is locked by Windows, so the merge
    # must run in the bootstrap helper AFTER this process exits (it
    # relaunches the app itself — the restart hook must not spawn anything).
    if deferred:
        return _start_deferred(root, ref, Path(sys.executable), os.getpid())
    expected_head = _full_revision(root, "HEAD")
    expected_sha = _full_revision(root, ref)
    # Merge the captured object, not a moving ref, and never report success
    # unless HEAD is exactly the revision that was requested.
    rc, out, err = _git(root, "merge", "--ff-only", expected_sha, "--quiet",
                        timeout=180.0)
    if rc != 0:
        return {"ok": False, "error": f"git merge failed: {err or out or 'unknown error'}"}
    _invalidate()
    actual_head = _full_revision(root, "HEAD")
    if actual_head != expected_sha:
        return {"ok": False, "error": "merged HEAD does not match the expected revision"}
    log.info("update applied: fast-forwarded from %s to %s", expected_head, actual_head)
    return {"ok": True, "ref": ref, "sha": actual_head}
