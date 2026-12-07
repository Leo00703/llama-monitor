# Graph Report - llama-monitor  (2026-12-07)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 948 nodes · 1959 edges · 48 communities (32 shown, 16 thin omitted)
- Extraction: 86% EXTRACTED · 14% INFERRED · 0% AMBIGUOUS · INFERRED: 271 edges (avg confidence: 0.91)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `b97bf9dc`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Tray launcher & startup
- FastAPI app & endpoints
- Analytics store (SQLite)
- llama-server process manager
- CLI flag translation
- FastAPI imports & request models
- Git self-update & relaunch env
- README feature & usage docs
- Build version info & GPU probe
- Frontend app shell
- Preset management
- Storage, manifest & CUDA runtime records
- Variant selection & download guards
- Download, extract & verify
- Proxy core & server glue
- Release asset discovery & variants
- Changelog
- Release API parsing
- Security policy
- Models page
- Metrics collection & GPU sampling
- Service worker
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
- Folder browse & path validation
- Spec settings & technique modules
- _rmtree_async
- Contributing guide
- Code of conduct
- Release fetch & cache refresh
- SlowRequestLogger
- Model browser scanner
- Update-checker thread
- Panel token gate
- Quick start docs
- Frontend API client
- Panel security middleware
- Pull request template

## God Nodes (most connected - your core abstractions)
1. `create_app()` - 86 edges
2. `Gotchas` - 85 edges
3. `LaunchSettings` - 80 edges
4. `LlamaServerManager` - 55 edges
5. `FlagContext` - 54 edges
6. `SpecSettings` - 26 edges
7. `run_tray()` - 21 edges
8. `AnalyticsStore` - 19 edges
9. `Technique` - 19 edges
10. `AppConfig` - 18 edges

## Surprising Connections (you probably didn't know these)
- `Gotchas` --references--> `LiveLogStats`  [INFERRED]
  AGENTS.md → backend/analytics.py
- `Gotchas` --references--> `PrintTimingTracker`  [INFERRED]
  AGENTS.md → backend/analytics.py
- `Gotchas` --references--> `LlamaServerManager`  [INFERRED]
  AGENTS.md → backend/process.py
- `Gotchas` --references--> `SpecSettings`  [INFERRED]
  AGENTS.md → backend/schema.py
- `Gotchas` --references--> `PanelTokenGate`  [INFERRED]
  AGENTS.md → backend/main.py

## Import Cycles
- None detected.

## Communities (48 total, 16 thin omitted)

### Community 0 - "Tray launcher & startup"
Cohesion: 0.06
Nodes (43): AppConfig, load_config(), set_restart_hook(), set_linger_server(), acquire_single_instance(), apply_state(), _apply_ui_now(), _bootstrap_failure() (+35 more)

### Community 1 - "FastAPI app & endpoints"
Cohesion: 0.05
Nodes (49): LlamaBackendPending, save_config(), parse_help(), create_app(), analytics_models(), analytics_summary(), analytics_timeseries(), backend_apply() (+41 more)

### Community 2 - "Analytics store (SQLite)"
Cohesion: 0.05
Nodes (15): AnalyticsStore, _avg(), _bucket_bounds(), _bucket_label(), _bucket_next(), _bucket_sequence(), _default_bucket(), _f() (+7 more)

### Community 4 - "CLI flag translation"
Cohesion: 0.07
Nodes (62): Repo layout, build_args(), _canon_flag(), _flag_name(), FlagContext, _is_flag(), _ngram_flags(), _r_alias() (+54 more)

### Community 5 - "FastAPI imports & request models"
Cohesion: 0.10
Nodes (5): _host_without_port(), _model_from_args(), PresetRequest, _split_host_port(), StartRequest

### Community 6 - "Git self-update & relaunch env"
Cohesion: 0.13
Nodes (19): no_window_kwargs(), onefile_relaunch_env(), apply_update(), check(), _check_now(), consume_update_result(), current_version(), _dirty_lines() (+11 more)

