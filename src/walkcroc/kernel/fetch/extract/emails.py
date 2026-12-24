"""Finding emails in text: harvest, de-obfuscation, classification."""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field
from typing import Any

from walkcroc.kernel.config import (
    FREEMAIL_DOMAINS,
    GENERIC_LOCALPARTS,
    PLACEHOLDER_DOMAINS,
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_AT_FORMS = [
    (r"\s*[\[\(]\s*at\s*[\]\)]\s*", "@"),
    (r"\s*\{at\}\s*", "@"),
    (
        r"\s+at\s+(?=[A-Za-z0-9-]+\s*(\[|\(|\.)?\s*(com|org|net|io|dev|ai|co|edu|gov|info|biz)\b)",
        "@",
    ),
    (r"(\w)\s*@\s*(\w)", r"\1@\2"),
]
_DOT_FORMS = [
    (r"\s*[\[\(]\s*dot\s*[\]\)]\s*", "."),
    (r"\s*\{dot\}\s*", "."),
]


def cf_decode(hexstr: str) -> str:
    """Decode a Cloudflare data-cfemail hex string (first byte = XOR key)."""
    try:
        raw = bytes.fromhex(hexstr.strip())
        return "".join(chr(b ^ raw[0]) for b in raw[1:])
    except Exception:
        return ""


def deobfuscate(text: str) -> str:
    """Normalise common obfuscated spellings back to name@domain.tld."""
    t = html_lib.unescape(text)
    for pat, repl in _AT_FORMS:
        t = re.sub(pat, repl, t, flags=re.I)
    for pat, repl in _DOT_FORMS:
        t = re.sub(pat, repl, t, flags=re.I)
    return t


@dataclass
class FoundEmail:
    email: str
    kind: str  # personal | generic | personal_freemail | third_party | placeholder
    source: str  # text | mailto | cfemail | obfuscated | pdf
    context: str = ""  # ±90 chars of surrounding text, whitespace-collapsed

    def to_dict(self) -> dict[str, Any]:
        return {
            "email": self.email,
            "kind": self.kind,
            "source": self.source,
            "context": self.context,
        }


@dataclass
class PageExtraction:
    text: str = ""
    links: list[str] = field(default_factory=list)
    emails: list[FoundEmail] = field(default_factory=list)
    title: str = ""

    def emails_only(self) -> list[str]:
        return [e.email for e in self.emails]


def classify(email: str, crawl_domain: str) -> str:
    local, _, domain = email.partition("@")
    domain = domain.lower().rstrip(".")
    local_base = local.lower().split("+")[0]
    if domain in PLACEHOLDER_DOMAINS or local_base in {
        "example",
        "test",
        "user",
        "admin@example",
    }:
        return "placeholder"
    bare = crawl_domain.lower().removeprefix("www.")
    host_only = bare.split(":")[0]
    if domain == host_only or domain.endswith("." + host_only):
        return "generic" if local_base in GENERIC_LOCALPARTS else "personal"
    if domain in FREEMAIL_DOMAINS:
        # A named-person freemail is personal; a functional word is generic.
        return "generic" if local_base in GENERIC_LOCALPARTS else "personal_freemail"
    return "third_party"


# Backwards-compatible alias used by tests and older callers.
_classify = classify


def context(text: str, needle: str, radius: int = 90) -> str:
    i = text.lower().find(needle.lower())
    if i < 0:
        return ""
    s = max(0, i - radius)
    e = min(len(text), i + len(needle) + radius)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def add_email(hits: dict[str, str], email: str, source: str) -> None:
    e = email.strip().strip(".,;:()[]<>\"'").lower()
    if EMAIL_RE.fullmatch(e) and e not in hits:
        hits[e] = source


def harvest_hits(text: str, source: str = "text") -> dict[str, str]:
    """Email -> source hits from plain text, including de-obfuscated forms."""
    hits: dict[str, str] = {}
    for e in EMAIL_RE.findall(text):
        add_email(hits, e, source)
    for e in EMAIL_RE.findall(deobfuscate(text)):
        add_email(hits, e, "obfuscated")
    return hits


def classify_hits(
    hits: dict[str, str], text: str, crawl_domain: str
) -> list[FoundEmail]:
    found = [
        FoundEmail(
            email=email,
            kind=classify(email, crawl_domain),
            source=source,
            context=context(text, email),
        )
        for email, source in hits.items()
    ]
    found.sort(key=lambda x: (x.kind, x.email))
    return found


def harvest_emails(
    text: str, crawl_domain: str, source: str = "text"
) -> list[FoundEmail]:
    return classify_hits(harvest_hits(text, source), text, crawl_domain)


def registrable_match(email_domain: str, crawl_domain: str) -> bool:
    """True if email_domain is crawl_domain or a subdomain of it."""
    d = email_domain.lower().split(":")[0].removeprefix("www.")
    c = crawl_domain.lower().split(":")[0].removeprefix("www.")
    return d == c or d.endswith("." + c)
