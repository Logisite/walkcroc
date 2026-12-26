"""Domain identity policy: registrable domains and seed denylists."""

from __future__ import annotations

from collections.abc import Iterable

_SECOND_LEVEL_SUFFIXES = frozenset({"co", "com", "org", "net", "ac", "gov"})


def registrable_domain(host: str) -> str:
    """Registrable domain for a host; IPs and single labels stay whole."""
    cleaned = host.lower().removeprefix("www.").rstrip(".").split(":")[0]
    labels = [part for part in cleaned.split(".") if part]
    if len(labels) <= 2 or cleaned.replace(".", "").isdigit():
        return cleaned
    if len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def is_denylisted(registrable: str, host: str, denylist: Iterable[str]) -> bool:
    """True when a registrable domain or host matches the seed denylist."""
    denied = {
        registrable_domain(entry.strip().lower()) for entry in denylist if entry.strip()
    }
    return registrable in denied or any(
        host == deny or host.endswith("." + deny) for deny in denied
    )
