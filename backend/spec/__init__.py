"""Speculative decoding techniques (issue #17) — one module per technique.

The registry maps the DRAFT-MODEL --spec-type values implemented by
llama.cpp main to Technique objects (UI metadata, extra fields, flag
translation, validation). spec_type is a comma-separated list (#55): at
most one draft-model type (the only kind with a registry entry — it owns
the shared draft context) plus any number of ngram types, which need no
drafter or extra fields and are handled directly in flags._ngram_flags.
"""

from __future__ import annotations

from typing import Optional

from .base import Technique
from .dflash import TECHNIQUE as _DFLASH
from .dflash2 import TECHNIQUE as _DFLASH2
from .dspark import TECHNIQUE as _DSPARK
from .draft_simple import TECHNIQUE as _DRAFT_SIMPLE
from .eagle3 import TECHNIQUE as _EAGLE3
from .lilicorr import TECHNIQUE as _LILICORR
from .mtp import TECHNIQUE as _MTP

TECHNIQUES: dict[str, Technique] = {
    t.spec_type: t
    for t in (_MTP, _DFLASH, _DFLASH2, _DSPARK, _LILICORR,
              _DRAFT_SIMPLE, _EAGLE3)
}


def get(spec_type: str) -> Optional[Technique]:
    """The technique for a --spec-type value, or None (none/ngram-*/unknown)."""
    return TECHNIQUES.get(spec_type)


__all__ = ["Technique", "TECHNIQUES", "get"]
