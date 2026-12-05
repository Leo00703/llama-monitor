"""DFlash2 speculative decoding — `draft-dflash2`.

DFlash backbone + local convolution + a candidate selector on the block
(llama.cpp #27816/#30663). #32016 split it out of `draft-dflash` into its
own type: `draft-dflash` remains the generic driver (it runs any
DFlash-backbone draft with the driver of its head), while the explicit
types must match the draft's head — on a mismatch, speculative decoding
is not initialized.

--spec-draft-p-min truncates the draft at the first step whose selector
probability falls below P (default 0 = disabled). --spec-draft-n-max is
clamped by llama.cpp to the draft model's trained block size.
"""

from __future__ import annotations

from ..schema import LaunchSettings, SpecSettings
from .base import DRAFTER_REQUIRED, Technique, Resolver


class _DFlash2(Technique):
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


TECHNIQUE = _DFlash2(
    spec_type="draft-dflash2",
    label="draft-dflash2",
    description=(
        "DFlash backbone + candidate selector head (split out of "
        "draft-dflash, #32016); the type must match the draft's head. "
        "Optional selector-probability early-stop (--spec-draft-p-min)."
    ),
    drafter=DRAFTER_REQUIRED,
    extra_fields=("draft_conf_min",),
)
