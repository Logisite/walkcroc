"""Scheduling rules: junk detection, prioritisation, reorganisation."""

from walkcroc.kernel.scheduling.domains import is_denylisted, registrable_domain
from walkcroc.kernel.scheduling.rules import (
    is_asset_url,
    is_junk_email,
    on_target,
    prioritise,
    reclassify,
    reorganise,
)

__all__ = [
    "is_asset_url",
    "is_denylisted",
    "is_junk_email",
    "on_target",
    "prioritise",
    "reclassify",
    "registrable_domain",
    "reorganise",
]
