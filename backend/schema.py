"""Semantic data models: presets, launch settings, speculative decoding.

Presets are stored as structured semantic settings, never as raw CLI
strings (plan 4.3). The translation to real flags lives in flags.py.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

# --spec-type values (from llama-server --help, kept in sync manually)
SPEC_TYPES = [
    "none",
    "draft-simple",
    "draft-eagle3",
    "draft-mtp",
    "draft-dflash",
    "draft-dspark",
    "draft-dflash2",
    "draft-lilicorr",
    "ngram-simple",
    "ngram-map-k",
    "ngram-map-k4v",
    "ngram-mod",
    "ngram-cache",
]

# draft-model types: all share ONE draft context, so at most one per launch
DRAFT_TYPES = (
    "draft-simple",
    "draft-eagle3",
    "draft-mtp",
    "draft-dflash",
    "draft-dspark",
    "draft-dflash2",
    "draft-lilicorr",
)
# ngram types (stateless lookup tables; no drafter needed). Order = the
# server's fixed speculator priority (ngram-simple is tried first, ...).
NGRAM_TYPES = (
    "ngram-simple",
    "ngram-map-k",
    "ngram-map-k4v",
    "ngram-mod",
    "ngram-cache",
)


class NgramLookupSettings(BaseModel):
    """ngram-simple / ngram-map-k / ngram-map-k4v params
    (--spec-ngram-*-size-n, -size-m, -min-hits). Defaults = server defaults."""

    size_n: int = 12
    size_m: int = 48
    min_hits: int = 1


class NgramModSettings(BaseModel):
    """ngram-mod params (--spec-ngram-mod-n-match, -n-min, -n-max).
    Defaults = server defaults."""

    n_match: int = 24
    n_min: int = 48
    n_max: int = 64


class SpecSettings(BaseModel):
    # --spec-type: comma-separated list (issue #55). At most one draft-model
    # type (draft-*) plus any number of ngram types. The server tries the
    # impls in fixed priority order (all ngram types first, then the draft
    # type) — the first to produce a draft wins that step, so ngram acts as
    # the fast path and the draft model as fallback. Stored in canonical
    # order: draft type first, then ngram types in server priority order.
    spec_type: str = "none"
    draft_model: str = ""  # path relative to models_root
    draft_n_max: int = 3
    draft_n_min: int = 0
    # DFlash family: min acceptance confidence for block truncation
    # (--spec-draft-p-min); 0 = off. Emitted for the DFlash-family types
    # (draft-dflash / draft-dspark / draft-dflash2 / draft-lilicorr — each
    # honours the generic early-stop with its own head's probability).
    draft_conf_min: float = 0.0
    # Draft-model resource controls (#190) — only emitted when a draft-model
    # type is enabled; "" / 0 = unset (the server default applies). These are
    # the knobs that control the draft's VRAM footprint.
    draft_ngl: str = ""  # int | "auto" | "all"  (--spec-draft-ngl)
    draft_device: str = ""  # comma-separated device list (--spec-draft-device)
    # KV cache types for the draft context; "" = server default (f16)
    draft_cache_type_k: str = ""  # (--spec-draft-type-k)
    draft_cache_type_v: str = ""  # (--spec-draft-type-v)
    draft_sampling: Literal["", "greedy", "probabilistic"] = ""  # (--spec-draft-sampling)
    draft_n_ubatch: int = Field(0, ge=0)  # 0 = same as -ub (--spec-draft-n-ubatch)

    @field_validator("draft_ngl")
    @classmethod
    def _draft_ngl_ok(cls, v: str) -> str:
        v = (v or "").strip()
        if v and v not in ("auto", "all") and not v.isdigit():
            raise ValueError(
                "spec.draft_ngl must be an integer, 'auto' or 'all' (empty = unset)"
            )
        return v
    ngram_simple: NgramLookupSettings = Field(default_factory=NgramLookupSettings)
    ngram_map_k: NgramLookupSettings = Field(default_factory=NgramLookupSettings)
    ngram_map_k4v: NgramLookupSettings = Field(default_factory=NgramLookupSettings)
    ngram_mod: NgramModSettings = Field(default_factory=NgramModSettings)

    @field_validator("spec_type")
    @classmethod
    def _normalize_spec_type(cls, v: str) -> str:
        parts = [t.strip() for t in v.split(",") if t.strip()]
        if not parts:
            return "none"
        for t in parts:
            if t not in SPEC_TYPES:
                raise ValueError(
                    f"unknown --spec-type value '{t}' (valid: {', '.join(SPEC_TYPES)})"
                )
        if "none" in parts:
            return "none"
        seen: set[str] = set()
        uniq: list[str] = []
        for t in parts:
            if t not in seen:
                seen.add(t)
                uniq.append(t)
        drafts = [t for t in uniq if t in DRAFT_TYPES]
        if len(drafts) > 1:
            raise ValueError(
                "only one draft-model spec type is allowed per launch "
                f"(got: {', '.join(drafts)}) — pick one"
            )
        ngrams = [t for t in NGRAM_TYPES if t in uniq]
        return ",".join(drafts + ngrams) if (drafts or ngrams) else "none"

    @property
    def types(self) -> list[str]:
        """The enabled speculator types (empty for "none")."""
        return [] if self.spec_type == "none" else self.spec_type.split(",")

    @property
    def draft_type(self) -> str | None:
        """The enabled draft-model type, or None (ngram-only / off)."""
        for t in self.types:
            if t in DRAFT_TYPES:
                return t
        return None

    @property
    def ngram_types(self) -> list[str]:
        return [t for t in self.types if t in NGRAM_TYPES]

    @property
    def has_draft(self) -> bool:
        return self.draft_type is not None


class LaunchSettings(BaseModel):
    """Server launch parameters (plan 4.8). All model-related paths are
    relative to models_root (plan 4.5)."""

    # model & memory
    model: str = ""
    alias: str = ""
    mmproj: str = ""
    # router / multi-model server mode (#196 phase 1, #208): one llama-server
    # hosting many models, routing each request by its "model" field. Router
    # mode = models_dir or models_preset set; -m/--model is then unused
    # (mutually exclusive — validate_settings enforces it).
    models_dir: str = ""  # --models-dir: directory of models
    models_preset: str = ""  # --models-preset: INI file of model presets
    models_max: int = Field(4, ge=0)  # --models-max (0 = unlimited)
    # MiB of device memory kept free per device (LRU-unload until a new
    # model fits); 0 = off (the server default)
    models_memory_margin: int = Field(0, ge=0)  # --models-memory-margin
    models_autoload: bool = True  # False → --no-models-autoload
    # LoRA adapters (#197) — resolved against models_root like model/mmproj.
    # Per-adapter scaling (--lora-scaled FNAME:SCALE) is deliberately not a
    # field: the colon is ambiguous with Windows drive letters — use
    # extra_flags for scaling.
    lora: list[str] = Field(default_factory=list)
    lora_init_without_apply: bool = False  # --lora-init-without-apply
    context_size: int = 0  # 0 = the model's native context (-c omitted; #188)
    n_gpu_layers: int = 99
    n_cpu_moe: int = 0
    # MoE / dense CPU offload + expert cache (#191). The cache only matters
    # when the experts stay in host memory (--cpu-moe / --n-cpu-moe /
    # --override-tensor) — see upstream docs/moe-cache.md (RFC #24528).
    cpu_moe: bool = False  # --cpu-moe: keep ALL MoE weights in CPU
    n_cpu_ffn: int = 0  # --n-cpu-ffn: dense FFN of the first N layers in CPU
    moe_cache_mib: int = Field(0, ge=0)  # --moe-cache-mib (0 = disabled)
    moe_cache_cpu_share: float = Field(0.0, ge=0.0, le=1.0)  # --moe-cache-cpu-share
    moe_cache_fit: bool = False  # --moe-cache-fit: server picks the unset MoE cache args (#204)
    override_tensors: list[str] = Field(default_factory=list)
    cache_type_k: str = "f16"
    cache_type_v: str = "f16"
    # Literal sets mirror the Settings page selects (#121): bad values are
    # rejected at save/API time instead of reaching llama-server's parser
    flash_attn: Literal["auto", "on", "off"] = "auto"
    # "auto" is the current llama.cpp default (mmap unless the device does
    # not support it) — offered since #184, but the panel default stays the
    # historic explicit "mmap" so saved AND new presets keep their behavior
    load_mode: Literal["auto", "mmap", "none", "mlock", "mmap+mlock", "dio"] = "mmap"
    # --lazy-mode (#184): where the huge lookup tensors of n-gram/PLE models
    # (Qwen3.8-Flash-Next & co — per-layer embedding tables, tens of GB)
    # live. "auto" = the server default (lazy-load tensors > 4 GiB) and emits
    # no flag; "on" = always read them from disk on demand (they are mmap'ed
    # regardless of load_mode, so `-lm none -lzm on` keeps the model weights
    # in RAM while the tables stay on SSD); "off" = keep them fully resident.
    lazy_mode: Literal["auto", "on", "off"] = "auto"

    # multi-GPU
    tensor_split: list[int] = Field(default_factory=list)
    main_gpu: int = 0
    split_mode: Literal["layer", "none", "row"] = "layer"

    # CPU & batching
    threads: int = 0  # 0 = auto
    threads_batch: int = 0  # 0 = same as threads
    batch_size: int = 2048
    micro_batch: int = 512
    cache_reuse: int = 0  # 0 = off
    # Prompt cache family (#206): cache_ram caps the RAM prompt cache (server
    # default 8192 MiB); -1 = omit, 0 = disable. The disk cache stores prompt
    # tokens on disk and requires the RAM cache.
    cache_ram: int = Field(-1, ge=-1)
    cache_idle_slots: bool = True  # False → --no-cache-idle-slots
    cache_disk: str = ""  # --cache-disk: disk prompt cache directory
    cache_disk_max_mib: int = 0  # 0 = omit (server default: no limit)
    cache_disk_min_tokens: int = 0  # 0 = omit (server default 1024)

    # speculative decoding
    spec: SpecSettings = Field(default_factory=SpecSettings)

    # concurrency (parallel slots / continuous batching / unified KV).
    # "auto" = emit no flag, the server default applies (slots sized by
    # free memory, typically 2-4; unified KV enabled when slots is auto)
    slots: int = -1  # -1 = auto
    cont_batching: str = "auto"  # auto | on | off
    kv_unified: str = "auto"  # auto | on | off
    kv_unified_preempt: bool = True  # False → --no-kv-unified-preempt (requires unified KV; #205)

    # network & observability
    # 127.0.0.1 = llama.cpp's own default (#92): reach the server through
    # the panel proxy; set 0.0.0.0 here on purpose to expose inference on
    # the LAN directly
    host: str = "127.0.0.1"
    # 9931 = llama.cpp's default server port since b11521 (was 8080; #187) —
    # the default for NEW presets only; saved presets keep their stored port.
    port: int = Field(9931, ge=1, le=65535)
    api_key: str = ""
    jinja: bool = True
    prompt_hints: bool = True  # False → --prompt-hints off (#207)
    chat_input_special: bool = True  # False → --no-chat-input-special (#207)
    reasoning_preserve: bool = False
    # reasoning / thinking controls (#193) — launch-level server defaults;
    # "auto" / "" / -1 = unset (the server default applies, no flag emitted).
    # Per-request overrides live in the generation dict (Generation page).
    reasoning: Literal["auto", "on", "off"] = "auto"  # --reasoning
    reasoning_effort: Literal["", "default", "minimal", "low", "medium",
                              "high", "xhigh", "max"] = ""  # --reasoning-effort
    reasoning_budget: int = Field(-1, ge=-1)  # --reasoning-budget; 0 = immediate end
    reasoning_budget_message: str = ""  # --reasoning-budget-message
    reasoning_format: Literal["", "none", "deepseek",
                              "deepseek-legacy"] = ""  # --reasoning-format
    # merge_qkv / graph_reuse removed (#120): --merge-qkv / -gr exist in no
    # current llama.cpp (master + b11304 arg.cpp verified) — the toggles
    # could only ever be dropped-with-warning or crash the launch.
    fit: bool = False
    # --fit tuning (#192) — only meaningful with --fit on; 0 / empty = unset
    # (server defaults: fit-ctx 4096, fit-target 1024 per device)
    fit_ctx: int = Field(0, ge=0)
    fit_target: list[int] = Field(default_factory=list)
    extra_flags: str = ""
    # master switch for the extra_flags box: false keeps the saved text but
    # emits nothing (flags._r_extra) — toggling is non-destructive
    apply_extra_flags: bool = True

    # generation defaults (plan 4.9) — injected per-request via the proxy,
    # saved here only for convenience as preset defaults
    generation: dict[str, Any] = Field(default_factory=dict)


class Preset(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = "New preset"
    launch: LaunchSettings = Field(default_factory=LaunchSettings)
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)

    def summary(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "model": self.launch.model,
            "alias": self.launch.alias,
            "context_size": self.launch.context_size,
            "n_gpu_layers": self.launch.n_gpu_layers,
            "spec_type": self.launch.spec.spec_type,
            # shown in the card's spec chip as a suffix on the draft type
            # (draft-mtp -> draft-mtp-3); ngram-only presets don't use it
            "draft_n_max": self.launch.spec.draft_n_max,
            # shown as the card's KV chip (KV f16 / KV q8_0 / KV q8_0/f16)
            "cache_type_k": self.launch.cache_type_k,
            "cache_type_v": self.launch.cache_type_v,
            "port": self.launch.port,
            "updated_at": self.updated_at,
        }
