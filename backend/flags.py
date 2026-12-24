"""Semantic settings -> llama-server CLI flags translation (plan 4.4).

The FLAG_RULES list below is the single source of truth mapping semantic
settings to real CLI flags. If llama.cpp ever renames a flag (as happened
with --no-mmap/--mlock becoming --load-mode), only the affected rule needs
to change — presets are untouched.

build_args() also cross-checks the produced flags against the actually
installed binary (via `llama-server --help`): flags the binary doesn't
know are dropped with a warning instead of blocking the launch.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .config import no_window_kwargs, spawn_argv
from .schema import LaunchSettings, SpecSettings
from .spec import get as get_spec_technique

# ---------------------------------------------------------------------------
# cross-field validation
# ---------------------------------------------------------------------------


def validate_settings(
    s: LaunchSettings,
    gpu_count: int = 0,
    models_root: Optional[Path] = None,
) -> tuple[list[str], list[str]]:
    """Return (warnings, errors). Errors block the launch, warnings don't."""
    warnings: list[str] = []
    errors: list[str] = []

    # router mode (#208): the server picks the model per request, so the
    # model path is unused — and mutually exclusive with the router sources
    router = bool(s.models_dir.strip() or s.models_preset.strip())
    if router:
        if s.model.strip():
            errors.append(
                "model path is set together with router mode (models_dir / "
                "models_preset) — the two are mutually exclusive"
            )
        if s.models_dir.strip() and not Path(s.models_dir).expanduser().is_dir():
            errors.append(
                f"models_dir is not a directory: {Path(s.models_dir).expanduser()}"
            )
        if s.models_preset.strip() and not Path(s.models_preset).expanduser().is_file():
            errors.append(
                f"models_preset file not found: {Path(s.models_preset).expanduser()}"
            )
    elif not s.model.strip():
        errors.append("model path is empty")

    if models_root is not None and not models_root.is_dir():
        warnings.append(f"models_root does not exist: {models_root}")

    def _check_model_file(label: str, raw: str) -> None:
        """Reject paths that llama-server cannot open (folder instead of .gguf)."""
        if not raw.strip():
            return
        p = Path(raw).expanduser()
        if not p.is_absolute():
            if models_root is None:
                return  # unresolvable relative path — skip the check
            p = models_root / p
        if p.is_dir():
            ggufs = sorted(f.name for f in p.glob("*.gguf")
                           if not f.name.lower().startswith("mmproj"))
            hint = f" — .gguf files inside: {', '.join(ggufs[:5])}" if ggufs else ""
            errors.append(f"{label} path is a directory, not a .gguf file: {p}{hint}")
        elif not p.exists():
            errors.append(f"{label} file not found: {p}")

    _check_model_file("model", s.model)
    if s.mmproj.strip():
        _check_model_file("mmproj", s.mmproj)  # (#121) same UX as the model check
    for adapter in s.lora:
        if adapter.strip():
            _check_model_file("LoRA adapter", adapter)  # (#197)
    if s.lora_init_without_apply and not any(a.strip() for a in s.lora):
        # (#197) the flag only decides WHEN adapters apply — with none
        # configured there is nothing to load and nothing to apply later
        warnings.append(
            "lora_init_without_apply is set but no LoRA adapters are configured "
            "(lora) — the flag has nothing to do"
        )
    if s.spec.has_draft:
        _check_model_file("drafter model", s.spec.draft_model)
    if s.spec.draft_model.strip() and not s.spec.has_draft:
        warnings.append(
            "spec.draft_model is set but no draft-model spec type is enabled "
            "(ngram-only) — it will be ignored"
        )

    # spec decoding validation (per-technique modules, backend/spec/)
    tech = get_spec_technique(s.spec.draft_type)
    if tech is not None:
        errors.extend(tech.validate(s))

    if gpu_count > 0 and s.tensor_split and len(s.tensor_split) != gpu_count:
        warnings.append(
            f"tensor-split has {len(s.tensor_split)} values but {gpu_count} GPUs were detected"
        )

    if gpu_count > 0 and s.main_gpu > 0 and s.main_gpu >= gpu_count:
        warnings.append(
            f"main-gpu {s.main_gpu} is out of range — only {gpu_count} GPU(s) "
            f"were detected (valid indices: 0..{gpu_count - 1}); the server "
            "will warn and ignore the flag"
        )

    if s.split_mode == "tensor":
        warnings.append(
            "split-mode 'tensor' is incompatible with quantized KV cache"
        )

    if ((s.moe_cache_mib > 0 or s.moe_cache_cpu_share > 0) and not s.moe_cache_fit
            and not (s.cpu_moe or s.n_cpu_moe > 0 or s.override_tensors)):
        # (#191) the expert cache holds the most-used experts of the MoE
        # weights kept in HOST memory — with everything on the GPU there is
        # nothing to cache and the flag just wastes the reservation
        warnings.append(
            "moe_cache_* is set but no MoE weights are kept in host memory "
            "(--cpu-moe / --n-cpu-moe / --override-tensor) — the expert cache "
            "has nothing to cache"
        )

    if s.cache_disk and s.cache_ram == 0:
        warnings.append(
            "--cache-disk requires the RAM prompt cache (--cache-ram) — with the "
            "RAM cache disabled the disk cache never fills"
        )

    return warnings, errors


