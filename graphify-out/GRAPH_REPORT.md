# Graph Report - llama-monitor  (2027-01-01)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 1220 nodes · 2545 edges · 87 communities (72 shown, 15 thin omitted)
- Extraction: 88% EXTRACTED · 12% INFERRED · 0% AMBIGUOUS · INFERRED: 302 edges (avg confidence: 0.91)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `6ef67c33`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Tray startup & transport
- App factory & analytics
- Analytics SQLite store
- llama-server process manager
- CLI flag translation
- API models & host helpers
- Git self-update & relaunch
- README feature & usage docs
- Tray menu & actions
- Frontend app shell
- Preset models & storage
- Download & extraction safety
- Backend variant & download guards
- Build provenance & version probes
- Proxy core & credentials
- Release asset discovery
- Changelog
- Archive path & link validation
- Security policy
- Models page
- Metrics & launch helpers
- Service worker
- Archive merge & containment
- Backend updater page
- Metrics page
- Analytics page
- Dashboard & router card
- Generation page
- Presets page
- Settings & path fields
- UI helpers
- Update page
- Agent conventions & code graph
- Implementation Plan
- Folder browsing & validation
- Speculative decoding techniques
- Updater endpoints & downloads
- Project docs & guides
- Code of conduct
- Release fetch & cache
- Energy sampling & skill docs
- Model browser scanner
- Config & local host validation
- Analytics & data model helpers
- Config settings models
- Frontend API client
- Process launch & adoption
- Process monitoring & checks
- Scheduling & variant helpers
- Panel security middleware
- Print timing tracker
- Pull request template
- Live log stats & enrichment
- Updater API & background loop
- Parallel test script
- CPU sensors
- Process stop & identity guards
- Proxy route & analytics
- Graphify reference: exports
- External server detection
- Config & preset mutation endpoints
- Launch preparation & flag parsing
- Config-aware panel launcher
- Tray restart & panel polling
- Graphify reference: queries
- macOS tray UI marshaling
- Process version & state publishing
- Tray startup failure diagnostics
- Cache-aware static files
- Graphify reference: add/watch
- Graphify reference: commit hooks
- Graphify reference: incremental updates
- ProxyOffline exception
- Graphify reference: GitHub merge
- Graphify reference: transcription
- Graphify reference: extraction spec
- Router & background lifecycle
- Panel transport guard
- Design guidelines
- Tray lifecycle & smoke test
- Bounded ZIP reader
- ZIP extraction & validation
- Changelog — recent releases
- Tray resources & icons
- Tray runtime bootstrap
- macOS app build script
- External argv & identity checks

## God Nodes (most connected - your core abstractions)
1. `create_app()` - 97 edges
2. `LaunchSettings` - 95 edges
3. `Gotchas` - 91 edges
4. `FlagContext` - 68 edges
5. `LlamaServerManager` - 62 edges
6. `UpdateError` - 37 edges
7. `SpecSettings` - 26 edges
8. `run_tray()` - 22 edges
9. `AnalyticsStore` - 19 edges
10. `Technique` - 19 edges

## Surprising Connections (you probably didn't know these)
- `Gotchas` --references--> `LlamaServerManager`  [INFERRED]
  AGENTS.md → backend/process.py
- `Gotchas` --references--> `SpecSettings`  [INFERRED]
  AGENTS.md → backend/schema.py
- `Gotchas` --references--> `PanelRequestGuard`  [INFERRED]
  AGENTS.md → backend/main.py
- `Gotchas` --references--> `PanelTokenGate`  [INFERRED]
  AGENTS.md → backend/main.py
- `Gotchas` --references--> `PresetRequest`  [INFERRED]
  AGENTS.md → backend/main.py

## Import Cycles
- None detected.

## Communities (87 total, 15 thin omitted)

### Community 0 - "Tray startup & transport"
Cohesion: 0.15
Nodes (16): argparse, set_linger_server(), _acquire_posix_lock(), acquire_single_instance(), _check_panel_transport(), _panel_headers(), _panel_post(), _panel_verify() (+8 more)

### Community 1 - "App factory & analytics"
Cohesion: 0.10
Nodes (15): create_app(), analytics_models(), analytics_summary(), analytics_timeseries(), _current_launch(), _launch_for(), _price(), _router_call() (+7 more)

