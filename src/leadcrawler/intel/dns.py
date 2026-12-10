"""DNS intelligence via Google DNS-over-HTTPS JSON API.

The gold here is the DMARC record: `rua=mailto:<mailbox>` is a public,
machine-readable pointer to a real mailbox — at Kastle it names the CTO
(a named mailbox in the wild). MX/SPF reveal mail infrastructure (provider intel
that corroborates company identity); verification TXT strings are
recorded as props, never treated as contact addresses.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

_MAILTO_RE = re.compile(r"mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.I)


def _resolve(name: str, rtype: str, timeout: int = 20) -> list[str]:
    url = "https://dns.google/resolve?" + urllib.parse.urlencode({"name": name, "type": rtype})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return [a.get("data", "") for a in data.get("Answer", [])]


def collect_domain(graph, domain: str) -> dict:
    """Deposit domain node, DMARC report mailboxes, MX providers."""
    stats = {"domain": domain, "dmarc_rua": [], "dmarc_ruf": [], "mx": [], "errors": []}
    graph.upsert_node("domain", domain, {})
    # DMARC on _dmarc.<domain>
    try:
        for txt in _resolve(f"_dmarc.{domain}", "TXT"):
            for kind in ("rua", "ruf"):
                m = re.search(rf"{kind}=mailto:([^;\s]+)", txt, re.I)
                if m:
                    stats[f"dmarc_{kind}"].append(m.group(1).lower())
            for em in _MAILTO_RE.findall(txt):
                graph.add_edge("domain", domain, "dmarc_reports_to", "email", em,
                               f"https://dns.google/resolve?name=_dmarc.{domain}&type=TXT")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"dmarc: {type(e).__name__}")
    # MX hosts (provider intel as domain nodes)
    try:
        for mx in _resolve(domain, "MX"):
            host = mx.split()[-1].rstrip(".") if mx.split() else ""
            if host:
                stats["mx"].append(host)
                graph.add_edge("domain", domain, "mail_hosted_by", "domain", host,
                               f"https://dns.google/resolve?name={domain}&type=MX")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"mx: {type(e).__name__}")
    return stats
