# AGENTS.md

Guidance for AI agents (and humans) working in this repo. This repo is
developed *with* AI agents — agent-filed issues and agent-written PRs are
normal here; the bar is the same as for human contributions: cite what you
verified and how.

## Project

llama-monitor: a lightweight web control panel for a local `llama-server`
(llama.cpp) instance. Stack: FastAPI backend + vanilla HTML/CSS/JS frontend
(**no build step, no frontend dependencies**) + a system-tray (Windows) /
menu-bar (macOS) launcher (`tray.py`). `Implementation Plan.md` is the
requirements source of truth.

## Development phases

The panel was built in incremental phases (see `Implementation Plan.md`):

1. Process start/stop/restart + live log streaming — done
2. Preset system (CRUD, JSON storage, flag translation layer) — done
3. Resource monitoring (CPU/RAM/GPU, inference metrics) with history charts — done
4. Model browser, mmproj, speculative decoding, generation parameters + proxy — done
5. Analytics: usage history (SQLite), energy cost, historical charts — done
6. Header (status/version/host), collapsible sidebar, design polish — done

## Repo layout

- `backend/` — FastAPI app + logic modules:
  - `main.py` REST API, WebSockets, static frontend
  - `__main__.py` config-aware source launcher (saved host/port/TLS)
  - `config.py` config load/save + user-data-dir resolution & legacy migration
  - `schema.py` Pydantic models (launch settings, API payloads)
  - `process.py` llama-server child-process manager (state machine, log capture)
  - `flags.py` semantic settings → CLI flags translation + `--help` validation
  - `spec/` speculative decoding — one module per draft-model technique
    (`mtp`, `dflash`, `dspark`, `draft_simple`, `eagle3`) + registry
    (`get()`); ngram-* types are flag-only (no module, no drafter/extra
    fields) and are emitted by `flags._ngram_flags`. `spec_type` is a
    comma-separated list (#55): ≤1 draft-model type + any ngram types.
  - `presets.py` preset CRUD (JSON files under `<data-dir>/presets`)
  - `metrics.py` CPU/RAM (psutil), GPU (nvidia-smi), inference metrics
  - `models.py` recursive `.gguf` browser + mmproj detection
  - `browse.py` single-level folder listing (`/api/browse`) + path-field
    validation (`/api/validate-paths`) for the Settings path pickers (#84)
  - `proxy.py` `/proxy/*` forwarding with per-endpoint generation injection —
    OpenAI-style paths + `/v1/responses` (blanket setdefault) and Anthropic
    `/v1/messages` (converter-whitelist mapping, see Gotchas)
  - `analytics.py` print_timing parser + SQLite request/energy history
  - `update.py` git self-update (fetch/ff-only pull of origin, version info)
  - `backend_update.py` llama.cpp build updater (release check, release-asset
    discovery, download, verify, install/rollback, retention; CUDA
    runtime companion-asset probe — see Gotchas #81, #85)
- `frontend/` — single-page vanilla app: `index.html`, `css/style.css`,
  `js/` (app shell + `pages/`), `fonts/` (bundled Geist Mono woff2),
  `manifest.webmanifest` + `sw.js` + `icons/icon-*.png` (PWA — network-first
  shell cache, live endpoints never cached; optional panel TLS makes LAN/
  tailscale installs possible, see README)
- `tray.py` — Windows tray / macOS menu-bar launcher (embeds the panel;
  `--smoke` headless self-test; `--restarting` internal flag for the update
  relaunch handoff)
- `build_mac_app.sh` — local PyInstaller build of `dist/llama-monitor.app`
  (macOS; the CI `build-mac-app` job runs it on demand)
- `graphify-out/` — graphify knowledge graph of the codebase (committed):
  `graph.json` (query target), `GRAPH_REPORT.md`, `graph.html` (interactive),
  `manifest.json` + `.graphify_labels.json` (incremental updates + curated
  community names). Local artifacts (`cache/`, `.graphify_root`, `cost.json`,
  `memory/`) are gitignored — `.graphify_root` holds a machine path.
- `.pi/agent/skills/graphify/` — graphify agent skill (project-scoped), so
  pi/opencode agents query the graph for codebase questions instead of
  re-reading files.
- `build_exe.bat` — local PyInstaller build → `dist\llama-monitor.exe`
- `llama-monitor.exe` — latest CI-built tray exe, **tracked at the repo root**
  so `git pull` always ships it (refreshed by CI, see Gotchas)
- `requirements-tray.txt` — tray-only deps (pystray, Pillow, pyinstaller;
  pyobjc-framework-Cocoa with a darwin marker — the windows lock target is
  unaffected, verified by regenerating)
- `requirements.lock.txt` — hash-pinned lock of both requirement sets for the
  CI build env (windows/cp312); regenerate after dep changes (see Gotchas)
- `assets/tray/` — tray mark PNGs + exe icon
- `docs/` — README screenshots (desktop + mobile)
- `.github/workflows/build-exe.yml` — CI: smoke test + bake
  `backend/_buildinfo.json` (commit + date, gitignored) + PyInstaller +
  artifact upload + commit refreshed exe back to the repo root
  (actions SHA-pinned; workflow defaults to `contents: read`, only the
  publish-exe job holds `write`)

## Commands

```bash
python -m venv .venv
pip install -r requirements.txt        # + requirements-tray.txt for the tray launcher
python -m backend                       # run using saved panel host/port/TLS settings
python tray.py                         # tray launcher (Windows/macOS); --smoke = self-test
build_exe.bat                          # build dist\llama-monitor.exe (Windows)
./build_mac_app.sh                     # build dist/llama-monitor.app (macOS)
```

There is **no test framework, linter, or formatter** configured. Verification is
manual/ad-hoc (see Verification below).

## Data & config

- All persistent data (config, presets, analytics DB) lives **outside the repo**:
  `%APPDATA%\llama-monitor` (Windows), `~/.config/llama-monitor` (Linux/macOS);
  override with the `LLAMA_MONITOR_DATA` env var.
- Never write config/data into the working tree. In-repo `config.json` and
  `data/` are gitignored legacy, auto-migrated **merge-based** on startup
  (destination wins name collisions; conflicting files are kept + warned,
  never deleted). Frozen builds resolve the legacy root from the **exe's own
  folder** (PyInstaller onefile `__file__` points at `_MEIPASS`), so a pulled
  repo with legacy data next to `llama-monitor.exe` migrates on first
  start.
- `config.example.json` is the source of truth for config keys.
- **Config values shown publicly are placeholders.** `config.example.json`,
  README examples and docs never contain a real path/host from a working
  machine (see Privacy below).
- The panel only manages `llama-server` processes it started itself. A
  `llama-server` already running is treated as **external**: at startup
  `_find_external_server()` (process scan by name, port from its `--port`
  flag) finds it on ANY port; the `default_server_port` any-process fallback
  adopts only llama-server owners (#95); `start()` adopts a llama-server on
  the requested port instead of failing (ok:true, state external). Adoption
  records the process creation time and validates it again before every stop;
  reused PIDs, replacement owners, and foreign processes are refused. The
  external connection snapshot comes from validated actual argv: host, port,
  API key, and router flags are never replaced by a mutable preset. If argv
  is unreadable or invalid, `connection_error` is set and upstream/proxy
  connections are refused rather than defaulting to loopback or using preset
  credentials. `stop()` stops only verified llama-server processes (#68, #95)
  — a non-llama-server port owner is reported and refused, never killed.

## Privacy — never commit user-identifying data

Nothing that identifies the maintainer, a user, a machine, or a network may
enter the repo **or** GitHub — not code, comments, docs, commit messages,
issue/PR bodies, comments, screenshots, or logs. Agents are held to this the
most strictly: they are the ones pasting log excerpts and writing issue text.

- Never write a real local path (`C:\Users\<name>\…`, `/home/<name>/…`,
  `/Users/<name>/…` — the username is the leak), hostname, tailscale name or
  `*.ts.net` address, LAN IP, machine serial, token/API key, or private-key
  content. Use placeholders instead: `C:/llama/llama-server.exe`,
  `C:/models`, `%APPDATA%\llama-monitor`, `<your-host>`.
- **Log excerpts**: trim to the failing lines and scrub paths, hosts and any
  prompt text — the `[panel] starting: …` line contains the whole launch
  command including model paths.
- **Screenshots** (`docs/`, issues, README): check every visible path, model
  folder, host and address before publishing — the Settings page shows the
  data dir and the exe path, the model browser shows real folder names, the
  log pane shows full commands.
- **Editing a GitHub body or comment is not deleting it** — GitHub keeps
  revisions. A genuine secret (key, token) means the item is deleted, not
  redacted; a personal path is redacted for consistency.
- Re-scan what was written (issue text + commit message) before closing an
  item.

## Git workflow

- Branch `main`. Commit style: `Fix: <short imperative subject>` /
  `Feat: <short imperative subject>` / `Docs: <short imperative subject>`.
- One commit per fix; **push after every fix**. Docs updates are separate
  commits, never mixed with code changes.
- Never commit: `TODO.md`, `config.json`, `data/`, `*.log`, `build/`, `dist/`,
  `*.spec`, `.venv/`, audit write-ups (`AUDIT_REPORT*.md`, `*Audit.md`) and
  agent-tool scratch (`CLAUDE.md`, `.claude/`) — all gitignored — and never
  commit user-identifying data (real paths, hosts, keys), see **Privacy** above.
  Audit findings belong in GitHub Issues + AGENTS.md, not in the repo tree.
- **Keep `README.md` current**: it describes the product (feature bullets,
  config keys, project layout, commands, tray exe). Re-check it and fix stale
  spots — in a separate `Docs:` commit — whenever a change alters what it
  describes (feature, config key, layout, command, tray/exe behavior) AND at
  least at the end of every work batch, even if the batch was fixes-only. When
  updating, verify each claim against the actual code (grep the module), don't
  just append.

## Working with the user (task tracking)

- **Open work is tracked in GitHub Issues, not a local file.** The old
  `TODO.md` local scratchpad is **retired** (still gitignored — do not
  recreate or commit it).
- **Any bugfix, new feature, or change the user reports → immediately create a
  GitHub Issue**, even in the middle of other work.
- **At session start (and after any compaction): `gh issue list` and work
  through the open Issues in order** (lowest number first, unless the user
  re-prioritizes). Verify each item before closing it.
- **Close the Issue when done** with a short comment recording the outcome
  (commit sha + verification). Add progress/decision notes as Issue comments
  while working.
- Verify before committing (see Verification). Ask when a requirement is
  ambiguous.

### GitHub Issues (`gh` CLI, authenticated as `Leo00703`)

```bash
gh issue list                                   # the open work queue
gh issue list --json number,title,labels        # compact queue view
gh issue view <n>                               # full body of one issue
gh issue create --title "..." --body-file f.md --label bug   # new work item
gh issue close <n> --comment "done: <sha> — verified ..."    # finish an item
gh issue edit <n> --label enhancement           # relabel
```

Labels: `bug` (defect, incl. minor/edge-case findings) and `enhancement`
(feature / optimization / cross-platform gap). The grouped "Backlog / future
ideas" issue holds the out-of-scope plan §7 items.

## Context resilience (compaction)

This repo is developed by a **local model (Qwen 3.8 27B Q4_K_S, ~100k context)
in opencode / pi**, where **conversations are compacted mid-work frequently**.
To stay focused on the current work:

- `AGENTS.md` (this file) + **the open GitHub Issues** are the durable
  memory. This file holds the stable rules/conventions/gotchas (update it
  when any of those change); the open Issues hold the volatile work queue.
- **Re-read this file and `gh issue list` at the start of a turn or right
  after a compaction, before acting.** The open Issues (lowest number first)
  are the map of the current work.
- After finishing an item: commit + push, close the Issue with a short
  outcome comment (sha + verification), then update this file if anything
  permanent changed (new command, module, convention, or gotcha), and
  re-check `README.md` if the change is user-facing (see Git workflow).

## Verification

- **UI changes**: headless Chrome at **true viewport sizes via CDP
  `Emulation.setDeviceMetricsOverride`** (Chrome clamps window width to
  ~500px — see Gotchas). **Before committing any frontend change** (owner
  rule, 2026-12-23), audit EVERY viewport class below on EVERY page, portrait
  AND landscape where applicable: `document.documentElement.scrollWidth <=
  width` and nothing clipped or overlapping:
  - **Desktop** (32:9, 21:9, 16:9, 16:10, 3:2, 4:3): 3840×1080 · 2560×1080 /
    3440×1440 · 1366×768 / 1920×1080 / 2560×1440 / 5120×2880 (Studio
    Display) · 1280×800 / 1440×900 / 1728×1080 (MB Air 13) / 1920×1200 /
    3024×1964 (MBP 14) · 1800×1200 / 2880×1920 (Surface) / 3456×2234 (MBP 16)
    · 1024×768 / 1280×960 / 1600×1200.
  - **Tablet** (4:3, 16:10, 3:2, 7:5, 16:9): iPad 1024×768 · iPad Pro/Air 11
    1194×834 / 1180×820 · iPad Pro 12.9/13 1366×1024 / 2732×2048 · Android
    2560×1600 · 7:5 1120×800 / 1680×1200 · 16:9 1920×1080 — plus portrait
    (w/h swapped) for each.
  - **Mobile** (19.5:9, 20:9, 21:9, 16:9): iPhone SE 375×667 · iPhone 12/13
    390×844 · 14/15 393×852 · 16/16 Pro 402×874 · XR/11 414×896 · Pro Max
    430×932 / 440×956 · Android 360×720 / 360×780 / 360×800 / 412×915 (Pixel)
    · 21:9 360×840 (Xperia 1 class) — portrait AND landscape.
  Every real device class (Mac, iPad, iPhone, Android phone) must render
  correctly — the gate runs before every commit, not just redesigns.
- **Hard rule: never horizontal scroll on mobile**; topbar stays static (only
  `main` scrolls, with safe-area bottom padding).
- **Live E2E**: start the panel on :8000 and exercise the API
  (`/api/health`, config save round-trip, a real generation through the proxy).
- **Backend logic**: ad-hoc inline Python scripts with synthetic data
  (no framework).
- **Frozen builds**: `python tray.py --smoke` (headless self-test used by CI).

## Code graph (graphify)

`graphify-out/` holds a [graphify](https://github.com/Graphify-Labs/graphify)
knowledge graph of the codebase (tree-sitter AST, fully local, no API key —
code-only extraction). It is **committed** so every agent clone can query it
without rebuilding.

- **Query before grepping**: for questions about codebase structure
  ("what calls X?", "how do settings become CLI flags?"), prefer
  `graphify query "<question>"`, `graphify explain "<node>"`,
  `graphify path "A" "B"`, `graphify god-nodes` over reading files one by
  one. The installed skill (`.pi/agent/skills/graphify/`) carries the full
  query workflow.
- **Refresh after code changes**: `graphify update .` (no LLM, cheap) then
  `graphify cluster-only . --no-label` (reuses the curated community names
  from `.graphify_labels.json`; no LLM). Check staleness via
  `graph.json`'s `built_at_commit` vs `git rev-parse HEAD`.
- **Re-curate labels after a reshuffle**: when the repo shape changes enough
  to add/merge communities, fingerprint-based label inheritance falls back
  to auto-names (top node names). After a refresh, diff
  `.graphify_labels.json` — any auto-named community needs a hand-written
  name back before committing (`cluster-only --no-label` then preserves it).
- **Community labels are curated by hand** (`.graphify_labels.json`) — this
  machine has no LLM API key, so never re-label with a backend; keep
  `--no-label`.
- **Install** (dev machine): `uv tool install graphifyy` (isolated uv-tool env,
  NOT in `.venv` — it is a dev tool, not a panel dependency). Re-register the
  skill after a major graphify upgrade with
  `graphify install --project --platform pi`.
- `graphify-out/cache/`, `.graphify_root`, `cost.json`, `memory/` are
  gitignored (local artifacts; `.graphify_root` contains an absolute machine
  path — never commit it).

## Deliberate choices — don't "improve" them

- **No test framework, linter, or formatter** — verification is manual/ad-hoc
  (see Verification); don't add pytest/black/ruff/CI lint jobs.
- **No frontend framework, build step, or dependencies** — vanilla
  HTML/CSS/JS, no bundler, no `package.json`.
- **No new Python dependencies** without an issue discussion first.
- **The theme is the llama.app dark design language** (#20, slices 1–4) —
  the oklch tokens in `style.css :root` are the source of truth (verbatim
  from the site's CSS bundle): `#0d0d0d` background, flat white/2 cards
  (rounded-2xl, no blur/shadow), near-white primary buttons, brand orange
  `#f65e00` as a SPARSE accent only, semantic ok/warn/err/info preserved, no
  gradients, bundled Geist Mono for code/metrics. No Google Fonts or any
  other CDN.
- **Windows is primary; Linux and macOS must keep working** — `nvidia-smi` is
  optional (GPU cards are replaced by a “No GPU detected” note when absent).
- **Never pin or downgrade PyInstaller** — the onefile relaunch env handling
  is a fix for a real bug (see Gotchas).
- **Never commit** `config.json`, `data/`, `TODO.md`, `*.log`, `build/`,
  `dist/`, `*.spec` — they are gitignored on purpose.
- **New config keys must also go into `config.example.json`.**

## Code conventions

- Frontend: vanilla HTML/CSS/JS, no framework, no build step; follow the
  existing patterns in `frontend/js/pages/`.
- Python: `pathlib` everywhere, no hardcoded absolute paths; stay
  cross-platform (Windows primary; Linux **and macOS** must keep working;
  `nvidia-smi` is optional — with no NVIDIA GPU the GPU cards are replaced by
  an explicit "No GPU detected" note, never a silent empty grid).
- Theme: **llama.app dark design language** (#20) — the oklch tokens in
  `style.css :root` are the source of truth: `--bg: #0d0d0d`, flat white/2
  cards (rounded-2xl, no blur/shadow), near-white `--primary` buttons,
  orange `--accent` (#f65e00) SPARSE, semantics ok `#00bc7d` / warn
  `#fe9a00` / err `#ff6467` / info `#ad46ff`, **no gradients** (the `<select>`
  chevron arrows are the one sanctioned gradient). Font: system sans stack +
  bundled **Geist Mono** (`frontend/fonts/geist-mono-latin.woff2`, variable
  400–600) for logs/code/metrics — do not add a Google Fonts CDN dependency.
- Comments: minimal; add a comment only for a non-obvious "why".

## Gotchas

- **#106 perf invariants**: the analytics HTTP handlers (`summary/timeseries/models/records/export`, main.py) stay plain `def` — FastAPI dispatches sync handlers to the threadpool; as `async def` their sqlite scans froze the loop inline. Per-request analytics writes go through `_submit_db_write` (default executor + done-callback logging) — `PrintTimingTracker`'s on-complete hook and `_record_failure` run in loop-thread context. `failed_requests` has a 400-day retention pruned daily by `_metrics_loop` (seeded to also run on the first tick, BEFORE the `has_listeners` skip — the table grows precisely while the panel is unattended and proxied calls fail); `generation_records` is the user's usage history and is NEVER pruned. `MetricsCollector._inference` reuses ONE long-lived `httpx.AsyncClient` — auth headers pass per-request (#99 key rotation keeps working; re-raise `CancelledError` from the gather pair or shutdown hangs). `snapshot()`'s nvidia-smi path goes through `nvidia_smi_cached()` (negative result cached 60 s; a working GPU machine still spawns per tick for live utilisation) — launch validation and the Settings GPU card keep calling `run_nvidia_smi` fresh. psutil full scans (`_find_external_server`, `_pid_on_port`) run via `asyncio.to_thread` while state application/publishing stays on the loop — `_broadcast` is `asyncio.Queue.put_nowait`, NOT thread-safe. `/api/state` carries `active_preset_id` folded in (the tray contract: one poll every 2 s; the tray must never GET `/api/config`; the poll URL is pinned to what the panel BOUND at boot — only `panel.token` is re-read from disk per poll, host/port/TLS changes apply on the next launch, #166. The same payload also carries the #185 reach keys (`server_port`/`server_host`/`server_no_ui`, feeding the dashboard's Chat UI button; host/no_ui are gated on the LIVE panel-owned child because `_launch_args` outlives stop()) — the tray reads only named keys, so snapshot additions are contract-safe; #196 p2 added `router`/`router_autoload` the same way: router mode = the live launch args carry `--models-dir/--models-preset`; an external server uses its validated argv snapshot, and unknown argv reports no router instead of falling back to the active preset (#99)). Router-mode forwarding (`/api/router/models|load|unload` → the server's `/models*` API) goes through `proxy.request` — auth injection (#99) for free, generation injection NOT (the paths are not in `INJECT_PATHS`); a build without `/models` answers 404 and the card renders a "server too old" note (`old_server: true` in the envelope). Frontend log autoscroll uses `queueAutoscroll()` (rAF-coalesced) — reading `scrollHeight` per appended line forced a reflow per line on the WS-reconnect replay.

- **#105 hardening invariants**: (a) `update.py` has TWO locks — `_lock` guards `_cache` only, never held across the git fetch (up to 300 s; holding it pinned a threadpool worker per blocked `/api/update/check`), `_exec_lock` serializes actual checks and waiters re-read the cache under `_lock` once it lands; (b) fire-and-forget asyncio tasks in `process.py`/`backend_update.py`/`main.py` go through each module's `_spawn()` (`_bg_tasks` strong-ref set + `add_done_callback(discard)`) — bare `asyncio.create_task` can be GC'd mid-flight ("Task was destroyed but it is pending", silently killing log capture); the monitor task additionally carries the #167 generation guard: `_run_monitor` returns WITHOUT touching state when `self._proc is not proc` (checked both after the readiness loop and after `await proc.wait()`) — psutil can observe the old pid gone before the monitor's `wait()` resumes, and a Start in that window would otherwise get its `_port`/`_external_pid`/`_preset_id` cleared and be flagged stopped/crashed; (c) `frontend/js/api.js` `parseBody()` resolves JSON for **any** HTTP status (the token gate 401 / request guard 403 return `{ok:false,error}` JSON that callers read) and throws `HTTP <code> … on <path>: <snippet>` only on non-JSON or empty-non-ok bodies — never simplify back to `res.json()` or throw on every non-2xx; (d) `/api/analytics/timeseries` validates `bucket` against `analytics.BUCKETS` (an unknown bucket silently degrades to a blank chart); (e) `_ps_str()` (update.py) escapes the **backtick first**, then `"` and `$` — backtick is PowerShell's escape char, and the escape order keeps the doubling from re-escaping the new `"`/`$` escapes; a repo/exe path containing one would break the update bootstrap script.

- **Stale `_MEI*` startup cleanup is scoped + probe-guarded (#104)**: `_cleanup_stale_mei_dirs()` (tray.py) runs **only after** `acquire_single_instance()` succeeds and removes only folders that are (a) older than 24 h, (b) llama-monitor extractions (`frontend/index.html` + `frontend/js/app.js` — other PyInstaller apps' `_MEI*` are never touched), and (c) provably dead: it probes by **unlinking the folder's `python*.dll`** — Windows refuses to delete a mapped image (renaming the containing folder does NOT fail, so a rename probe cannot work) — a failed unlink means a live process owns the folder: skip it, deleting nothing. The old sweep (any `_MEI*` older than 24h, `rmtree(ignore_errors=True)`, run before the mutex) could gut a >24h-running instance's extraction and any other PyInstaller app's folder. The #34 purpose stands: force-killed bootloader parents leave ~25 MB dirs, still swept — just correctly targeted.
- **macOS tray: the status item is main-thread-only (#203)**: pystray's Cocoa
  backend mutates `NSStatusItem` directly and BoardServices asserts its
  run-loop queue — `icon.icon` / `icon.title` / `icon.update_menu()` from the
  poller thread TRAPS the process (SIGTRAP + a system "unexpectedly quit"
  dialog; the win32 `PostMessageW` hop of #142 has no effect there).
  `apply_state()` therefore marshals onto the main thread through a pyobjc
  `NSObject` drainer (`performSelectorOnMainThread_`). Two pyobjc traps to
  remember: (a) EVERY underscore in a Python method name becomes a colon in
  the selector — `lm_drain_` compiles to `lm:drain:` and raises
  `BadPrototypeError` (killing the poller thread); drainer methods use ONE
  trailing underscore (`drain_` → `drain:`); (b) a marshal failure must never
  fall back to inline mutation on darwin. The menu-bar icon draws the mark at
  ~3/4 of the canvas with transparent padding: pystray's Cocoa backend
  resizes whatever it gets to the FULL menu-bar thickness, so full-bleed art
  towers over the ~16pt neighbours (#203). Single instance on POSIX is `flock()` on
  `<data-dir>/tray.lock` (the win32 mutex is nt-only); dialogs are
  `osascript` instead of powershell/MessageBoxW. The menu parity set reads
  `/api/state` named keys (incl. `server_port`) plus a THROTTLED `/api/presets`
  cache (30 s / on state change) — the poll contract stays one `/api/state`
  poll per 2 s. In router mode the status row reads `router · N loaded`; the
  count comes from a second throttled cache (`/api/router/models`, same 30 s /
  on-state-change tick, only while `state.router`) — best-effort, a failed
  read keeps the last good count (#196 p2). `build_mac_app.sh` mirrors
  `build_exe.bat` (posix `:` data separators, `--hidden-import
  pystray._darwin`, `--windowed`).

- **Analytics `mktime` calls pass `tm_isdst=-1` (#102)**: `time.mktime` with `tm_isdst=0` interprets the components as STANDARD time, so every "local midnight" boundary (range_start "day", `_bucket_bounds`/`_bucket_next`, week/month edges) landed at 01:00 through the whole DST period — "today" lost its first hour and day/month charts shifted by an hour. `-1` lets mktime decide from the date itself (and resolves DST-transition days correctly). Windows note kept: far-past (pre-epoch) starts are clamped in `_bucket_sequence` because Windows mktime overflows there.

- **Downloaded-file ownership in storage = the filename prefix (#101)**: every build/companion zip the panel downloads is named `llama-monitor-<asset>` (`PANEL_DL_PREFIX` + `panel_download_path()` — its partial is that name + `.part`), and `cleanup_partials()` deletes **only** panel-prefixed `.part`/`.zip`/`.tar.gz` files. The old sweep (any `*.part` + the release-name regex) ate browser download partials and hand-downloaded release zips whenever `llama_backend.storage_dir` overlapped a user download folder — storage defaults next to the exe, so that is a real folder the user cares about. Never widen the cleanup back to name-shape matching. Pre-#101 bare leftovers from interrupted panel downloads may linger in storage by design (deleting them is the data-loss bug); never re-add a legacy sweep without prefix-scoping it.

- **Router SSE bridge = supervisor task + idempotent merge (#212, #196 p3)**:
  `_router_sse_supervisor` (main.py — spawned in the lifespan, cancelled on
  shutdown) keeps ONE httpx streaming connection to the router server's
  `/models/sse` while the running server is a router and re-emits every
  `data: <json>` frame as `{"type": "router.event", "data": ...}` through
  `manager.broadcast` — loop-thread only (Queue is not thread-safe). The auth
  header is re-read per connect (#99 rotation); a 404 (build without the
  endpoint) backs off 60 s, other errors exponentially to 30 s max. The
  frontend `RouterCard.onEvent` merges `model_status` / `download_progress` /
  `model_memory` in place (rAF-coalesced render) and refetches the list on the
  terminal events (`download_finished` / `download_failed`, `model_remove`,
  `models_reload`) — the 5 s REST poll stays as the reconciliation safety
  net, so a missed event is never fatal. `unload` always sends `wait=1`
  (#34351 — the response lands once the model's process has exited, so an
  immediate Load cannot hit `--models-max`). Delete honours the server's
  `can_remove` (preset entries never get the button; the server refuses
  DELETE on them), and `_router_call` flattens the server's
  `{"error": {code,message,type}}` envelope into a plain `error` string.
- **Router UI = embedded collapsible section, owner decision (#213)**:
  `#router-section` lives INSIDE `#server-card` as a divider sub-panel — do
  not split it back out into a standalone Router card. Collapsed by default
  everywhere; the choice persists in `lm.router.collapsed` (same pattern as
  `lm.sidebar.collapsed`) and the head keeps rendering the live summary +
  Reload + Show/Hide while folded. Phones (≤720px): Server-head buttons are
  icon-only (`.btn-label` hidden, aria/title kept) riding the title line.
- **Proxy injection is per-endpoint, gated by ONE set (#194)**: `proxy.INJECT_PATHS`
  is the single source for BOTH the injection paths in `_injected` AND the
  analytics `is_generation` / #117 non-object-400 gates in main.py (it imports
  the constant) — extending one without the other desyncs analytics. The
  OpenAI-style paths (`completion(s)`, `v1/completions`, `chat/completions`,
  `v1/responses`) take the blanket setdefault + /props known-gate injection
  (the Responses converter copies the whole body, so the keys pass through).
  Anthropic `/v1/messages` is different: the server-side converter rebuilds
  the body field-by-field, so injection maps `stop`→`stop_sequences`, passes
  `temperature/top_p/top_k/max_tokens` direct, and merges the remaining known
  keys under `extra_params` (user's own `extra_params` keys win; the
  `n_predict` #130 shadow is excluded — it would race `max_tokens`).
  Token-counting endpoints are deliberately NOT in the set.

- **Streaming proxy mirrors the upstream status (#100)**: `ServerProxy.stream()` is a coroutine returning `(status, headers, body_iter)` — the upstream request is SENT before the route builds its response; a bare async-generator used to lock `llama_proxy` into a fixed 200 `text/event-stream` (upstream 4xx/5xx arrived as a "successful" SSE stream, `_record_failure` never ran, and a mid-stream `ProxyOffline` escaped after headers were sent). The route forwards non-2xx as a plain `Response` (body drained from the iterator, counted in analytics — same path/record rule as non-streaming: `is_generation` only) and only wraps 2xx in `StreamingResponse` (upstream headers pass through; explicit `content-type` wins over the `media_type` param). `body_iter`'s `finally` closes resp+client on exhaustion AND on client disconnect (Starlette `aclose()`s the generator) — keep that pairing, the `httpx.AsyncClient` is created per-stream.

- **Panel internal polls carry the running server's API key (#99)**: a llama-server started with `--api-key` protects everything except `/health`, so the panel's own GETs must send `Authorization: Bearer <actual launch api_key>` or the dashboard silently shows a busy server as idle. Single source: `ServerProxy.auth_header()` (proxy.py; `_server_api_key()` feeds it and `_forward_headers`); `server_params` (/props) uses it directly, and `MetricsCollector(get_auth=proxy.auth_header)` (main.py — created AFTER the proxy) passes it to the /metrics + /slots client. Both 401 → `_inference` returns `{"ok": False, "auth_error": True}` instead of None; `_enrich_inference` skips it (its `ok` gate), and the dashboard shows the `#auth-banner` (mirrors the #81 gpu-banner pattern) + the Inference state reads "API key rejected" — never a silent blank card. Panel-owned launches use the key parsed from their actual argv; adopted external servers use only their validated argv snapshot. Unknown external argv supplies no key and refuses upstream connections instead of borrowing `config.active_preset_id` credentials.

- **Supply-chain-hardened build + update flow (#96)**: CI installs from `requirements.lock.txt` with `--require-hashes` (generated by `uv pip compile requirements.txt requirements-tray.txt --generate-hashes --python-version 3.12 --python-platform x86_64-pc-windows-msvc --output-file requirements.lock.txt` — the target MUST match the runner's python, windows/cp312; regenerate after ANY requirements*.txt change). Dependabot pip PRs also edit the lock and can miss an exact transitive pin (pydantic 2.14.4 requires `pydantic-core==2.50.5` while its PR still pinned `2.50.4` — PR CI went `unstable`), so regenerating after a dependabot merge is mandatory, not optional; the merge itself is done locally (API merge endpoint 404s — see the agent-session gotcha (d)). Workflow actions are pinned to full commit SHAs (bump = update the sha + `# vX` comment). The workflow defaults `permissions: contents: read`; only the `publish-exe` job holds `write` (it commits the exe back) — any new job that pushes needs its own job-level grant. `backend_update.download_file()` is the single download chokepoint: it computes sha256 while streaming, verifies the declared asset size, enforces the optional `llama_backend.expected_sha256` pin (user-configured, **main build archive only** — companions are recorded, not pinned), and returns the hex digest; `write_manifest()` records it as `sha256`, `record_cuda_runtime()` under `cuda_runtime.sha256`. Extract + `verify_build()` (which spawns `--version`) run strictly after those checks — never execute a downloaded exe first. The release API DOES publish a per-asset `digest` (`sha256:<hex>`, verified on b12418): `download_file()` compares it automatically and hard-fails on a mismatch (skipped only when an asset carries none); the user pin is the extra defense against a re-uploaded asset and must hard-fail too. A failed install removes its build folder again (`be_download` tracks `build_dir`/`installed`) — never leave a manifest-bearing folder the picker would offer as installable.

- **Never kill a non-llama-server port owner (#95)**: `stop()`'s external branch and `_detect_external()`'s any-process fallback both name-check via `_llama_server_port(pid)` before acting — foreign owners are refused (`ok:false`, "port N is held by X (pid P) — not a llama-server, refusing to stop it") / never adopted. Stop targets the ADOPTED pid first (`_external_pid` + `_external_create_time`, set at every adopt point and re-validated with `psutil.pid_exists`, process creation time, + `_llama_server_port` before use, cleared wherever `_port` is cleared): the socket probe `_pid_on_port` can miss the adopted process (psutil sometimes reports these listeners' status as neither LISTEN nor a known state), which made Stop a silent no-op. A reused PID or a replacement port owner is refused rather than signaled. Windows-only artifact to know when testing: a fake llama-server spawned as a CHILD of the test gets Ctrl-Break-broadcast to the whole console group (the test itself dies 0xC000013A) unless launched with `CREATE_NEW_PROCESS_GROUP`.

- **Proxy API key injection is caller-scoped (#94)**: `ServerProxy._forward_headers(headers, inject_key)` — `llama_proxy` in main.py computes `inject_key = token_on or loopback-caller` per request (caller IP from `request.client`). The preset `--api-key` is injected ONLY for loopback callers or when `panel.token` protects `/proxy`; an open remote caller never gets the key (panel log note throttled 10 min) and its own `Authorization` header is forwarded verbatim (previously always stripped + replaced). Changing the protected set must stay in sync with `_protected_path` / the token gate.

- **Panel request guard (#93)**: `PanelRequestGuard` in `backend/main.py` — pure ASGI, inside the outermost `PanelTransportGuard` (before the token gate). Active on the same `_protected_path()` set as the token gate (shared helper — change it in one place). Host allowlist: loopback/localhost, any IP literal, dotless short names (a rebinding attack needs a delegated domain, so these are safe), machine hostname/FQDN, `*.local`/`*.ts.net`/`*.localhost`, and the configured `panel.host` when concrete — never reject LAN/mDNS/tailscale names. Origin (when present) must be same-origin with Host — **host AND port** (`localhost:5500` → `localhost:8000` is another origin: a local dev server previewing an untrusted page must not drive the panel); a Host without a port only matches a default-port Origin (80/443 — panel on a default port or a Host-preserving TLS proxy); loopback↔loopback counts as the same host; unparseable/`null` origin blocks. `Sec-Fetch-Site: cross-site|same-site` is refused too (covers no-cors GETs, which carry no Origin); `same-origin`/`none`/absent pass. `/proxy` strips `X-Panel-Token` before forwarding (PROXY_SKIP_REQUEST_HEADERS) — the panel credential never reaches llama-server. HTTP 403 / WS close 1008 pre-accept. Browserless clients send neither header = pass through (proxy + tray keep working).

- **Panel token gate (#92)**: `PanelTokenGate` in `backend/main.py` is a pure-ASGI middleware (NOT `BaseHTTPMiddleware` — the WebSocket scope must be rejectable too), registered just before `PanelRequestGuard`; `PanelTransportGuard` is the outermost layer. Active only while `config.panel.token` is non-empty; enforces `X-Panel-Token` (HTTP) / `?token=` (WS — browsers cannot set WS headers) on `/api/*` except `/api/health`, `/proxy/*`, `/ws/*`; 401 JSON / WS close 1008, `secrets.compare_digest`. Static files stay open (token-prompt bootstrap). Defaults changed: `PanelSettings.host` and `LaunchSettings.host` → `127.0.0.1` (never rewrite existing saved configs). Non-loopback binding requires a TLS cert/key pair; non-loopback + no token = warn only (startup `manager.note` + settings.js toast). `PanelTransportGuard` also refuses plaintext remote clients and any plaintext transport when TLS is configured, including direct Uvicorn launches. The tray sends the token from the on-disk config (`_panel_token`/`_panel_headers()` in tray.py, set in `run_tray` AND `run_smoke`); the web UI stores it in localStorage `lm.panel.token` (401 → one `window.prompt` retry; settings.js syncs localStorage on save). Tray HTTPS uses system CA verification by default; `LLAMA_MONITOR_TLS_CA` is the explicit private-CA/self-signed-certificate opt-in, token-bearing requests use `trust_env=False`, and non-loopback plaintext requests are refused before any header is sent (#218, #223).

- **Settings path fields (#84)**: the five path values (exe, models root, TLS cert/key, build storage dir) are canonicalized once on the backend — the `normalize_path_str()` Pydantic `mode="before"` validators in `config.py` fire on **every** `model_validate` (config load AND `POST /api/config`), and `frontend/js/pages/settings.js` `PathHints.norm()` mirrors the same rule (strip quotes/whitespace/trailing separators, keep `~` and drive roots like `C:\`). If you change the rule, change both. `GET /api/browse` (backend/browse.py) is deliberately **unrestricted** read-only folder listing of the panel host's filesystem (issue decision: the panel is an unauthenticated LAN tool and the model browser already walks any subtree a root points at) — names only, never file contents, one level per request, `#drives` sentinel on Windows. `POST /api/validate-paths` validates a field set without saving (levels ok/warn/err/muted); the exe probe reuses the cached `backend_update.run_version()`, so keep that cache — typing must not spawn a process per keystroke.

- **macOS memory/launch semantics**: psutil on macOS computes `virtual_memory().percent` as `(total − available)/total` with `available = free + inactive`, while `used` = active + inactive + wired + wired_down + compressed + external — the two disagree badly on an Apple Silicon Mac (e.g. 88% vs 10.9/16 GB), so `MetricsCollector.snapshot()` derives `ram.percent` from `used/total` itself; do not switch it back to `ram.percent`. On Apple Silicon there is no separate VRAM — the GPU shares the CPU's physical memory (unified memory; Metal allocations show up in RAM's "external" bucket), so the dashboard's no-GPU note says so on Macs. llama-server launched from a quarantined binary (browser-downloaded zip) can spawn fine, show the Gatekeeper dialog, then be SIGKILLed before serving (asyncio returncode −9 with no output) — `LlamaServerManager` diagnoses that pre-ready darwin case and the spawn-time EACCES/EPERM cases with the `xattr -d com.apple.quarantine` remedy (the zip sets the attribute on *every* file, so `xattr -dr` on the folder is the practical form).
- **Python 3.14 + PyInstaller**: `import pyinstaller` (lowercase) fails without
  `PYTHONCASEOK=1` (case-insensitive-import quirk). It is set in `build_exe.bat`
  and the CI workflow — keep it there.
- **pystray 0.19.x API**: there is **no `icon.update()`**. Use
  `icon.icon = <PIL image>`, `icon.title = <text>`, `icon.update_menu()`.
  Dynamic menus: `pystray.Menu(callable_factory)`.
- **Uvicorn in a daemon thread**: shut down via `server.should_exit = True` →
  `thread.join(...)` → `server.force_exit = True`. In a `--noconsole` frozen
  build `sys.stdout`/`sys.stderr` are `None`; uvicorn's default logging config
  (`ext://sys.stderr`) then raises `ValueError: Unable to configure formatter`
  and the panel thread dies silently (health never comes up). Redirect both
  streams to `os.devnull` before starting uvicorn
  (see `_install_stdout_stderr()` in `tray.py`).
- **PyInstaller flags** (see `build_exe.bat`): `--onefile --noconsole`,
  `--add-data "frontend;frontend"` (Windows path separator), `--icon
  assets\tray\icon.ico`, plus `--hidden-import` for uvicorn's auto-imported
  modules (`uvicorn.loops.auto`, `uvicorn.loops.asyncio`,
  `uvicorn.protocols.http.auto`, `uvicorn.protocols.http.h11_impl`,
  `uvicorn.protocols.websockets.auto`, `uvicorn.protocols.websockets.wsproto_impl`,
  `uvicorn.protocols.websockets.websockets_impl`, `websockets`, `wsproto`,
  `six`, `pystray._win32`).
- **Frozen startup bootstrap = retried native imports (#64)**: `tray.py` no
  longer imports the native/third-party runtime at module level — `_load_stack()`
  does, with 10 × 2 s retries, because the DLLs it imports live in the freshly
  self-extracted `%TEMP%\_MEI*` folder and a real-time AV scan can lock or
  quarantine them for seconds right after extraction (a top-level import then
  died with a raw `DLL load failed ... _ctypes` traceback — a --noconsole
  build has no console to show it in; the exact report in issue #64). Split in
  #150: `_load_panel_stack()` (httpx/uvicorn/backend) + `_load_tray_stack()`
  (ctypes/pystray/subprocess/PIL); `--smoke` loads only the panel stack (raw
  `--smoke` argv peek, `_SMOKE_ONLY`), so the documented self-test runs in a
  panel-only venv. `ModuleNotFoundError` fails fast (an absent package does
  not appear after a wait — the retry is for AV-locked DLLs = ImportError/
  DLL-load failures) and a missing pystray/PIL names `requirements-tray.txt`
  instead of the AV wording in both stderr and the dialog. The
  bundle itself is complete: every CI exe ever shipped contains
  `VCRUNTIME140.dll`/`VCRUNTIME140_1.dll`/`libffi-8.dll`/`ucrtbase.dll` +
  `python312.dll`, all Authenticode-valid (Microsoft / Python Software
  Foundation) — so "missing runtime DLL" in the bundle is not the cause,
  AV interference with the extraction is. On persistent failure
  `_bootstrap_failure()` (pure stdlib only — ctypes/PIL are the things that
  broke) writes `llama-monitor-startup-error.log` next to the exe (dev: 
  `startup-error.log` in the data dir) with the traceback + the DLLs actually
  found in `_MEIPASS` + `_PYI_*` env, and shows a detached WinForms dialog via
  `powershell` (skipped for `--smoke`). The message box must stay
  powershell-based — never `ctypes.windll` there (ctypes may be the module
  that failed). CI runs `dist\llama-monitor.exe --smoke` after the build
  (frozen-only breakage the dev smoke can't catch); locally the fresh exe is
  often blocked by Smart App Control (unsigned, by hash) — that's the machine,
  not the build. `requirements-tray.txt` pins `pyinstaller>=6,<7`.
- **PyInstaller ≥ 6.22 onefile relaunch = environment poisoning**: an onefile
  exe determines its process role *solely* from inherited env vars
  (`_PYI_ARCHIVE_FILE`, `_PYI_PARENT_PROCESS_LEVEL`, `_PYI_APPLICATION_HOME_DIR`).
  A relaunched exe (e.g. the updater's bootstrap `Start-Process`, or
  `tray.py`'s `Popen([sys.executable, ...])`) inherits the running app's
  `_PYI_*` vars, takes the CHILD path, and 6.22+ then validates that the
  parent process runs the same executable — parent is powershell.exe, so it
  dies with the modal "Security validation failure: parent process has
  different executable!" dialog (issue #11). Fix: every relaunch point must
  use `onefile_relaunch_env()` (config.py) — environment minus all `_PYI_*`
  plus the documented `PYINSTALLER_RESET_ENVIRONMENT=1` escape hatch (the
  generated bootstrap ps1 repeats both before `Start-Process` as
  defense-in-depth). Do NOT "fix" by pinning PyInstaller: the validation is
  legitimate, the inherited role vars are the bug.
- **Agent sessions and the tracked exe make git operations non-obvious**:
  (a) in a non-TTY agent shell the default credential helper starts an
  interactive device-code flow and the push dies (`could not read Username for
  'https://github.com'`) — push with
  `git -c credential.helper= -c credential.helper='!f() { echo "username=<account>"; echo "password=$(gh auth token)"; }; f' push origin main`.
  (b) every push triggers `build-exe.yml`, so the CI bot commit `Build: refresh
  bundled tray exe` is normally sitting on `main` when you go to push — rebase
  onto it, never `--force` it away. (c) if the tray app is running **from the
  repo-root `llama-monitor.exe`**, a `git pull --rebase` that has to update that
  file dies with `unable to unlink old 'llama-monitor.exe': Invalid argument`
  (Windows keeps the running image mapped) and leaves the working tree reverted
  to the pre-pull content — `git checkout -- <your files>` first. Windows does
  allow a RENAME of the mapped exe, so the unattended path is: `mv
  llama-monitor.exe .old.exe` → `git checkout -- llama-monitor.exe` → `git pull
  --rebase` (git can now write the new blob) → push → `rm .old.exe` (works while
  the process holds it share-delete; if it fails the stray is ignored by the
  `*.old.exe` rule (#152) so an accidental `git add -A` cannot commit it —
  delete it after quitting the tray anyway, it is dead weight).
  Quitting the tray first is the simpler path.
  (d) the GitHub API PR-merge endpoint (`PATCH /pulls/N/merge`) 404s with the
  GCM-stored token (scopes gist/repo/workflow — issue close and push work):
  merge dependabot PRs locally instead — `git fetch origin pull/N/head:prN` +
  `git merge --squash prN` + commit `Fix: Bump X from A to B (#N)` + push,
  then close the PR via REST with an outcome comment. Dependabot pip PRs also
  edit `requirements.lock.txt` and can miss an exact transitive pin — always
  regenerate the lock after merging (see #96).
- **Unsigned exes**: Smart App Control (enforce mode) blocks freshly built exes
  by hash; SmartScreen warns on any unsigned exe. Known environment caveat,
  not a code bug.
- **llama-server logs**: print_timing lines are right-aligned / space-padded in
  current builds — all log-parsing regexes must be whitespace-tolerant.
- **Log capture never uses readline() (#98)**: `_read_output` (process.py) splits lines off raw `read(64 KiB)` chunks with a carry buffer — `StreamReader.readline()` raises `LimitOverrunError` on a line past the stream limit and, since the over-long line stays at the buffer head, raises forever after: the old reader task died and the log pane went permanently silent mid-server. `read()` has no limit; a line is truncated at `LOG_LINE_LIMIT` (16 KiB, publish-side cap: the 4000-line ring, the WS replay and the per-line regex hooks all scale with it) and the unterminated carry is bounded by the same cap (head published once, rest dropped until the newline — a newline-free stream used to grow it forever); `LOG_STREAM_LIMIT` (8 MiB) on `create_subprocess_exec` is only defensive. Trailing `\r` is stripped (CRLF children) and a `\r`-redrawn progress line collapses to its final state.
- **b10566 slot semantics (tested)**: `-np auto` (default, `-1`) is NOT 1 slot — it starts **4** slots (`n_slots = 4, n_ctx_slot = 8192, kv_unified = 'true'`). With ≥2 slots, 4 concurrent requests run fully parallel (wall/sum ≈ 0.25), also with `--no-cont-batching` (0.29) and `--no-kv-unified`. The **only** config that serializes requests is **1 slot**. The startup log line `load_model: initializing, n_slots = N` (visible in the panel's log view) is the ground truth for what the RUNNING server has; a running server keeps its original flags until restarted (preset edits never auto-restart it).
- **b10566/b10621 KV pool + OOM semantics (verified against source)**: with `--kv-unified`, `n_ctx_seq` = full `-c` (each slot may use the WHOLE pool, dynamic sharing + LCP prefix reuse — server picks slots by prompt similarity), but the pool itself is `-c` tokens **total** (`llama-context.cpp`: `n_ctx_seq = n_ctx` unified vs `n_ctx / n_seq_max` non-unified; `llama-kv-cache.cpp`: K tensor = `n_embd_k × kv_size × n_stream`, `n_stream = 1` unified vs `n_seq_max`). Without unified the pool is the SAME `-c` total, statically split `-c/n_slots` per slot. So **unified vs non-unified costs the same VRAM — switching it off is NOT a memory lever**, it only changes the per-slot cap. What DOES scale with slot count: graph compute buffers (worst-case batch grows with `n_seq_max`) + the MTP draft context (hybrid Qwen3.5/3-Next: plain KV cache of ONLY the nextn layers, pool = target's `n_ctx`, a few hundred MiB — `llama-model.cpp` `mtp_on_hybrid_qwen`). That's why `-np 3/4` OOMs at draft init (~0.5 GB short) while `-np 2` fits, and why the memory levers are `-c` (pool size), MTP off (draft KV + draft buffers), `-b`/`-ub` — NOT `kv_unified`. Consequence: with unified KV the total ACTIVE context across ALL concurrent chats ≤ `-c` tokens (observed: a 78K-token chat then a new chat reusing the slot via LCP).
- **Spec decode does NOT force 1 slot anymore** (verified against b10566 + b10621 source): PR #22838 "parallel drafting" (merged 2026-05-11) reworked the draft context to serve ALL slots in parallel (`common_speculative_init(spec, n_seq)` with `n_seq = n_parallel` in `server-context.cpp`), so `--spec-type draft-mtp -np 4` works on b10xxx+ builds. The panel used to hard-code `-np 1` whenever spec was enabled (stale pre-#22838 assumption, #17) and the presets form locked the slots field to 1 — that silent override was the root cause of the "concurrent chats don't work" report (user preset had MTP + slots 4, panel launched `-np 1`). Removed in `691e32a` (flags.py, presets.js, main.py mismatch-hint). Pre-b10xxx builds may still clamp to 1 slot — the Inference card's orange mismatch hint (`server has N slot · preset wants M`) surfaces that case.
- **Spec types are COMBINABLE — `spec_type` is a comma list (#55, verified against llama.cpp master `common/speculative.cpp` + `docs/speculative.md` + live launches)**: `--spec-type` accepts a comma-separated list of the 13 types (`none`, the 7 draft-model types `draft-simple|draft-eagle3|draft-mtp|draft-dflash|draft-dspark|draft-dflash2|draft-lilicorr`, and the 5 stateless ngram types `ngram-simple|ngram-map-k|ngram-map-k4v|ngram-mod|ngram-cache`). The parser (`common_speculative_types_from_names`) accumulates all listed types — every one is instantiated. Precedence is a per-seq, per-step FALLBACK CHAIN (`common_speculative_draft`): a FIXED priority order `ngram-simple > ngram-map-k > ngram-map-k4v > ngram-mod > ngram-cache > draft-simple > draft-eagle3 > draft-mtp > draft-dflash > draft-dspark > draft-dflash2 > draft-lilicorr` (re-verified against master's `common_speculative_init` config list, 2026-12 — #32016 appended the two new draft types at the END of the chain); the first impl producing a non-empty draft wins that step ("draftless decoding takes precedence"). So ngram types are cheap add-ons tried BEFORE the draft model; ordering in the list is functionally irrelevant. **Multiple draft-model types are structurally invalid** — all of them share ONE draft context (`params.draft.ctx_dft`, loaded once; `draft-mtp` forces `LLAMA_CONTEXT_TYPE_MTP`) — so `schema.SpecSettings` rejects 2+ draft types (the llama.cpp parser does NOT; upstream additionally hard-throws when the four DFlash-family types are combined — `common_speculative.cpp` "cannot be combined" — so the panel's single-draft rule is the stricter subset). The DFlash family (`draft-dflash`/`draft-dflash2`/`draft-dspark`/`draft-lilicorr`, split out by #32016) shares ONE driver dispatch: the impl is chosen by `llama_model_dflash_variant(draft model)`, so an explicit type must MATCH the head the checkpoint carries or spec decoding is not initialized — `draft-dflash` is the generic driver that runs any family draft with its head's driver. ngram-only works (the impl list init is NOT gated by `has_spec`; that only gates the draft context). Storage is canonical: draft type first, then ngrams in the priority order (validator normalizes; `none` alone if only none/empty). Panel: one `backend/spec/` module per draft-model type (mtp, dflash, dflash2, dspark, lilicorr, draft_simple, eagle3 + registry `get()`; the DFlash-family modules all emit `--spec-draft-p-min` from `draft_conf_min`); `flags._ngram_flags()` emits the per-ngram flags (ngram-simple/map-k/map-k4v: `--spec-ngram-<t>-size-n`/`-size-m`/`-min-hits`; ngram-mod: `--spec-ngram-mod-n-match`/`-n-min`/`-n-max`; ngram-cache: none); draft tokens (`--spec-draft-model`/`-n-max`/`-n-min`/`-p-min`) are emitted ONLY when a draft-model type is present. The old generic `--spec-ngram-size-n/-size-m/-min-hits` are REMOVED deprecated aliases — do not emit them. UI: primary `<select>` (none + 7 draft types) + 5 ngram checkboxes; the comma list is assembled on read (`specTypeFromDOM`) and split on fill (`setSpecTypeUI`). Verified live: `--spec-type ngram-simple,ngram-mod` (230M) and `--spec-type draft-mtp,ngram-simple` (Qwen3.5-0.8B-MTP, `draft acceptance` line present) both run with `speculative:true`.
- **Live tok/s: prefer the server's own log lines, not /metrics.** Recent
  llama.cpp updates its `/metrics` token counters only when a request
  completes (per-request, not live), so 1.5s counter deltas read 0 for the
  whole generation. Newer builds (b10xxx) also print live progress to the
  log — `prompt processing, ... N tokens per second` (~1/s during prompt) and
  `n_gen = N, tg = X t/s, tg_3s = Y t/s` (~3/s during generation). `LiveLogStats`
  (analytics.py) parses those and `_enrich_inference` (main.py) uses them as
  the PRIMARY live source while a slot is busy (fresh = ≤10s, per-phase),
  falling back to `/slots` per-slot progress deltas (`next_token.n_decoded`,
  `n_prompt_tokens`, see `MetricsCollector._inference()`), then to the
  counter deltas for older builds / external servers. NOTE: llama.cpp changes
  the `/slots` and `/metrics` JSON between builds, so the log lines are the
  most build-proof live source; keep the /slots + counter fallbacks.
  A print
  timing block is several `print_timing` lines (prompt/eval/total, and for
  spec-decode a `draft acceptance` line); newer builds insert extra
  `print_timing` continuation lines (e.g. `graphs reused = N`) inside the
  block. The tracker must therefore treat the block as open until a
  NON-`print_timing` line arrives — finalizing on the `total` line (or any
  single line) silently drops the later `draft acceptance` line.
- **DSpark confidence flag is `--spec-draft-p-min`, not `--spec-draft-conf-min`**: the DSpark section of llama.cpp's `docs/speculative.md` still shows the pre-rename name; the current `--help` flag list and `common/speculative.cpp` use `--spec-draft-p-min` (block truncation when the draft's confidence head falls below it; also a generic early-stop for other draft types). Verified against master 2026-08-23. Don't "fix" `dspark.py` back to conf-min.
- **llama.cpp build updater (#18)** — release facts (verified 2026-08, will
  drift): stable tags ship NO binaries — they carry only a `nightly-tag.txt`
  pointer (v0.2.0 → b10566), so "stable" downloads the pinned NIGHTLY zip;
  every `b[NNNN]` nightly is `prerelease: True` and `/releases/latest`
  returns the stable tag. Windows zips are FLAT (`llama-server.exe` at zip
  root). No signature artifacts; each asset carries an API `digest`
  (sha256) that the downloader verifies — trust = GitHub TLS + that
  digest + the `verify_build()` step. Archive extraction is fail-closed:
  reject traversal/absolute/drive-qualified paths, sparse members, unsupported
  types, unsafe Windows names, escaping or cyclic links, and symlinked
  destinations; never fall back to an unfiltered `extractall`. Backend download
  operations carry correlation IDs, reserve the single-flight slot
  synchronously, and release it in the done callback on cancellation; legacy
  events without IDs remain compatible. Release lookups `raise_for_status()`:
  an error answer (rate limit) must never be cached as release data, and
  `be_loop` waits `BE_CHECK_RETRY_SECONDS` after a failed scheduled check. Provenance: `llama-server --version` prints to
  **stderr**; official = `build > 0` AND `commit != "unknown"`; build maps
  1:1 to the `b{N}` tag (that's what makes current-vs-remote comparable).
  `backend_update.py` keeps a 30-min release cache; the panel-side loop
  (`be_loop` in main.py, daemon thread: 25 s startup sleep, 60 s poll) uses
  `check_due()` (≥12 h since last check OR crossed the 00:00/12:00
  boundary) and broadcasts `llama.update.*` via `run_coroutine_threadsafe`
  (never `manager.broadcast` off-thread). All state lives on
  `config.llama_backend` (mutated in place + `save_config`) — restarting
  the panel is the only way to reset `last_check`/`pending` from disk. **Apply is restricted to builds inside
  the storage folder** (`relative_to(storage)`) — rollback to a custom/
  non-managed folder is rejected by design (switch custom builds by editing
  `llama_server_exe`). Retention keeps current + previous MANAGED builds
  (identified by the `llama-monitor.json` manifest); folders without a
  manifest are never deleted. `be_apply` captures `manager.preset_id`
  BEFORE `manager.stop()` (stop clears it).
- **Release assets are DISCOVERED, never declared (#85, verified against
  b11304)**: there is NO variant table. `parse_build_asset()` parses
  `llama-<tag>-bin-<platform>[-<backend>[-<version>]][-<arch>].<zip|tar.gz>`
  (the arch token position is NOT fixed: `win-cpu-x64` vs
  `linux-arm64-snapdragon`; non-`-bin-` assets like `llama-ui.tar.gz` and
  `…-xcframework.zip` never match), `local_platform()` (win|linux|macos) +
  `local_arch()` pick this machine's line, and `variants_available()` /
  `cached_variants()` put the list into `/api/backend/versions` and
  `/api/backend/check` as `variants` — the Settings variant `<select>` is
  built from that (index.html keeps only a cpu/vulkan fallback). Reason:
  llama.cpp renames variants (win-cuda-13.3 → 13.4, 2026-09) and adds whole
  lines (macos-arm64, win-arm64, ubuntu-cuda-*) — the old hard-coded table
  broke the updater on someone else's release day and made macOS download a
  Linux x86_64 tarball. Asset lists cache per tag (`_assets_cache`, 15 min)
  and are seeded free by the releases-LIST call; the stable channel's pinned
  nightly (v0.5.0 → b11146) is OLDER than that list, so it is fetched once
  per release-cache refresh — without that the picker is empty for the
  DEFAULT channel. `variant` is an OPEN set (`is_valid_variant()` is a shape
  check only): `cpu | vulkan | cuda-<ver> | rocm-<ver> | openvino-<ver> |
  sycl[-fp16|fp32] | …`. Tags got the same treatment (#97): `is_valid_tag()`
  = nightly `b<digits>` OR stable `v<d>.<d>.<d>`, and `POST
  /api/backend/download` shape-checks BOTH tag and variant before anything is
  built from them — the download flow builds `storage/llama-<tag>-<variant>`
  and rmtree's it on failure, so an unvalidated tag is a path-injection
  hazard waiting for a future find_asset relaxation. `extract_archive()`
  capability-gates `filter="data"` with `hasattr(tarfile, "data_filter")`,
  never a `sys.version_info` check (backports would silently extract
  unfiltered, #97). A stored variant the target release no longer
  ships stays selectable (labelled "not in the latest build") — never
  silently rewritten. `suggest_variant(tag)`: nvidia-smi driver major → CUDA
  major ceiling (≥580 → 13, ≥525 → 12; NVIDIA minor-version compatibility
  means only the MAJOR is compared) → the highest CUDA line the TARGET
  RELEASE actually ships; no nvidia-smi → cpu; macOS → cpu (the macos
  archive IS the Metal build, there is no separate Metal prebuilt).
  `pick_suggested_variant()` is pure so it can be tested against a synthetic
  asset list. Detect applies AND persists the suggestion (still user-editable).
- **CUDA builds need a SECOND asset (#81 verified against b10566, #85
  against b11304)**: the official CUDA archive does NOT contain the
  proprietary NVIDIA runtime libraries (`cublas64_13.dll`,
  `cublasLt64_13.dll`, `cudart64_13.dll`; Linux `libcublas.so*`,
  `libcublasLt.so*`, `libcudart.so*` — separately licensed); they ship in a
  companion asset. The Windows name carries **NO build tag**
  (`cudart-llama-bin-win-cuda-13.4-x64.zip`, `…-cuda-12.4-…` — the libs
  depend only on the CUDA major, so every release attaches the same
  companions), the Linux one **carries the build tag**
  (`cudart-llama-b11304-bin-ubuntu-cuda-13.4-x64.tar.gz`) and must match the
  build exactly. `companion_supported()` = cuda variant on win|linux (macOS
  has no CUDA line). ~370 MB, flat layout. Without them the CUDA backend
  fails to load SILENTLY (release builds) and every inference runs on the
  CPU with no error. The install flow (be_download, any cuda variant on
  win/linux)
  probes the freshly extracted build with `--list-devices` (60 s timeout
  — AV scans the first launch of a fresh exe; a tight timeout would
  misread that as "no GPU" and fetch 370 MB for nothing); only when no
  non-CPU device appears it downloads + extracts the companion into the
  build dir, records it in the manifest (`cuda_runtime`), and re-probes;
  still no GPU → install fails with the missing-library list. The probe (not
  library file existence) is the gate — a CUDA Toolkit on the PATH
  legitimately satisfies the loader. `probe_gpu()` caches per (exe
  realpath, mtime) for 60 s (`force` bypasses — the "Recheck" button).
  Runtime detection: `LiveLogStats.gpu_offload` ("offloaded N/M layers to
  GPU") + `.loaded_weights` ("loaded weights in") are SERVER-lifetime
  flags — `reset()` is request-boundary, `invalidate()` is
  server-boundary (stop/restart). The metrics loop sets
  `gpu_offload_missing` (preset wants >0 gpu layers, panel-launched
  server only — `manager.preset_id`) → the dashboard `#gpu-banner`
  warns. `GET /api/backend/gpu?force=1` (Settings card: cross-references
  the probe with nvidia-smi; `managed_dir` + `variant` when the exe is a
  panel-managed build) and `POST /api/backend/repair` (companion-only
  repair for pre-#81 installs — the main zip is NOT re-downloaded) round
  it out. `main_gpu` out-of-range is a warn-only check in flags.py
  (real GPU count from `prepare_launch` via `run_nvidia_smi`; nvidia-smi
  absent → count 0 → check off). The Settings hint (`#be-gpu-hint`) is
  variant-aware: cuda build + no GPU → DLLs/repair; non-cuda build on a
  GPU machine → "download a CUDA build"; no nvidia-smi at all → generic.
- **Headless Chrome** clamps window width to ~500px — set the viewport with
  CDP `Emulation.setDeviceMetricsOverride` per width (works with
  `--headless=new`; verify with `document.documentElement.scrollWidth <= w`).
  In CDP `/json` targets, pick `type === "page"` — `targets[0]` may be a
  chrome-extension background page (symptom: `net::ERR_ABORTED` on navigate,
  empty eval results). Chrome auto-updates can BREAK this: on 152.x (observed
  2026-09) `--remote-debugging-port` binds nothing and even `--dump-dom`
  prints nothing — check `--version` first, and when CDP is dead fall back
  to node-based verification (stub the DOM/SW APIs, run the real file source,
  exercise the exact branches) plus a real uvicorn process + HTTP/WS clients.
- **Restarting a dev panel**: `pkill -f "uvicorn backend.main"` does NOT
  match (the venv `python.exe` launcher stub re-execs core Python with a
  different command line). Find the real PID via `netstat -ano | grep :PORT`
  and `taskkill //PID <pid> //F` — if the old panel keeps the port, the new
  uvicorn fails to bind SILENTLY and every request (and timing measurement!)
  hits the old code.
- **Headless Chrome CDP + caching**: the persistent profile keeps its disk
  cache between runs — when verifying a JS change, send `Network.enable` +
  `Network.setCacheDisabled` BEFORE navigating, or the page loads the old
  cached script (symptom: `ReferenceError` for a symbol you just added).
- **Inspecting the frozen exe**: `PyInstaller.archive.readers.CArchiveReader`.
  App modules live in the PYZ (`a.open_embedded_archive("PYZ.pyz")`, then
  `pyz.extract("backend.flags")` → code object; list with `pyz.toc`). The
  main script `tray.py` is NOT in the PYZ — it's the CArchive entry named
  `tray` (first TOC entry; `marshal.loads(a.extract("tray"))`). Data files
  are CArchive entries with Windows backslash names (`frontend\index.html`).
  `backend\_buildinfo.json` in the archive carries the built commit sha —
  compare it with `git log` to know which fix the bundled exe contains.
- **CI commits the exe back to `main`**: `build-exe.yml` pushes the built exe
  to the repo root as bot commit `"Build: refresh bundled tray exe"` (sha256
  skip when unchanged). #151: the push is a bounded 5-attempt loop and every
  attempt first re-aligns onto the current main tip (`git fetch --depth 1
  origin main` + `git reset --hard FETCH_HEAD`, then re-commit from `dist/`)
  before `git push origin HEAD:main` — main routinely moves during the
  minutes-long build and a bare push gets rejected (red badge + stale exe).
  The sha-compare runs against the NEW tip, so a duplicate refresh already
  published by a racing run is skipped with a notice. Never replace the
  reset-and-recommit with a plain `git pull --rebase`: the checkout is
  shallow (fetch-depth: 1), and re-applying a single exe-blob commit from
  `dist/` is the conflict-free form of the same thing. Loop prevention =
  the workflow skips the whole build
  when the triggering push's HEAD is that exact bot commit (author + subject
  match) — keep that commit subject stable. Observed 2026-08-19: GitHub does
  NOT trigger a new run for the bot's own push (no run is ever registered
  for a bot commit), so the skip step is defensive and the loop ends after
  one bot commit. PyInstaller output is slightly non-deterministic between
  runner runs (a few hundred bytes), so even doc-only pushes can produce a
  refresh commit. Each refresh adds a ~25MB object to git history (known
  bloat, revisit later, e.g. GitHub Releases).
- **Config API merges only sent keys**: `POST /api/config` overwrites just
  the fields present in the body — omitted keys keep their current value
  (a full-replace once wiped `active_preset_id` on every Settings save).
  Nested models (`panel`, `dashboard`, `llama_backend`) merge the same
  way, one level deep: a `panel` object without `token` keeps the stored
  token (full replacement used to switch the token gate off that way). Same semantics
  on `PUT /api/presets/{id}` (#103): `name`/`launch`/`generation` are all
  optional on `PresetRequest` and a missing field leaves the stored value
  untouched (an always-write `name` default silently renamed launch-only
  API PUTs); create falls back to "New preset".
- **Shell files must stay cache-coherent after a deploy**: the backend
  serves the frontend through `_CacheAwareStaticFiles` (main.py) —
  html/js/css get `Cache-Control: no-cache` (etag revalidation), everything
  else `public, max-age=1y, immutable`. Without explicit headers Chrome's
  HEURISTIC freshness served the NEW index.html with OLD js/css from the
  disk cache after a deploy (mixed shell: new markup the old scripts don't
  know — the #58 loading screen stranded on screen; the #55 ngram
  checkboxes with no fields). Keep both halves: the SW (sw.js) fetches
  navigations with `cache: "reload"` and subresources with `cache:
  "no-cache"` so the HTTP disk cache can't shadow the network-first path.
  When you change shell files in a way that must invalidate already-cached
  copies in the field, bump the `CACHE` name in sw.js (currently v15) —
  activate() wipes older versions.
- **Self-update = git pull, repo layout is load-bearing**: `update.py` runs
  git in the *repo root* (frozen: exe dir; dev: repo checkout), so updates
  work only when the app runs from a real git checkout with an `origin`
  remote — the bundled exe at the repo root is what makes `git pull` ship
  both code and exe. `apply_update()` is `git merge --ff-only` only and
  refuses local divergence (never rewrites local work). It never automatically
  hard-resets a dirty checkout: tracked changes are refused, and the deferred
  frozen-Windows path also refuses untracked and ignored files so the helper
  cannot overwrite them while waiting for the old app. Required Git status or
  revision failures abort the update instead of being treated as a clean or
  successful result; the error/status output lists the offending paths.
  **Frozen on Windows the merge is DEFERRED**: a running exe is locked by
  Windows, so `git merge` could never replace `llama-monitor.exe` in-process
  (and every CI refresh ships a new exe). `apply_update()` then fetches,
  writes `<data-dir>/update-bootstrap.ps1` and launches it detached; the
  helper waits for the old PID to die (`Get-Process -Id`) AND until no
  process runs from the exe path and the exe opens exclusively — the
  onefile PARENT (same exe path, not the waited-for PID) keeps the exe image
  mapped until it exits, and merging while it is locked leaves a PARTIAL
  merge (`frontend/*` written, exe not) + a dirty tree (issue #23). The
  helper gives the parent a short (10 s) grace to exit cleanly; if the exe
  is still locked it then looks for exe processes WITHOUT a live child — a
  healthy running instance always has its app child alive and the old app
  child is already gone (PID wait), so only a STUCK bootloader parent
  qualifies (e.g. sitting on the "Failed to remove temporary directory"
  dialog when Windows/Defender won't let it delete its `_MEI*` dir — issue
  #34) and is force-killed; the dialog dies with it and the merge +
  relaunch proceed UNATTENDED (a `note: force-killed …` line is appended to
  `update-result.txt`). A wedged live panel is protected by the same filter
  (its child — or the lingering llama-server — keeps a live child
  relationship), so that case still ends in `RESULT:fail` + skipped merge
  (never a partial merge). The helper then relaunches the app (success OR
  failure — the user always gets a running panel; the lock-timeout path
  skips the relaunch since an instance is still alive).
  `tray.py` removes stale `_MEI*` temp dirs at startup — only its own old
  dead extractions (#104 gotcha: mutex-scoped, llama-monitor-scoped,
  delete-probed) — a force-killed parent (or a crash) leaves its ~25 MB
  extraction dir behind.
  The restart hook is called with `deferred=True` and must NOT spawn
  `--restarting` (the helper is the relauncher). The outcome lands
  in `<data-dir>/update-result.txt` (`pending`, git output, `RESULT:ok` +
  `SHA:` or `RESULT:fail`; no RESULT line = interrupted) and is consumed
  one-shot at next startup via `/api/update/result` → toast. Read it with
  `utf-8-sig` (PowerShell 5.1 `-Encoding utf8` writes a BOM). Dev mode and
  Linux keep the direct in-process merge.
  Restart handoff: `tray.py` registers `set_restart_hook(_restart_app)` in
  `backend.main`; direct updates: the hook spawns the launcher with
  `--restarting` (new process retries the single-instance mutex + waits for
  the old panel's port) and then quits via the normal clean path. Dev/uvicorn
  mode has no hook: the pull succeeds, the restart is reported as manual.
  **Update relaunch keeps the llama-server child running**: `_restart_app`
  calls `set_linger_server()` (backend.process), which makes
  `LlamaServerManager.shutdown()` skip stopping the child — the relaunched
  panel adopts it as an EXTERNAL server, so an in-flight inference survives
  the update AND the old process exits fast (no STOP/KILL_TIMEOUT waits) so
  the bootstrap helper's PID wait stays short. Normal quit (tray menu) does
  NOT linger — the server is stopped as before.
  **Client restart wait = 300 s** (update.js `waitPanelBack`, with live
  elapsed seconds + hint, closable modal): the deferred chain is
  old-exit → helper PID-wait → merge → `Start-Process`, where the relaunched
  onefile exe RE-EXTRACTS its ~25MB bundle on first launch (Windows Defender
  scans it) — commonly 1–3 min, machine-dependent. 120 s timed out this in
  practice (issue #12). Each health probe is abort-bounded (4 s) so a hung
  TCP probe can't eat the budget; the timeout message points at
  `update-result.txt` in the data folder (remote-update diagnosis).
  Version of the running app: frozen builds read
  `_MEIPASS/backend/_buildinfo.json` (CI bakes `GITHUB_SHA`); dev
  reports live `git HEAD`.
- **Detached helper processes on Windows**: `tasklist`/`timeout` silently
  kill a console-less detached `cmd /c` (empirically) — use a PowerShell
  script instead (`powershell -NoProfile -ExecutionPolicy Bypass -File
  x.ps1`); `Get-Process`, `Start-Sleep`, `git`, `Start-Process` all work
  detached. `DETACHED_PROCESS` (0x8) makes powershell.exe die at startup
  with rc 0 and no output — launch with `CREATE_NO_WINDOW |
  CREATE_NEW_PROCESS_GROUP` + devnull stdout/stderr only. `Start-Process`
  takes `-FilePath` (there is no `-LiteralPath`). PID 0 is the system idle
  process (always alive) — never use it as a "dead PID" in tests.
- **Update-checker thread**: `create_app()`'s lifespan starts a daemon
  thread (`_update_loop`) that polls `update_check_minutes` (live config,
  0 = off) and broadcasts `update.available` over WS via
  `loop.call_soon_threadsafe(manager.broadcast, ...)` — never call
  `manager.broadcast` from another thread directly (asyncio.Queue is not
  thread-safe). The frontend toast dedupes by the latest commit sha; a
  dismissed sha stays dismissed until a newer commit arrives.
