# Graph Report - llama-monitor  (2026-12-23)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 1008 nodes · 1979 edges · 76 communities (59 shown, 17 thin omitted)
- Extraction: 87% EXTRACTED · 13% INFERRED · 0% AMBIGUOUS · INFERRED: 259 edges (avg confidence: 0.92)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `100b4fa2`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Tray launcher & startup
- App factory & analytics endpoints
- Analytics store (SQLite)
- llama-server process manager
- CLI flag translation
- API request models & host helpers
- Git self-update & relaunch env
- README feature & usage docs
- GPU probe (--list-devices)
- Frontend app shell
- Preset management
- Storage, manifest & CUDA runtime records
- Variant selection & download guards
- Download, extract & verify
- Proxy core & server glue
- Release asset discovery & variants
- Changelog
- Release asset parsing
- Security policy
- Models page
- Server state & GPU/metrics helpers
- Service worker
- Server reach & loopback helpers
- Backend updater page
- Metrics page
- Analytics page
- Dashboard page
- Generation page
- Presets page
- Settings page
- UI helpers
- Update page
- Docs & contributor conventions
- Implementation Plan (requirements doc)
- Version probe & folder browse
- Spec settings & technique modules
- Updater endpoints & download flow
- Contributing guide
- Code of conduct
- Release fetch & cache refresh
- Energy sampling & agent skill docs
- Model browser scanner
- Config models & data-dir resolution
- Analytics bucket helpers
- Quick start docs
- Frontend API client
- Process start/restart & state publishing
- Run monitor & process checks
- Time & schedule helpers
- Panel security middleware
- Print timing tracker
- Pull request template
- Live log stats & inference enrichment
- Updater API & background loop
- parallel-test.py script
- CPU sensors (power/temp)
- Process stop/shutdown guards
- Proxy route & analytics recording
- graphify reference: extra exports and benchmark
- External server detection & port probes
- Config & preset mutation endpoints
- --help parsing & spec types
- Launch preparation & server control
- Metrics collector
- graphify reference: query, path, explain
- Active server port/host state
- External adoption on startup
- Log capture & publishing
- Cache-aware static files
- graphify reference: add a URL and watch a folder
- graphify reference: commit hook and native CLAUDE.md integration
- graphify reference: incremental update and cluster-only
- ProxyOffline exception
- graphify reference: GitHub clone and cross-repo merge
- graphify reference: transcribe video and audio
- extraction-spec.md

## God Nodes (most connected - your core abstractions)
1. `Gotchas` - 85 edges
2. `create_app()` - 83 edges
3. `LaunchSettings` - 80 edges
4. `LlamaServerManager` - 55 edges
5. `FlagContext` - 54 edges
6. `SpecSettings` - 26 edges
7. `run_tray()` - 21 edges
8. `AnalyticsStore` - 19 edges
9. `Technique` - 19 edges
10. `AppConfig` - 18 edges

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

## Communities (76 total, 17 thin omitted)

### Community 0 - "Tray launcher & startup"
Cohesion: 0.06
Nodes (69): argparse, AppConfig, load_config(), Live configuration, persisted to config.json (machine specific)., Load config.json, seeding it from the example file on first run., set_restart_hook(), set_linger_server(), BaseException (+61 more)

### Community 1 - "App factory & analytics endpoints"
Cohesion: 0.10
Nodes (6): create_app(), analytics_models(), analytics_summary(), analytics_timeseries(), _price(), FastAPI

### Community 2 - "Analytics store (SQLite)"
Cohesion: 0.15
Nodes (10): AnalyticsStore, _avg(), Any, Path, SQLite-backed per-request history with range aggregations., Most recent completed request, or None. Seeds the live inference card's sticky…, Delete failed_requests older than the retention window (#106 O2). Returns the…, Rows within the range, cached per range name. The analytics page refreshes… (+2 more)

