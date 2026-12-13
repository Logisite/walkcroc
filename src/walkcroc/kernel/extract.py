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
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from walkcroc.kernel.config import (
    FREEMAIL_DOMAINS,
    GENERIC_LOCALPARTS,
    PLACEHOLDER_DOMAINS,
)

try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None  # type: ignore

if TYPE_CHECKING:
    from bs4 import BeautifulSoup as _SoupBase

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
    source: str  # text | mailto | cfemail | obfuscated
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


def _classify(email: str, crawl_domain: str) -> str:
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


def _context(text: str, needle: str, radius: int = 90) -> str:
    i = text.lower().find(needle.lower())
    if i < 0:
        return ""
    s = max(0, i - radius)
    e = min(len(text), i + len(needle) + radius)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def _add_email(hits: dict[str, str], email: str, source: str) -> None:
    e = email.strip().strip(".,;:()[]<>\"'").lower()
    if EMAIL_RE.fullmatch(e) and e not in hits:
        hits[e] = source


def _parse_soup(html_text: str) -> _SoupBase | None:
    if BeautifulSoup is None or not html_text:
        return None
    try:
        return BeautifulSoup(html_text, "lxml")
    except Exception:
        try:
            return BeautifulSoup(html_text, "html.parser")
        except Exception:
            return None


def _source_text(soup: _SoupBase | None, html_text: str) -> tuple[str, str]:
    if soup is not None:
        title = (
            (soup.title.string or "").strip()
            if soup.title and soup.title.string
            else ""
        )
        return title, soup.get_text(" ")
    return "", re.sub(r"<[^>]+>", " ", html_text or "")


def _harvest_hrefs(
    soup: _SoupBase, base_url: str, hits: dict[str, str], links: list[str]
) -> None:
    from urllib.parse import urljoin

    for a in soup.select("a[href]"):
        raw_href = a.get("href")
        href = raw_href.strip() if isinstance(raw_href, str) else ""
        if href.lower().startswith("mailto:"):
            for e in EMAIL_RE.findall(unquote(href[7:])):
                _add_email(hits, e, "mailto")
        elif href and not href.startswith(("#", "javascript:", "data:", "tel:")):
            links.append(urljoin(base_url, href))


def _harvest_cfemail(soup: _SoupBase, hits: dict[str, str]) -> None:
    for el in soup.select("[data-cfemail]"):
        cf_val = el.get("data-cfemail")
        decoded = cf_decode(cf_val if isinstance(cf_val, str) else "")
        if "@" in decoded:
            _add_email(hits, decoded, "cfemail")


def extract_from_html(
    html_text: str, crawl_domain: str, base_url: str = ""
) -> PageExtraction:
    """Full extraction for one fetched page. Never raises on bad HTML."""
    out = PageExtraction()
    soup = _parse_soup(html_text)
    out.title, text = _source_text(soup, html_text)
    text = re.sub(r"\s+", " ", text)
    out.text = text

    hits: dict[str, str] = {}
    for e in EMAIL_RE.findall(text):
        _add_email(hits, e, "text")
    for e in EMAIL_RE.findall(deobfuscate(text)):
        _add_email(hits, e, "obfuscated")

    if soup is not None:
        _harvest_hrefs(soup, base_url, hits, out.links)
        _harvest_cfemail(soup, hits)

    for email, source in hits.items():
        out.emails.append(
            FoundEmail(
                email=email,
                kind=_classify(email, crawl_domain),
                source=source,
                context=_context(text, email),
            )
        )
    out.emails.sort(key=lambda x: (x.kind, x.email))
    return out


def registrable_match(email_domain: str, crawl_domain: str) -> bool:
    """True if email_domain is crawl_domain or a subdomain of it."""
    d = email_domain.lower().split(":")[0].removeprefix("www.")
    c = crawl_domain.lower().split(":")[0].removeprefix("www.")
    return d == c or d.endswith("." + c)
