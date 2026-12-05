"""DFlash speculative decoding — `draft-dflash`.

Block-diffusion draft: the draft model emits a whole block of tokens in
a single forward pass, injecting the target's hidden states into its
attention. --spec-draft-n-max is clamped by llama.cpp to the draft
model's trained block size.

DFlash2, DSpark and LiliCorr drafts are DFlash backbones with a head on
the block; `draft-dflash` runs each of them with the driver of its head.
The explicit types (#32016 split) must match the draft's head — on a
mismatch, speculative decoding is not initialized. Without --spec-type,
the type is detected from the draft model itself.
"""

from __future__ import annotations

from ..schema import LaunchSettings, SpecSettings
from .base import DRAFTER_REQUIRED, Technique, Resolver


class _DFlash(Technique):
    def flags(self, spec: SpecSettings, resolve: Resolver) -> list[str]:
        out = super().flags(spec, resolve)
        if spec.draft_conf_min > 0:
            out.extend(["--spec-draft-p-min", f"{spec.draft_conf_min:.4g}"])
        return out

    def validate(self, s: LaunchSettings) -> list[str]:
        errors = super().validate(s)
        if not 0.0 <= s.spec.draft_conf_min <= 1.0:
            errors.append("spec.draft_conf_min must be between 0 and 1")
        return errors


TECHNIQUE = _DFlash(
    spec_type="draft-dflash",
    label="draft-dflash",
    description=(
        "Block-diffusion draft; emits a whole token block per forward pass. "
        "Runs any DFlash-backbone draft with its head's driver — the explicit "
        "dflash2/dspark/lilicorr types must match the head. n-max is clamped "
        "to the draft's trained block size."
    ),
    drafter=DRAFTER_REQUIRED,
    extra_fields=("draft_conf_min",),
)