# ---------------------------------------------------------------------------
# flag translation rules
# ---------------------------------------------------------------------------
# each builder returns the full argument tokens (flag + values) or None to skip.
# keep this list in sync with schema.LaunchSettings.


@dataclass
class FlagContext:
    models_root: Optional[Path] = None
    warnings: Optional[list[str]] = None  # filled during build
    # flag names the semantic rules emitted BEFORE extra_flags (#113) —
    # extra_flags is last in FLAG_RULES, so this set is complete by the
    # time the extra rule runs; used to keep panel-managed flags singular
    emitted: set[str] = field(default_factory=set)

    def resolve(self, rel: str) -> str:
        """Resolve a model-relative path against models_root."""
        rel = rel.strip()
        p = Path(rel).expanduser()
        if p.is_absolute():
            return str(p)
        if self.models_root is not None:
            return str(self.models_root / p)
        if self.warnings is not None:
            self.warnings.append(f"models_root not configured, using path as-is: {rel}")
        return rel


def _r_model(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.model.strip():
        return None
    return ["-m", c.resolve(s.model)]


# --- router / multi-model server mode (#196 phase 1, #208) ----------------
# every router flag is gated on router mode; the sources are user paths
# (absolute or ~), NOT models-root-relative like the model fields.

def _router_mode(s: LaunchSettings) -> bool:
    return bool(s.models_dir.strip() or s.models_preset.strip())


def _r_models_dir(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.models_dir.strip():
        return None
    return ["--models-dir", str(Path(s.models_dir).expanduser())]


def _r_models_preset(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.models_preset.strip():
        return None
    return ["--models-preset", str(Path(s.models_preset).expanduser())]


def _r_models_max(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # 4 = the server default: emitted only when changed
    if not _router_mode(s) or s.models_max == 4:
        return None
    return ["--models-max", str(s.models_max)]


def _r_models_memory_margin(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # 0 = off = the server default
    if not _router_mode(s) or s.models_memory_margin == 0:
        return None
    return ["--models-memory-margin", str(s.models_memory_margin)]


def _r_models_autoload(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # true = the server default
    if not _router_mode(s) or s.models_autoload:
        return None
    return ["--no-models-autoload"]


def _r_alias(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-a", s.alias] if s.alias.strip() else None


def _r_mmproj(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.mmproj.strip():
        return None
    return ["-mm", c.resolve(s.mmproj)]


def _r_lora(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # #197: --lora takes a comma-separated adapter list; each path resolves
    # against models_root like model/mmproj
    adapters = [a.strip() for a in s.lora if a.strip()]
    if not adapters:
        return None
    return ["--lora", ",".join(c.resolve(a) for a in adapters)]


def _r_lora_init_without_apply(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # one rule per flag keeps an old-build drop scoped
    return ["--lora-init-without-apply"] if s.lora_init_without_apply else None


def _r_ctx(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-c", str(s.context_size)] if s.context_size > 0 else None


def _r_ngl(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-ngl", str(s.n_gpu_layers)] if s.n_gpu_layers > 0 else None


def _r_ncmoe(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--n-cpu-moe", str(s.n_cpu_moe)] if s.n_cpu_moe > 0 else None


def _r_cpu_moe(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # #191: one rule per flag — build_args drops a whole rule when ANY of its
    # flags is unknown to the installed build, so single-flag rules keep an
    # old-build drop scoped to the one flag.
    return ["--cpu-moe"] if s.cpu_moe else None


def _r_n_cpu_ffn(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--n-cpu-ffn", str(s.n_cpu_ffn)] if s.n_cpu_ffn > 0 else None


def _r_moe_cache_mib(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--moe-cache-mib", str(s.moe_cache_mib)] if s.moe_cache_mib > 0 else None


def _r_moe_cache_cpu_share(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return (["--moe-cache-cpu-share", f"{s.moe_cache_cpu_share:.4g}"]
            if s.moe_cache_cpu_share > 0 else None)


def _r_moe_cache_fit(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--moe-cache-fit"] if s.moe_cache_fit else None


def _r_override(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.override_tensors:
        return None
    return ["--override-tensor", ",".join(s.override_tensors)]


def _r_ctk(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--cache-type-k", s.cache_type_k] if s.cache_type_k else None


def _r_ctv(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--cache-type-v", s.cache_type_v] if s.cache_type_v else None


def _r_fa(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-fa", s.flash_attn]


def _r_load(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--load-mode", s.load_mode]


def _r_lazy(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # "auto" = the server default (#184): emit nothing — same reason as
    # cont_batching/kv_unified, and a build without --lazy-mode would
    # otherwise get a drop-with-warning on EVERY launch of every preset.
    if s.lazy_mode == "auto":
        return None
    return ["--lazy-mode", s.lazy_mode]


def _r_split(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.tensor_split:
        return None
    return ["--tensor-split", ",".join(str(n) for n in s.tensor_split)]


def _r_main_gpu(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--main-gpu", str(s.main_gpu)] if s.main_gpu > 0 else None


def _r_split_mode(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--split-mode", s.split_mode]


def _r_threads(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-t", str(s.threads)] if s.threads > 0 else None


def _r_threads_batch(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-tb", str(s.threads_batch)] if s.threads_batch > 0 else None


def _r_batch(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # 0 is never a valid batch size (#135) — treat it like "unset" instead of
    # emitting -b 0, which kills the server at init.
    return ["-b", str(s.batch_size)] if s.batch_size > 0 else None


def _r_ubatch(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["-ub", str(s.micro_batch)] if s.micro_batch > 0 else None


def _r_cache_reuse(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--cache-reuse", str(s.cache_reuse)] if s.cache_reuse > 0 else None


def _r_cache_ram(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--cache-ram", str(s.cache_ram)] if s.cache_ram >= 0 else None


def _r_cache_idle_slots(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--no-cache-idle-slots"] if not s.cache_idle_slots else None


def _r_cache_disk(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--cache-disk", s.cache_disk] if s.cache_disk else None


def _r_cache_disk_max_mib(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return (["--cache-disk-max-size", str(s.cache_disk_max_mib)]
            if s.cache_disk_max_mib > 0 else None)


def _r_cache_disk_min_tokens(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return (["--cache-disk-min-tokens", str(s.cache_disk_min_tokens)]
            if s.cache_disk_min_tokens > 0 else None)


def _ngram_flags(spec: SpecSettings) -> list[str]:
    """Per-ngram-type params (issue #55). Emitted when the type is enabled;
    values default to the server's own defaults, so a plain enable adds no
    behavioural change. ngram-cache has no per-type params."""
    out: list[str] = []
    for t in spec.ngram_types:
        if t == "ngram-simple":
            p = spec.ngram_simple
            out += ["--spec-ngram-simple-size-n", str(p.size_n),
                    "--spec-ngram-simple-size-m", str(p.size_m),
                    "--spec-ngram-simple-min-hits", str(p.min_hits)]
        elif t == "ngram-map-k":
            p = spec.ngram_map_k
            out += ["--spec-ngram-map-k-size-n", str(p.size_n),
                    "--spec-ngram-map-k-size-m", str(p.size_m),
                    "--spec-ngram-map-k-min-hits", str(p.min_hits)]
        elif t == "ngram-map-k4v":
            p = spec.ngram_map_k4v
            out += ["--spec-ngram-map-k4v-size-n", str(p.size_n),
                    "--spec-ngram-map-k4v-size-m", str(p.size_m),
                    "--spec-ngram-map-k4v-min-hits", str(p.min_hits)]
        elif t == "ngram-mod":
            p = spec.ngram_mod
            out += ["--spec-ngram-mod-n-match", str(p.n_match),
                    "--spec-ngram-mod-n-min", str(p.n_min),
                    "--spec-ngram-mod-n-max", str(p.n_max)]
    return out


def _r_spec(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    """--spec-type (comma list, #55) plus draft-technique tokens (one module
    per draft-model technique, #17). The draft-model / n-max / n-min / p-min
    tokens only apply when a draft-model type is enabled; ngram types add
    their per-type params instead (they use no draft context)."""
    if s.spec.spec_type == "none":
        return None
    out = ["--spec-type", s.spec.spec_type]
    tech = get_spec_technique(s.spec.draft_type)
    if tech is not None:
        out.extend(tech.flags(s.spec, c.resolve))
    out.extend(_ngram_flags(s.spec))
    return out


def _r_draft_ngl(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # #190: draft-model resource controls — emitted only when a draft-model
    # type is enabled. One rule per flag on purpose: build_args drops a whole
    # rule when ANY of its flags is unknown to the installed build, so six
    # single-flag rules keep an old-build drop scoped to the one flag.
    v = s.spec.draft_ngl.strip()
    if not s.spec.has_draft or not v:
        return None
    return ["--spec-draft-ngl", v]


def _r_draft_device(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    v = s.spec.draft_device.strip()
    if not s.spec.has_draft or not v:
        return None
    return ["--spec-draft-device", v]


def _r_draft_ctk(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    v = s.spec.draft_cache_type_k.strip()
    if not s.spec.has_draft or not v:
        return None
    return ["--spec-draft-type-k", v]


def _r_draft_ctv(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    v = s.spec.draft_cache_type_v.strip()
    if not s.spec.has_draft or not v:
        return None
    return ["--spec-draft-type-v", v]


def _r_draft_sampling(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    v = s.spec.draft_sampling
    if not s.spec.has_draft or not v:
        return None
    return ["--spec-draft-sampling", v]


def _r_draft_n_ubatch(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.spec.has_draft or s.spec.draft_n_ubatch <= 0:
        return None
    return ["--spec-draft-n-ubatch", str(s.spec.draft_n_ubatch)]


def _r_slots(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # -1 = auto (llama-server sizes the slot count by free memory); any
    # other invalid value falls back to auto instead of breaking the launch.
    # Spec decode no longer forces 1 slot: since b10xxx (2026-05, PR #22838
    # "parallel drafting") the draft context serves all slots in parallel,
    # so MTP + N slots works on modern builds (older ones may clamp to 1).
    slots = s.slots if (s.slots == -1 or s.slots >= 1) else -1
    return ["-np", str(slots)]


def _r_cont_batching(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if s.cont_batching == "on":
        return ["--cont-batching"]
    if s.cont_batching == "off":
        return ["--no-cont-batching"]
    return None  # auto: server default (enabled)


def _r_kv_unified(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if s.kv_unified == "on":
        return ["--kv-unified"]
    if s.kv_unified == "off":
        return ["--no-kv-unified"]
    return None  # auto: server default (enabled when slots is auto)


def _r_kv_unified_preempt(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--no-kv-unified-preempt"] if not s.kv_unified_preempt else None


def _r_host(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--host", s.host]


def _r_port(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--port", str(s.port)]


def _r_api_key(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--api-key", s.api_key] if s.api_key.strip() else None


def _r_jinja(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--jinja"] if s.jinja else ["--no-jinja"]


def _r_prompt_hints(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--prompt-hints", "off"] if not s.prompt_hints else None


def _r_chat_input_special(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--no-chat-input-special"] if not s.chat_input_special else None


def _r_reasoning(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--reasoning-preserve"] if s.reasoning_preserve else ["--no-reasoning-preserve"]


def _r_reasoning_mode(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # "auto" = the server default (#193): emit nothing — same reason as
    # cont_batching/kv_unified/lazy_mode
    if s.reasoning == "auto":
        return None
    return ["--reasoning", s.reasoning]


def _r_reasoning_effort(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # one rule per flag keeps an old-build drop scoped (build_args drops a
    # whole rule when ANY of its flags is unknown)
    return ["--reasoning-effort", s.reasoning_effort] if s.reasoning_effort else None


def _r_reasoning_budget(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # -1 = the server default (unrestricted) — emit nothing for it
    return (["--reasoning-budget", str(s.reasoning_budget)]
            if s.reasoning_budget != -1 else None)


def _r_reasoning_budget_message(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    v = s.reasoning_budget_message.strip()
    return ["--reasoning-budget-message", v] if v else None


def _r_reasoning_format(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    return ["--reasoning-format", s.reasoning_format] if s.reasoning_format else None


def _r_fit(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # llama.cpp defaults fit_params=true, so OMITTING --fit is "on", not
    # "off" — the unchecked box must emit the explicit negative (#119).
    # An old build without the flag gets dropped by --help validation with
    # a warning (the sanctioned escape hatch).
    return ["--fit", "on" if s.fit else "off"]


def _r_fit_ctx(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # #192: one rule per flag keeps an old-build drop scoped to the flag
    return ["--fit-ctx", str(s.fit_ctx)] if s.fit_ctx > 0 else None


def _r_fit_target(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.fit_target:
        return None
    return ["--fit-target", ",".join(str(n) for n in s.fit_target)]


def _r_metrics(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    # always enabled: the dashboard depends on /metrics and /slots
    return ["--metrics", "--slots"]


def _split_extra(text: str) -> list[str]:
    """(#113) Split the extra_flags field. POSIX shlex eats backslashes —
    a pasted Windows path (`C:\\models\\my lora.gguf`) became
    `C:modelsmy` + a stray argument. posix=False keeps backslashes and
    still groups on quotes, but preserves the quote characters, so the
    surrounding pair is stripped afterwards."""
    if os.name == "nt":
        toks = shlex.split(text, posix=False)
        return [t[1:-1]
                if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t
                for t in toks]
    return shlex.split(text)


# short forms of the highest-impact panel-managed flags, so `-p 9999` in
# extra_flags collides with --port like `--port 9999` does (#113). Only
# unambiguous llama.cpp aliases belong here.
_EXTRA_ALIASES = {
    "-m": "--model",
    "-p": "--port",
    "-c": "--ctx-size",
    "-t": "--threads",
    "-ngl": "--n-gpu-layers",
    "--gpu-layers": "--n-gpu-layers",
    "--hostname": "--host",
    # the remaining short forms the semantic rules themselves emit
    "-a": "--alias",
    "-mm": "--mmproj",
    "-fa": "--flash-attn",
    "-lzm": "--lazy-mode",
    "-tb": "--threads-batch",
    "-b": "--batch-size",
    "-ub": "--ubatch-size",
    "-np": "--parallel",
    "-ctk": "--cache-type-k",
    "-ctv": "--cache-type-v",
    # draft-model controls (#190) — the unambiguous short forms of the flags
    # the new spec_draft_* rules emit, so `-ngld 8` in extra_flags collides
    # with the preset field like the long form does
    "-ngld": "--spec-draft-ngl",
    "--gpu-layers-draft": "--spec-draft-ngl",
    "--n-gpu-layers-draft": "--spec-draft-ngl",
    "-devd": "--spec-draft-device",
    "-ctkd": "--spec-draft-type-k",
    "-ctvd": "--spec-draft-type-v",
    # MoE / dense offload (#191)
    "-cmoe": "--cpu-moe",
    "-ncffn": "--n-cpu-ffn",
    # fit tuning (#192)
    "-fitc": "--fit-ctx",
    "-fitt": "--fit-target",
    # reasoning controls (#193)
    "-rea": "--reasoning",
}


def _canon_flag(name: str) -> str:
    return _EXTRA_ALIASES.get(name, name)


def _r_extra(s: LaunchSettings, c: FlagContext) -> Optional[list[str]]:
    if not s.apply_extra_flags:
        # (#154) toggle off: the saved text stays saved, it is just not
        # emitted (non-destructive include/exclude for the launch)
        return None
    if not s.extra_flags.strip():
        return None
    try:
        tokens = _split_extra(s.extra_flags)
    except ValueError:
        if c.warnings is not None:
            c.warnings.append(f"extra_flags could not be parsed: {s.extra_flags!r}")
        return None
    # (#113) llama.cpp keeps the LAST occurrence of a flag, so a bare
    # extra "--port 9999" silently beat the preset's 8080 while the panel's
    # readiness probe / proxy / stop still used 8080. Deterministic
    # precedence instead: panel-managed flags (those emitted by the
    # semantic rules) occur exactly once — the semantic value; colliding
    # extra occurrences are dropped with a warning.
    # Both sides are canonicalized: the rules emit SHORT forms for several
    # flags (-m, -c, -ngl, -t, ...), so comparing an alias-expanded extra
    # token against the raw emitted names only ever matched the flags whose
    # rule happens to emit the long form (--port, --host). `-c 16384` or
    # `--ctx-size 8192` in extra_flags went through as a duplicate and beat
    # the preset field silently.
    emitted = {_canon_flag(n) for n in c.emitted}
    kept: list[str] = []
    dropped: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _is_flag(tok):
            name = _flag_name(tok)
            canon = _canon_flag(name)
            if canon in emitted:
                dropped.append(canon)
                i += 1
                # consume the value token of "--flag value"; "--flag=value"
                # carried its value inside the flag token itself
                if "=" not in tok and i < len(tokens) \
                        and not _is_flag(tokens[i]):
                    i += 1
                continue
        kept.append(tok)
        i += 1
    if dropped and c.warnings is not None:
        c.warnings.append(
            "extra_flags dropped (panel-managed, set the preset field "
            "instead): " + ", ".join(sorted(set(dropped))))
    return kept or None


FLAG_RULES: list[tuple[str, Callable[[LaunchSettings, FlagContext], Optional[list[str]]]]] = [
    ("model", _r_model),
    ("models_dir", _r_models_dir),
    ("models_preset", _r_models_preset),
    ("models_max", _r_models_max),
    ("models_memory_margin", _r_models_memory_margin),
    ("models_autoload", _r_models_autoload),
    ("alias", _r_alias),
    ("mmproj", _r_mmproj),
    ("lora", _r_lora),
    ("lora_init_without_apply", _r_lora_init_without_apply),
    ("context_size", _r_ctx),
    ("n_gpu_layers", _r_ngl),
    ("n_cpu_moe", _r_ncmoe),
    ("cpu_moe", _r_cpu_moe),
    ("n_cpu_ffn", _r_n_cpu_ffn),
    ("moe_cache_mib", _r_moe_cache_mib),
    ("moe_cache_cpu_share", _r_moe_cache_cpu_share),
    ("moe_cache_fit", _r_moe_cache_fit),
    ("override_tensors", _r_override),
    ("cache_type_k", _r_ctk),
    ("cache_type_v", _r_ctv),
    ("flash_attn", _r_fa),
    ("load_mode", _r_load),
    ("lazy_mode", _r_lazy),
    ("tensor_split", _r_split),
    ("main_gpu", _r_main_gpu),
    ("split_mode", _r_split_mode),
    ("threads", _r_threads),
    ("threads_batch", _r_threads_batch),
    ("batch_size", _r_batch),
    ("micro_batch", _r_ubatch),
    ("cache_reuse", _r_cache_reuse),
    ("cache_ram", _r_cache_ram),
    ("cache_idle_slots", _r_cache_idle_slots),
    ("cache_disk", _r_cache_disk),
    ("cache_disk_max_mib", _r_cache_disk_max_mib),
    ("cache_disk_min_tokens", _r_cache_disk_min_tokens),
    ("spec", _r_spec),
    ("spec_draft_ngl", _r_draft_ngl),
    ("spec_draft_device", _r_draft_device),
    ("spec_draft_cache_type_k", _r_draft_ctk),
    ("spec_draft_cache_type_v", _r_draft_ctv),
    ("spec_draft_sampling", _r_draft_sampling),
    ("spec_draft_n_ubatch", _r_draft_n_ubatch),
    ("slots", _r_slots),
    ("cont_batching", _r_cont_batching),
    ("kv_unified", _r_kv_unified),
    ("kv_unified_preempt", _r_kv_unified_preempt),
    ("host", _r_host),
    ("port", _r_port),
    ("api_key", _r_api_key),
    ("jinja", _r_jinja),
    ("prompt_hints", _r_prompt_hints),
    ("chat_input_special", _r_chat_input_special),
    ("reasoning_preserve", _r_reasoning),
    ("reasoning_mode", _r_reasoning_mode),
    ("reasoning_effort", _r_reasoning_effort),
    ("reasoning_budget", _r_reasoning_budget),
    ("reasoning_budget_message", _r_reasoning_budget_message),
    ("reasoning_format", _r_reasoning_format),
    ("fit", _r_fit),
    ("fit_ctx", _r_fit_ctx),
    ("fit_target", _r_fit_target),
    ("observability", _r_metrics),
    ("extra_flags", _r_extra),
]


# a CLI flag starts with '-' or '--' followed by a letter; tokens like
# '-0.5' or '-1' are negative *values*, not flags
_FLAG_TOKEN_RE = re.compile(r"^--?[A-Za-z]")


def _is_flag(token: str) -> bool:
    return bool(_FLAG_TOKEN_RE.match(token))


def _flag_name(token: str) -> str:
    # '--temp=0.7' style: the documented name is the part before '='
    return token.split("=", 1)[0]


def build_args(
    s: LaunchSettings,
    models_root: Optional[Path] = None,
    supported: Optional[set[str]] = None,
) -> tuple[list[str], list[str]]:
    """Translate semantic settings into CLI argument tokens.

    `supported` (from parse_supported_flags) enables the version check:
    unknown flags are dropped and reported as warnings (plan 4.4).
    Returns (args, warnings).
    """
    ctx = FlagContext(models_root=models_root, warnings=None)
    args: list[str] = []
    warnings: list[str] = []
    ctx.warnings = warnings

    for key, builder in FLAG_RULES:
        tokens = builder(s, ctx)
        if not tokens:
            continue
        if supported is not None:
            unknown = [t for t in tokens if _is_flag(t) and _flag_name(t) not in supported]
            if unknown:
                warnings.append(
                    f"flag(s) {', '.join(unknown)} (setting: {key}) are not supported by "
                    f"this llama-server version — skipped"
                )
                continue
        args.extend(tokens)
        # #113: remember the panel-managed flag names actually emitted
        # before extra_flags (which is last in FLAG_RULES) so they stay single
        for t in tokens:
            if _is_flag(t):
                ctx.emitted.add(_flag_name(t))

    return args, warnings


# ---------------------------------------------------------------------------
# --help parsing (plan 4.4)
# ---------------------------------------------------------------------------

_HELP_FLAG_RE = re.compile(r"(?:^|\s)(--?[A-Za-z][A-Za-z0-9-]*)")
# --spec-type value hint is a comma/pipe-separated list with no spaces:
# "  --spec-type none,draft-simple,...,ngram-mod   <description>"
_SPEC_TYPE_VALUE_RE = re.compile(r"^\s*--spec-type\s+([A-Za-z0-9,|\[\]-]+)")

_help_cache: dict[tuple[str, float], tuple[set[str], set[str]]] = {}


def _parse_help_output(out: bytes) -> tuple[set[str], set[str]]:
    """(documented flag names, documented --spec-type values) from --help."""
    flags: set[str] = set()
    spec_types: set[str] = set()
    for line in out.decode(errors="replace").splitlines():
        for m in _HELP_FLAG_RE.finditer(line):
            flags.add(m.group(1))
        if not spec_types:
            m = _SPEC_TYPE_VALUE_RE.match(line)
            if m:
                hint = m.group(1).strip("[]<>")
                types = {t.strip() for t in re.split(r"[,|]", hint) if t.strip()}
                # "none" is documented by every build — sanity marker
                if "none" in types:
                    spec_types = types
    return flags, spec_types


async def parse_help(exe: str) -> tuple[set[str], set[str]]:
    """Run `llama-server --help`.

    Returns (documented flag names, documented --spec-type values). Cached
    per (exe path, mtime). Returns empty sets on any failure (in which
    case no version check is performed).
    """
    try:
        path = Path(exe)
        key = (str(path), path.stat().st_mtime if path.exists() else 0.0)
        if key in _help_cache:
            return _help_cache[key]
        proc = await asyncio.create_subprocess_exec(
            *spawn_argv(exe, "--help"),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **no_window_kwargs(),
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        except asyncio.TimeoutError:
            # A hung --help must not leak a subprocess — failures are not
            # cached, so one orphan would accumulate per launch attempt (#69).
            proc.kill()
            with contextlib.suppress(Exception):
                await proc.wait()
            raise
        result = _parse_help_output(out)
        _help_cache[key] = result
        return result
    except (OSError, asyncio.TimeoutError):
        return (set(), set())
