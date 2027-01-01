# llama-monitor

A web control panel for a local [`llama-server`](https://github.com/ggml-org/llama.cpp) (llama.cpp)
instance — start it, tune it, watch it and keep it updated, all from a browser.
Run it on the same machine as the server and open it from that machine, over
the LAN, or over Tailscale: everything happens without touching the command
line.

[![License](https://img.shields.io/github/license/Leo00703/llama-monitor)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](#requirements)
[![Windows / Linux / macOS](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)](#requirements)
[![Release](https://img.shields.io/github/v/release/Leo00703/llama-monitor?label=release)](https://github.com/Leo00703/llama-monitor/releases)
[![Build tray exe](https://img.shields.io/github/actions/workflow/status/Leo00703/llama-monitor/build-exe.yml?branch=main&label=tray%20exe)](https://github.com/Leo00703/llama-monitor/actions/workflows/build-exe.yml)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-f65e00)](CONTRIBUTING.md)

![Dashboard](docs/llama-monitor-desktop.png)

*The dashboard — server controls with the Router section unfolded (model
rows with live status, download form) and live resource cards (CPU / RAM /
per-GPU) with the inference card below.*

<img src="docs/llama-monitor-mobile.png" width="320" alt="Mobile view">

*The same panel on a phone — fully responsive, installable as a PWA. The
Router section stays folded here: one tap unfolds it and the choice is
remembered.*

## Features at a glance

- **Server control from the browser** — start / stop / restart `llama-server`
  with live log streaming and a copy button that makes the launch command
  paste-ready for your shell
- **Semantic presets** — launch settings translated to real `llama-server`
  flags and validated against the installed build
- **Router mode** — a preset can point at a directory of models or an INI of
  model presets (`--models-dir` / `--models-preset`, plus `--models-max`,
  `--models-memory-margin` and autoload): one `llama-server` then hosts many
  models and routes each request by its `model` field. While a router server
  runs, the Server card grows a collapsible **Router** section — every model
  with its status (loaded / loading / sleeping / downloading / incomplete),
  memory measurements, Load / Unload / Pause / Resume / Delete actions and a
  download form for new HF models (`repo:QUANT`); statuses and download
  progress update live from the server's event stream. It starts collapsed —
  the head keeps the live summary, one click unfolds it (remembered) — and
  the tray status row reads `router · N loaded` (#196)
- **Speculative decoding** — MTP, DFlash, DSpark, draft-simple, EAG-3, each
  combinable with any of five ngram fallbacks (no VRAM cost)
- **Live monitoring** — per-core CPU / RAM / per-GPU cards plus per-slot tok/s
  and context usage, taken from the server's own log lines
- **Analytics** — per-request tokens / speed / energy history in SQLite:
  charts, model breakdown, CSV export
- **OpenAI-compatible proxy** — point your clients at `/proxy/v1/...` (OpenAI
  chat/completions **and** the Responses API, plus the Anthropic-compatible
  `/proxy/v1/messages`); the panel injects your per-preset generation
  parameters into every request
- **Model browser** — recursive `.gguf` scan of your models folder with
  automatic mmproj (vision) detection
- **Built-in updaters** — the panel self-updates in one click, and llama.cpp
  builds update from the official releases (variant picker, CUDA runtime DLLs
  included)
- **Runs your way** — a single-file Windows tray `.exe` / macOS menu bar
  app, or the config-aware `python -m backend` launcher on Windows / Linux /
  macOS; installable PWA for phone and tablet

## Quick start

### Windows — the tray exe

```bash
git clone https://github.com/Leo00703/llama-monitor
cd llama-monitor
```

Then double-click `llama-monitor.exe` (or run `.\llama-monitor.exe` from
PowerShell in that folder). **Or, without cloning** — download the latest
`llama-monitor.exe` from [Releases](https://github.com/Leo00703/llama-monitor/releases/latest)
and run it directly.

The exe is self-contained (no Python install needed): a tray icon appears —
open `http://127.0.0.1:8000` in a browser, or use the tray menu's **Open
panel**. First run: SmartScreen may warn about the unsigned build
(*More info → Run anyway*). Re-running the exe while it is open just focuses
the running panel.

### Any OS — from source

```bash
git clone https://github.com/Leo00703/llama-monitor
cd llama-monitor
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m backend
```

Then open `http://127.0.0.1:8000` (or `https://…` when TLS is configured)
and, under **Settings**, point `llama_server_exe` at your `llama-server`
binary. The launcher reads `panel.host`, `panel.port`, and the TLS pair from
the saved configuration. The tray verifies HTTPS certificates with the system
CA by default. For a private CA or a self-signed certificate, set
`LLAMA_MONITOR_TLS_CA` to the PEM CA/certificate bundle before starting the
tray; this is an explicit trust opt-in, not a disabled verification mode.
Token-bearing tray requests do not use environment proxies, and non-loopback
plaintext requests are refused before any credentials are sent. The browser
still needs to trust the certificate separately.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Configure](#configure)
- [Run](#run)
  - [Diagnostics](#diagnostics)
- [Tray launcher (Windows + macOS)](#tray-launcher-windows--macos)
- [Project layout](#project-layout)
- [Contributing](#contributing)
- [Design guidelines](DESIGN_GUIDELINES.md)
- [Security](#security)
- [Changelog](#changelog)
- [License](#license)

## Features

- **Process control** — start / stop / restart `llama-server` as a child process,
  with live stdout/stderr streaming in a terminal panel. The dashboard also
  previews the exact launch command for the selected preset; a copy button
  puts it on the clipboard one flag per line — paste-ready as a single pending
  command for cmd, PowerShell, or bash (a small shell selector picks the
  line-continuation character) — so the same setup can be started from a
  terminal. While a server is up, a **Chat UI** button opens the built-in
  llama.cpp chat (Llama Chat, served at the server's root URL on recent
  builds) in a new tab — hidden when the server is stopped or was launched
  with `--no-ui`.
- **Presets** — full CRUD on launch configurations, stored as *semantic*
  settings (never raw CLI strings). The dashboard's preset dropdown switches
  the **active** preset live and persists it — the tray's Start server uses it
  for new launches. A running server keeps its own launch snapshot; an adopted
  external server uses validated actual argv and never inherits this preset's
  credentials. A translation layer converts
  them to real
  `llama-server` flags at launch time, and validates them against the actually
  installed version via `llama-server --help` — unknown flags are reported as
  warnings instead of blocking the start. Speculative decoding is organized
  per technique (MTP, DFlash, DFlash2, DSpark, LiliCorr, draft-simple,
  EAGLE-3), and any
  draft-model type can be **combined with any number of ngram fallbacks**
  (`ngram-simple`, `ngram-map-k`, `ngram-map-k4v`, `ngram-mod`,
  `ngram-cache`) — or the ngram fallbacks can run **on their own, with no
  drafter at all**. A combo is sent as a single comma-separated
  `--spec-type` list; on every decode step the server tries the ngram
  fallbacks first and falls back to the draft model (so ngram types are a
  cheap, stateless add-on that needs no extra VRAM). At most one draft-model
  type is allowed, since all of them share a single draft context. Each
  ngram type has its own tunable lookup parameters (size-n / size-m /
  min-hits, or n-match / n-min / n-max for `ngram-mod`), shown in the editor
  only when that type is checked. Types the installed build doesn't document
  are greyed out in the editor and blocked at launch with a clear message.
  The DFlash family offers four types since the
  [llama.cpp #32016](https://github.com/ggml-org/llama.cpp/pull/32016)
  split: `draft-dflash` is the generic driver (it runs any DFlash-backbone
  draft with the driver of its head), while `draft-dspark` (Markov head),
  `draft-dflash2` (candidate selector) and `draft-lilicorr` (candidate
  scorer) must match the draft's head — on a mismatch, speculative decoding
  is not initialized. All four honour the per-block confidence early-stop
  (`--spec-draft-p-min`). DFlash2 drafts must be converted with the updated
  converter (GGUFs generated before 2026-08-27 need reconversion). MTP
  uses the target's built-in head, or
  an external MTP GGUF when a drafter model is set (for targets that ship
  no built-in head). Concurrency is per preset too:
  parallel slots (`-np`, **auto** by default), continuous batching
  and the unified KV buffer, each auto / on / off. Memory placement for
  models with huge n-gram / PLE lookup tables (e.g. Qwen3.8-Flash-Next) is
  a preset field as well: `--lazy-mode` keeps those tables on SSD and reads
  them on demand (auto / on / off — pair **on** with load mode **none** to
  keep the model weights in RAM while the tables stay on disk), and the
  load-mode select offers `auto`, the current llama.cpp default. Also
   available as preset fields: MoE offload + expert cache (`--cpu-moe`,
   `--n-cpu-ffn`, `--moe-cache-*`), auto-fit tuning (`--fit-ctx` /
   `--fit-target`), the prompt cache (`--cache-ram`, `--cache-idle-slots`,
   `--cache-disk*`), unified-KV preemption (`--kv-unified-preempt`) and the
   chat-behavior toggles (`--prompt-hints`, `--chat-input-special`),
   reasoning / thinking defaults (`--reasoning`,
   `--reasoning-effort`, `--reasoning-budget`, `--reasoning-format`), and
   LoRA adapters (`--lora`, `--lora-init-without-apply`, paths resolved
   against the models root and validated at launch).
- **Resource monitoring** — CPU (per-core), RAM, and one card per detected GPU
  (utilization, VRAM, temperature, power draw) via `nvidia-smi`; with no
  NVIDIA GPU in sight (Apple Silicon, AMD, CPU-only) the GPU cards are
  replaced by an explicit “No GPU detected” note.
  On Linux the CPU card also shows package temperature (sysfs thermal zones)
  and power draw (Intel RAPL / AMD hwmon), and CPU power joins the per-request
  energy estimate; Windows and macOS expose neither without admin/root, so
  the fields are hidden there.
  It also shows inference metrics (prompt/generation tok/s, per-slot context
  usage, draft acceptance for spec decode) sourced from the server's own log
  lines, with `/slots` and `/metrics` as fallbacks. The card also shows the running server's live slot count and turns orange when the active preset's parallel-slots setting differs (the server needs a restart to pick it up). The usage cards render as
  sparkline graphs (default) or big traffic-light bars — switchable live
  from **Settings** ("Dashboard usage display").
- **Generation parameters** — sampling / penalties / control fields that are
  *not* launch flags: they are injected into every proxied generation request
  — `/v1/chat/completions`, `/completion` and their aliases, the OpenAI
  Responses API (`/v1/responses`), and the Anthropic Messages API
  (`/v1/messages`, where the panel maps the field names the server's converter
  accepts and passes the rest through its `extra_params` channel) — so they
  can be changed at
  any time without restarting the server. Saved defaults are **per preset**:
  the Generation page edits the currently active preset's values (each preset
  keeps its own), and saving a preset from the Presets page never touches them.
- **Model browser** — recursive scan of `models_root` for `.gguf` files with
  size/sort, plus automatic mmproj (vision) projectors detection per model.
  The scan is cached for 60 s, so very large model folders stay fast and a
  just-downloaded model appears within a minute.
- **Path pickers** — every path field in **Settings** (llama-server exe,
  models root, TLS cert/key, llama.cpp download folder) has a **Browse**
  button: an in-app picker listing the panel host's filesystem (read-only —
  names only, never file contents; works from any device, unlike a native OS
  dialog). Typed/pasted paths are stored normalized (quotes from Explorer
  "Copy as path" / Finder "Copy Path", stray spaces and trailing separators
  are stripped — quoted pastes used to fail every existence check) and
  validated live on the field: the exe is probed with `--version` (works —
  llama.cpp bNNNNN), folder values count their `.gguf` files, the TLS pair
  is actually loaded — so mistakes surface as ok/warn/err hints instead of a
  Start failure.
- **Analytics** — per-request history (tokens, latency, energy estimate) in
  SQLite: summary cards, token/speed charts, model breakdown, a request
  table, and CSV export, all with a day/week/month/year/all range picker.
  Completed requests are kept indefinitely; failed-request counts older
  than ~13 months are pruned automatically.
- **PWA / installable app** — the panel is a progressive web app: install
  it from the browser (phone, tablet, desktop) to get a native app icon, a
  standalone window, and an offline shell (live data always comes from the
  network; only the UI is cached). Browsers allow installing only on a
  secure context, so for LAN / tailscale devices configure TLS in
  **Settings** (TLS certificate / key fields, off by default; required for
  non-loopback binding) — the panel then serves HTTPS and Android offers the
  install; on tailscale a
  `tailscale cert` (or `tailscale serve`) gives a fully trusted certificate.
  `localhost` (the desktop/tray case) is installable without TLS, and iOS
  can add the home-screen app even over plain http.
- **Panel access control** — the panel binds to `127.0.0.1` by default (new
  installs are local-only). To expose it over the LAN / Tailscale set
  `panel.host` to `0.0.0.0`, and in that case set a **Panel token** in
  Settings: with a token, every API, proxy and WebSocket request must carry
  it (the browser asks for it once), so the control panel — which can launch
  programs — is not an open door on your network. Binding a non-loopback
  address requires both TLS certificate and key; without a token the panel still
  loudly warns (panel log + Settings toast). Host and Origin headers are checked
  on every API, proxy and
  WebSocket request, so DNS rebinding, CSRF and cross-site log streaming are
  blocked even without a token (non-browser clients — curl, OpenAI SDKs — are
  unaffected). The running server's `--api-key`, read from its actual launch
  argv, follows the same rule: the proxy injects it only for local callers or
  token-authenticated remote ones — an
  open (no-token) LAN caller never sees your key and must send its own
  `Authorization` header. The panel's own health polls (`/metrics`, `/slots`,
  `/props`) carry the same key, so the dashboard stays live against a
  key-protected server — if the server rejects it, a banner says so instead
  of the cards just looking dead. `llama-server` itself now also binds to `127.0.0.1` by default —
  clients reach it through the panel proxy; expose it per-preset only if you
  want direct LAN access to inference.
- **Loading screen** — every open/reload first shows a branded loading
  screen (logo + progress bar) that fades out the moment the first state
  round-trip arrives; while each dataset is still pending (metrics,
  presets, server log) the cards show skeleton placeholders that are
  replaced in place, so data arriving causes no layout shift. If the host
  is unreachable the screen gives way to the offline error state instead of
  spinning forever.
- **Self-updating** — the panel checks the git remote in the background and
  offers a one-click **Update now** (bottom-right toast, also in Settings):
  it pulls the latest commits from the repo and restarts the app. The repo
  ships the code *and* the bundled tray exe (CI commits the latest
  `llama-monitor.exe` back to the repo root, so a plain `git pull` updates
  both). Fast-forward only — unpushed local commits, tracked changes, and (for
  deferred frozen-Windows updates) untracked or ignored files block the update
  with a clear message. The panel never hard-resets local work to recover an
  interrupted update; inspect `git status` and recover it manually first. A
  running model server is kept across the update (the restarted panel
  re-detects it), so inference is not interrupted. The first launch after an
  update can take a while — the
  relaunched tray exe re-extracts its bundle on start, and the panel
  reports the wait live (up to ~5 min).
- **llama.cpp build updater** — a separate Settings card keeps the
  *llama.cpp binary* current (independent of the panel's own self-update):
  it checks the official GitHub releases — **stable** (the pinned nightly of
  the latest stable release) or **nightly** — twice a day, downloads the
  chosen build to a local builds folder (next to the current build by
  default; optional auto-download), and verifies it by running its
  `--version`. **Update llama.cpp** then installs it in one step — stops the
  server first if it is running, swaps `llama_server_exe` to the new build,
  and offers to restart the current preset. Every downloaded build stays on
  disk (retention: current + previous), so the same picker is also the
  rollback path; the latest nightly is always listed in the picker (even in stable mode), and the channel / variant selects apply live (no Save round-trip). The **Build variant** picker is built from the release itself — whatever llama.cpp actually ships for *your* OS and CPU arch (Windows / Linux / macOS, x64 / arm64, CPU / Vulkan / CUDA / ROCm / OpenVINO / SYCL), so a toolkit rename on llama.cpp's side (CUDA 13.3 → 13.4) never breaks the updater. Custom / PR-branch builds are detected from the
  `--version` output and never touched — updates stay fully manual for them. Windows and Linux **CUDA** builds additionally fetch the NVIDIA runtime libraries (cublas, cublasLt, cudart) from a separate release asset — but only if the freshly extracted build can't see the GPU (`llama-server --list-devices`; a CUDA Toolkit already on the PATH makes the ~370 MB extra unnecessary) — and installs made before that can fetch them afterwards with **Repair CUDA DLLs**. If a running server loads a model but never reports a GPU offload, the dashboard warns that inference is silently running on the CPU.

## Requirements

- Python 3.10+ (tested on 3.11/3.14)
- Windows, Linux, or macOS (Apple Silicon)
- A `llama-server` binary (llama.cpp) on the same machine — **only needed to
  launch the server**; the panel, monitoring, model browser, and presets all
  work without it (Start/Restart just fail until the exe path is set)
- NVIDIA GPU driver providing `nvidia-smi` (optional — machines without an
  NVIDIA GPU, e.g. Apple Silicon, show a “No GPU detected” note in place of
  GPU cards; works on CPU-only machines too)

## Configure

All persistent data (config, presets, analytics history) lives in a stable
per-user directory **outside the repository**, so `git pull`, fresh clones,
`git clean`, or sync tools can never wipe it:

- Windows: `%APPDATA%\llama-monitor\`
- Linux/macOS: `~/.config/llama-monitor/` (or `$XDG_CONFIG_HOME/llama-monitor`)
- Override: set the `LLAMA_MONITOR_DATA` environment variable

On first start the config is seeded from `config.example.json` (or migrated
from a legacy in-repo `config.json` / `data/` if present). Edit it with the
in-app **Settings** page (which shows the data directory in use):

| Key | Meaning |
| --- | --- |
| `llama_server_exe` | Path to the `llama-server` executable (or a bare name found in `PATH`) |
| `models_root` | Root folder scanned for `.gguf` models; preset model paths are relative to it |
| `default_server_port` | Port assumed for external/ready checks when nothing else is known (default `9931` — llama.cpp's default server port since b11521; an adopted external server without `--port` gets its real port resolved from the socket table) |
| `panel.host` / `panel.port` | Bind address/port of the panel itself (default `127.0.0.1:8000` — local only; set `0.0.0.0` to reach it over the LAN / Tailscale; non-loopback binding requires the TLS pair below) |
| `panel.token` | Optional panel access token: when set, every API, proxy and WebSocket request must carry it (the browser asks once). Keep one set before binding a non-loopback address |
| `panel.tls_cert` / `panel.tls_key` | Optional PEM cert + key paths — serve the panel over HTTPS (needed for PWA installs over LAN/tailscale and required for non-loopback binding; empty = plain http for loopback) |
| `active_preset_id` | Preset currently selected for launches |
| `energy_price_eur_kwh` | € per kWh, used for the cost estimates on the Analytics page |
| `energy_overhead_w` | Constant idle-system wattage added to the GPU power estimate |
| `update_check_minutes` | Self-update background poll interval (0 disables the check) |
| `dashboard.usage_style` | Dashboard usage-card style: `graph` (sparklines) or `bar` (big traffic-light bars) |
| `llama_backend.channel` | Build channel: `stable` (pinned nightly of the latest stable release) or `nightly` |
| `llama_backend.variant` | Build flavor — the picker lists what the target build actually ships for your OS + CPU arch (`cpu`, `vulkan`, `cuda-<ver>`, `rocm-<ver>`, `openvino-<ver>`, `sycl`, …); the **Detect** button suggests one from `nvidia-smi` |
| `llama_backend.auto_download` | Download new builds automatically when a check finds them (installing always stays manual) |
| `llama_backend.storage_dir` | Folder for downloaded builds (default: a `llama-builds`-style sibling of the current build) |
| `llama_backend.expected_sha256` | Optional sha256 of the build archive to download: when set, a download whose digest differs is refused (advanced pin — without it the panel still checks every download against its declared size and the sha256 GitHub publishes for the asset, and records the digest in the build manifest) |

## Run

```bash
python -m backend
# Set panel.host / panel.port in Settings (or config.json) before launching.
# Non-loopback binding requires panel.tls_cert + panel.tls_key and uses HTTPS.
```

Then open `http://127.0.0.1:8000` (or the corresponding `https://` URL when
TLS is configured; use `https://<server-ip>:8000` for a public interface) in a
browser. Point your OpenAI-compatible clients at
`https://<server-ip>:8000/proxy/v1/...` when TLS is enabled (or `http://` for a
loopback/plaintext setup) to have generation parameters applied to every request
through the panel.
Both streaming and non-streaming requests mirror the server's real status
code and response headers (a rejected request is a real 4xx/5xx for the
client, not a 200), and failed generations are counted in Analytics.

> Note: the panel only manages `llama-server` processes it started itself.
> If a `llama-server` is already running on the port you try to use, the
> panel marks it as **external** and you can stop it from the panel (at
> startup it finds running `llama-server`s on any port). External proxy and
> monitoring details come from validated process argv; if they cannot be read
> or validated, the panel refuses upstream connections instead of guessing or
> borrowing preset credentials. Process identity is checked by creation time
> before stopping. Processes that are not `llama-server` are never touched:
> if the port is held by something else, the panel says so and refuses to stop
> it.

### Diagnostics

`tools/parallel-test.py` checks whether a `llama-server` really serves
concurrent chats — it reads the live slot count and fires N simultaneous
streaming requests, then reports **PARALLEL** or **SERIALIZED**. A server
started with an API key needs the same key for everything but `/health`:

```bash
python tools/parallel-test.py http://127.0.0.1:9931 2
python tools/parallel-test.py http://127.0.0.1:9931 2 --api-key YOUR_KEY
```

## Tray launcher (Windows + macOS)

Windows gets a single-file `.exe` and macOS a menu bar app (same `tray.py`,
pystray's Cocoa backend on darwin) that run the whole panel in the tray /
menu bar — no console, no browser tab needed for the panel itself. The icon
mirrors the server state (colored status dot + tooltip) and the menu has
**Open panel**, **Start / Stop / Restart server**, a **Start with preset**
submenu (switch the server to any preset), **Update…** and **Quit**. It polls
the panel every
2 s and re-reads the saved config each poll, so a rotated **panel token** is
picked up within seconds (a token-gated panel shows as its own error state
rather than a false "stopped"); the tray keeps polling the address the panel
bound at launch, so **panel host / port / TLS changes in Settings apply on the
next launch** of llama-monitor. After ~20 s of silence the icon reports
**panel unreachable — restart llama-monitor** with a notification. Start waits
up to 2 min for a cold model load; Stop follows the server's 10 s graceful +
5 s force-kill budget. The panel is embedded in
the same process (uvicorn in a daemon thread) on the configured
`panel.host:panel.port`, so OpenAI-compatible proxying works exactly as above.

- **Get it (Windows)** — the fastest way is the latest `llama-monitor.exe` from
  [Releases](https://github.com/Leo00703/llama-monitor/releases/latest). It is
  also tracked at the repo root (the latest CI build): `git clone` (or
  `git pull` / the in-app **Update now**) and run it. A fresh build is also
  uploaded as an artifact by the `Build Windows tray exe` GitHub Actions
  workflow on every push to `main` (or run the workflow manually).
- **Build locally** — `build_exe.bat` (creates/updates `.venv`, installs deps,
  runs a headless smoke test, then PyInstaller) produces
  `dist\llama-monitor.exe`; on macOS `./build_mac_app.sh` produces
  `dist/llama-monitor.app` (the CI `build-mac-app` job runs the same script
  on demand and uploads the `.app` as an artifact).
- **Run from source** — `python tray.py` on Windows **and macOS** (the macOS
  menu bar backend needs `pip install -r requirements-tray.txt`, which pulls
  pyobjc-framework-Cocoa on darwin); `--smoke` runs the headless self-test
  used by CI — it boots only the panel, so it also works in a venv with just
  `requirements.txt` installed; pystray/Pillow are tray-only.

On Linux the panel is run from source with `python -m backend` (see **Run**
above) — there is no tray launcher for that platform yet.

A single-instance lock (win32 mutex / flock on POSIX) prevents duplicate
panels: re-launching while one is already running opens the running instance's
dashboard in the default browser (if it is still starting up, it waits ~10 s,
then says so). A
log is written to `launcher.log` in the data directory.

If the `.exe` fails at startup before the tray icon appears (e.g. an
`ImportError` / `DLL load failed`), the launcher retries the native imports
for a few seconds — antivirus often locks the freshly self-extracted
`%TEMP%\_MEI*` files for a moment — and then, on a persistent failure, shows a
dialog and writes a diagnostic log (`llama-monitor-startup-error.log` next to
the exe, or `startup-error.log` in the data dir when run from source) listing
the DLLs actually found in the bundle. Re-running the exe, adding an antivirus
exclusion for the temp folder, or re-downloading the exe usually resolves it.
A genuinely missing Python package is not retried — the dialog names it
directly (a missing `pystray` / Pillow says `pip install -r
requirements-tray.txt` instead of blaming the antivirus).

## Project layout

```
backend/
  main.py        FastAPI app: REST API, WebSockets, static frontend
  __main__.py    config-aware source launcher (saved host/port/TLS)
  config.py      config loading/saving + user-data-dir resolution & legacy migration
  schema.py      Pydantic models for launch settings, specs, and API payloads
  process.py     llama-server child-process manager (state machine, log capture)
  flags.py       semantic settings -> CLI flags translation + --help validation
  spec/          speculative decoding: one module per draft-model technique
                 (mtp, dflash, dspark, draft-simple, eagle3) + registry;
                 ngram-* types are flag-only (no drafter / extra fields, #55)
  presets.py     preset CRUD (JSON files under <data-dir>/presets)
  metrics.py     CPU/RAM (psutil), GPU (nvidia-smi), inference metrics
  models.py      recursive .gguf browser + mmproj detection
  browse.py      single-level folder listing + path-field validation for the
                 Settings path pickers
  proxy.py       proxy to llama-server with per-endpoint settings injection
                  (chat/completions + aliases, /v1/responses, Anthropic /v1/messages)
  analytics.py   print_timing parser + SQLite request/energy history
  update.py      git self-update (fetch/ff-only pull of origin, version info)
  backend_update.py  llama.cpp build updater (release check, download, verify,
                     install/rollback, retention)
llama-monitor.exe    latest CI-built tray exe, tracked at the repo root so
                     `git pull` always ships it
config.example.json  template documenting every config key
frontend/
  index.html     single-page app (vanilla HTML/CSS/JS, no build step)
  css/style.css  llama.app dark design tokens (issue #20)
  js/            app shell (app.js), api/ui/metrics/backend/update helpers, pages/
                 (dashboard, generation, presets, models, analytics, settings)
  fonts/         bundled Geist Mono (woff2)
tray.py          Windows tray / macOS menu-bar launcher (embeds the panel,
                 --smoke self-test, --restarting handoff for the update relaunch)
graphify-out/    graphify knowledge graph of the codebase (graph.json +
                 GRAPH_REPORT.md + graph.html) — committed so AI agents can
                 query it; refresh with `graphify update .` after code changes
.pi/agent/skills/ graphify agent skill (project-scoped) — tells agents to
                 query the graph for codebase questions instead of re-reading
build_exe.bat    local PyInstaller build of dist\llama-monitor.exe
build_mac_app.sh local PyInstaller build of dist/llama-monitor.app (macOS)
requirements-tray.txt   extra deps for the tray launcher (pystray, Pillow,
                        pyinstaller; pyobjc-framework-Cocoa on macOS)
requirements.lock.txt   hash-pinned lock (uv, windows/cp312) — the CI build env
                        installs it with --require-hashes
assets/tray/     tray mark (PNG) + exe icon (ICO)
docs/            README screenshots
LICENSE          MIT
README.md / DESIGN_GUIDELINES.md / SECURITY.md / CONTRIBUTING.md /
                 CODE_OF_CONDUCT.md / CHANGELOG.md
                 product, design, trust model, contribution guide, conduct, versioned log
.github/ISSUE_TEMPLATE/  bug.yml, feature.yml, config.yml (blank issues off,
                       support/security links)
.github/dependabot.yml   version updates for requirements*.txt + workflow actions
.github/workflows/build-exe.yml   CI: smoke test + PyInstaller + artifact upload +
                     commit the refreshed exe back to the repo root
                       (actions SHA-pinned, hash-locked deps, write perms
                       scoped to the exe-refresh job)
```

Persistent data lives outside the repo (see Configure): config.json,
presets/, analytics.db under `%APPDATA%\llama-monitor` (Windows) or
`~/.config/llama-monitor` (Linux/macOS).

## Contributing

The project has a single maintainer and is developed *with* AI agents; work is
triaged from the GitHub Issues queue in order. The fastest ways to help, in
order of value per unit of effort:

1. **File a precise issue** — a bug with the triage checklist, or an idea in the
   goal/scope shape. A good issue is worth more than a quick PR.
2. **Send a small PR** — bug fixes are very welcome; for a larger feature, open
   an issue first and align on the goal.
3. **Improve the docs** — stale-claim fixes, screenshots, missing config keys.

Issue and PR templates live in [`.github/ISSUE_TEMPLATE`](.github/ISSUE_TEMPLATE),
and the full guide — triage checklist, commit style (`Fix:` / `Feat:` / `Docs:`),
the verification bar (no test framework, by design), and the deliberate-choices
list — lives in [`CONTRIBUTING.md`](CONTRIBUTING.md). The single source of truth
for layout, commands, conventions and hard-won gotchas is [`AGENTS.md`](AGENTS.md);
read it before a PR. For setup and "how do I…" questions, use
[Discussions](https://github.com/Leo00703/llama-monitor/discussions).

## Security

llama-monitor is a **single-user control panel for a `llama-server` on a machine
(or private network) you own** — it is local by default (`127.0.0.1`), can be
opt-in exposed over the LAN / Tailscale behind an optional panel **token**, and
checks Host / Origin headers even without one. It is **not** a public
multi-tenant service. The full trust model, supported versions, and the private
reporting path are in [`SECURITY.md`](SECURITY.md); please report vulnerabilities
privately via [GitHub Security Advisories](https://github.com/Leo00703/llama-monitor/security/advisories/new),
not as a public issue.

## Changelog

Notable changes are recorded in [`CHANGELOG.md`](CHANGELOG.md)
([Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
[semver](https://semver.org/)). The current release is
[v0.1.0](https://github.com/Leo00703/llama-monitor/releases/tag/v0.1.0).

## License

Released under the [MIT](LICENSE) license. By submitting a pull request you agree
that your contribution is licensed under MIT.
