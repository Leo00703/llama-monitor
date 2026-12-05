"""LiliCorr speculative decoding — `draft-lilicorr`.

DFlash backbone + a candidate scorer head (llama.cpp #30506): a small
transformer over the top-k candidates of each block position, conditioned
on the target's hidden state at the last position, scores the paths
through the block like the DFlash2 selector. The explicit type must match
the draft's head — on a mismatch, speculative decoding is not
initialized.

--spec-draft-p-min truncates the draft at the first step whose scorer
probability falls below P (default 0 = disabled).
"""

from __future__ import annotations

from ..schema import LaunchSettings, SpecSettings
from .base import DRAFTER_REQUIRED, Technique, Resolver


class _LiliCorr(Technique):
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


TECHNIQUE = _LiliCorr(
    spec_type="draft-lilicorr",
    label="draft-lilicorr",
    description=(
        "DFlash backbone + candidate scorer head (#30506); the type must "
        "match the draft's head. Optional scorer-probability early-stop "
        "(--spec-draft-p-min)."
    ),
    drafter=DRAFTER_REQUIRED,
    extra_fields=("draft_conf_min",),
)