### Community 7 - "README feature & usage docs"
Cohesion: 0.14
Nodes (14): Changelog, Configure, Contents, Contributing, Diagnostics, Features, Features at a glance, License (+6 more)

### Community 8 - "Build version info & GPU probe"
Cohesion: 0.17
Nodes (6): BuildInfo, parse_devices(), probe_gpu(), provenance(), run_version(), spawn_argv()

### Community 9 - "Frontend app shell"
Cohesion: 0.10
Nodes (31): appendLogLine(), applyState(), autoscrollEl, badge, btnCollapse, btnRestart, btnSidebar, btnStart (+23 more)

### Community 10 - "Preset management"
Cohesion: 0.23
Nodes (3): _now(), PresetStore, Preset

### Community 11 - "Storage, manifest & CUDA runtime records"
Cohesion: 0.12
Nodes (9): cuda_lib_patterns(), free_bytes(), missing_cuda_dlls(), panel_download_path(), prune(), read_manifest(), record_cuda_runtime(), resolve_storage() (+1 more)

### Community 12 - "Variant selection & download guards"
Cohesion: 0.15
Nodes (6): cleanup_partials(), cuda_major_for_driver(), _is_panel_download(), is_valid_tag(), pick_suggested_variant(), _ver_tuple()

### Community 13 - "Download, extract & verify"
Cohesion: 0.17
Nodes (6): download_file(), extract_archive(), local_builds(), server_exe_name(), UpdateError, verify_build()

### Community 14 - "Proxy core & server glue"
Cohesion: 0.11
Nodes (7): Gotchas, check_due(), is_valid_variant(), _CacheAwareStaticFiles, ProxyOffline, ServerProxy, body_iter()

### Community 15 - "Release asset discovery & variants"
Cohesion: 0.14
Nodes (10): cached_variants(), companion_supported(), find_asset(), find_companion_asset(), local_arch(), local_platform(), nvidia_driver_version(), release_assets() (+2 more)

### Community 16 - "Changelog"
Cohesion: 0.17
Nodes (12): [0.1.0] - 2026-11-16, Added — models & paths, Added — monitoring & analytics, Added — panel access control, Added — presets & launch translation, Added — process control, Added — proxy & generation parameters, Added — speculative decoding (+4 more)

### Community 17 - "Release API parsing"
Cohesion: 0.22
Nodes (6): _backend_label(), _fetch_releases_network(), parse_build_asset(), parse_cudart_asset(), _parse_rest(), _variant_id()

### Community 18 - "Security policy"
Cohesion: 0.24
Nodes (6): Not considered vulnerabilities, Privacy of reports, Reporting a vulnerability, Security Policy, Supported versions, Trust model — read this first

### Community 20 - "Metrics collection & GPU sampling"
Cohesion: 0.05
Nodes (15): _parse_help_output(), CpuSensors, _find_any(), MetricsCollector, nvidia_smi_cached(), parse_prometheus(), run_nvidia_smi(), _to_float() (+7 more)

### Community 29 - "Settings page"
Cohesion: 0.40
Nodes (4): Browse, PATH_FIELDS, PathHints, Settings

### Community 32 - "Docs & contributor conventions"
Cohesion: 0.15
Nodes (12): Code conventions, Code graph (graphify), Commands, Context resilience (compaction), Deliberate choices — don't "improve" them, Development phases, Git workflow, GitHub Issues (`gh` CLI, authenticated as `Leo00703`) (+4 more)

### Community 33 - "Implementation Plan (requirements doc)"
Cohesion: 0.08
Nodes (25): 1. Ruolo e obiettivo, 2. Contesto hardware (ambiente reale in cui girerà), 3. Stack tecnologico richiesto, 4.10 Analytics e storico, 4.10 Analytics e storico d'uso, 4.11 Stima costo energetico, 4.1 Gestione del processo server, 4.2 Monitoraggio risorse in tempo reale (+17 more)

### Community 34 - "Folder browse & path validation"
Cohesion: 0.06
Nodes (25): browse_directory(), _count_gguf(), _is_dir(), _parent_of(), _res(), _start_dir(), _validate_exe(), _validate_models_root() (+17 more)

