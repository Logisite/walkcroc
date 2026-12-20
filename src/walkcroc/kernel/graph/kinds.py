"""Email kind classification: the one rule used at deposit and backfill."""

from __future__ import annotations

from walkcroc.kernel.config import (
    FREEMAIL_DOMAINS,
    GENERIC_LOCALPARTS,
    PLACEHOLDER_DOMAINS,
)


def classify_email(email: str, seed_domains: set[str]) -> str:
    """Kind against the seed set (not the email's own domain, which would
    make everything 'personal'): generic wordlist -> generic, freemail ->
    personal_freemail, on-seed -> personal, otherwise third_party."""
    local, _, dom = email.partition("@")
    dom = dom.lower().rstrip(".")
    base = local.lower().split("+")[0]
    if dom in PLACEHOLDER_DOMAINS or base in {"example", "test", "user"}:
        return "placeholder"
    if base in GENERIC_LOCALPARTS:
        return "generic"
    if dom in FREEMAIL_DOMAINS:
        return "personal_freemail"
    seeds = {s.lower().removeprefix("www.").rstrip("/") for s in seed_domains}
    if any(dom == s or dom.endswith("." + s) for s in seeds):
        return "personal"
    return "third_party"
