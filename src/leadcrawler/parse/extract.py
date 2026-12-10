"""Email extraction and classification from fetched pages.

Pipeline per page:
  1. BeautifulSoup parse (lxml if available, else html.parser)
  2. visible text + mailto: hrefs + Cloudflare data-cfemail attributes
  3. de-obfuscation pass ([at]/[dot]/spaced forms) on the text
  4. regex harvest, lower-cased dedupe
  5. classification per address: personal / generic / personal_freemail /
     third_party / placeholder, with a context snippet for audit

Classification rules encode the project policy: named-person mailboxes at
the crawled domain (or a known freemail) are leads; functional boxes are
generic; addresses belonging to other organisations (testimonials, demo
content, customer logos) are third-party and never filed against the
crawled company.
"""
from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from ..core.config import FREEMAIL_DOMAINS, GENERIC_LOCALPARTS, PLACEHOLDER_DOMAINS

try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None  # type: ignore

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_AT_FORMS = [
    (r"\s*[\[\(]\s*at\s*[\]\)]\s*", "@"),
    (r"\s*\{at\}\s*", "@"),
    (r"\s+at\s+(?=[A-Za-z0-9-]+\s*(\[|\(|\.)?\s*(com|org|net|io|dev|ai|co|edu|gov|info|biz)\b)", "@"),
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
    kind: str                      # personal | generic | personal_freemail | third_party | placeholder
    source: str                    # text | mailto | cfemail | obfuscated
    context: str = ""              # ±90 chars of surrounding text, whitespace-collapsed

    def to_dict(self) -> dict:
        return {"email": self.email, "kind": self.kind, "source": self.source, "context": self.context}


@dataclass
class PageExtraction:
    text: str = ""
    links: list[str] = field(default_factory=list)
    emails: list[FoundEmail] = field(default_factory=list)
    title: str = ""

    def emails_only(self) -> list[str]:
        return [e.email for e in self.emails]


def _classify(email: str, crawl_domain: str) -> str:
    local, _, domain = email.partition("@")
    domain = domain.lower().rstrip(".")
    local_base = local.lower().split("+")[0]
    if domain in PLACEHOLDER_DOMAINS or local_base in {"example", "test", "user", "admin@example"}:
        return "placeholder"
    bare = crawl_domain.lower().removeprefix("www.")
    host_only = bare.split(":")[0]
    if domain == host_only or domain.endswith("." + host_only):
        return "generic" if local_base in GENERIC_LOCALPARTS else "personal"
    if domain in FREEMAIL_DOMAINS:
        # A named-person freemail is personal; a functional word is generic.
        return "generic" if local_base in GENERIC_LOCALPARTS else "personal_freemail"
    return "third_party"


def _context(text: str, needle: str, radius: int = 90) -> str:
    i = text.lower().find(needle.lower())
    if i < 0:
        return ""
    s = max(0, i - radius)
    e = min(len(text), i + len(needle) + radius)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def extract_from_html(html_text: str, crawl_domain: str, base_url: str = "") -> PageExtraction:
    """Full extraction for one fetched page. Never raises on bad HTML."""
    out = PageExtraction()
    soup = None
    if BeautifulSoup is not None and html_text:
        try:
            soup = BeautifulSoup(html_text, "lxml")
        except Exception:
            try:
                soup = BeautifulSoup(html_text, "html.parser")
            except Exception:
                soup = None
    if soup is not None:
        out.title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
        text = soup.get_text(" ")
    else:
        text = re.sub(r"<[^>]+>", " ", html_text or "")
    text = re.sub(r"\s+", " ", text)
    out.text = text

    raw_hits: dict[str, str] = {}  # email(lower) -> first source seen
    def add(email: str, source: str) -> None:
        e = email.strip().strip(".,;:()[]<>\"'").lower()
        if EMAIL_RE.fullmatch(e) and e not in raw_hits:
            raw_hits[e] = source

    for e in EMAIL_RE.findall(text):
        add(e, "text")
    for e in EMAIL_RE.findall(deobfuscate(text)):
        add(e, "obfuscated")

    if soup is not None:
        from urllib.parse import urljoin

        for a in soup.select("a[href]"):
            href = (a.get("href") or "").strip()
            if href.lower().startswith("mailto:"):
                for e in EMAIL_RE.findall(unquote(href[7:])):
                    add(e, "mailto")
            elif href and not href.startswith(("#", "javascript:", "data:", "tel:")):
                out.links.append(urljoin(base_url, href))
        for el in soup.select("[data-cfemail]"):
            decoded = cf_decode(el.get("data-cfemail") or "")
            if "@" in decoded:
                add(decoded, "cfemail")

    for email, source in raw_hits.items():
        out.emails.append(FoundEmail(
            email=email,
            kind=_classify(email, crawl_domain),
            source=source,
            context=_context(text, email),
        ))
    out.emails.sort(key=lambda x: (x.kind, x.email))
    return out


def registrable_match(email_domain: str, crawl_domain: str) -> bool:
    """True if email_domain is crawl_domain or a subdomain of it."""
    d = email_domain.lower().split(":")[0].removeprefix("www.")
    c = crawl_domain.lower().split(":")[0].removeprefix("www.")
    return d == c or d.endswith("." + c)