### Community 35 - "Spec settings & technique modules"
Cohesion: 0.06
Nodes (8): NgramLookupSettings, NgramModSettings, SpecSettings, Technique, _DFlash2, _DFlash, _DSpark, _LiliCorr

### Community 37 - "Contributing guide"
Cohesion: 0.25
Nodes (7): Bug reports, Contributing to llama-monitor, Deliberate choices — don't "improve" them, Feature requests, How to help (in order of value per unit of effort), Privacy — never introduce user-identifying data, Pull requests

### Community 38 - "Code of conduct"
Cohesion: 0.29
Nodes (6): Attribution, Contributor Covenant Code of Conduct, Enforcement, Our pledge, Our standards, Scope

### Community 39 - "Release fetch & cache refresh"
Cohesion: 0.40
Nodes (4): fetch_releases(), _kick_background_refresh(), _bg(), _spawn()

### Community 41 - "Model browser scanner"
Cohesion: 0.20
Nodes (5): models_list(), _iter_files(), walk(), list_models(), _scan()

### Community 44 - "Quick start docs"
Cohesion: 0.67
Nodes (3): Any OS — from source, Quick start, Windows — the tray exe

### Community 45 - "Frontend API client"
Cohesion: 0.48
Nodes (6): API, authHeaders(), panelToken(), parseBody(), request(), unauthorizedError()

### Community 49 - "Panel security middleware"
Cohesion: 0.24
Nodes (4): get_config(), _is_loopback_host(), PanelRequestGuard, _protected_path()

### Community 51 - "Pull request template"
Cohesion: 0.50
Nodes (3): Verified how, What, Why

## Knowledge Gaps
- **16 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Gotchas` connect `Proxy core & server glue` to `Tray launcher & startup`, `FastAPI app & endpoints`, `Analytics store (SQLite)`, `llama-server process manager`, `CLI flag translation`, `FastAPI imports & request models`, `Git self-update & relaunch env`, `Build version info & GPU probe`, `Frontend app shell`, `Storage, manifest & CUDA runtime records`, `Variant selection & download guards`, `Download, extract & verify`, `Release asset discovery & variants`, `Release API parsing`, `Metrics collection & GPU sampling`, `Docs & contributor conventions`, `Folder browse & path validation`, `Spec settings & technique modules`, `Update-checker thread`, `Panel token gate`, `Frontend API client`, `Panel security middleware`?**
  _High betweenness centrality (0.353) - this node is a cross-community bridge._
- **Are the 9 inferred relationships involving `create_app()` (e.g. with `Gotchas` and `.latest_record()`) actually correct?**
  _`create_app()` has 9 INFERRED edges - model-reasoned connections that need verification._
- **Should `Tray launcher & startup` be split into smaller, more focused modules?**
  _Cohesion score 0.05516431924882629 - nodes in this community are weakly interconnected._
- **Why does `create_app()` connect `FastAPI app & endpoints` to `Tray launcher & startup`, `Analytics store (SQLite)`, `Folder browse & path validation`, `CLI flag translation`, `FastAPI imports & request models`, `llama-server process manager`, `Model browser scanner`, `Preset management`, `Proxy core & server glue`, `Panel security middleware`, `Metrics collection & GPU sampling`?**
  _High betweenness centrality (0.172) - this node is a cross-community bridge._
- **Are the 84 inferred relationships involving `Gotchas` (e.g. with `_bucket_bounds()` and `_bucket_next()`) actually correct?**
  _`Gotchas` has 84 INFERRED edges - model-reasoned connections that need verification._
- **Should `FastAPI app & endpoints` be split into smaller, more focused modules?**
  _Cohesion score 0.0505175983436853 - nodes in this community are weakly interconnected._
- **Why does `LlamaServerManager` connect `llama-server process manager` to `FastAPI app & endpoints`, `Analytics store (SQLite)`, `FastAPI imports & request models`, `Update-checker thread`, `Proxy core & server glue`, `Metrics collection & GPU sampling`?**
  _High betweenness centrality (0.110) - this node is a cross-community bridge._