### Community 2 - "Analytics SQLite store"
Cohesion: 0.14
Nodes (12): AnalyticsStore, _avg(), _bucket_label(), _default_bucket(), Any, Path, SQLite-backed per-request history with range aggregations., Most recent completed request, or None. Seeds the live inference card's sticky… (+4 more)

### Community 3 - "llama-server process manager"
Cohesion: 0.11
Nodes (8): LlamaServerManager, The host a launch binds to (#185), using the same last-flag rule as the actual…, Owns the llama-server child process and streams its output. State transitions:…, Remember which preset was used to launch the current server., Port of the active server (panel-started or external), or None., Register a sync callback invoked for every log line (e.g. the print_timing…, Send an event to every WebSocket listener (public entry point)., Queue

### Community 4 - "CLI flag translation"
Cohesion: 0.06
Nodes (88): Repo layout, build_args(), _canon_flag(), _flag_name(), FlagContext, _is_flag(), _ngram_flags(), Path (+80 more)

### Community 5 - "API models & host helpers"
Cohesion: 0.11
Nodes (23): llama-monitor backend package., _host_without_port(), PresetRequest, FastAPI application: REST API, WebSockets, static frontend serving., BaseModel, (host, port) of a Host header value; port is None when not given., RouterDownloadRequest, RouterModelRequest (+15 more)

### Community 6 - "Git self-update & relaunch"
Cohesion: 0.10
Nodes (47): AbstractEventLoop, onefile_relaunch_env(), Environment for (re)launching the frozen onefile exe. PyInstaller >= 6.22…, Periodically fetch the git origin and toast about new commits. The interval is…, _update_loop(), apply_update(), _apply_update(), check() (+39 more)

### Community 7 - "README feature & usage docs"
Cohesion: 0.12
Nodes (17): Any OS — from source, Changelog, Configure, Contents, Contributing, Diagnostics, Features, Features at a glance (+9 more)

### Community 8 - "Tray menu & actions"
Cohesion: 0.14
Nodes (20): _active_model(), _menu_items(), _notify(), open_panel(), _open(), open_update(), _open(), quit_app() (+12 more)

### Community 9 - "Frontend app shell"
Cohesion: 0.10
Nodes (32): appendLogLine(), applyState(), autoscrollEl, badge, btnCollapse, btnRestart, btnSidebar, btnStart (+24 more)

### Community 10 - "Preset models & storage"
Cohesion: 0.16
Nodes (12): _now(), PresetStore, Any, Path, (#124) JSON files that exist but cannot be loaded. A preset that fails…, (preset, error): error is None on success, else a short human-readable reason.…, NgramLookupSettings, NgramModSettings (+4 more)

### Community 11 - "Download & extraction safety"
Cohesion: 0.17
Nodes (23): _absolute_destination(), _check_download_entry(), _cleanup_staging(), download_file(), _run(), _download_paths(), extract_archive(), _fresh_destination() (+15 more)

### Community 12 - "Backend variant & download guards"
Cohesion: 0.06
Nodes (36): _check_zip_central_directory(), _check_zip_central_directory_file(), cleanup_partials(), cuda_lib_patterns(), cuda_major_for_driver(), free_bytes(), _is_panel_download(), is_valid_tag() (+28 more)

### Community 13 - "Build provenance & version probes"
Cohesion: 0.18
Nodes (10): BuildInfo, local_builds(), provenance(), Run `--version` inside the extracted build; the flip needs a match. Only ever…, Panel-managed builds (dirs with a manifest), newest first., Run `<exe> --version` (printed to stderr) and parse the version line. Cached…, Current build identity + provenance of the configured executable., run_version() (+2 more)

### Community 14 - "Proxy core & credentials"
Cohesion: 0.21
Nodes (7): Any, Validate once and return the numeric address that may be dialed., Authorization header for validated local upstream polls only., default_generation_settings.params from the live server, cached., Non-streaming forward. Returns (status, headers, content)., Streaming forward (SSE): sends the upstream request first and returns (status,…, ServerProxy

### Community 15 - "Release asset discovery"
Cohesion: 0.10
Nodes (30): AsyncClient, _backend_label(), cached_variants(), companion_supported(), find_asset(), find_companion_asset(), local_arch(), local_platform() (+22 more)

### Community 16 - "Changelog"
Cohesion: 0.20
Nodes (10): [0.1.0] - 2026-11-16, Added — models & paths, Added — monitoring & analytics, Added — panel access control, Added — presets & launch translation, Added — process control, Added — proxy & generation parameters, Added — speculative decoding (+2 more)

### Community 17 - "Archive path & link validation"
Cohesion: 0.20
Nodes (19): _archive_path(), _extract_tar_manual(), make_directory(), make_file(), make_link(), _is_within(), _link_target_parts(), _open_new_file() (+11 more)

### Community 18 - "Security policy"
Cohesion: 0.33
Nodes (6): Not considered vulnerabilities, Privacy of reports, Reporting a vulnerability, Security Policy, Supported versions, Trust model — read this first

### Community 20 - "Metrics & launch helpers"
Cohesion: 0.07
Nodes (36): asyncio, no_window_kwargs(), parse_nonnegative_int(), Any, Parse an integer without coercing booleans, floats, or signs. Telemetry JSON…, Spawn kwargs that keep console-app children (llama-server, nvidia-smi, ...)…, _validate_launch_value(), _counter_number() (+28 more)

### Community 22 - "Archive merge & containment"
Cohesion: 0.28
Nodes (16): _is_link_or_reparse(), Exception, Resolve archive symlinks in the final, merged destination tree. Every lookup is…, Backend update failure with a user-facing message., UpdateError, _validate_merge_links(), check_target(), collect() (+8 more)

### Community 29 - "Settings & path fields"
Cohesion: 0.29
Nodes (4): Browse, PATH_FIELDS, PathHints, Settings

### Community 32 - "Agent conventions & code graph"
Cohesion: 0.15
Nodes (12): Code conventions, Code graph (graphify), Commands, Context resilience (compaction), Deliberate choices — don't "improve" them, Development phases, Git workflow, GitHub Issues (`gh` CLI, authenticated as `Leo00703`) (+4 more)

### Community 33 - "Implementation Plan"
Cohesion: 0.08
Nodes (25): 1. Ruolo e obiettivo, 2. Contesto hardware (ambiente reale in cui girerà), 3. Stack tecnologico richiesto, 4.10 Analytics e storico, 4.10 Analytics e storico d'uso, 4.11 Stima costo energetico, 4.1 Gestione del processo server, 4.2 Monitoraggio risorse in tempo reale (+17 more)

### Community 34 - "Folder browsing & validation"
Cohesion: 0.11
Nodes (29): browse_directory(), _count_gguf(), _is_dir(), _parent_of(), Any, Path, Filesystem browse + path validation for the settings path pickers (#84). GET…, Validate settings path fields without writing anything. Only keys present in… (+21 more)

### Community 35 - "Speculative decoding techniques"
Cohesion: 0.07
Nodes (25): field_validator, The enabled speculator types (empty for "none")., The enabled draft-model type, or None (ngram-only / off)., SpecSettings, Resolver, Base type for speculative decoding techniques (issue #17). One module per…, CLI tokens for this technique (excluding --spec-type itself)., Technique (+17 more)

### Community 36 - "Updater endpoints & downloads"
Cohesion: 0.19
Nodes (13): backend_gpu(), backend_repair(), be_download(), fail(), progress(), progress_cuda(), be_repair(), progress() (+5 more)

### Community 37 - "Project docs & guides"
Cohesion: 0.15
Nodes (9): Changelog, [Unreleased], Bug reports, Contributing to llama-monitor, Deliberate choices — don't "improve" them, Feature requests, How to help (in order of value per unit of effort), Privacy — never introduce user-identifying data (+1 more)

### Community 38 - "Code of conduct"
Cohesion: 0.29
Nodes (6): Attribution, Contributor Covenant Code of Conduct, Enforcement, Our pledge, Our standards, Scope

### Community 39 - "Release fetch & cache"
Cohesion: 0.29
Nodes (8): fetch_releases(), _fetch_releases_network(), _kick_background_refresh(), _bg(), Latest stable tag + its pinned nightly + the latest nightly (b-tag). Cached for…, The actual GitHub calls (releases/latest + releases list)., Refresh the stale release cache in the background (one at a time). Failures…, _spawn()

### Community 40 - "Energy sampling & skill docs"
Cohesion: 0.06
Nodes (27): PowerSampler, Ring buffer of (ts, total_power_w) samples; estimates Wh over a window.…, Average power in [start, end] x duration, in Wh. None if no samples., For /graphify add and --watch, For /graphify query, For the commit hook and native CLAUDE.md integration, For --update and --cluster-only, /graphify (+19 more)

### Community 41 - "Model browser scanner"
Cohesion: 0.27
Nodes (10): models_list(), _iter_files(), walk(), list_models(), Any, Path, List every .gguf file under `root` (mmproj files excluded from the list itself…, Depth-first walk of `root`, skipping hidden entries (dot-prefixed files and… (+2 more)

### Community 42 - "Config & local host validation"
Cohesion: 0.11
Nodes (29): _canonical_ip(), default_data_dir(), ensure_private_dir(), _host_without_brackets(), is_local_host(), _is_local_ip(), _is_same_file(), _legacy_root() (+21 more)

### Community 43 - "Analytics & data model helpers"
Cohesion: 0.15
Nodes (17): Analytics: persistent per-request history (SQLite) + energy cost estimates.…, GGUF model browser: recursive scan of models_root, mmproj detection (plan 4.6)., Preset CRUD, persisted as JSON files under data/presets/<id>.json., Semantic data models: presets, launch settings, speculative decoding. Presets…, collections, contextlib, csv, io (+9 more)

### Community 44 - "Config settings models"
Cohesion: 0.15
Nodes (10): DashboardSettings, LlamaBackendPending, LlamaBackendSettings, PanelSettings, BaseModel, field_validator, A build that is available/downloaded but not yet applied., llama.cpp backend (build) update settings — see backend_update.py. (+2 more)

### Community 45 - "Frontend API client"
Cohesion: 0.31
Nodes (8): API, API_ROOT_PATH, authHeaders(), panelToken(), panelUrl(), parseBody(), request(), unauthorizedError()

### Community 46 - "Process launch & adoption"
Cohesion: 0.21
Nodes (9): _is_network_flag_token(), _last_flag_value(), Any, Stop (if running) and start again. Falls back to last launch args. With no…, (#114) Mask secret flag values for any log line. The log ring is replayed to…, Capture connection details from an adopted process's actual argv. No semantic…, Return the last value of any of `names` in an argv list. llama.cpp's argument…, _redact_secrets() (+1 more)

### Community 47 - "Process monitoring & checks"
Cohesion: 0.12
Nodes (7): Probe loopback plus a validated numeric bound address (#112). A hostname is…, (#112) any of `hosts` accepting = open (loopback covers wildcard/loopback…, Publish a panel-generated line to the log view. (The log card is visible in dev…, Wait until the server accepts connections, then watch for exit. (#112) The…, Message when macOS SIGKILLed the child before it could serve — the classic…, Best-effort: the most specific fatal line in the recent log tail, so the error…, Process

### Community 48 - "Scheduling & variant helpers"
Cohesion: 0.21
Nodes (10): Gotchas, _bucket_bounds(), _bucket_next(), _bucket_sequence(), check_due(), is_valid_variant(), True when a scheduled check is due: last check >12 h old, or a 12 h slot…, Shape check for a stored variant id (cpu / vulkan / cuda-13.4 / openvino-2026.4… (+2 more)

### Community 49 - "Panel security middleware"
Cohesion: 0.15
Nodes (10): get_config(), _is_loopback_host(), _normalized_route_path(), PanelRequestGuard, PanelTokenGate, _protected_path(), Optional shared-secret panel auth (#92). Enforced only while `panel.token` is…, The endpoints both panel guards (token #92, host/origin #93) cover. (+2 more)

### Community 50 - "Print timing tracker"
Cohesion: 0.20
Nodes (7): _f(), PrintTimingTracker, Close a block whose total line arrived but was never followed by a draft line…, Drop a partially parsed block (e.g. on server stop/restart)., Trust the server-reported tps unless it is a division artifact of a near-zero…, Accumulates the print_timing block into one completed record. The block is…, _tps()

### Community 51 - "Pull request template"
Cohesion: 0.50
Nodes (3): Verified how, What, Why

### Community 52 - "Live log stats & enrichment"
Cohesion: 0.25
Nodes (7): LiveLogStats, Live tok/s from the server's own progress log lines. These are the server's own…, Server boundary (stop/restart): full reset PLUS the startup flags — they belong…, _enrich_inference(), _metrics_loop(), Poll system + inference metrics and push them to WebSocket listeners., Show real per-request speeds when idle; live speeds when busy. While a slot is…

### Community 53 - "Updater API & background loop"
Cohesion: 0.32
Nodes (8): backend_check(), backend_download(), backend_suggest(), backend_versions(), be_current(), be_run_check(), be_target_tag(), _start_be_download()

### Community 54 - "Parallel test script"
Cohesion: 0.36
Nodes (8): concurrent_futures, auth_headers(), main(), one_request(), open_url(), parallel-test.py — does this llama-server really serve concurrent chats? Fires…, urllib_error, urllib_request

### Community 55 - "CPU sensors"
Cohesion: 0.22
Nodes (5): CpuSensors, CPU package temperature + power from sysfs (Linux only). Windows exposes…, Hottest CPU package zone in °C, or None when no zone is exposed., Package power in watts (RAPL energy delta, or AMD hwmon average)., `get_auth` returns headers (Authorization) for the llama-server polls — the…

### Community 56 - "Process stop & identity guards"
Cohesion: 0.18
Nodes (4): Snapshot pid + its whole descendant tree, children first, the tracked pid last…, True when every pid in the snapshot exited within timeout., Whether `pid` still names the process originally inspected., Wait for the original process, never a reused PID.

### Community 57 - "Proxy route & analytics"
Cohesion: 0.25
Nodes (9): _complete_request(), llama_proxy(), _model_for_request(), _record_failure(), _submit_db_write(), _done(), _warn_key_withheld(), _model_from_args() (+1 more)

### Community 58 - "Graphify reference: exports"
Cohesion: 0.22
Nodes (8): graphify reference: extra exports and benchmark, Step 6b - Wiki (only if --wiki flag), Step 7 - Neo4j export (only if --neo4j or --neo4j-push flag), Step 7a - FalkorDB export (only if --falkordb or --falkordb-push flag), Step 7b - SVG export (only if --svg flag), Step 7c - GraphML export (only if --graphml flag), Step 7d - MCP server (only if --mcp flag), Step 8 - Token reduction benchmark (only if total_words > 5000)

### Community 59 - "External server detection"
Cohesion: 0.29
Nodes (4): Data & config, The explicit --port value of a process cmdline, or None when the flag is absent…, Best-effort: the TCP port this pid listens on (#187). FULL-SYSTEM…, (pid, port) of a running llama-server, optionally on one port.

### Community 60 - "Config & preset mutation endpoints"
Cohesion: 0.22
Nodes (9): Atomically persist the configuration to config.json. (#111) Callers span the…, save_config(), backend_apply(), backend_set_config(), be_apply(), post_config(), presets_activate(), presets_delete() (+1 more)

### Community 61 - "Launch preparation & flag parsing"
Cohesion: 0.14
Nodes (14): Validate a bind and return its numeric connection address. Returning the…, validate_local_host(), parse_help(), _parse_help_output(), (documented flag names, documented --spec-type values) from --help., Run `llama-server --help`. Returns (documented flag names, documented --spec-…, _warm_help(), prepare_launch() (+6 more)

### Community 62 - "Config-aware panel launcher"
Cohesion: 0.20
Nodes (10): AppConfig, load_config(), Live configuration, persisted to config.json (machine specific)., Resolved models root directory, or None if unset., Load config.json, seeding it from the example file on first run., main(), Config-aware panel launcher: ``python -m backend``. The tray uses the same TLS…, local_host() (+2 more)

### Community 63 - "Tray restart & panel polling"
Cohesion: 0.24
Nodes (12): set_restart_hook(), _cleanup_stale_mei_dirs(), _install_stdout_stderr(), _panel_get(), poll_loop(), Menu support cache: preset id/name/model for the status row and the "start with…, Loaded-model count for the router status row (#196 p2). Best-effort — a failed…, Remove leftover llama-monitor PyInstaller onefile extraction dirs (_MEI*) older… (+4 more)

### Community 64 - "Graphify reference: queries"
Cohesion: 0.33
Nodes (5): For /graphify explain, For /graphify path, graphify reference: query, path, explain, Step 0 — Constrained query expansion (REQUIRED before traversal), Step 1 — Traversal

### Community 65 - "macOS tray UI marshaling"
Cohesion: 0.24
Nodes (12): Icon, apply_state(), _apply_ui_now(), _drain_ui(), _post_ui(), _post_ui_cocoa(), drain_(), Record the new state and refresh icon/tooltip/menu. #142: pystray 0.19 has no… (+4 more)

### Community 66 - "Process version & state publishing"
Cohesion: 0.29
Nodes (3): Return a direct, shell-free argv for a real executable. In particular, Windows…, spawn_argv(), Re-probe the configured exe (e.g. after the build updater swapped it) and…

### Community 67 - "Tray startup failure diagnostics"
Cohesion: 0.20
Nodes (9): BaseException, _bootstrap_failure(), _data_dir_fallback(), _message_box(), _osascript_dialog(), Path, Resolve the user data dir without importing backend.config (which may itself be…, Last-resort startup handler: the native runtime could not be imported even… (+1 more)

### Community 68 - "Cache-aware static files"
Cohesion: 0.50
Nodes (3): _CacheAwareStaticFiles, Response, StaticFiles

### Community 69 - "Graphify reference: add/watch"
Cohesion: 0.50
Nodes (3): For /graphify add, For --watch, graphify reference: add a URL and watch a folder

### Community 70 - "Graphify reference: commit hooks"
Cohesion: 0.50
Nodes (3): For git commit hook, For native CLAUDE.md integration, graphify reference: commit hook and native CLAUDE.md integration

### Community 71 - "Graphify reference: incremental updates"
Cohesion: 0.50
Nodes (3): For --cluster-only, For --update (incremental re-extraction), graphify reference: incremental update and cluster-only

### Community 72 - "ProxyOffline exception"
Cohesion: 0.67
Nodes (3): ProxyOffline, Exception, Raised when no llama-server port is known or it cannot be reached.

### Community 76 - "Router & background lifecycle"
Cohesion: 0.29
Nodes (7): be_loop(), lifespan(), _router_info(), _router_sse_read(), _router_sse_supervisor(), state(), _spawn()

### Community 77 - "Panel transport guard"
Cohesion: 0.25
Nodes (5): PanelTransportGuard, Surface slow requests in the panel's own log view (#77). The log card is the…, Never serve a TLS-configured panel over a plaintext ASGI transport. ``python -m…, SlowRequestLogger, BaseHTTPMiddleware

### Community 78 - "Design guidelines"
Cohesion: 0.25
Nodes (8): Components and states, Interaction and performance, Layout and navigation, llama-monitor design guidelines, Purpose, Responsive rules from the audit, Verification checklist, Visual system

### Community 79 - "Tray lifecycle & smoke test"
Cohesion: 0.32
Nodes (8): Server, Thread, main(), Headless self-test used by CI: boot the panel, hit /api/health, exit., run_smoke(), setup_logging(), shutdown_panel(), start_panel()

### Community 80 - "Bounded ZIP reader"
Cohesion: 0.40
Nodes (5): _BoundedZipFile, Read EOCD/ZIP64 bounds and scan records without allocating entries., ZipFile reader whose central-directory allocations are pre-bounded., _zip_directory_metadata(), _zip_read_exact()

### Community 81 - "ZIP extraction & validation"
Cohesion: 0.60
Nodes (6): _extract_zip(), _zip_kind(), _zip_members(), _zip_target(), ZipFile, ZipInfo

### Community 82 - "Changelog — recent releases"
Cohesion: 0.33
Nodes (6): [0.2.0] - 2026-12-30, Added — macOS tray, Added — preset fields for newer llama.cpp builds, Added — router mode (multi-model server, #196), Changed — design, Fixed

### Community 83 - "Tray resources & icons"
Cohesion: 0.40
Nodes (6): Image, dot_image(), load_mark(), Directory that holds bundled resources (frontend, config.example.json, assets)., The mark with a small status dot in the corner, cached per colour., resource_dir()

### Community 84 - "Tray runtime bootstrap"
Cohesion: 0.33
Nodes (6): _load_panel_stack(), _load_stack(), _load_tray_stack(), Panel runtime: config/backend/uvicorn/httpx (requirements.txt)., Tray-only runtime: pystray/PIL + the native helpers (#150 split)., Import the native/third-party runtime and bind it as module globals. Retries…

## Knowledge Gaps
- **161 isolated node(s):** `Added — models & paths`, `Added — monitoring & analytics`, `Added — panel access control`, `Added — presets & launch translation`, `Added — process control` (+156 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 495 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **15 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Gotchas` connect `Scheduling & variant helpers` to `Tray startup & transport`, `App factory & analytics`, `llama-server process manager`, `CLI flag translation`, `API models & host helpers`, `Git self-update & relaunch`, `Frontend app shell`, `Download & extraction safety`, `Backend variant & download guards`, `Build provenance & version probes`, `Proxy core & credentials`, `Release asset discovery`, `Metrics & launch helpers`, `Agent conventions & code graph`, `Folder browsing & validation`, `Speculative decoding techniques`, `Updater endpoints & downloads`, `Frontend API client`, `Process monitoring & checks`, `Panel security middleware`, `Print timing tracker`, `Live log stats & enrichment`, `Process stop & identity guards`, `Proxy route & analytics`, `External server detection`, `Config & preset mutation endpoints`, `Launch preparation & flag parsing`, `Config-aware panel launcher`, `Tray restart & panel polling`, `macOS tray UI marshaling`, `Tray startup failure diagnostics`, `Cache-aware static files`, `ProxyOffline exception`, `Router & background lifecycle`, `Panel transport guard`, `Tray lifecycle & smoke test`, `Tray runtime bootstrap`, `External argv & identity checks`?**
  _High betweenness centrality (0.311) - this node is a cross-community bridge._
- **Why does `create_app()` connect `App factory & analytics` to `Tray startup & transport`, `Analytics SQLite store`, `llama-server process manager`, `CLI flag translation`, `API models & host helpers`, `Preset models & storage`, `Proxy core & credentials`, `Metrics & launch helpers`, `Folder browsing & validation`, `Updater endpoints & downloads`, `Energy sampling & skill docs`, `Model browser scanner`, `Config settings models`, `Scheduling & variant helpers`, `Panel security middleware`, `Print timing tracker`, `Live log stats & enrichment`, `Updater API & background loop`, `Proxy route & analytics`, `Config & preset mutation endpoints`, `Launch preparation & flag parsing`, `Config-aware panel launcher`, `Cache-aware static files`, `ProxyOffline exception`, `Router & background lifecycle`, `Tray lifecycle & smoke test`?**
  _High betweenness centrality (0.148) - this node is a cross-community bridge._
- **Why does `LlamaServerManager` connect `llama-server process manager` to `App factory & analytics`, `Process version & state publishing`, `API models & host helpers`, `Git self-update & relaunch`, `Process launch & adoption`, `Process monitoring & checks`, `Scheduling & variant helpers`, `Live log stats & enrichment`, `Metrics & launch helpers`, `External argv & identity checks`, `Process stop & identity guards`, `External server detection`?**
  _High betweenness centrality (0.080) - this node is a cross-community bridge._
- **Are the 8 inferred relationships involving `create_app()` (e.g. with `Gotchas` and `AppConfig`) actually correct?**
  _`create_app()` has 8 INFERRED edges - model-reasoned connections that need verification._
- **Are the 75 inferred relationships involving `LaunchSettings` (e.g. with `build_args()` and `_r_alias()`) actually correct?**
  _`LaunchSettings` has 75 INFERRED edges - model-reasoned connections that need verification._
- **Are the 90 inferred relationships involving `Gotchas` (e.g. with `_bucket_bounds()` and `_bucket_next()`) actually correct?**
  _`Gotchas` has 90 INFERRED edges - model-reasoned connections that need verification._
- **Are the 3 inferred relationships involving `LlamaServerManager` (e.g. with `Gotchas` and `_metrics_loop()`) actually correct?**
  _`LlamaServerManager` has 3 INFERRED edges - model-reasoned connections that need verification._