### Community 3 - "llama-server process manager"
Cohesion: 0.13
Nodes (7): LlamaServerManager, Any, Owns the llama-server child process and streams its output. State transitions:…, Remember which preset was used to launch the current server., Register a sync callback invoked for every log line (e.g. the print_timing…, Send an event to every WebSocket listener (public entry point)., Queue

### Community 4 - "CLI flag translation"
Cohesion: 0.07
Nodes (73): Repo layout, build_args(), _canon_flag(), _flag_name(), FlagContext, _is_flag(), _ngram_flags(), Path (+65 more)

### Community 5 - "API request models & host helpers"
Cohesion: 0.13
Nodes (15): llama-monitor backend package., _host_without_port(), PresetRequest, BaseModel, FastAPI application: REST API, WebSockets, static frontend serving., (host, port) of a Host header value; port is None when not given., _split_host_port(), StartRequest (+7 more)

### Community 6 - "Git self-update & relaunch env"
Cohesion: 0.11
Nodes (38): AbstractEventLoop, no_window_kwargs(), onefile_relaunch_env(), Spawn kwargs that keep console-app children (llama-server, nvidia-smi, ...)…, Environment for (re)launching the frozen onefile exe. PyInstaller >= 6.22…, Periodically fetch the git origin and toast about new commits. The interval is…, _update_loop(), apply_update() (+30 more)

### Community 7 - "README feature & usage docs"
Cohesion: 0.14
Nodes (14): Changelog, Configure, Contents, Contributing, Diagnostics, Features, Features at a glance, License (+6 more)

### Community 8 - "GPU probe (--list-devices)"
Cohesion: 0.50
Nodes (4): parse_devices(), probe_gpu(), Non-CPU device lines from `--list-devices` output (empty = none)., Run `<exe> --list-devices` and report whether the server sees any non-CPU…

### Community 9 - "Frontend app shell"
Cohesion: 0.10
Nodes (31): appendLogLine(), applyState(), autoscrollEl, badge, btnCollapse, btnRestart, btnSidebar, btnStart (+23 more)

### Community 10 - "Preset management"
Cohesion: 0.23
Nodes (7): _now(), PresetStore, Any, Path, (#124) JSON files that exist but cannot be loaded. A preset that fails…, (preset, error): error is None on success, else a short human-readable reason.…, Preset

### Community 11 - "Storage, manifest & CUDA runtime records"
Cohesion: 0.12
Nodes (16): cuda_lib_patterns(), free_bytes(), missing_cuda_dlls(), panel_download_path(), prune(), Path, The panel manifest in a build dir, or None (not panel-managed / bad)., The CUDA runtime library globs still absent from the build folder (empty when… (+8 more)

### Community 12 - "Variant selection & download guards"
Cohesion: 0.14
Nodes (16): cleanup_partials(), cuda_major_for_driver(), _is_panel_download(), is_valid_tag(), pick_suggested_variant(), llama.cpp backend (llama-server build) updates: check / download / verify.…, Shape check for a llama.cpp release tag: nightly (`b10566`) or stable…, Drop interrupted-download partials and orphan panel-downloaded release archives… (+8 more)

### Community 13 - "Download, extract & verify"
Cohesion: 0.17
Nodes (12): download_file(), extract_archive(), local_builds(), Exception, Stream a release asset to dest; returns its sha256 hex. Atomic replace; .part…, Run `--version` inside the extracted build; the flip needs a match. Only ever…, Backend update failure with a user-facing message., Panel-managed builds (dirs with a manifest), newest first. (+4 more)

### Community 14 - "Proxy core & server glue"
Cohesion: 0.22
Nodes (6): Any, Authorization header for the panel's own polls of the live server (/metrics,…, default_generation_settings.params from the live server, cached., Non-streaming forward. Returns (status, headers, content)., Streaming forward (SSE): sends the upstream request first and returns (status,…, ServerProxy

### Community 15 - "Release asset discovery & variants"
Cohesion: 0.14
Nodes (21): AsyncClient, cached_variants(), companion_supported(), find_asset(), find_companion_asset(), local_arch(), local_platform(), nvidia_driver_version() (+13 more)

### Community 16 - "Changelog"
Cohesion: 0.17
Nodes (12): [0.1.0] - 2026-11-16, Added — models & paths, Added — monitoring & analytics, Added — panel access control, Added — presets & launch translation, Added — process control, Added — proxy & generation parameters, Added — speculative decoding (+4 more)

### Community 17 - "Release asset parsing"
Cohesion: 0.22
Nodes (11): _backend_label(), parse_build_asset(), parse_cudart_asset(), _parse_rest(), provenance(), Any, `<platform>[-<backend>[-<version>]][-<arch>]` -> the match parts. None when the…, Parsed `llama-<tag>-bin-...` asset, or None (not a server build). (+3 more)

### Community 18 - "Security policy"
Cohesion: 0.24
Nodes (6): Not considered vulnerabilities, Privacy of reports, Reporting a vulnerability, Security Policy, Supported versions, Trust model — read this first

### Community 20 - "Server state & GPU/metrics helpers"
Cohesion: 0.13
Nodes (19): asyncio, _find_any(), nvidia_smi_cached(), parse_prometheus(), Resource and inference metrics collection. - CPU/RAM: psutil - GPU: nvidia-smi…, run_nvidia_smi with the negative result held for GPU_NEGATIVE_TTL., Extract the counters we need from a Prometheus text exposition., One dict per GPU, or None when nvidia-smi is unavailable/failed. (+11 more)

### Community 22 - "Server reach & loopback helpers"
Cohesion: 0.22
Nodes (8): loopback_bind(), True when a server bound to `bind` is reachable on 127.0.0.1. (#112)…, Host the panel dials to reach a server bound to `bind` (#112); URL-safe (bare…, server_client_host(), HTTP proxy to the running llama-server (plan 4.7/4.9). Forwards /proxy/*…, httpx, logging, time

### Community 29 - "Settings page"
Cohesion: 0.40
Nodes (4): Browse, PATH_FIELDS, PathHints, Settings

### Community 32 - "Docs & contributor conventions"
Cohesion: 0.15
Nodes (12): Code conventions, Code graph (graphify), Commands, Context resilience (compaction), Deliberate choices — don't "improve" them, Development phases, Git workflow, GitHub Issues (`gh` CLI, authenticated as `Leo00703`) (+4 more)

### Community 33 - "Implementation Plan (requirements doc)"
Cohesion: 0.08
Nodes (25): 1. Ruolo e obiettivo, 2. Contesto hardware (ambiente reale in cui girerà), 3. Stack tecnologico richiesto, 4.10 Analytics e storico, 4.10 Analytics e storico d'uso, 4.11 Stima costo energetico, 4.1 Gestione del processo server, 4.2 Monitoraggio risorse in tempo reale (+17 more)

### Community 34 - "Version probe & folder browse"
Cohesion: 0.09
Nodes (31): BuildInfo, Run `<exe> --version` (printed to stderr) and parse the version line. Cached…, run_version(), browse_directory(), _count_gguf(), _is_dir(), _parent_of(), Any (+23 more)

### Community 35 - "Spec settings & technique modules"
Cohesion: 0.06
Nodes (31): NgramLookupSettings, NgramModSettings, BaseModel, field_validator, Semantic data models: presets, launch settings, speculative decoding. Presets…, The enabled speculator types (empty for "none")., The enabled draft-model type, or None (ngram-only / off)., ngram-simple / ngram-map-k / ngram-map-k4v params (--spec-ngram-*-size-n,… (+23 more)

### Community 36 - "Updater endpoints & download flow"
Cohesion: 0.19
Nodes (13): backend_gpu(), backend_repair(), be_download(), fail(), progress(), progress_cuda(), be_repair(), progress() (+5 more)

### Community 37 - "Contributing guide"
Cohesion: 0.25
Nodes (7): Bug reports, Contributing to llama-monitor, Deliberate choices — don't "improve" them, Feature requests, How to help (in order of value per unit of effort), Privacy — never introduce user-identifying data, Pull requests

### Community 38 - "Code of conduct"
Cohesion: 0.29
Nodes (6): Attribution, Contributor Covenant Code of Conduct, Enforcement, Our pledge, Our standards, Scope

### Community 39 - "Release fetch & cache refresh"
Cohesion: 0.29
Nodes (8): fetch_releases(), _fetch_releases_network(), _kick_background_refresh(), _bg(), Latest stable tag + its pinned nightly + the latest nightly (b-tag). Cached for…, The actual GitHub calls (releases/latest + releases list)., Refresh the stale release cache in the background (one at a time). Failures…, _spawn()

### Community 40 - "Energy sampling & agent skill docs"
Cohesion: 0.06
Nodes (27): PowerSampler, Ring buffer of (ts, total_power_w) samples; estimates Wh over a window.…, Average power in [start, end] x duration, in Wh. None if no samples., For /graphify add and --watch, For /graphify query, For the commit hook and native CLAUDE.md integration, For --update and --cluster-only, /graphify (+19 more)

### Community 41 - "Model browser scanner"
Cohesion: 0.27
Nodes (10): models_list(), _iter_files(), walk(), list_models(), Any, Path, List every .gguf file under `root` (mmproj files excluded from the list itself…, Depth-first walk of `root`, skipping hidden entries (dot-prefixed files and… (+2 more)

### Community 42 - "Config models & data-dir resolution"
Cohesion: 0.12
Nodes (21): DashboardSettings, default_data_dir(), _is_same_file(), _legacy_root(), LlamaBackendPending, LlamaBackendSettings, migrate_legacy_data(), PanelSettings (+13 more)

### Community 43 - "Analytics bucket helpers"
Cohesion: 0.11
Nodes (18): _bucket_label(), _default_bucket(), Analytics: persistent per-request history (SQLite) + energy cost estimates.…, GGUF model browser: recursive scan of models_root, mmproj detection (plan 4.6)., Preset CRUD, persisted as JSON files under data/presets/<id>.json., collections, contextlib, copy (+10 more)

### Community 44 - "Quick start docs"
Cohesion: 0.67
Nodes (3): Any OS — from source, Quick start, Windows — the tray exe

### Community 45 - "Frontend API client"
Cohesion: 0.48
Nodes (6): API, authHeaders(), panelToken(), parseBody(), request(), unauthorizedError()

### Community 46 - "Process start/restart & state publishing"
Cohesion: 0.16
Nodes (5): Re-probe the configured exe (e.g. after the build updater swapped it) and…, Stop (if running) and start again. Falls back to last launch args., (#114) Mask secret flag values for any log line. The log ring is replayed to…, _redact_secrets(), _spawn()

### Community 47 - "Run monitor & process checks"
Cohesion: 0.15
Nodes (6): Wait until the server accepts connections, then watch for exit. (#112) The…, Message when macOS SIGKILLed the child before it could serve — the classic…, Best-effort: the most specific fatal line in the recent log tail, so the error…, (#112) Loopback + the bound address. Wildcard/loopback binds are already…, (#112) any of `hosts` accepting = open (loopback covers wildcard/loopback…, Process

### Community 48 - "Time & schedule helpers"
Cohesion: 0.21
Nodes (10): Gotchas, _bucket_bounds(), _bucket_next(), _bucket_sequence(), check_due(), is_valid_variant(), True when a scheduled check is due: last check >12 h old, or a 12 h slot…, Shape check for a stored variant id (cpu / vulkan / cuda-13.4 / openvino-2026.4… (+2 more)

### Community 49 - "Panel security middleware"
Cohesion: 0.12
Nodes (11): get_config(), _is_loopback_host(), PanelRequestGuard, PanelTokenGate, _protected_path(), Surface slow requests in the panel's own log view (#77). The log card is the…, Optional shared-secret panel auth (#92). Enforced only while `panel.token` is…, The endpoints both panel guards (token #92, host/origin #93) cover. (+3 more)

### Community 50 - "Print timing tracker"
Cohesion: 0.20
Nodes (7): _f(), PrintTimingTracker, Close a block whose total line arrived but was never followed by a draft line…, Drop a partially parsed block (e.g. on server stop/restart)., Trust the server-reported tps unless it is a division artifact of a near-zero…, Accumulates the print_timing block into one completed record. The block is…, _tps()

### Community 51 - "Pull request template"
Cohesion: 0.50
Nodes (3): Verified how, What, Why

### Community 52 - "Live log stats & inference enrichment"
Cohesion: 0.25
Nodes (7): LiveLogStats, Live tok/s from the server's own progress log lines. These are the server's own…, Server boundary (stop/restart): full reset PLUS the startup flags — they belong…, _enrich_inference(), _metrics_loop(), Poll system + inference metrics and push them to WebSocket listeners., Show real per-request speeds when idle; live speeds when busy. While a slot is…

### Community 53 - "Updater API & background loop"
Cohesion: 0.24
Nodes (11): backend_check(), backend_download(), backend_suggest(), backend_versions(), be_current(), be_loop(), be_run_check(), be_target_tag() (+3 more)

### Community 54 - "parallel-test.py script"
Cohesion: 0.27
Nodes (10): concurrent_futures, json, sys, auth_headers(), main(), one_request(), open_url(), parallel-test.py — does this llama-server really serve concurrent chats? Fires… (+2 more)

### Community 55 - "CPU sensors (power/temp)"
Cohesion: 0.22
Nodes (5): CpuSensors, CPU package temperature + power from sysfs (Linux only). Windows exposes…, Hottest CPU package zone in °C, or None when no zone is exposed., Package power in watts (RAPL energy delta, or AMD hwmon average)., `get_auth` returns headers (Authorization) for the llama-server polls — the…

### Community 57 - "Proxy route & analytics recording"
Cohesion: 0.25
Nodes (9): _complete_request(), llama_proxy(), _model_for_request(), _record_failure(), _submit_db_write(), _done(), _warn_key_withheld(), _model_from_args() (+1 more)

### Community 58 - "graphify reference: extra exports and benchmark"
Cohesion: 0.22
Nodes (8): graphify reference: extra exports and benchmark, Step 6b - Wiki (only if --wiki flag), Step 7 - Neo4j export (only if --neo4j or --neo4j-push flag), Step 7a - FalkorDB export (only if --falkordb or --falkordb-push flag), Step 7b - SVG export (only if --svg flag), Step 7c - GraphML export (only if --graphml flag), Step 7d - MCP server (only if --mcp flag), Step 8 - Token reduction benchmark (only if total_words > 5000)

### Community 59 - "External server detection & port probes"
Cohesion: 0.29
Nodes (4): Data & config, The explicit --port value of a process cmdline, or None when the flag is absent…, Best-effort: the TCP port this pid listens on (#187). FULL-SYSTEM…, (pid, port) of a running llama-server not started by this panel, or None.

### Community 60 - "Config & preset mutation endpoints"
Cohesion: 0.29
Nodes (7): Atomically persist the configuration to config.json. (#111) Callers span the…, save_config(), backend_set_config(), post_config(), presets_activate(), presets_create(), presets_delete()

### Community 61 - "--help parsing & spec types"
Cohesion: 0.33
Nodes (6): parse_help(), _parse_help_output(), (documented flag names, documented --spec-type values) from --help., Run `llama-server --help`. Returns (documented flag names, documented --spec-…, _warm_help(), spec_types()

### Community 62 - "Launch preparation & server control"
Cohesion: 0.33
Nodes (6): backend_apply(), be_apply(), prepare_launch(), preset_preview(), server_restart(), server_start()

### Community 63 - "Metrics collector"
Cohesion: 0.40
Nodes (3): MetricsCollector, Polls system + inference metrics and computes live tok/s deltas., Collect one full sample. `port` = active llama-server port (or None).

### Community 64 - "graphify reference: query, path, explain"
Cohesion: 0.33
Nodes (5): For /graphify explain, For /graphify path, graphify reference: query, path, explain, Step 0 — Constrained query expansion (REQUIRED before traversal), Step 1 — Traversal

### Community 68 - "Cache-aware static files"
Cohesion: 0.50
Nodes (3): _CacheAwareStaticFiles, Response, StaticFiles

### Community 69 - "graphify reference: add a URL and watch a folder"
Cohesion: 0.50
Nodes (3): For /graphify add, For --watch, graphify reference: add a URL and watch a folder

### Community 70 - "graphify reference: commit hook and native CLAUDE.md integration"
Cohesion: 0.50
Nodes (3): For git commit hook, For native CLAUDE.md integration, graphify reference: commit hook and native CLAUDE.md integration

### Community 71 - "graphify reference: incremental update and cluster-only"
Cohesion: 0.50
Nodes (3): For --cluster-only, For --update (incremental re-extraction), graphify reference: incremental update and cluster-only

### Community 72 - "ProxyOffline exception"
Cohesion: 0.67
Nodes (3): ProxyOffline, Exception, Raised when no llama-server port is known or it cannot be reached.

## Knowledge Gaps
- **146 isolated node(s):** `Added — models & paths`, `Added — monitoring & analytics`, `Added — panel access control`, `Added — presets & launch translation`, `Added — process control` (+141 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 438 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **17 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Gotchas` connect `Time & schedule helpers` to `Tray launcher & startup`, `App factory & analytics endpoints`, `llama-server process manager`, `CLI flag translation`, `API request models & host helpers`, `Git self-update & relaunch env`, `GPU probe (--list-devices)`, `Frontend app shell`, `Storage, manifest & CUDA runtime records`, `Variant selection & download guards`, `Download, extract & verify`, `Proxy core & server glue`, `Release asset discovery & variants`, `Release asset parsing`, `Server state & GPU/metrics helpers`, `Docs & contributor conventions`, `Version probe & folder browse`, `Spec settings & technique modules`, `Updater endpoints & download flow`, `Frontend API client`, `Run monitor & process checks`, `Panel security middleware`, `Print timing tracker`, `Live log stats & inference enrichment`, `Updater API & background loop`, `Process stop/shutdown guards`, `Proxy route & analytics recording`, `External server detection & port probes`, `Config & preset mutation endpoints`, `Launch preparation & server control`, `Metrics collector`, `External adoption on startup`, `Log capture & publishing`, `Cache-aware static files`, `ProxyOffline exception`?**
  _High betweenness centrality (0.313) - this node is a cross-community bridge._
- **Why does `create_app()` connect `App factory & analytics endpoints` to `Tray launcher & startup`, `Analytics store (SQLite)`, `llama-server process manager`, `CLI flag translation`, `API request models & host helpers`, `Preset management`, `Proxy core & server glue`, `Version probe & folder browse`, `Updater endpoints & download flow`, `Energy sampling & agent skill docs`, `Model browser scanner`, `Config models & data-dir resolution`, `Time & schedule helpers`, `Panel security middleware`, `Print timing tracker`, `Live log stats & inference enrichment`, `Updater API & background loop`, `Proxy route & analytics recording`, `Config & preset mutation endpoints`, `--help parsing & spec types`, `Launch preparation & server control`, `Metrics collector`, `Cache-aware static files`, `ProxyOffline exception`?**
  _High betweenness centrality (0.194) - this node is a cross-community bridge._
- **Why does `LlamaServerManager` connect `llama-server process manager` to `App factory & analytics endpoints`, `Active server port/host state`, `External adoption on startup`, `Log capture & publishing`, `API request models & host helpers`, `Git self-update & relaunch env`, `Process start/restart & state publishing`, `Run monitor & process checks`, `Time & schedule helpers`, `Live log stats & inference enrichment`, `Server state & GPU/metrics helpers`, `Process stop/shutdown guards`, `External server detection & port probes`?**
  _High betweenness centrality (0.126) - this node is a cross-community bridge._
- **Are the 84 inferred relationships involving `Gotchas` (e.g. with `_bucket_bounds()` and `_bucket_next()`) actually correct?**
  _`Gotchas` has 84 INFERRED edges - model-reasoned connections that need verification._
- **Are the 6 inferred relationships involving `create_app()` (e.g. with `Gotchas` and `AppConfig`) actually correct?**
  _`create_app()` has 6 INFERRED edges - model-reasoned connections that need verification._
- **Are the 60 inferred relationships involving `LaunchSettings` (e.g. with `build_args()` and `_r_alias()`) actually correct?**
  _`LaunchSettings` has 60 INFERRED edges - model-reasoned connections that need verification._
- **Are the 3 inferred relationships involving `LlamaServerManager` (e.g. with `Gotchas` and `_metrics_loop()`) actually correct?**
  _`LlamaServerManager` has 3 INFERRED edges - model-reasoned connections that need verification._